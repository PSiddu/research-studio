"""Agentic mode: the three script research roles on a strong model, in parallel.

Approved by the user on 2026-12-17 to replace the old pipeline as thorough mode.

1. Claim Extractor (no search) lists every factual claim with its exact quote.
   Python anchors each quote in the script; unplaced quotes are kept.
2. Fact Checkers research the claims in groups of CHECK_BATCH, several at once,
   with web search.
3. The Critic independently re-checks every claim in groups of CRITIC_BATCH. It
   never sees a Fact Checker's verdict, so it runs at the same time as them.
   reconcile() compares the two verdicts; disagreements are surfaced.

Python owns anchoring, source observation labels, the call ceiling, completeness
and reporting. Shared pieces (Finding, QuickRun, anchoring, sources,
reconciliation, the report) live in quick.py.
"""

import asyncio
import time

from agents import Runner

from orchestrator import invoke
from quick import (CONTEXT_CHARS, Finding, Opinions, Placer, QuickRun, QuickSource,
                   mark_sources, observed_urls, reconcile, render_quick, strong_agent)
from schemas import Record, Verdict
from script_parts import split_parts
from scripts import MAX_CHARACTERS
from validation import WorkflowError, validate_input

# The extractor writes about 65 output tokens per claim (plus reasoning), so scripts
# are extracted in one call only up to SINGLE_CALL_CHARS (~90 claims).
SINGLE_CALL_CHARS = 15_000
PART_UNITS = 100
CHECK_BATCH = 10
CRITIC_BATCH = 15
EXTRACT_TIMEOUT = 300
CHECK_TIMEOUT = 480
DEFAULT_CONCURRENCY = 6
MAX_CONCURRENCY = 12
DEFAULT_CALL_LIMIT = 60
MAX_CALL_LIMIT = 120


class ExtractedClaim(Record):
    quote: str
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


# Extraction is truth-neutral and needs no research, so it has no search tool.
extractor = strong_agent("Claim Extractor", "agentic_extractor.md", Extraction, 20000, search=False)
# Output caps: observed research batches wrote 2.6k-4.8k tokens, extraction 6.4k.
fact_checker = strong_agent("Fact Checker", "agentic_checker.md", Checks, 10000)
critic = strong_agent("Critic", "agentic_critic.md", Opinions, 10000)


def settle(finding):
    """Compare the two verdicts once both agents have answered."""
    if finding.verdict is not None and finding.second is not None:
        finding.agreement = reconcile(finding.verdict, finding.second)


async def run_agentic(text, runner=Runner.run, *, concurrency=DEFAULT_CONCURRENCY,
                      call_limit=DEFAULT_CALL_LIMIT, progress=None, on_update=None):
    """Check `text` with the three agents. progress(used, limit, stage) and
    on_update(run) are called on the event loop thread whenever state changes."""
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
    run.stages = {"extracted": None}
    if len(text) <= SINGLE_CALL_CHARS:
        run.parts = split_parts(text, 10**9)
    else:
        run.parts = split_parts(text, PART_UNITS, respect_dependencies=False)
    slots = asyncio.Semaphore(concurrency)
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
            output = await invoke(agent, payload, [], runner, timeout=timeout,
                                  observe=lambda result: observed.update(observed_urls(result)))
        return output, observed

    async def extract(part):
        before = text[max(0, part.start - CONTEXT_CHARS):part.start]
        payload = {"script": part.text, "context_before": before}
        output, error = None, None
        for _ in range(2):  # One retry for transient or schema failures.
            try:
                output, _ = await call(extractor, payload, EXTRACT_TIMEOUT, "Finding claims")
                break
            except WorkflowError as exc:
                error = str(exc)
        if output is None:
            run.failed_parts[part.index] = error
            run.parts_done += 1
            return
        placer = Placer(part.text)
        for item in output.claims:
            span = placer.place(item.quote, item.claim)
            start = end = None
            if span is not None:
                start, end = part.start + span[0], part.start + span[1]
            run.findings.append(Finding(
                f"C{len(run.findings) + 1}", part.index, start, end, item.quote, item.claim,
                None, "Checking this claim…", None, [], True, agreement="pending"))
        run.parts_done += 1

    def excerpt(finding):
        if finding.start is None:
            return ""  # Unplaced: the claim and quote are all the context there is.
        begin = text.rfind("\n", 0, finding.start) + 1
        stop = text.find("\n", finding.end)
        stop = len(text) if stop == -1 else stop
        return text[max(begin, finding.start - 800):min(stop, finding.end + 400)]

    def payload_for(batch):
        return {"claims": [{"id": f.id, "claim": f.claim, "quote": f.quote, "context": excerpt(f)}
                           for f in batch]}

    async def check(batch, retry=True):
        try:
            output, observed = await call(fact_checker, payload_for(batch), CHECK_TIMEOUT,
                                          "Researching claims")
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
            settle(f)
        changed("Researching claims")
        if missing and retry:
            await check(missing, retry=False)
        elif missing:
            for f in missing:
                failures[f.id] = reason
                f.explanation = f"Not checked: {reason}"

    async def review(batch, retry=True):
        try:
            output, observed = await call(critic, payload_for(batch), CHECK_TIMEOUT,
                                          "Independent review")
            answers = {o.id: o for o in output.opinions}
        except WorkflowError:
            answers = {}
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
            for f in missing:
                f.agreement = "failed"

    tasks = []
    try:
        tasks = [asyncio.ensure_future(extract(part)) for part in run.parts]
        await asyncio.gather(*tasks)
        run.stages["extracted"] = time.monotonic()
        findings = list(run.findings)
        checks = [findings[i:i + CHECK_BATCH] for i in range(0, len(findings), CHECK_BATCH)]
        reviews = [findings[i:i + CRITIC_BATCH] for i in range(0, len(findings), CRITIC_BATCH)]
        # Reserve room for every check and one retry per check before any review,
        # so a Critic call can never take the call a fact-check retry needs.
        if run.calls_used + 2 * len(checks) + len(reviews) > run.call_limit:
            room = max(0, run.call_limit - run.calls_used - 2 * len(checks))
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
EXTRACT_SECONDS_PER_CHAR = 0.003  # measured: 43 s for 9,024 characters (icw-agentic-2)
BATCH_BASE_SECONDS = 26  # measured: about 56 s per 10-claim research batch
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
    batches = -(-int(claims) // CHECK_BATCH) + -(-int(claims) // CRITIC_BATCH)
    waves = max(1, -(-batches // concurrency))
    research = waves * (BATCH_BASE_SECONDS + BATCH_SECONDS_PER_CLAIM * CRITIC_BATCH)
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
    return render_quick(run, receipt, mode="three-agent check")
