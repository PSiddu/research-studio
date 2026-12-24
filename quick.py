"""Quick mode: one strong-model pass per script part, then verification.

Approved by the user on 2026-12-17 after a single strong-model call outscored the
multi-stage pipeline on their script (docs/EVALUATION_RESULTS.md, "Single-call
baselines"). The thorough pipeline in scripts.py is unchanged and still available.

1. Strong pass. The script is split at paragraph breaks; every part is checked
   by one strong-model call with web search. Earlier text is passed as
   read-only context so references resolve across part boundaries.
2. Anchoring. Python locates each returned quote in the script. A quote that
   cannot be found is kept and marked unplaced, never silently dropped. Every
   sentence without a claim is listed.
3. Source check. A cited URL is marked observed only if it appeared in that
   call's own web search results; anything else is labeled unverified.
4. Blind second opinion. Claims judged Contradicted, Misleading or
   Insufficient, and Supported claims with no observed source, are rechecked
   by an independent call that is not told the first verdict. Disagreement is
   reported as such rather than resolved by fiat.
"""

import asyncio
from dataclasses import dataclass, field
import os
import random
import re
import sys
import time
from typing import Literal

from agents import Agent, ModelSettings, Runner, WebSearchTool
from openai.types.shared import Reasoning

from orchestrator import instructions_for, invoke
from schemas import Record, Verdict
from script_parts import split_parts
from scripts import MAX_CHARACTERS, index_units
from validation import WorkflowError, searches, source_key, validate_input

STRONG_MODEL = os.getenv("OPENAI_STRONG_MODEL") or "gpt-6.2-sol"
STRONG_EFFORT = os.getenv("OPENAI_STRONG_EFFORT", "medium") or None
# One call checks the whole script. Only very long scripts (~5,000+ words) are
# split, at paragraph breaks, into parts of about PART_UNITS sentences.
SINGLE_CALL_CHARS = 30_000
PART_UNITS = 150
CONTEXT_CHARS = 1200
CHECK_TIMEOUT = 600
OPINION_TIMEOUT = 480
OPINION_BATCH = 30      # claims re-checked together in one blind call
DEFAULT_CONCURRENCY = 4
MAX_CONCURRENCY = 8
DEFAULT_CALL_LIMIT = 12
MAX_CALL_LIMIT = 60
FALSEISH = {"Contradicted", "Misleading"}


class QuickSource(Record):
    title: str
    url: str
    stance: Literal["supports", "contradicts", "context", "qualifies"]
    note: str


class QuickClaim(Record):
    quote: str
    claim: str
    verdict: Verdict
    explanation: str
    correction: str | None
    sources: list[QuickSource]


class QuickCheck(Record):
    claims: list[QuickClaim]


class Opinion(Record):
    id: str
    verdict: Verdict
    explanation: str
    sources: list[QuickSource]


class Opinions(Record):
    opinions: list[Opinion]


def strong_agent(name, prompt, output, max_tokens, search=True, effort=None, max_searches=None):
    """effort overrides OPENAI_STRONG_EFFORT for roles that need less reasoning;
    max_searches caps web searches per call (each search costs a fee plus the
    page text it adds to the input)."""
    effort = effort or STRONG_EFFORT
    return Agent(
        name=name, model=STRONG_MODEL, instructions=instructions_for(prompt), output_type=output,
        tools=[WebSearchTool()] if search else [],
        model_settings=ModelSettings(
            max_tokens=max_tokens,
            reasoning=Reasoning(effort=effort) if effort else None,
            response_include=["web_search_call.action.sources"] if search else None,
            extra_body={"max_tool_calls": max_searches} if search and max_searches else None),
    )


# USD per million tokens (input, cached input, output) and per web search, for
# the cost readout. Unknown models show no cost.
PRICES = {"gpt-6.2-sol": (2.00, 0.10, 10.00, 0.01), "gpt-4.1-mini": (0.40, 0.10, 1.60, 0.01)}


def call_cost(result, model=None):
    """Estimated USD for one finished agent run, from its reported usage."""
    prices = PRICES.get(model or STRONG_MODEL)
    if prices is None:
        return None
    inp, cached_rate, out, per_search = prices
    total = 0.0
    for response in getattr(result, "raw_responses", ()) or ():
        usage = getattr(response, "usage", None)
        if usage is None:
            continue
        details = getattr(usage, "input_tokens_details", None)
        cached = getattr(details, "cached_tokens", 0) or 0
        total += ((usage.input_tokens - cached) * inp + cached * cached_rate
                  + usage.output_tokens * out) / 1_000_000
        total += per_search * sum(1 for item in getattr(response, "output", ()) or ()
                                  if getattr(item, "type", "") == "web_search_call")
    return total


# Output caps include reasoning tokens. A ~10-sentence part used well under this.
checker = strong_agent("Quick Checker", "quick_check.md", QuickCheck, 20000)
second_opinion = strong_agent("Second Opinion", "second_opinion.md", Opinions, 12000)


# ---- Source observation ---------------------------------------------------

def observed_urls(result):
    """Keys of URLs returned by this call's completed web searches. Pages the model
    chose to open, and citation annotations, are not evidence that a search saw them
    (same rule as validation.searches)."""
    keys = set()
    for call in searches("quick", result):
        if call.status != "completed":
            continue
        for url in call.urls or ():
            try:
                keys.add(source_key(url))
            except WorkflowError:
                continue
    return keys


def mark_sources(sources, observed):
    """Safe URLs only; each labeled by whether its own call's search saw it."""
    rows, seen = [], set()
    for source in sources:
        try:
            key = source_key(source.url)
        except WorkflowError:
            continue
        if key in seen:
            continue
        seen.add(key)
        rows.append({"title": source.title, "url": key, "stance": source.stance,
                     "note": source.note, "observed": key in observed})
    return rows


# ---- Anchoring --------------------------------------------------------------

FOLD = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"',
                      "‟": '"', "–": "-", "—": "-", "‐": "-", "‑": "-", " ": " "})


def folded(text):
    """Text with typographic variants folded, whitespace collapsed and case folded,
    plus a map from each folded index back to the original index."""
    chars, mapping = [], []
    space = False
    for index, char in enumerate(text.translate(FOLD)):
        if char.isspace():
            if not space and chars:
                chars.append(" ")
                mapping.append(index)
            space = True
            continue
        space = False
        for piece in char.casefold():  # casefold can expand ("ß" -> "ss").
            chars.append(piece)
            mapping.append(index)
    return "".join(chars), mapping


def anchor(text, quote, start_from=0):
    """(start, end) of quote in text, preferring matches at or after start_from."""
    quote = quote.strip()
    if not quote:
        return None
    for begin in (start_from, 0):
        found = text.find(quote, begin)
        if found != -1:
            return found, found + len(quote)
    haystack, mapping = folded(text)
    needle, _ = folded(quote)
    needle = needle.strip()
    if not needle:
        return None
    for begin in (start_from, 0):
        offset = next((i for i, original in enumerate(mapping) if original >= begin), len(mapping))
        found = haystack.find(needle, offset)
        if found != -1:
            end = mapping[found + len(needle) - 1] + 1
            return mapping[found], end
    return None


class Placer:
    """Anchors a call's quotes in order. Two claims taken from the same sentence
    (identical quote, different claim) share its span; an identical quote with the
    identical claim is a repetition and moves to the next occurrence. Other quotes
    are searched from the previous quote's start, so clauses of one sentence and
    later sentences both resolve forward."""

    def __init__(self, text):
        self.text, self.cursor, self.seen = text, 0, {}

    def place(self, quote, claim):
        key = quote.strip()
        try:
            previous = self.seen.get(key)
            if previous is not None and claim not in previous[1]:
                previous[1].add(claim)
                return previous[0]
            begin = previous[0][1] if previous is not None else self.cursor
            span = anchor(self.text, quote, begin)
        except Exception:  # A malformed quote is reported unplaced, never fatal.
            return None
        if span is not None:
            self.cursor = span[0]
            self.seen[key] = (span, {claim})
        return span


# ---- Calling the model ----

# Error types worth waiting out: the request was rejected or dropped before any
# answer, so retrying cannot double-count work (OpenAI does not bill these).
TRANSIENT = ("RateLimitError", "InternalServerError", "APIConnectionError", "APITimeoutError",
             "ServiceUnavailableError", "APIStatusError")
BACKOFF_SECONDS = (10, 30, 60, 90)  # waits before each further attempt of one call


class Throttle:
    """Shared by every call in one run. A rate-limit answer pauses all new calls
    for the backoff period and halves how many may run at once (down to one), so a
    run slows itself to what the account allows instead of failing."""

    def __init__(self, limit):
        self.limit, self.active, self.resume_at = max(1, limit), 0, 0.0
        self.changed = asyncio.Condition()

    async def __aenter__(self):
        async with self.changed:
            while True:
                wait = self.resume_at - time.monotonic()
                if wait <= 0 and self.active < self.limit:
                    break
                try:
                    await asyncio.wait_for(self.changed.wait(), max(wait, 0.05) if wait > 0 else None)
                except asyncio.TimeoutError:
                    pass
            self.active += 1

    async def __aexit__(self, *exc):
        async with self.changed:
            self.active -= 1
            self.changed.notify_all()

    async def slow_down(self, seconds):
        async with self.changed:
            self.limit = max(1, self.limit // 2)
            self.resume_at = max(self.resume_at, time.monotonic() + seconds)
            self.changed.notify_all()


def error_kind(reason):
    found = re.search(r"\((\w+)\)", reason or "")
    return found.group(1) if found else ""


def plain_reason(reason):
    reason = reason or ""
    kind = error_kind(reason)
    if kind == "RateLimitError":
        return "OpenAI's rate limit for your account was reached (too many requests at once)"
    if kind in ("InternalServerError", "ServiceUnavailableError", "APIStatusError"):
        return "OpenAI returned server errors"
    if kind in ("APIConnectionError", "APITimeoutError"):
        return "the connection to OpenAI failed"
    if kind == "InsufficientQuota":
        return "your OpenAI account is out of credit or over its spending limit"
    if kind == "AuthenticationError":
        return "the OpenAI API key was rejected"
    if kind in ("BadRequestError", "NotFoundError", "PermissionDeniedError"):
        return f"OpenAI refused the request ({kind}); the model may not be available to your account"
    if "timed out" in reason:
        return "an AI call took too long and timed out"
    if "Call limit reached" in reason:
        return "the AI call limit ran out"
    if "returned no answer" in reason:
        return "the AI skipped some claims twice"
    return reason.rstrip(".") or "an unknown error"


async def patient_invoke(agent, payload, runner, timeout, observe, log=None, throttle=None):
    """invoke() with backoff for transient API errors. All attempts are one call
    against the run's limit: rejected requests produce no answer and no charge."""
    throttle = throttle or Throttle(1)
    for attempt in range(len(BACKOFF_SECONDS) + 1):
        try:
            async with throttle:
                return await invoke(agent, payload, [], runner, timeout=timeout, observe=observe)
        except WorkflowError as exc:
            kind = error_kind(str(exc))
            if kind not in TRANSIENT or attempt == len(BACKOFF_SECONDS):
                if log:
                    log(f"{agent.name}: {exc}")
                raise
            wait = BACKOFF_SECONDS[attempt] * (1 + random.random() / 2)
            if kind == "RateLimitError":
                await throttle.slow_down(wait)
            if log:
                log(f"{agent.name}: {kind}; retrying in {wait:.0f} s"
                    + (f", at most {throttle.limit} at once" if kind == "RateLimitError" else ""))
            await asyncio.sleep(wait)


def log_problem(message):
    """One line per failed or retried call in the server terminal: agent and error
    type only, never request or response text."""
    print(f"[check] {message}", file=sys.stderr, flush=True)


# ---- Run state ----------------------------------------------------------------

@dataclass
class Finding:
    id: str
    part: int
    start: int | None
    end: int | None
    quote: str
    claim: str
    verdict: str | None   # None until a fact checker has answered (agentic mode)
    explanation: str
    correction: str | None
    sources: list
    needs_second: bool
    second: dict | None = None
    agreement: str = "not_needed"   # confirmed, disputed, unconfirmed, resolved, pending, failed, skipped

    @property
    def final_explanation(self):
        if self.agreement == "resolved" and self.second:
            return self.second["explanation"]
        return self.explanation

    @property
    def final_verdict(self):
        """The verdict to show. A disputed claim keeps no single verdict."""
        if self.agreement == "resolved" and self.second:
            return self.second["verdict"]
        return self.verdict


@dataclass
class QuickRun:
    text: str
    findings: list[Finding] = field(default_factory=list)
    failed_parts: dict[int, str] = field(default_factory=dict)
    parts: list = field(default_factory=list)
    parts_done: int = 0
    calls_used: int = 0
    call_limit: int = DEFAULT_CALL_LIMIT
    finished: bool = False
    started: float = field(default_factory=time.monotonic)
    checked_at: float | None = None
    problems: list[str] = field(default_factory=list)  # plain-language reasons work did not finish
    cost_usd: float = 0.0  # estimated from reported usage of finished calls (a lower bound)
    repeats: list = field(default_factory=list)  # (start, end, kept Finding) of removed duplicates

    def note_problem(self, reason):
        text = plain_reason(reason)
        if text not in self.problems:
            self.problems.append(text)

    @property
    def complete(self):
        return (self.finished and not self.failed_parts
                and all(f.verdict is not None and f.agreement not in ("pending", "failed", "skipped")
                        for f in self.findings))


# Measured on gpt-6.2-sol, medium reasoning (ICW script, 9,024 characters):
# the check call took 169 s and the batched second check of 17 claims 49 s.
CHECK_BASE_SECONDS = 25
CHECK_SECONDS_PER_CHAR = 0.016
SECOND_BASE_SECONDS = 20
SECOND_SECONDS_PER_CLAIM = 1.8
FLAGGED_PER_CHAR = 1 / 530   # about one Contradicted/Misleading claim per 530 characters


def time_estimate(run, now=None):
    """(percent, seconds_left) for a running quick check. An estimate: the model
    reports no progress inside a call, so time is projected from script size and
    corrected as each stage finishes. Never reports 100% before the run ends."""
    now = time.monotonic() if now is None else now
    if run.finished:
        return 100, 0
    elapsed = now - run.started
    longest = max((len(p.text) for p in run.parts), default=len(run.text))
    if run.checked_at is None:
        check = CHECK_BASE_SECONDS + CHECK_SECONDS_PER_CHAR * longest
        flagged = FLAGGED_PER_CHAR * len(run.text)
        check = max(check, elapsed + 5)
        total = check
    else:
        flagged = sum(1 for f in run.findings if f.needs_second)
        total = run.checked_at - run.started
    if flagged:
        batch = min(flagged, OPINION_BATCH)
        total += SECOND_BASE_SECONDS + SECOND_SECONDS_PER_CLAIM * batch
    total = max(total, elapsed + 3)  # Running late: keep a small remainder, never 100%.
    percent = max(1, min(99, round(100 * elapsed / total)))
    return percent, max(0, round(total - elapsed))


def needs_second(claim, sources):
    """Only verdicts that would make the creator change the script are re-checked."""
    return claim.verdict in FALSEISH


def reconcile(first, second):
    """How the blind second opinion relates to the first verdict. Agreement only
    counts as confirmation when the second check's own search saw a source."""
    other = second["verdict"]
    seen = any(s["observed"] for s in second["sources"])
    if other == first and (seen or first in ("Non-verifiable", "Insufficient evidence")):
        return "confirmed"
    if first in FALSEISH:
        if other in FALSEISH:
            return "confirmed" if seen else "unconfirmed"
        return "disputed" if other == "Supported" else "unconfirmed"
    if first == "Supported":
        if other == "Supported":
            return "confirmed" if seen else "unconfirmed"
        return "disputed" if other in FALSEISH else "unconfirmed"
    if first == "Insufficient evidence":
        # The first pass found nothing. A definitive answer backed by a page the
        # second call actually saw is adopted and labeled as a single check.
        if other in FALSEISH | {"Supported"} and seen:
            return "resolved"
        return "unconfirmed"
    return "unconfirmed"


# ---- Execution ----------------------------------------------------------------

async def run_quick(text, runner=Runner.run, *, concurrency=DEFAULT_CONCURRENCY,
                    call_limit=DEFAULT_CALL_LIMIT, progress=None, on_update=None):
    """Check `text` in quick mode. progress(used, limit, stage) and on_update(run)
    are called on the event loop thread whenever the state changes."""
    validate_input(text)
    if not text.strip():
        raise WorkflowError("Empty script.")
    if len(text) > MAX_CHARACTERS:
        raise WorkflowError(f"Script exceeds {MAX_CHARACTERS} characters. Split the input.")
    if not 1 <= concurrency <= MAX_CONCURRENCY:
        raise WorkflowError(f"Choose parallelism between 1 and {MAX_CONCURRENCY}.")
    if not 1 <= call_limit <= MAX_CALL_LIMIT:
        raise WorkflowError(f"Choose a call limit between 1 and {MAX_CALL_LIMIT}.")
    run = QuickRun(text, call_limit=call_limit)
    if len(text) <= SINGLE_CALL_CHARS:
        run.parts = split_parts(text, 10**9)  # One part: the whole script.
    else:
        run.parts = split_parts(text, PART_UNITS, respect_dependencies=False)
    if len(run.parts) > call_limit:
        raise WorkflowError(f"The script has {len(run.parts)} parts; raise the call limit above that.")
    slots = asyncio.Semaphore(concurrency)
    throttle = Throttle(concurrency)  # slows the whole run on rate limits

    def add_cost(result):
        cost = call_cost(result)
        if cost is not None:
            run.cost_usd += cost

    def changed(stage):
        if progress is not None:
            progress(run.calls_used, run.call_limit, stage)
        if on_update is not None:
            on_update(run)

    async def call(agent, payload, timeout, stage):
        observed = set()
        async with slots:
            if run.calls_used >= run.call_limit:
                raise WorkflowError("Call limit reached.")
            run.calls_used += 1
            changed(stage)
            output = await patient_invoke(agent, payload, runner, timeout,
                                          lambda result: (observed.update(observed_urls(result)),
                                                          add_cost(result)),
                                          log_problem, throttle)
        return output, observed

    async def check(part):
        before = text[max(0, part.start - CONTEXT_CHARS):part.start]
        payload = {"script": part.text, "context_before": before}
        output, error = None, None
        for _ in range(2):  # One retry for transient or schema failures.
            try:
                output, observed = await call(checker, payload, CHECK_TIMEOUT, "Checking claims")
                break
            except WorkflowError as exc:
                error = str(exc)
        if output is None:
            run.failed_parts[part.index] = error
            run.note_problem(error)
            run.parts_done += 1
            changed("Checking claims")
            return
        placer = Placer(part.text)
        for claim in output.claims:
            sources = mark_sources(claim.sources, observed)
            span = placer.place(claim.quote, claim.claim)
            start = end = None
            if span is not None:
                start, end = part.start + span[0], part.start + span[1]
            run.findings.append(Finding(
                f"Q{len(run.findings) + 1}", part.index, start, end, claim.quote, claim.claim,
                claim.verdict, claim.explanation, claim.correction, sources,
                needs_second(claim, sources)))
        run.parts_done += 1
        changed("Checking claims")

    def excerpt(finding):
        """The claim's paragraph, or the text around an unplaced quote's part."""
        if finding.start is None:
            part = run.parts[finding.part]
            return part.text[:1500]
        begin = text.rfind("\n", 0, finding.start) + 1
        stop = text.find("\n", finding.end)
        stop = len(text) if stop == -1 else stop
        return text[max(begin, finding.start - 800):min(stop, finding.end + 400)]

    async def second(batch):
        payload = {"claims": [{"id": f.id, "claim": f.claim, "quote": f.quote,
                               "context": excerpt(f)} for f in batch]}
        try:
            output, observed = await call(second_opinion, payload, OPINION_TIMEOUT, "Second check")
        except WorkflowError as exc:
            run.note_problem(str(exc))
            for f in batch:
                f.agreement = "failed"
            changed("Second check")
            return
        answers = {o.id: o for o in output.opinions}
        for f in batch:
            answer = answers.get(f.id)
            if answer is None:
                f.agreement = "failed"
                continue
            f.second = {"verdict": answer.verdict, "explanation": answer.explanation,
                        "sources": mark_sources(answer.sources, observed)}
            f.agreement = reconcile(f.verdict, f.second)
        changed("Second check")

    tasks = []
    try:
        tasks = [asyncio.ensure_future(check(part)) for part in run.parts]
        await asyncio.gather(*tasks)
        run.checked_at = time.monotonic()
        doubtful = [f for f in run.findings if f.needs_second]
        batches = [doubtful[i:i + OPINION_BATCH] for i in range(0, len(doubtful), OPINION_BATCH)]
        allowed = max(0, run.call_limit - run.calls_used)
        for index, batch in enumerate(batches):
            for f in batch:
                f.agreement = "pending" if index < allowed else "skipped"
        changed("Second check")
        tasks = [asyncio.ensure_future(second(b)) for b in batches if b[0].agreement == "pending"]
        await asyncio.gather(*tasks)
    finally:
        # Never leave paid calls running after cancellation or failure.
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    run.findings.sort(key=lambda f: (f.start if f.start is not None else run.parts[f.part].start, f.id))
    run.finished = True
    changed("Done")
    return run


STOPWORDS = frozenset(
    "the a an and or of to in on at for by with from as is are was were be been being it its "
    "this that these those which who whom has have had not but into than then there their they "
    "he she his her them also about over under more most some such very would could will".split())


def words(text):
    """Distinctive words and every number (1620s counts as 1620s)."""
    return {w for w in re.findall(r"\w+", text.casefold())
            if (len(w) > 3 or w[0].isdigit()) and w not in STOPWORDS}


def overlap(claim, sentence):
    """The share of the claim's distinctive words that the sentence contains."""
    wanted = words(claim)
    return len(wanted & words(sentence)) / len(wanted) if wanted else 0.0


# A sentence repeating checked claims (an outline line, notes, a draft intro) is
# labelled a repeat when:
# - its text is identical to a checked claim's wording (questions included); or
# - nearly all its distinctive words appear in the wording of one checked claim,
#   or of two (6+ distinctive words) or three (6+ words and a stated number)
#   claims, as when a note line packs several facts ("Work began in 1830 and
#   was completed in 1834 (Envisioned in 1690s)"); every number it states must
#   appear there too.
# Never matched: questions that are not exact copies, all-caps production notes
# ("TALK ABOUT MAJOR CITIES") and lines with fewer than 3 distinctive words.
# Checked on the user's waterway and French documents (no false matches).
REPEAT_OVERLAP = 0.75


def _plain(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def repeat_of(sentence, findings):
    """The checked findings (one to three) this sentence repeats, or []."""
    placed = [f for f in findings if f.start is not None]
    same = [f for f in placed if _plain(f.quote) == _plain(sentence)]
    if same:
        return same[:1]
    own = words(sentence)
    letters = re.sub(r"[^A-Za-z]", "", sentence)
    if len(own) < 3 or sentence.rstrip().endswith("?") or (letters and letters.isupper()):
        return []
    numbers = {w for w in own if w[0].isdigit()}
    scored = [(f, words(f.claim) | words(f.quote)) for f in placed]
    ranked = sorted(scored, key=lambda item: len(own & item[1]), reverse=True)

    def covers(group):
        theirs = set().union(*(item[1] for item in group))
        return numbers <= theirs and len(own & theirs) / len(own) >= REPEAT_OVERLAP
    for size in (1, 2, 3):
        if len(ranked) < size or (size > 1 and len(own) < 6) or (size == 3 and not numbers):
            break
        group = ranked[:size]
        if all(own & item[1] for item in group) and covers(group):
            return sorted((item[0] for item in group), key=lambda f: f.start)
    return []


def uncovered_units(run):
    """Sentences with no anchored claim, and sentences of parts that failed."""
    claimed = [(f.start, f.end) for f in run.findings if f.start is not None]
    unplaced_parts = {f.part for f in run.findings if f.start is None}
    rows = []
    for unit in index_units(run.text):
        start, end = unit.start, unit.start + len(unit.text)
        part = next((p for p in run.parts if p.start <= start < max(p.end, p.start + 1)), None)
        if part is not None and part.index in run.failed_parts:
            rows.append((unit, "unaccounted", run.failed_parts[part.index]))
        elif not any(s < end and start < e for s, e in claimed):
            repeat = next((kept for s, e, kept in run.repeats if s < end and start < e), None)
            repeated = [repeat] if repeat is not None else repeat_of(unit.text, run.findings)
            if repeated:
                ids = ", ".join(f.id for f in repeated[:-1]) + (" and " if len(repeated) > 1 else "") + repeated[-1].id
                rows.append((unit, "repeat", f"Same claim{'s' if len(repeated) > 1 else ''} as {ids}, "
                             f"checked there."))
            elif part is not None and part.index in unplaced_parts:
                rows.append((unit, "unplaced", "A claim from this section could not be matched "
                             "to its exact wording; see the unplaced claims."))
            else:
                rows.append((unit, "no-claim", "No checkable factual claim identified."))
    return rows


LABEL = {"confirmed": "Confirmed by an independent check.",
         "disputed": "Independent checks disagree. Verify this claim yourself.",
         "unconfirmed": "An independent check could not confirm this verdict.",
         "agreed": "Both agents agree, from their own knowledge; no source was checked.",
         "documented": "Backed by a passage in your documents; no independent source was found.",
         "sourced": "Backed by a source the Fact Checker found; the Critic could not judge it from memory.",
         "resolved": "Only the independent check found evidence; treat as a single check.",
         "failed": "The independent check did not finish.",
         "skipped": "No independent check: the call limit was reached.",
         "pending": "Independent check still running."}


def status_label(finding):
    """The agreement note, or a note that the fact check itself is missing."""
    if finding.verdict is None:
        if finding.agreement == "pending":
            return ""
        return "The fact check did not finish; any Critic view shown is a single check."
    return LABEL.get(finding.agreement, "")


def source_line(s):
    if s.get("document"):
        excerpt = " ".join(s["excerpt"].split())
        excerpt = excerpt[:300] + ("…" if len(excerpt) > 300 else "")
        return (f"- {s['stance']} · {s['title']} (your document, not an independent source) — "
                f"{s['note']}\n  > {excerpt}")
    tag = "found in search" if s["observed"] else "unverified"
    return f"- {s['stance']} · [{s['title']}](<{s['url']}>) ({tag}) — {s['note']}"


def render_quick(run, receipt, mode="quick mode"):
    """Markdown report for a quick-mode or agentic-mode run."""
    status = "Complete" if run.complete else "INCOMPLETE"
    lines = [f"# Script fact-check ({mode}) — {status}", "", receipt, "",
             f"- Claims checked — {len(run.findings)}",
             f"- AI calls — {run.calls_used}/{run.call_limit} (model {STRONG_MODEL})",
             f"- Estimated cost — about ${run.cost_usd:.2f} (from reported token and search usage)",
             f"- Parts that failed — {len(run.failed_parts)}", "",
             "Sources marked unverified were not returned by the model's own search in that call.",
             "Source notes are model summaries, not verified quotations.", ""]
    documents = getattr(run, "documents", None)
    if documents:
        searched = ("not searched, because no claims were found" if documents["method"] == "not searched"
                    else f"searched by {documents['method']}")
        lines[-1:] = ["Passages from your documents are quoted word for word, with spacing simplified.", "",
                      f"**Your documents** — {', '.join(documents['names'])} "
                      f"({searched}; {documents['used']} passage{'' if documents['used'] == 1 else 's'} used)", ""]
        if documents.get("warning"):
            lines += [f"**Note** — {documents['warning']}", ""]
    for f in run.findings:
        verdict = ("Disputed" if f.agreement == "disputed"
                   else f.final_verdict or "Not checked")
        where = (f"characters [{f.start}, {f.end})" if f.start is not None
                 else "quote not found in the script")
        lines += [f"## {f.id} · {verdict}", "", f"> {f.quote}", "", f"*{where}*", "",
                  f"**Claim** — {f.claim}", "", f.final_explanation, ""]
        if f.correction:
            lines += [f"**Suggested fix** — {f.correction}", ""]
        lines += [source_line(s) for s in f.sources]
        if f.second:
            who = "Second opinion" if mode == "quick mode" else "Critic"
            lines += ["", f"**{who} — {f.second['verdict']}** — {f.second['explanation']}"]
            lines += [source_line(s) for s in f.second["sources"]]
        label = status_label(f)
        if label:
            lines += ["", f"*{label}*"]
        lines.append("")
    skipped = uncovered_units(run)
    if skipped:
        lines += ["## Sentences without a checked claim", ""]
        for unit, kind, reason in skipped:
            lines.append(f"- {unit.unit_id} ({kind}) — {re.sub(r'\\s+', ' ', unit.text)[:200]} — {reason}")
    return "\n".join(lines) + "\n"
