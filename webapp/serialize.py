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


def quick_json(run, text, live=False):
    """Serialize a quick-mode run in the same comment shape the editor uses.
    The blind second opinion is shown in the review slot."""
    from quick import status_label, uncovered_units
    from scripts import index_units

    at = Offsets(text)
    units = index_units(text)

    def unit_for(start):
        return next((u for u in units if u.start <= start < u.start + len(u.text)), None)

    who = "Critic" if getattr(run, "mode", "quick") == "agentic" else "Second check"
    comments, unplaced = [], []
    for f in run.findings:
        if f.start is None:
            unplaced.append({"id": f.id, "quote": f.quote, "assertion": f.claim,
                             "verdict": f.final_verdict, "agreement": f.agreement,
                             "explanation": f.final_explanation})
            continue
        unit = unit_for(f.start)
        evidence = [{"title": s["title"], "url": "", "stance": s["stance"], "passage": s["note"],
                     "observed": True, "document": True, "excerpt": s["excerpt"],
                     "relevance": "From your documents, not an independent source"}
                    if s.get("document") else
                    {"title": s["title"], "url": s["url"], "stance": s["stance"],
                     "passage": s["note"], "observed": s["observed"],
                     "relevance": "Found in this check's own search" if s["observed"]
                     else "Unverified: not returned by the model's search"} for s in f.sources]
        review = None
        label = status_label(f)
        if f.second is not None or label:
            assessment = label
            context = []
            if f.second is not None:
                assessment += f" {who}: {f.second['verdict']}."
                context = [f.second["explanation"]]
                evidence += [{"title": s["title"], "url": s["url"], "stance": s["stance"],
                              "passage": s["note"], "observed": s["observed"],
                              "relevance": who + ("" if s["observed"] else " (unverified)")}
                             for s in f.second["sources"]]
            review = {"assessment": assessment.strip(), "confirmed": [], "context": context,
                      "contradictions": [], "concerns": []}
        if f.verdict is None:
            status = "pending" if live else "incomplete"
        else:
            status = "reviewed"
        comments.append({
            "id": f.id, "start": at(f.start), "end": at(f.end), "wording": text[f.start:f.end],
            "assertion": f.claim, "unit_id": unit.unit_id if unit else "",
            "paragraph": unit.line if unit else 0,
            "preliminary": live and f.agreement == "pending",
            "status": status, "verdict": f.final_verdict, "agreement": f.agreement,
            "explanation": f.final_explanation, "correction": f.correction,
            "evidence": evidence, "review": review})
    skipped = []
    if not live:
        for unit, kind, reason in uncovered_units(run):
            skipped.append({"unit_id": unit.unit_id, "start": at(unit.start),
                            "end": at(unit.start + len(unit.text)), "text": unit.text,
                            "kind": kind, "reason": reason})
    return {"complete": run.complete and not live, "live": live, "mode": getattr(run, "mode", "quick"),
            "problems": list(getattr(run, "problems", [])),
            "documents": getattr(run, "documents", None),
            "cost_usd": round(getattr(run, "cost_usd", 0.0), 4),
            "calls_used": run.calls_used, "call_limit": run.call_limit, "units": len(units),
            "parts": len(run.parts), "parts_done": run.parts_done,
            "comments": comments, "skipped": skipped, "unplaced": unplaced}
