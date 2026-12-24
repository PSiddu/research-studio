"""Agentic mode: the three script research roles on a strong model, in parallel.

Approved by the user on 2026-12-17 to replace the old pipeline as thorough mode.

1. Claim Extractor (no search) lists every factual claim by the numbers of the
   sentences it comes from. Python checks each number against the claim's
   wording and anchors the sentence; unplaced claims are kept.
2. Fact Checkers research the claims in groups of CHECK_BATCH, several at once,
   with web search.
3. The Critic independently re-checks every claim in groups of CRITIC_BATCH. It
   never sees a Fact Checker's verdict, so it runs at the same time as them.
   reconcile() compares the two verdicts; disagreements are surfaced.

With reference documents attached (library.py), Fact Checkers also receive the
passages closest to their claims. Runs without documents are unchanged.

Python owns anchoring, source observation labels, the call ceiling, completeness
and reporting. Shared pieces (Finding, QuickRun, anchoring, sources,
reconciliation, the report) live in quick.py.
"""

import asyncio
from dataclasses import replace
from openai.types.shared import Reasoning
import os
import re
import time
from typing import Literal

from agents import Runner

from quick import (CONTEXT_CHARS, FALSEISH, Finding, Opinions, QuickRun, QuickSource,
                   Throttle, anchor, call_cost, overlap, log_problem, mark_sources, observed_urls,
                   patient_invoke, render_quick, strong_agent)
from library import select
from orchestrator import PROMPTS_DIR
from schemas import Record, Verdict
from script_parts import split_parts
from scripts import MAX_CHARACTERS, index_units
from validation import WorkflowError, validate_input

# The extractor writes about 50 output tokens per claim (plus reasoning), so scripts
# are extracted in one call only up to SINGLE_CALL_CHARS (~90 claims).
SINGLE_CALL_CHARS = 30_000  # ~120 claims at low reasoning fit the 20k output cap
PART_UNITS = 100
# Cost (2026-12-17 target: under $0.25 for a 1,500-word script): few large batches,
# capped searches, and a Critic that reviews from its own knowledge in one call.
CHECK_BATCH = 25
CRITIC_BATCH = 60
CHECK_SEARCHES = 2
# Low reasoning for research keeps output (the largest cost) down; set
# OPENAI_CHECKER_EFFORT=medium for more careful, roughly twice as costly checks.
CHECKER_EFFORT = os.getenv("OPENAI_CHECKER_EFFORT") or "low"
EXTRACT_TIMEOUT = 300
CHECK_TIMEOUT = 480
DEFAULT_CONCURRENCY = 4  # 6 at once hit OpenAI rate limits in the editor
MAX_CONCURRENCY = 12
DEFAULT_CALL_LIMIT = 60
MAX_CALL_LIMIT = 120


class ExtractedClaim(Record):
    sentences: list[int]
    clause: str | None
    claim: str


class Extraction(Record):
    claims: list[ExtractedClaim]


class CheckResult(Record):
    id: str
    verdict: Verdict
    explanation: str
    correction: str | None
    sources: list[QuickSource]


class Checks(Record):
    results: list[CheckResult]


class PassageUse(Record):
    id: str
    stance: Literal["supports", "contradicts", "context", "qualifies"]
    note: str


class DocumentCheckResult(CheckResult):
    passages: list[PassageUse]


class DocumentChecks(Record):
    results: list[DocumentCheckResult]


# Extraction is truth-neutral and needs no research, so it has no search tool.
extractor = strong_agent("Claim Extractor", "agentic_extractor.md", Extraction, 20000, search=False,
                         effort="low")
# Output caps: observed research batches wrote 2.6k-4.8k tokens, extraction 6.4k.
fact_checker = strong_agent("Fact Checker", "agentic_checker.md", Checks, 16000,
                            max_searches=CHECK_SEARCHES, effort=CHECKER_EFFORT)
# Careful mode (user toggle): the same Fact Checker with medium reasoning.
# Measured once on the waterway script (icw-agentic-4): $0.27 vs $0.25, 204 s vs 122 s,
# 15/4/2 vs 16/3/2 graded: no measurable accuracy gain.
careful_checker = fact_checker.clone(model_settings=replace(
    fact_checker.model_settings, reasoning=Reasoning(effort="medium")))
# The same Fact Checkers for runs with reference documents: extra instructions and
# a field for the passages used. Not a new role.
_documents_prompt = (PROMPTS_DIR / "agentic_documents.md").read_text(encoding="utf-8")
document_checker, careful_document_checker = (
    agent.clone(instructions=agent.instructions + "\n" + _documents_prompt, output_type=DocumentChecks)
    for agent in (fact_checker, careful_checker))
critic = strong_agent("Critic", "agentic_critic.md", Opinions, 16000, search=False, effort="low")


# ---- Sentence numbers ----
# The script is shown to every agent once, with each sentence numbered ([S12]).
# The Extractor names a claim's sentences instead of copying its wording, and the
# checkers read the wording from the numbered script.

def numbered(units, start, end):
    """The sentences between offsets start and end, each prefixed [S<n>], one
    paragraph per line as in the script."""
    out, line = [], None
    for number, unit in enumerate(units, 1):
        if not start <= unit.start < end:
            continue
        if line is not None:
            out.append("\n" if unit.line != line else " ")
        out.append(f"[S{number}] {unit.text}")
        line = unit.line
    return "".join(out)


# The Extractor's sentence numbers are trusted. An earlier check that "corrected"
# numbers by word overlap misplaced 3 claims across 3 live runs (short sentences
# and outline repeats share more words elsewhere), while the Extractor's own
# numbers were right every time they could be checked. Python only falls back to
# word matching when no usable number was given (missing or outside the part).
FALLBACK_OVERLAP = 0.5   # a fallback sentence must share this much of the claim


def choose_sentences(claim, named, candidates, units):
    """Returns (sentence numbers, how): how is named, moved or unplaced."""
    if named:
        return named, "named"
    best, best_score = None, 0.0
    for n in candidates:
        score = overlap(claim, units[n - 1].text)
        if score > best_score:
            best, best_score = n, score
    if best is not None and best_score >= FALLBACK_OVERLAP:
        return [best], "moved"
    return [], "unplaced"


def agreement(verdict, sources, second):
    """How the Critic's blind view relates to the Fact Checker's verdict. The Critic
    does not search, so the evidence is the Fact Checker's: agreement counts as
    confirmation only when the Fact Checker's own search saw a cited source.

    - Same verdict, or both judge the claim false: confirmed when the Fact
      Checker's search saw a source whose stance fits the verdict, otherwise
      agreed (both from knowledge). Insufficient/Non-verifiable agreement is
      confirmed without a source.
    - Supported against Contradicted/Misleading, either way round: disputed.
    - The Critic unsure but the Fact Checker's search saw a source: sourced (no
      doubt is cast on a sourced verdict just because memory cannot recall it).
    - A fitting passage from the author's own documents, but no web source:
      documented, never confirmed, because the author's file is not independent.
    - Anything else (one side unsure): unconfirmed. The Fact Checker's verdict
      stands; a memory-only Critic never overrides it."""
    other = second["verdict"]
    fitting = {"Supported": ("supports",)}.get(verdict, ("contradicts", "qualifies"))
    fits = [s for s in sources if s.get("observed") and s.get("stance") in fitting]
    seen = any(not s.get("document") for s in fits)
    unsure = ("Insufficient evidence", "Non-verifiable")
    if other == verdict and verdict in unsure:
        return "confirmed"
    if other == verdict or (verdict in FALSEISH and other in FALSEISH):
        return "confirmed" if seen else "documented" if fits else "agreed"
    if {verdict, other} & {"Supported"} and ({verdict, other} & FALSEISH):
        return "disputed"
    if other in unsure and verdict not in unsure and fits:
        return "sourced" if seen else "documented"
    return "unconfirmed"


def document_rows(uses, supplied):
    """Source rows for the passages an answer used. Ids that were not supplied in
    that call are dropped; the excerpt is Python's own copy of the passage."""
    rows, seen = [], set()
    for use in uses:
        passage = supplied.get(use.id.strip("[]"))
        if passage is None or passage.id in seen:
            continue
        seen.add(passage.id)
        rows.append({"title": f"{passage.document}, {passage.locator}", "url": "",
                     "stance": use.stance, "note": use.note, "observed": True,
                     "document": True, "excerpt": passage.text})
    return rows


def settle(finding):
    """Compare the two verdicts once both agents have answered."""
    if finding.verdict is not None and finding.second is not None:
        finding.agreement = agreement(finding.verdict, finding.sources, finding.second)


async def run_agentic(text, runner=Runner.run, *, concurrency=DEFAULT_CONCURRENCY,
                      call_limit=DEFAULT_CALL_LIMIT, progress=None, on_update=None,
                      careful=False, library=None):
    """Check `text` with the three agents. progress(used, limit, stage) and
    on_update(run) are called on the event loop thread whenever state changes.
    library is an optional library.Library of the author's reference documents."""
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
    run.mode = "agentic"
    run.careful = careful
    run.stages = {"extracted": None}
    run.documents = None if library is None else {
        "names": list(library.names), "method": library.method, "used": 0, "warning": library.warning}
    related = {}  # id(finding) -> its closest document passages
    spent_before = 0.0 if library is None else library.cost_usd
    if len(text) <= SINGLE_CALL_CHARS:
        run.parts = split_parts(text, 10**9)
    else:
        run.parts = split_parts(text, PART_UNITS, respect_dependencies=False)
    units = index_units(text)
    run.placement = {"named": 0, "moved": 0, "unplaced": 0}
    where = {}  # id(finding) -> its sentence numbers
    clause_only = set()  # id(finding) of claims that cover part of one sentence
    slots = asyncio.Semaphore(concurrency)
    throttle = Throttle(concurrency)  # slows the whole run on rate limits

    def add_cost(result):
        cost = call_cost(result)
        if cost is not None:
            run.cost_usd += cost
            usage = [u for r in getattr(result, "raw_responses", ()) or ()
                     if (u := getattr(r, "usage", None)) is not None]
            if usage:  # One line per call in the server terminal: cost and token counts only.
                name = getattr(getattr(result, "last_agent", None), "name", "Agent")
                log_problem(f"{name}: about ${cost:.3f} (input {sum(u.input_tokens for u in usage):,} "
                            f"tokens, output {sum(u.output_tokens for u in usage):,}); "
                            f"run total ${run.cost_usd:.2f}")
    failures = {}   # finding id -> reason a fact check could not be completed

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

    def in_part(part):
        end = part.start + max(len(part.text), 1)
        return [n for n, unit in enumerate(units, 1) if part.start <= unit.start < end]

    async def extract(part):
        before = text[max(0, part.start - CONTEXT_CHARS):part.start]
        payload = {"script": numbered(units, part.start, part.start + max(len(part.text), 1)),
                   "context_before": before}
        output, error = None, None
        for _ in range(2):  # One retry for transient or schema failures.
            try:
                output, _ = await call(extractor, payload, EXTRACT_TIMEOUT, "Finding claims")
                break
            except WorkflowError as exc:
                error = str(exc)
        if output is None:
            run.failed_parts[part.index] = error
            run.note_problem(error)
            run.parts_done += 1
            return
        candidates = in_part(part)
        allowed = set(candidates)
        for item in output.claims:
            named = sorted({n for n in item.sentences if n in allowed})
            chosen, how = choose_sentences(item.claim, named, candidates, units)
            run.placement[how] += 1
            start = end = None
            quote = item.claim
            if chosen:
                first, last = units[chosen[0] - 1], units[chosen[-1] - 1]
                start, end = first.start, last.start + len(last.text)
                quote = text[start:end]
                if item.clause and len(chosen) == 1:  # Narrow to the clause when it is really there.
                    span = anchor(quote, item.clause)
                    if span is not None:
                        start, end = start + span[0], start + span[1]
                        quote = text[start:end]
            finding = Finding(f"C{len(run.findings) + 1}", part.index, start, end, quote, item.claim,
                              None, "Checking this claim…", None, [], True, agreement="pending")
            where[id(finding)] = chosen
            if start is not None and quote != " ".join(units[n - 1].text for n in chosen):
                clause_only.add(id(finding))
            run.findings.append(finding)
        run.parts_done += 1

    def payload_for(batch):
        """The script sections the batch's claims come from, once, with the claims
        pointing at their sentences."""
        shown = sorted({f.part for f in batch})
        script = "\n\n".join(numbered(units, run.parts[p].start,
                                       run.parts[p].start + max(len(run.parts[p].text), 1))
                               for p in shown)
        claims = []
        for f in batch:
            item = {"id": f.id, "claim": f.claim, "sentences": where.get(id(f), [])}
            if id(f) in clause_only:
                item["quote"] = f.quote
            claims.append(item)
        return {"script": script, "claims": claims}

    def with_passages(payload, batch):
        """The payload plus the passages closest to its claims, and those passages."""
        supplied = select([related.get(id(f), []) for f in batch])
        for item, f in zip(payload["claims"], batch):
            item["passages"] = [p.id for p in related.get(id(f), []) if p.id in supplied]
        payload["documents"] = [{"id": p.id, "file": p.document, "place": p.locator, "text": p.text}
                                for p in supplied.values()]
        return payload, supplied

    async def check(batch, retry=True):
        agent, payload, supplied = careful_checker if careful else fact_checker, payload_for(batch), {}
        if any(related.get(id(f)) for f in batch):
            agent = careful_document_checker if careful else document_checker
            payload, supplied = with_passages(payload, batch)
        try:
            output, observed = await call(agent, payload, CHECK_TIMEOUT, "Researching claims")
            answers = {r.id: r for r in output.results}
        except WorkflowError as exc:
            answers, reason = {}, str(exc)
        else:
            reason = "The fact checker returned no answer for this claim."
        missing = []
        for f in batch:
            answer = answers.get(f.id)
            if answer is None:
                missing.append(f)
                continue
            f.verdict, f.explanation = answer.verdict, answer.explanation
            f.correction = answer.correction
            f.sources = mark_sources(answer.sources, observed)
            if supplied:
                f.sources += document_rows(answer.passages, supplied)
            settle(f)
        changed("Researching claims")
        if missing and retry:
            await check(missing, retry=False)
        elif missing:
            for f in missing:
                failures[f.id] = reason
                run.note_problem(reason)
                f.explanation = f"Not checked: {reason}"

    async def review(batch, retry=True):
        try:
            output, observed = await call(critic, payload_for(batch), CHECK_TIMEOUT,
                                          "Independent review")
            answers = {o.id: o for o in output.opinions}
        except WorkflowError as exc:
            answers, reason = {}, str(exc)
        else:
            reason = "The critic returned no answer for this claim."
        missing = []
        for f in batch:
            answer = answers.get(f.id)
            if answer is None:
                missing.append(f)
                continue
            f.second = {"verdict": answer.verdict, "explanation": answer.explanation,
                        "sources": mark_sources(answer.sources, observed)}
            settle(f)
        changed("Independent review")
        if missing and retry:
            await review(missing, retry=False)
        elif missing:
            run.note_problem(reason)
            for f in missing:
                f.agreement = "failed"

    tasks = []
    try:
        tasks = [asyncio.ensure_future(extract(part)) for part in run.parts]
        await asyncio.gather(*tasks)
        run.stages["extracted"] = time.monotonic()
        # The same claim extracted twice (outline and final script, or two parts)
        # is checked once, at its last occurrence: usually the final script.
        def key(f):
            return " ".join(re.findall(r"\w+", f.claim.casefold()))

        def rank(f):  # placed beats unplaced; then the later position wins
            return (f.start is not None, f.start if f.start is not None else -1)

        latest = {}
        for f in run.findings:
            if key(f) not in latest or rank(f) > rank(latest[key(f)]):
                latest[key(f)] = f
        dropped = [f for f in run.findings if latest[key(f)] is not f]
        run.findings = [f for f in run.findings if latest[key(f)] is f]
        # Parts finish in any order: number claims by their place in the script.
        run.findings.sort(key=lambda f: (f.start if f.start is not None else run.parts[f.part].start,
                                         int(f.id[1:])))
        for number, finding in enumerate(run.findings, 1):
            finding.id = f"C{number}"
        run.repeats = [(f.start, f.end, latest[key(f)]) for f in dropped if f.start is not None]
        findings = list(run.findings)
        if library is not None and findings:
            changed("Searching your documents")
            for f, passages in zip(findings, await library.search([f.claim for f in findings])):
                related[id(f)] = passages
            run.documents.update(method=library.method, warning=library.warning)
            run.cost_usd += library.cost_usd - spent_before
        checks = [findings[i:i + CHECK_BATCH] for i in range(0, len(findings), CHECK_BATCH)]
        reviews = [findings[i:i + CRITIC_BATCH] for i in range(0, len(findings), CRITIC_BATCH)]
        # Every batch may need one retry. Reserve the checks and their retries
        # first, then run only the reviews whose call and retry both fit, so a
        # Critic retry can never take the call a fact-check retry needs.
        if run.calls_used + 2 * len(checks) + 2 * len(reviews) > run.call_limit:
            room = max(0, run.call_limit - run.calls_used - 2 * len(checks)) // 2
            for batch in reviews[room:]:
                for f in batch:
                    f.agreement = "skipped"
            reviews = reviews[:room]
        changed("Researching claims")
        # The Critic is blind to the Fact Checkers, so both run at the same time.
        # Interleave so neither role waits behind the other for concurrency slots.
        work = []
        for index in range(max(len(checks), len(reviews))):
            if index < len(checks):
                work.append(check(checks[index]))
            if index < len(reviews):
                work.append(review(reviews[index]))
        tasks = [asyncio.ensure_future(job) for job in work]
        await asyncio.gather(*tasks)
        if run.documents is not None:
            run.documents["used"] = len({(s["title"], s["excerpt"]) for f in run.findings
                                         for s in f.sources if s.get("document")})
        if run.placement["moved"] or run.placement["unplaced"]:
            log_problem(f"Sentence numbers: {run.placement['moved']} missing and matched by wording, "
                        f"{run.placement['unplaced']} unplaced, {run.placement['named']} as named")
    finally:
        # Never leave paid calls running after cancellation or failure.
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    for f in run.findings:
        if f.verdict is None and f.agreement in ("pending", "confirmed", "disputed", "unconfirmed",
                                                  "resolved"):
            f.agreement = "failed"
    run.findings.sort(key=lambda f: (f.start if f.start is not None else run.parts[f.part].start,
                                     int(f.id[1:])))
    run.finished = True
    changed("Done")
    return run


# Rough timings for gpt-6.2-sol at medium reasoning; corrected live as stages end.
EXTRACT_BASE_SECONDS = 15
EXTRACT_SECONDS_PER_CHAR = 0.0015  # measured: 28 s for 9,024 characters (icw-agentic-5)
BATCH_BASE_SECONDS = 26  # measured: about 56 s per 10-claim batch (estimate; batches are now 25)
BATCH_SECONDS_PER_CLAIM = 3
CLAIMS_PER_CHAR = 1 / 185  # measured: 49 claims in 9,024 characters


def time_estimate(run, now=None, concurrency=DEFAULT_CONCURRENCY):
    """(percent, seconds_left) for a running agentic check. Never 100% early."""
    now = time.monotonic() if now is None else now
    if run.finished:
        return 100, 0
    elapsed = now - run.started
    longest = max((len(p.text) for p in run.parts), default=len(run.text))
    extracted = run.stages.get("extracted") if hasattr(run, "stages") else None
    if extracted is None:
        claims = CLAIMS_PER_CHAR * len(run.text)
        total = max(EXTRACT_BASE_SECONDS + EXTRACT_SECONDS_PER_CHAR * longest, elapsed + 5)
    else:
        claims = len(run.findings)
        total = extracted - run.started
    # Fact-check batches set the pace; the search-free Critic runs alongside.
    size = min(CHECK_BATCH, max(1, int(claims)))
    waves = max(1, -(-(-(-int(claims) // CHECK_BATCH)) // concurrency))
    research = waves * (BATCH_BASE_SECONDS + BATCH_SECONDS_PER_CLAIM * size)
    if extracted is not None and run.findings:
        settled = sum(1 for f in run.findings
                      if (f.verdict is not None or f.agreement == "failed")
                      and (f.second is not None or f.agreement in ("skipped", "failed")))
        if settled:
            # Blend in observed progress once results arrive.
            observed = (now - extracted) / (settled / len(run.findings))
            research = (research + observed) / 2
    total = max(total + (research if claims else 0), elapsed + 3)
    percent = max(1, min(99, round(100 * elapsed / total)))
    return percent, max(0, round(total - elapsed))


def render_agentic(run, receipt):
    label = "three-agent check, careful" if getattr(run, "careful", False) else "three-agent check"
    return render_quick(run, receipt, mode=label)
