"""Parallel script verification by independent parts.

A long script is split at paragraph (line) breaks into parts, and several parts
run the unchanged script pipeline (`run_script`) at the same time. Each part has
its own ScriptRun, source registry and call budget, so provenance never mixes
between parts.

A part boundary is placed only where the next paragraph can stand on its own.
The extractor resolves references such as "It was built in 1825" from the
neighbouring sentences, and a part cannot see across its boundary, so
paragraphs that open with a reference, a connective or an answer to a question
stay with the paragraph before them. When in doubt, the paragraphs stay
together: a missed split only costs speed, a wrong split can cost accuracy.
"""

import asyncio
from dataclasses import dataclass, field
import re

from agents import Runner

from scripts import MAX_AGENT_CALLS, run_script, sentence_spans
from validation import WorkflowError

DEFAULT_CONCURRENCY = 4
MAX_CONCURRENCY = 8
TARGET_UNITS = 8      # One extraction batch; smaller parts add calls without much speed.

# Opening words that lean on the previous paragraph.
DEPENDENT_OPENING = re.compile(
    r"(?i)^[\W_]*(?:"
    r"and|but|or|nor|so|yet|also|plus|however|therefore|thus|hence|then|still|instead|"
    r"meanwhile|moreover|furthermore|besides|likewise|similarly|otherwise|consequently|"
    r"accordingly|nevertheless|nonetheless|regardless|indeed|finally|lastly|"
    r"first|firstly|next|secondly|thirdly|fourthly|second|third|later|afterwards?|eventually|"
    r"because|since|which|who|whom|whose|where|when|while|whereas|although|though|"
    r"well|oh|ok|okay|now|here|there|again|even so|after all|of course|in fact|in turn|"
    r"as a result|as such|by then|by that time|that's why|that is why|this is why|"
    r"in other words|for example|for instance|in addition|on the other hand|"
    r"another|other|others|the other|the next|the rest|the latter|the former|the same|"
    r"the second|the third|the last|the final|the following|the above|both|each|either|neither"
    r")\b")
# Pronouns and demonstratives early in the opening sentence ("An example of one of these").
REFERENCE_WORD = re.compile(
    r"(?i)\b(?:it|its|it's|they|their|theirs|them|he|him|his|she|her|hers|"
    r"this|that|these|those|such|said|aforementioned)\b")
REFERENCE_WINDOW = 8   # words


@dataclass(frozen=True)
class Part:
    index: int
    start: int
    text: str
    units: int

    @property
    def end(self):
        return self.start + len(self.text)


def paragraphs(text):
    """Non-blank lines with their offsets. Script units never cross a line break."""
    offset = 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if body.strip():
            yield offset, body
        offset += len(line)


def first_sentence(line):
    spans = sentence_spans(line.strip())
    return line.strip()[spans[0][0]:spans[0][1]] if spans else line.strip()


def standalone(previous, line):
    """True when `line` can start a new part without its previous paragraph."""
    before = previous.rstrip()
    # A heading, a label or an unfinished line belongs with what follows it.
    if not re.search(r"[.!”\"')\]]$", before) or before.endswith(":"):
        return False
    # A rhetorical question is usually answered by the next paragraph.
    if before.endswith("?"):
        return False
    opening = first_sentence(line)
    if DEPENDENT_OPENING.match(opening):
        return False
    words = re.findall(r"[\w’']+", opening)[:REFERENCE_WINDOW]
    if REFERENCE_WORD.search(" ".join(words).replace("’", "'")):
        return False
    return True


def split_parts(text, target_units=TARGET_UNITS, *, respect_dependencies=True):
    """Group paragraphs into parts of about `target_units` sentences. With
    respect_dependencies, cut only at standalone paragraph openings; callers that
    pass earlier text as context may cut at any paragraph break.
    Part texts are exact slices of `text`."""
    lines = list(paragraphs(text))
    if not lines:
        return [Part(0, 0, text, 0)]
    groups, current, count = [], [lines[0]], len(sentence_spans(lines[0][1].strip()))
    for previous, line in zip(lines, lines[1:]):
        units = len(sentence_spans(line[1].strip()))
        if count >= target_units and (not respect_dependencies or standalone(previous[1], line[1])):
            groups.append((current, count))
            current, count = [], 0
        current.append(line)
        count += units
    groups.append((current, count))
    parts = []
    for index, (group, count) in enumerate(groups):
        start = group[0][0]
        end = group[-1][0] + len(group[-1][1])
        parts.append(Part(index, start, text[start:end], count))
    return parts


def allocate(parts, call_limit):
    """Split the call ceiling across parts by sentence count; the total never exceeds it."""
    if call_limit < len(parts):
        raise WorkflowError(f"A call limit of {call_limit} is too low for {len(parts)} parts. "
                            "Raise the limit or lower parallelism.")
    total = sum(max(1, p.units) for p in parts)
    shares = [max(1, call_limit * max(1, p.units) // total) for p in parts]
    spare = call_limit - sum(shares)
    for i in sorted(range(len(parts)), key=lambda i: -parts[i].units)[:max(0, spare)]:
        shares[i] += 1
    return [min(s, MAX_AGENT_CALLS) for s in shares]


class Limited:
    """Caps how many model calls run at once across all parts."""

    def __init__(self, runner, slots):
        self.runner = runner
        self.slots = slots
        # Budget chooses the two-phase pipeline for the real SDK runner; keep that choice.
        self.two_phase = runner == Runner.run or getattr(runner, "two_phase", False) is True

    async def __call__(self, *args, **kwargs):
        async with self.slots:
            return await self.runner(*args, **kwargs)


@dataclass
class PartResult:
    part: Part
    limit: int
    script: object = None
    error: str | None = None
    used: int = 0
    done: bool = False


@dataclass
class PartsRun:
    text: str
    results: list[PartResult] = field(default_factory=list)

    @property
    def complete(self):
        return bool(self.results) and all(r.script is not None and r.script.complete for r in self.results)

    @property
    def calls_used(self):
        return sum(r.script.calls_used if r.done and r.script is not None else r.used
                   for r in self.results)

    @property
    def call_limit(self):
        return sum(r.limit for r in self.results)


async def run_parts(text, runner=Runner.run, *, call_limit=MAX_AGENT_CALLS,
                    concurrency=DEFAULT_CONCURRENCY, progress=None, on_update=None,
                    target_units=TARGET_UNITS):
    """Run independent parts concurrently. `progress(used, limit, stage)` reports
    totals; `on_update(run)` fires whenever a part's live state changes."""
    if not 1 <= concurrency <= MAX_CONCURRENCY:
        raise WorkflowError(f"Choose parallelism between 1 and {MAX_CONCURRENCY}.")
    if not 1 <= call_limit <= MAX_AGENT_CALLS:
        raise WorkflowError(f"Choose a script call limit between 1 and {MAX_AGENT_CALLS}.")
    parts = split_parts(text, target_units) if concurrency > 1 else split_parts(text, 10**9)
    run = PartsRun(text, [PartResult(p, limit) for p, limit in zip(parts, allocate(parts, call_limit))])
    limited = Limited(runner, asyncio.Semaphore(concurrency))

    def notify(stage):
        if progress is not None:
            progress(sum(r.used for r in run.results), run.call_limit, stage)
        if on_update is not None:
            on_update(run)

    async def one(result):
        def counted(used, limit, stage):
            result.used = used
            notify(stage)

        def started(script):
            result.script = script
            notify("Researching claims")
        try:
            result.script = await run_script(result.part.text, limited, call_limit=result.limit,
                                             progress=counted, on_script=started)
            result.used = result.script.calls_used
        except WorkflowError as exc:
            result.error = str(exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # The message may contain model text; keep the type only.
            result.error = f"Unexpected error ({type(exc).__name__})."
        result.done = True
        notify("Part finished")

    # Parts start in document order, so the opening is checked first.
    await asyncio.gather(*(one(r) for r in run.results))
    return run
