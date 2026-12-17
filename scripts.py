"""Script ingestion, source accounting and bounded processing of fixed claim IDs."""

from dataclasses import asdict, dataclass, field
from collections import Counter
import re

from agents import Runner

from orchestrator import Run, extractor, fidelity_reviewer, invoke
from script_stages import first_pass_calls, process_batch, scope_for
from schemas import Assertion, UnitDisposition
from sources import Registry
from validation import Search, WorkflowError, checked_url, validate_input

UNIT_LIMIT = 1800
EXTRACTION_BATCH = 8
RESEARCH_BATCH = 4
MAX_CHARACTERS = 100_000
MAX_UNITS = 192
MAX_AGENT_CALLS = 400  # A ~1,500-word script needs roughly 250-300 calls.


@dataclass
class Attempt:
    stage: str
    ids: tuple[str, ...]
    retry: bool
    searches: int = 0
    search_ids: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)
    parent_search: int | None = None
    empty_catalog: bool = False
    handoff: Counter | None = None


@dataclass
class Budget:
    runner: object
    limit: int = MAX_AGENT_CALLS
    used: int = 0
    progress: object = None

    @property
    def two_phase(self):
        return self.runner == Runner.run or getattr(self.runner, "two_phase", False) is True

    async def call(self, agent, data, script, ids, retry=False):
        if self.used >= self.limit:
            raise WorkflowError("Not started — script agent call budget exhausted.")
        attempt = Attempt(agent.name, tuple(ids), retry)
        if agent.output_type is None and agent.tools:
            attempt.handoff = Counter()
        script.attempts.append(attempt)
        start = len(script.searches)
        try:
            observe = None
            if not agent.name.endswith(" selection"):
                observe = lambda result: script.registry.observe(result, attempt, self.used)
            return await invoke(agent, data, script.searches, self, observe=observe)
        except WorkflowError as exc:
            attempt.errors.update(dict.fromkeys(ids, str(exc)))
            raise
        finally:
            attempt.searches = len(script.searches) - start
            attempt.search_ids = tuple(call.call_id for call in script.searches[start:])

    async def __call__(self, *args, **kwargs):
        if self.used >= self.limit:
            raise WorkflowError("Script agent call budget exhausted.")
        self.used += 1
        if self.progress is not None:
            self.progress(self.used, self.limit, getattr(args[0], "name", "agent") if args else "agent")
        return await self.runner(*args, **kwargs)


@dataclass(frozen=True)
class Citation:
    url: str
    start: int
    end: int


@dataclass(frozen=True)
class Unit:
    unit_id: str
    line: int
    start: int
    text: str
    citations: list[Citation]


@dataclass(frozen=True)
class Entry:
    claim_id: str
    assertion: str
    wording: str
    start: int
    end: int
    unit: Unit


@dataclass
class ScriptRun:
    units: list[Unit]
    registry: Registry = field(default_factory=Registry)
    dispositions: dict[str, UnitDisposition] = field(default_factory=dict)
    unaccounted: dict[str, str] = field(default_factory=dict)
    inventory: list[Entry] = field(default_factory=list)
    runs: dict[str, Run] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    searches: list[Search] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    unresolved: dict[str, UnitDisposition] = field(default_factory=dict)
    claimed: set[str] = field(default_factory=set)
    last_disposition: dict[str, str] = field(default_factory=dict)
    attempts: list[Attempt] = field(default_factory=list)
    calls_used: int = 0
    call_limit: int = MAX_AGENT_CALLS
    two_phase: bool = False

    @property
    def complete(self):
        return (bool(self.inventory) and not self.unaccounted and not self.failed
                and len(self.runs) == len(self.inventory))


def receipt(text):
    paragraphs = len(re.split(r"\n[ \t\r]*\n(?:\s*\n)*", text.strip())) if text.strip() else 0
    return (f"Received {len(text)} characters · {len(text.split())} words · "
            f"{len(text.splitlines())} lines · {paragraphs} paragraphs")


def citations(text, offset):
    for match in re.finditer(r'https?://[^\s<>"\[\]]+', text, re.I):
        url = match.group().rstrip(".,;:!?")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        try:
            checked_url(url)
        except WorkflowError:
            continue
        start = offset + match.start()
        yield Citation(url, start, start + len(url))


ABBREVIATION = re.compile(
    r"(?:\b(?:St|Ste|Mt|Ft|Pt|Dr|Mr|Mrs|Ms|Jr|Sr|Prof|Gen|Gov|Sen|Rep|Capt|Lt|Col|Sgt|Rev|Hon|"
    r"vs|etc|approx|ca|No|Nos|Inc|Co|Corp|Ltd|Bros|Ave|Blvd|Rd|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|"
    r"Sept|Oct|Nov|Dec|e\.g|i\.e|U\.S|U\.K|U\.N|D\.C)|(?<![\w.])[A-Z])\.$")


def sentence_spans(line):
    """Sentence spans that never end at a common abbreviation or a single initial."""
    spans = [m.span() for m in re.finditer(r'.+?(?:[.!?](?=\s+(?!https?://|\[)\S)|$)', line)]
    merged = []
    for start, end in spans:
        if merged and ABBREVIATION.search(line[merged[-1][0]:merged[-1][1]]):
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def index_units(text):
    """Cover all non-whitespace characters without normalizing source offsets."""
    validate_input(text)
    if not text.strip():
        raise WorkflowError("Empty script.")
    if len(text) > MAX_CHARACTERS:
        raise WorkflowError(f"Script exceeds {MAX_CHARACTERS} characters. Split the input.")
    units = []
    offset = 0
    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        links = list(citations(line, offset))
        if any(link.end - link.start > UNIT_LIMIT for link in links):
            raise WorkflowError("A URL exceeds the source unit limit. Shorten it before processing.")
        # Keep URLs and inline references with the preceding sentence.
        for start, end in sentence_spans(line.rstrip()):
            while start < end:
                stop = min(start + UNIT_LIMIT, end)
                if stop < end:
                    space = line.rfind(" ", start + 1, stop)
                    if space > start:
                        stop = space
                    for link in links:
                        if link.start < offset + stop < link.end:
                            stop = link.start - offset
                            break
                chunk = line[start:stop]
                if chunk.strip():
                    pos = offset + start + len(chunk) - len(chunk.lstrip())
                    value = chunk.strip()
                    attached = [link for link in links if pos <= link.start and link.end <= pos + len(value)]
                    units.append(Unit(f"U{len(units)+1}", line_number, pos, value, attached))
                start = stop
        offset += len(line)
    return units


def locate(unit, decision):
    if bool(decision.assertions) != (decision.disposition == "claims"):
        raise WorkflowError("Disposition disagrees with assertions.")
    spans = []
    seen = set()
    for item in decision.assertions:
        starts = [m.start() for m in re.finditer(re.escape(item.wording), unit.text)]
        if len(starts) == 1:
            # A unique span is unambiguous whatever occurrence number was given.
            start = unit.start + starts[0]
        elif 1 <= item.occurrence <= len(starts):
            start = unit.start + starts[item.occurrence - 1]
        else:
            raise WorkflowError("Wording does not match the indexed source.")
        key = (start, item.wording, item.assertion)
        if key in seen:
            raise WorkflowError("Duplicate assertion at the same source location.")
        seen.add(key)
        spans.append((start, item))
    return spans


def mismatch_reason(unit, proposal, issue):
    source = issue.source_text
    proposed = issue.proposed_text
    i = issue.assertion_index
    if source not in unit.text or not any(c.isalnum() for c in source):
        raise WorkflowError("Reviewer cited text outside source.")
    if issue.kind == "omitted":
        if i is not None or proposed is not None or any(
                source.casefold() in a.assertion.casefold() for a in proposal.assertions):
            raise WorkflowError("Invalid omission evidence.")
        return f"omitted “{source}”"
    if i is None or not 1 <= i <= len(proposal.assertions):
        raise WorkflowError("Invalid assertion index.")
    assertion = proposal.assertions[i-1].assertion
    if not proposed or proposed not in assertion or proposed.casefold() == source.casefold():
        raise WorkflowError("Reviewer did not identify a textual difference.")
    if source.casefold() in assertion.casefold():
        raise WorkflowError("Quoted source phrase already present.")
    return f"{issue.kind} “{source}” vs “{proposed}”"


def conditional_or_causal(text):
    """These units always receive the conditional extraction fidelity review."""
    return "causal" in scope_for(text) or bool(re.search(
        r"\b(if|unless|provided|assuming|whenever|when|otherwise|conditional on|as long as)\b",
        text, re.I))


def exact_atomic(unit, proposal):
    if conditional_or_causal(unit.text):
        return False
    if len(proposal.assertions) != 1 or unit.citations:
        return False
    item = proposal.assertions[0]
    if item.wording != unit.text or item.assertion != unit.text:
        return False
    # A coordinated subject may still have one shared predicate.
    text = re.sub(r"^[A-Z][\w-]* and [A-Z][\w-]* (?=(?:are|were) (?:\w+ )?(?:unrelated|related|identical|different|similar)\b)", "", unit.text)
    return not re.search(r"(?i)[,;:?!()]|\b(?:and|or|but|while|because|although|despite|"
                         r"however|therefore|which|that|who|since|so|whereas|due to)\b", text)


def verbatim_unit(unit, proposal):
    """A single assertion copying the whole uncited unit cannot differ textually.

    mismatch_reason rejects every omission or changed phrase whose source text
    already appears in the assertion. For a verbatim copy that is every phrase
    of the unit, so mismatches=[] is the only valid review. When Python proves
    a returned review invalid, retrying it cannot change the accepted outcome.
    """
    if len(proposal.assertions) != 1 or unit.citations:
        return False
    item = proposal.assertions[0]
    return item.wording == unit.text and item.assertion == unit.text


OPENING_REFERENCE = re.compile(r"^(?:that|this|these|those)\s+(?:is|are|was|were|happens?|happened|"
                               r"occurs?|occurred|means?|meant)\b", re.I)
FRAMING = re.compile(
    r"(?i)^\s*(?:imagine\s+(?:a|an|the|that|if|yourself|you|what|how|this|\w+ing)\b"
    r"|picture\s+(?:this|a|an|the|yourself|you|\w+ing)\b|suppose\s+(?:that|you|we|a|an|the)\b"
    r"|what if\b|i (?:think|believe|feel|guess)\b|in my (?:opinion|view)\b|personally,?\s+i\b)")


def lost_qualifiers(unit, proposal):
    """Reject clear losses even if the semantic reviewer overlooked them."""
    if not proposal.assertions:
        return []
    text = " ".join(a.assertion for a in proposal.assertions).casefold()
    terms = re.findall(r"\b(?:only|always|never|no|not|without|completely|permanently|"
                       r"impossible|every|all|none|before|after|more|most|less|least|\d+)\b",
                       re.sub(r"https?://\S+", "", unit.text.casefold()))
    return [f"Missing qualifier {term}" for term in dict.fromkeys(terms)
            if not re.search(rf"\b{term}\b", text)]


def extraction_payload(script, units):
    payload = {"units": [asdict(unit) for unit in units]}
    context = {}
    for unit in units:
        # The source units stay intact. Only neighboring context is clipped.
        index = int(unit.unit_id[1:]) - 1
        neighbors = []
        if index:
            previous = script.units[index - 1]
            neighbors.append({"unit_id": previous.unit_id, "text": previous.text[-240:]})
            if len(previous.text) > 240:
                neighbors[-1]["clipped"] = True
        if index + 1 < len(script.units):
            following = script.units[index + 1]
            neighbors.append({"unit_id": following.unit_id, "text": following.text[:240]})
            if len(following.text) > 240:
                neighbors[-1]["clipped"] = True
        if neighbors:
            context[unit.unit_id] = neighbors
    if context:
        payload["context_by_unit"] = context
    return payload


async def review_extraction(script, pending, candidates, runner, retried):
    # Invalid reviews must not cause a rewrite of a faithful claim.
    remaining = candidates.copy()
    for key, proposal in candidates.items():
        if exact_atomic(pending[key], proposal):
            script.dispositions[key] = proposal
            script.unaccounted.pop(key, None)
            script.unresolved.pop(key, None)
            del pending[key], remaining[key]
    for attempt in range(2):
        if not remaining:
            break
        payload = extraction_payload(script, [pending[k] for k in remaining])
        payload["proposed"] = [d.model_dump() for d in remaining.values()]
        if attempt:
            payload["review_errors"] = {k: script.unaccounted[k] for k in remaining}
            payload["instruction"] = (
                "Python rejected the previous review for these units. Compare the original text and "
                "unchanged proposal again. If there is no exact textual mismatch, return mismatches=[]; "
                "never correct a factual error in the script."
            )
        attempt_index = len(script.attempts)
        try:
            review = await runner.call(fidelity_reviewer, payload, script, remaining,
                                       bool(attempt or retried))
            if any(d.unit_id not in remaining for d in review.decisions):
                raise WorkflowError("Unexpected unit in extraction review.")
        except WorkflowError as exc:
            script.unaccounted.update(dict.fromkeys(remaining, str(exc)))
            if len(script.attempts) > attempt_index:
                script.attempts[attempt_index].errors.update(dict.fromkeys(remaining, str(exc)))
            continue
        for key, proposal in list(remaining.items()):
            rows = [d for d in review.decisions if d.unit_id == key]
            try:
                if len(rows) != 1:
                    raise WorkflowError("Missing or duplicated extraction review.")
                issues = [mismatch_reason(pending[key], proposal, issue)
                          for issue in rows[0].mismatches]
                issues.extend(lost_qualifiers(pending[key], proposal))
            except WorkflowError as exc:
                if len(rows) == 1 and verbatim_unit(pending[key], proposal):
                    # Every objection to an exact copy is provably invalid.
                    script.attempts[-1].diagnostics.append(
                        f"{key} · Invalid objection to an exact source copy rejected — {exc}")
                    issues = []
                else:
                    script.unaccounted[key] = str(exc)
                    script.attempts[-1].errors[key] = str(exc)
                    continue
            del remaining[key]
            if issues:
                script.unaccounted[key] = "Extraction fidelity — " + " / ".join(issues)
                script.attempts[-1].errors[key] = script.unaccounted[key]
                continue
            script.dispositions[key] = proposal
            script.unaccounted.pop(key, None)
            script.unresolved.pop(key, None)
            del pending[key]
    for key in remaining:
        # Unusable review after one retry. Retain the original proposal for inspection.
        del pending[key]


async def extract_batch(script, batch, runner):
    pending = {u.unit_id: u for u in batch}
    for attempt in range(2):
        if not pending:
            break
        payload = extraction_payload(script, list(pending.values()))
        if script.unaccounted:
            payload["retry_reasons"] = {k: script.unaccounted[k] for k in pending
                                        if k in script.unaccounted}
        attempt_index = len(script.attempts)
        try:
            output = await runner.call(extractor, payload, script, pending, bool(attempt))
            if any(d.unit_id not in pending for d in output.units):
                raise WorkflowError("Unexpected source unit.")
        except WorkflowError as exc:
            script.unaccounted.update(dict.fromkeys(pending, str(exc)))
            if len(script.attempts) > attempt_index:
                script.attempts[attempt_index].errors.update(dict.fromkeys(pending, str(exc)))
            continue
        candidates = {}
        for key, unit in pending.items():
            records = [d for d in output.units if d.unit_id == key]
            if len(records) != 1:
                script.unaccounted[key] = "Missing or duplicated source unit."
                continue
            if records[0].disposition == "claims":
                script.claimed.add(key)
            script.last_disposition[key] = records[0].disposition
            try:
                locate(unit, records[0])
                if int(key[1:]) > 1 and any(OPENING_REFERENCE.match(item.assertion)
                                            for item in records[0].assertions):
                    script.unresolved[key] = records[0]
                    raise WorkflowError("Resolve the opening reference in assertion from context_by_unit. "
                                        "Keep wording exactly as written in the target unit.")
                if any(FRAMING.match(item.assertion) for item in records[0].assertions):
                    script.unresolved[key] = records[0]
                    raise WorkflowError(
                        "An assertion keeps hypothetical or first-person opinion framing. Return "
                        "non-factual unless the unit also makes a distinct, independently testable "
                        "assertion; then state only that factual clause in assertion.")
            except WorkflowError as exc:
                script.unaccounted[key] = str(exc)
                continue
            candidates[key] = records[0]
        script.unresolved.update(candidates)
        for key in pending.keys() - candidates.keys():
            script.attempts[-1].errors[key] = script.unaccounted[key]
        await review_extraction(script, pending, candidates, runner, attempt)


# A literal sentence opening with these cannot stand alone for the checker.
ANAPHOR = re.compile(r"(?i)^\s*(?:it|its|it's|they|their|theirs|them|he|she|his|her|hers|him|"
                     r"this|that|these|those|such|both|each|either|neither|"
                     r"the latter|the former|the same)\b")


def continuation(previous, unit):
    """A chunk of a longer sentence on the same line, split by the length limit."""
    return previous.line == unit.line and not re.search(r"[.!?][\"'”’)\]]*$", previous.text)


FALLBACK_NOTE = ("Verbatim fallback — the extractor identified a factual claim, but no proposal passed "
                 "the fidelity check within the retry limit, so the exact source sentence is checked.")


def verbatim_fallback(script, unit):
    """Check a claim-bearing unit as its exact sentence instead of leaving it unverified.

    Applies only after the bounded extraction and review retries left the unit
    unaccounted, and only if some extraction attempt classified it as making a
    factual claim. The whole uncited sentence is faithful by construction, and
    no unreviewed proposal is admitted. Units whose literal text needs reference
    resolution or carries opinion framing, and conditional or causal units
    (which always require the fidelity review), stay unaccounted.
    """
    key = unit.unit_id
    index = int(key[1:]) - 1
    reason = script.unaccounted.get(key, "")
    # The extractor's final judgment stands unless it was itself a claim or a
    # valid review showed that its final exclusion omitted a factual clause.
    if (key not in script.unaccounted or key not in script.claimed or unit.citations
            or not (script.last_disposition.get(key) == "claims"
                    or reason.startswith("Extraction fidelity — omitted"))):
        return
    if conditional_or_causal(unit.text) or FRAMING.match(unit.text):
        return
    if index and (ANAPHOR.match(unit.text) or continuation(script.units[index - 1], unit)):
        return
    script.dispositions[key] = UnitDisposition(
        unit_id=key, disposition="claims", reason=FALLBACK_NOTE,
        assertions=[Assertion(wording=unit.text, occurrence=1, assertion=unit.text)])
    script.unaccounted.pop(key)
    script.unresolved.pop(key, None)


async def extract_script(text, runner=Runner.run):
    if not isinstance(runner, Budget):
        runner = Budget(runner)
    script = ScriptRun(index_units(text))
    script.call_limit = runner.limit
    if len(script.units) > MAX_UNITS:
        reason = f"Preflight rejected more than {MAX_UNITS} source units. Split the script."
        script.unaccounted = {u.unit_id: reason for u in script.units}
        return script
    for i in range(0, len(script.units), EXTRACTION_BATCH):
        await extract_batch(script, script.units[i:i+EXTRACTION_BATCH], runner)
    for unit in script.units:
        verbatim_fallback(script, unit)
    for unit in script.units:
        if unit.unit_id not in script.dispositions:
            continue
        spans = locate(unit, script.dispositions[unit.unit_id])
        for start, item in sorted(spans, key=lambda pair: pair[0]):
            script.inventory.append(Entry(f"C{len(script.inventory)+1}", item.assertion,
                                          item.wording, start, start + len(item.wording), unit))
    script.calls_used = runner.used
    return script


async def run_script(text, runner=Runner.run, *, call_limit=MAX_AGENT_CALLS, progress=None,
                     on_script=None):
    """on_script, if given, receives the live ScriptRun once the inventory exists.
    It may read the run (e.g. for progress display) but must not modify it."""
    if not 1 <= call_limit <= MAX_AGENT_CALLS:
        raise WorkflowError(f"Choose a script call limit between 1 and {MAX_AGENT_CALLS}.")
    runner = Budget(runner, call_limit, progress=progress)
    script = await extract_script(text, runner)
    if on_script is not None:
        on_script(script)
    script.two_phase = runner.two_phase
    script.counts = dict.fromkeys(("Fact Checker", "Critic"), 0)
    batches = [script.inventory[i:i+RESEARCH_BATCH] for i in range(0, len(script.inventory), RESEARCH_BATCH)]
    costs = [first_pass_calls(entries) if runner.two_phase else 0 for entries in batches]
    remaining = sum(costs)
    followups = []
    for entries, cost in zip(batches, costs):
        remaining -= cost
        followup = await process_batch(script, entries, runner, remaining)
        if followup is not None:
            followups.append(followup)
    first_pass_complete = not script.failed
    for followup in followups:
        await followup(first_pass_complete)
    script.calls_used = runner.used
    return script
