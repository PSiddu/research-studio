"""Render only validated claims and reviewed evidence."""

import html
import re

from orchestrator import Run
from validation import CONTROLS, WorkflowError, source_key


def plain(value):
    value = CONTROLS.sub(" ", value)
    text = re.sub(r"(?i)(?:[a-z][a-z0-9+.-]*://|www\.)\S+",
                  "[link removed]", " ".join(value.split()))
    text = html.escape(text, quote=False)
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", text)


def source_text(value):
    """Preserve whitespace without interpreting the script as Markdown."""
    safe = CONTROLS.sub(lambda m: "\t" if m[0] == "\t" else " ", value)
    return "<pre>" + html.escape(safe, quote=False) + "</pre>"


def citation_observation(citation, run):
    if not run:
        return "No completed review"
    stages = {}
    for call in run.searches:
        if call.status != "completed":
            continue
        for url in call.urls or ():
            try:
                if source_key(url) == source_key(citation.url):
                    stages[call.stage] = None
            except WorkflowError:
                continue
    return "Observed by " + ", ".join(stages) if stages else "Not observed in batch search"


def render(run: Run):
    claims = {c.claim_id: c for c in run.research.claims}
    findings = {f.claim_id: f for f in run.checks.findings}
    reviews = {r.claim_id: r for r in run.critique.reviews}
    sources = {}
    lines = ["# Research report", "", "## Executive summary", ""]
    for key in run.report.summary_ids:
        lines.append(f"- [{key}](#{key.lower()}) **{findings[key].verdict}** — {plain(claims[key].text)}")
        for concern in reviews[key].concerns:
            lines.append(f"  - Caveat — {plain(concern)}")
    lines.extend(["", "## Claim verification"])
    for key in run.report.ordered_ids:
        lines.extend(["", f"### {key}", ""])
        detail(lines, key, run, sources)
    lines.extend(["", "## Search activity", ""])
    if run.dropped_candidates:
        lines.append(f"Excluded {run.dropped_candidates} unobserved research citations.\n")
    for call in run.searches:
        count = "unknown" if call.urls is None else str(len(call.urls))
        lines.append(f"- {call.stage} · {plain(call.call_id)} · {plain(call.status)} · {count} sources")
    return "\n".join(lines) + "\n"


def provenance(run, url, supplied=None, registry=None, key=None):
    stages = dict.fromkeys(c.stage for c in run.searches
                           if c.status == "completed" and url in (c.urls or ()))
    origin = ""
    if supplied is not None:
        locations = supplied.get(source_key(url))
        origin = ("User supplied at " + ", ".join(locations) + " and rediscovered · "
                  if locations else "Newly discovered · ")
    if registry:
        sid = registry.ids[source_key(url)]
        refs = [r for r in registry.seen[sid] if key in r.claims]
        labels = {"search": "Observed in search", "annotation": "Observed in URL annotation",
                  "open_page": "Observed in opened page", "find_in_page": "Observed in page search"}
        metadata = ", ".join(f"{labels[r.kind]} by {r.stage} ({r.kind} #{r.attempt})" for r in refs)
        return origin + metadata + " · verbatim text unverified"
    return origin + "Observed in search by " + ", ".join(stages) + " · verbatim text unverified"


def detail(lines, key, run, sources, supplied=None, registry=None):
    claim = next(c for c in run.research.claims if c.claim_id == key)
    finding = next(f for f in run.checks.findings if f.claim_id == key)
    review = next(r for r in run.critique.reviews if r.claim_id == key)
    prior = run.previous
    if prior:
        old_reviews = {r.claim_id: r for r in prior.critique.reviews}
        old_findings = {f.claim_id: f for f in prior.checks.findings}
        old_claims = {c.claim_id: c for c in prior.research.claims}
    lines.extend([f"**{finding.verdict}** — {plain(claim.text)}",
                  "", plain(finding.explanation), ""])
    if supplied is None:
        lines.extend([f"**Citation status** — {plain(finding.citation_status)}", ""])
    shown, merged = set(), 0
    for evidence in finding.evidence:
        url = evidence.source.url
        # The same passage text from the same source and stance is shown once.
        # Provenance already lists every role and search that observed the URL.
        identity = (url, evidence.stance, " ".join(evidence.passage_or_locator.split()).casefold())
        if identity in shown:
            merged += 1
            continue
        shown.add(identity)
        source_id = sources.setdefault(url, f"S{len(sources) + 1}")
        lines.append(f"- **{evidence.stance.capitalize()}** [{source_id} · "
                     f"{plain(evidence.source.title)}](<{url}>) — "
                     f"{provenance(run, url, supplied, registry, key)} — {plain(evidence.passage_or_locator)}. {plain(evidence.relevance)}")
        context = getattr(evidence, "search_note_context", None)
        if context:
            lines.append("  - Search-note context with other citations — " + plain(context))
    if merged:
        lines.append(f"- {merged} repeated evidence row{'s' if merged > 1 else ''} merged.")
    if not finding.evidence:
        lines.append("No verified evidence linked.")
    checked = {(e.source.url, e.stance) for e in finding.evidence}
    for candidate in claim.evidence:
        url = candidate.source.url
        if candidate.stance != "contradicts" or (url, candidate.stance) in checked:
            continue
        source_id = sources.setdefault(url, f"S{len(sources) + 1}")
        lines.append(f"- **Potential contradiction absent from verified evidence** "
                     f"[{source_id} · {plain(candidate.source.title)}](<{url}>) — "
                     f"{provenance(run, url, supplied)} — {plain(candidate.passage_or_locator)}. {plain(candidate.relevance)}")
    if finding.correction:
        lines.extend(["", f"**Suggested correction** — {plain(finding.correction)}"])
    lines.extend(["", f"**Critical review** — {plain(review.assessment)}", ""])
    for label, values in (("Confirmed", review.confirmed_findings),
                          ("Context", review.contextual_caveats),
                          ("Contradiction", review.contradictions)):
        for value in values:
            lines.append(f"- {label} — {plain(value)}")
    for concern in review.concerns:
        lines.append(f"- Unresolved — {plain(concern)}")
    if prior:
        earlier = old_reviews[key]
        lines.extend(["", "**Earlier review before follow-up**", "",
                      f"- {old_findings[key].verdict} — {plain(old_findings[key].explanation)}",
                      f"- Assessment — {plain(earlier.assessment)}"])
        for concern in earlier.concerns + earlier.contextual_caveats + earlier.contradictions:
            lines.append(f"- Earlier caveat — {plain(concern)}")
        opposition = old_claims[key].evidence + old_findings[key].evidence
        seen = set()
        for item in opposition:
            if item.stance != "contradicts" or item.model_dump_json() in seen:
                continue
            seen.add(item.model_dump_json())
            url = item.source.url
            source_id = sources.setdefault(url, f"S{len(sources) + 1}")
            lines.append(f"- Earlier contrary evidence [{source_id} · "
                         f"{plain(item.source.title)}](<{url}>) — "
                         f"{provenance(run, url, supplied, registry, key)} — {plain(item.passage_or_locator)}. {plain(item.relevance)}")


def render_script(script, receipt):
    total = len(script.inventory)
    expected = [f"C{i+1}" for i in range(total)]
    if (expected != [entry.claim_id for entry in script.inventory]
            or set(script.runs) & set(script.failed)
            or (set(script.runs) | set(script.failed)) != set(expected)):
        raise WorkflowError("Inconsistent report inventory.")
    supplied = {}
    for unit in script.units:
        for citation in unit.citations:
            supplied.setdefault(source_key(citation.url), []).append(f"{unit.unit_id} [{citation.start}, {citation.end})")
    status = "Complete" if script.complete else "INCOMPLETE"
    lines = [f"# Script verification — {status}", "", receipt, "", "## Coverage", "",
             f"- Source units accounted for — {len(script.dispositions)}/{len(script.units)}",
             f"- Extracted assertions — {total}"]
    for stage, count in script.counts.items():
        lines.append(f"- {stage} — {count}/{total}")
    lines.extend([f"- Fully reviewed — {len(script.runs)}/{total}",
                  f"- Agent calls — {script.calls_used}/{script.call_limit}",
                  f"- Remaining call budget — {script.call_limit - script.calls_used}",
                  f"- Retries and follow-ups — {sum(a.retry for a in script.attempts)}",
                  f"- Search actions — {len(script.searches)}",
                  f"- Incomplete assertions — {len(script.failed)}", "",
                  "Coverage measures processing of identified claims. It cannot prove semantic completeness.",
                  "", "## Executive summary", ""])
    for entry in script.inventory:
        key = entry.claim_id
        run = script.runs.get(key)
        if run and key in run.report.summary_ids:
            finding = next(f for f in run.checks.findings if f.claim_id == key)
            lines.append(f"- [{key}](#{key.lower()}) **{finding.verdict}** — {plain(entry.assertion)}")
    if not script.runs:
        lines.append("No reviewed findings available.")
    lines.extend(["", "## Source accounting", ""])
    for unit in script.units:
        key = unit.unit_id
        position = f"{key} · line {unit.line} · characters [{unit.start}, {unit.start + len(unit.text)})"
        if key in script.unaccounted:
            lines.append(f"- {position} · **Unaccounted** — {plain(script.unaccounted[key])} "
                         f"Original text\n\n{source_text(unit.text)}\n")
            if key in script.unresolved:
                for proposal in script.unresolved[key].assertions:
                    lines.append(f"  - Unresolved proposal, not verified — {plain(proposal.assertion)}")
        else:
            decision = script.dispositions[key]
            lines.append(f"- {position} · {decision.disposition} — {plain(decision.reason)}")
        for citation in unit.citations:
            lines.append(f"  - User supplied [{citation.start}, {citation.end}) — <{citation.url}>")
    if not total:
        lines.append("\nNo factual claims extracted. Review the source accounting before proceeding.")
    lines.extend(["", "## Claim verification", "",
                  "Source offsets are zero-based and end-exclusive. URLs in script text are listed separately.",
                  "All evidence passages and quotations are unverified verbatim. "
                  "Search metadata establishes URL provenance only."])
    sources = {url: sid for sid, url in script.registry.urls.items()}
    for entry in script.inventory:
        key = entry.claim_id
        lines.extend(["", f"### {key}", "",
                      f"**Original wording** · {entry.unit.unit_id} · line {entry.unit.line} "
                      f"· [{entry.start}, {entry.end})", "", source_text(entry.wording), ""])
        if entry.wording != entry.unit.text:
            lines.extend(["Full source unit", "", source_text(entry.unit.text), ""])
        if entry.unit.citations:
            for citation in entry.unit.citations:
                observation = citation_observation(citation, script.runs.get(key))
                lines.append(f"User citation in source unit [{citation.start}, {citation.end}) "
                             f"— <{citation.url}> · {observation}")
        else:
            lines.append("User citation missing in source unit.")
        lines.append("")
        if key in script.failed:
            lines.extend([f"Assertion — {plain(entry.assertion)}", "",
                          f"**Incomplete** — {plain(script.failed[key])}"])
            continue
        run = script.runs[key]
        detail(lines, key, run, sources, supplied, script.registry)
    rendered = [line[4:] for line in lines if line.startswith("### ")]
    if rendered != expected:
        raise WorkflowError("Rendered claim order or coverage mismatch.")
    lines.insert(7, f"- Rendered claims including incomplete entries — {len(rendered)}/{total}")
    lines.extend(["", "## Stage attempts", ""])
    for n, attempt in enumerate(script.attempts, 1):
        retry = " · retry or follow-up" if attempt.retry else ""
        lines.append(f"- {n}. {attempt.stage} · {', '.join(attempt.ids)}{retry} "
                     f"· {attempt.searches} searches · {script.call_limit - n} calls remaining")
        if attempt.search_ids:
            lines.append("  - Search IDs — " + ", ".join(plain(i) for i in attempt.search_ids))
        for claim, sid, number, direct in script.registry.uses:
            if number == n:
                origin = "observed this attempt" if direct else "inherited"
                lines.append(f"  - {claim} · {sid} · {origin}")
        for diagnostic in attempt.diagnostics:
            lines.append(f"  - {source_text(diagnostic)}")
        for key, error in attempt.errors.items():
            lines.append(f"  - {key} — {plain(error)}")
    lines.extend(["", "## Search activity", ""])
    dropped = sum(run.dropped_candidates for run in {id(r): r for r in script.runs.values()}.values())
    if dropped:
        lines.append(f"Excluded {dropped} unsafe or unobserved evidence references.")
    for call in script.searches:
        count = "unknown" if call.urls is None else str(len(call.urls))
        lines.append(f"- {call.stage} · {plain(call.call_id)} · {plain(call.status)} · {count} sources")
    return "\n".join(lines) + "\n"
