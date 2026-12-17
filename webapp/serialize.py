"""Convert a completed ScriptRun into document comments for the web editor.

Only reviewed findings and their already validated evidence are exposed. The
browser receives offsets in UTF-16 code units because JavaScript strings index
that way; Python offsets count code points.
"""

from validation import WorkflowError, checked_url


class Offsets:
    """Map code point offsets in text to UTF-16 offsets."""

    def __init__(self, text):
        self.table = [0]
        for char in text:
            self.table.append(self.table[-1] + (2 if ord(char) > 0xFFFF else 1))

    def __call__(self, index):
        return self.table[index]


def safe_url(url):
    try:
        return checked_url(url)
    except WorkflowError:
        return None


def evidence_rows(rows):
    shown, result = set(), []
    for row in rows:
        url = safe_url(row.source.url)
        if url is None:
            continue
        identity = (url, row.stance, " ".join(row.passage_or_locator.split()).casefold())
        if identity in shown:
            continue
        shown.add(identity)
        result.append({"title": row.source.title, "url": url, "stance": row.stance,
                       "passage": row.passage_or_locator, "relevance": row.relevance})
    return result


def comment(entry, script, at, live=False):
    key = entry.claim_id
    base = {"id": key, "start": at(entry.start), "end": at(entry.end),
            "wording": entry.wording, "assertion": entry.assertion,
            "unit_id": entry.unit.unit_id,
            "paragraph": entry.unit.line, "preliminary": live}
    pending = {**base, "status": "pending", "verdict": None, "explanation": "Checking this claim…",
               "correction": None, "evidence": [], "review": None}
    if live and key not in script.runs and key not in script.failed:
        return pending
    if key in script.failed:
        return {**base, "status": "incomplete", "verdict": None,
                "explanation": script.failed[key], "correction": None,
                "evidence": [], "review": None}
    run = script.runs.get(key)
    if run is None:
        return {**base, "status": "incomplete", "verdict": None,
                "explanation": "Not reviewed.", "correction": None, "evidence": [], "review": None}
    finding = next((f for f in run.checks.findings if f.claim_id == key), None)
    review = next((r for r in run.critique.reviews if r.claim_id == key), None)
    if finding is None or review is None:
        if live:
            return pending
        raise WorkflowError("Inconsistent review record.")
    return {**base, "status": "reviewed", "verdict": finding.verdict,
            "explanation": finding.explanation, "correction": finding.correction,
            "evidence": evidence_rows(finding.evidence),
            "review": {"assessment": review.assessment,
                       "confirmed": list(review.confirmed_findings),
                       "context": list(review.contextual_caveats),
                       "contradictions": list(review.contradictions),
                       "concerns": list(review.concerns)}}


def script_json(script, text, live=False):
    """live=True serializes a run still in progress: unreviewed claims are
    pending and every verdict is preliminary until the run finishes."""
    at = Offsets(text)
    skipped = []
    for unit in script.units:
        span = {"unit_id": unit.unit_id, "start": at(unit.start),
                "end": at(unit.start + len(unit.text)), "text": unit.text}
        if unit.unit_id in script.unaccounted:
            skipped.append({**span, "kind": "unaccounted", "reason": script.unaccounted[unit.unit_id]})
            continue
        decision = script.dispositions.get(unit.unit_id)
        if decision is not None and decision.disposition != "claims":
            skipped.append({**span, "kind": decision.disposition, "reason": decision.reason})
    return {"complete": script.complete and not live, "live": live,
            "calls_used": script.calls_used, "call_limit": script.call_limit,
            "units": len(script.units),
            "comments": [comment(entry, script, at, live) for entry in script.inventory],
            "skipped": skipped}
