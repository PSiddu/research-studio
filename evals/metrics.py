"""Score final script results outside the agent workflow. No model-based judging."""

from collections import Counter, defaultdict, deque
import hashlib
import re

from script_stages import scope_for
from validation import WorkflowError, pdf_page, source_key


SCORING_VERSION = 4
RATIOS = {
    "claim_recall": ("matched", "expected"),
    "claim_precision": ("matched", "extracted"),
    "processing": ("processed", "expected"),
    "verdict_accuracy_matched": ("correct", "matched_gold"),
    "verdict_accuracy_all": ("correct", "gold"),
    "source_polarity": ("correct_sources", "gold_sources"),
    "citation_grounding": ("grounded", "evidence"),
    "definitive_evidence": ("with_evidence", "definitive"),
}
GATES = ("missing", "extra", "unprocessed", "wrong_verdicts", "missed_sources",
         "ungrounded", "missing_evidence", "model_behavior_errors", "unaccounted_units",
         "incomplete_cases", "incomplete_extracted")
STANCE = {"Supported": "supports", "Contradicted": "contradicts", "Misleading": "qualifies"}


def rates(counts):
    return {name: counts.get(n, 0) / counts[d] if counts.get(d) else None
            for name, (n, d) in RATIOS.items()}


def normalize(value):
    """Only case and whitespace are ignored. Punctuation and unit identity matter."""
    return " ".join(value.split()).casefold()


def proof(script, entry):
    """Bind completed searches to their original attempt, even with reused call IDs."""
    claim = entry.claim_id
    scoped = bool(scope_for(entry.assertion))
    usable, current, reviewed = {}, {}, set()
    offset = 0
    for n, attempt in enumerate(script.attempts, 1):
        calls = script.searches[offset:offset + attempt.searches]
        offset += attempt.searches
        if claim not in attempt.ids or attempt.stage not in ("Fact Checker", "Critic"):
            continue
        required = attempt.stage == "Fact Checker" or scoped
        searched = (tuple(c.call_id for c in calls) == attempt.search_ids
                    and any(c.status == "completed" and c.stage == attempt.stage for c in calls))
        if claim in attempt.errors:
            continue
        current[attempt.stage] = n
        if required and not searched:
            continue
        if scoped and attempt.stage == "Critic" and attempt.ids != (claim,):
            continue
        if required and getattr(script, "two_phase", False):
            if attempt.ids != (claim,):
                continue
            if getattr(attempt, "empty_catalog", False):
                if not any(p.attempt == n for p in script.registry.passages.values()):
                    reviewed.add(n)
                # An empty catalog has no passage that could ground a citation.
                continue
            # One search, then its selection and at most one formatting retry.
            selectors = [a for a in script.attempts[n:n + 2]
                         if a.parent_search == n and a.stage == attempt.stage + " selection"
                         and a.ids == (claim,) and not a.searches and not a.errors]
            if not selectors:
                continue
        usable[n] = attempt.stage
        reviewed.add(n)
    complete = (all(current.get(stage) in reviewed for stage in ("Fact Checker", "Critic"))
                and current["Fact Checker"] < current["Critic"])
    return usable, current.get("Critic"), complete, scoped


def quoted(text):
    return bool(text and re.search(r'["“”«»]|(?<!\w)[‘\x27].+?[’\x27](?!\w)', text))


def source_record(script, claim, item, expected, provenance):
    try:
        key = source_key(item.source.url)
    except WorkflowError:
        key = None
    registry = script.registry
    sid = registry.ids.get(key)
    usable, critic, complete, _ = provenance
    observed = {r.attempt for r in registry.seen.get(sid, ())
                if claim in r.claims and usable.get(r.attempt) == r.stage
                and source_key(r.original_url) == key}
    grounded = independent = False
    page = None
    for use, signature, locator in registry.admissions:
        k, source, n, direct = use
        if (k != claim or source != sid or signature != item.model_dump_json()
                or use not in registry.uses or n not in usable):
            continue
        page = locator
        valid = n in observed if direct else any(prior < n for prior in observed)
        grounded |= complete and valid
        independent |= complete and direct and valid and n == critic
    # Keep source identity comparable without persisting raw model URLs or passages.
    return {"source_id": sid, "url_hash": fingerprint(key) if key else None,
            "stance": item.stance, "expected_stance": expected.get((key, page), expected.get((key, None))),
            "page": page, "independent_critic": independent, "full_scope": item.full_scope,
            "grounded": grounded, "verbatim_verified": False,
            "quotation": quoted(item.passage_or_locator) or quoted(item.relevance)}


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def score(case, script, *, live=False):
    """Missing cases keep all expected denominators. Match repeated occurrences once."""
    entries = script.inventory if script else []
    pool = defaultdict(deque)
    for entry in entries:
        pool[entry.unit.unit_id, normalize(entry.assertion)].append(entry)
    records = []

    def record(unit, entry, gold, status, label_id):
        key = entry.claim_id if entry else None
        run = script.runs.get(key) if entry else None
        finding = next((f for f in run.checks.findings if f.claim_id == key), None) if run else None
        expected = {(source_key(url), pdf_page(url)): stance for url, stance in gold["sources"].items()} if gold else {}
        verdict = finding.verdict if finding else None
        provenance = proof(script, entry) if finding else None
        processed = bool(finding and provenance[2] and
                         any(review.claim_id == key for review in run.critique.reviews))
        sources = [source_record(script, key, e, expected, provenance) for e in finding.evidence] if finding else []
        graded = []
        for (url, page), stance in expected.items():
            seen = [r for r in sources if r["url_hash"] == fingerprint(url)
                    and (page is None or r["page"] == page)]
            if live and not seen:
                # Independent research may use different sources. Unmatched
                # reference URLs cannot grade those sources by association.
                graded.append({"url_hash": fingerprint(url), "page": page, "expected": stance, "correct": None})
                continue
            # A duplicate with the opposite polarity must not mask a mismatch.
            ok = bool(seen) and all(r["grounded"] and r["stance"] == stance for r in seen)
            graded.append({"url_hash": fingerprint(url), "page": page, "expected": stance, "correct": ok})
        explanatory = []
        if finding:
            explanatory = [finding.explanation, finding.correction, finding.citation_status]
            for review in run.critique.reviews:
                explanatory.extend([review.assessment, *review.confirmed_findings, *review.concerns,
                                    *review.contradictions, *review.contextual_caveats])
        quote_fields = sum(map(quoted, explanatory))
        supported = None
        if verdict in STANCE:
            supported = any(r["grounded"] and r["stance"] == STANCE[verdict]
                            and (not provenance[3] or (r["independent_critic"] and r["full_scope"]))
                            for r in sources)
        records.append({"label_id": label_id, "unit": unit, "explanatory_quotes": quote_fields,
                        "has_required_evidence": supported, "claim": key, "match": status, "processed": processed,
                        "verdict": verdict, "expected_verdict": gold["verdict"] if gold else None,
                        "evidence": sources, "source_checks": graded})

    for unit, labels in case.labels.items():
        for index, label in enumerate(labels, 1):
            matches = pool[unit, normalize(label)]
            entry = matches.popleft() if matches else None
            record(unit, entry, case.gold.get((unit, label)), "matched" if entry else "missing", f"{unit}.{index}")
    for entries_left in pool.values():
        for entry in entries_left:
            record(entry.unit.unit_id, entry, None, "extra", f"extra.{entry.claim_id}")
    counts = tally(records)
    counts.update(incomplete_cases=int(not script or not script.complete or counts["incomplete_extracted"] > 0),
                  unaccounted_units=len(script.unaccounted) if script else len(case.labels),
                  model_behavior_errors=sum(
                      any("ModelBehaviorError" in msg for msg in a.errors.values())
                      for a in script.attempts) if script else 0)
    risks = [gate for gate in GATES if counts[gate]]
    return {"counts": dict(counts), "rates": rates(counts), "records": records, "risks": risks}


def tally(records):
    """Derive denominators from records both on creation and on baseline read."""
    labels = [r for r in records if r["match"] != "extra"]
    extracted = [r for r in records if r["match"] != "missing"]
    gold = [r for r in labels if r["expected_verdict"] is not None]
    evidence = [e for r in records for e in r["evidence"]]
    checks = [s for r in records for s in r["source_checks"]]
    counts = Counter(
        expected=len(labels), extracted=len(extracted), matched=sum(r["match"] == "matched" for r in labels),
        processed=sum(r["processed"] for r in labels),
        incomplete_extracted=sum(not r["processed"] for r in extracted),
        gold=len(gold), matched_gold=sum(r["match"] == "matched" for r in gold),
        correct=sum(r["processed"] and r["verdict"] == r["expected_verdict"] for r in gold),
        ungraded_claims=len(records)-len(gold),
        expected_sources=len(checks), gold_sources=sum(s["correct"] is not None for s in checks),
        correct_sources=sum(s["correct"] is True for s in checks),
        unmatched_gold_sources=sum(s["correct"] is None for s in checks),
        evidence=len(evidence), grounded=sum(e["grounded"] for e in evidence),
        ungraded_sources=sum(e["expected_stance"] is None for e in evidence),
        unverified_passages=len(evidence),
        unverified_quotes=sum(e["quotation"] for e in evidence) + sum(r["explanatory_quotes"] for r in records),
        definitive=sum(r["verdict"] in STANCE for r in records),
        with_evidence=sum(r["has_required_evidence"] is True for r in records))
    counts.update(missing=counts["expected"] - counts["matched"],
                  extra=counts["extracted"] - counts["matched"],
                  unprocessed=counts["expected"] - counts["processed"],
                  wrong_verdicts=counts["gold"] - counts["correct"],
                  missed_sources=counts["gold_sources"] - counts["correct_sources"],
                  ungrounded=counts["evidence"] - counts["grounded"],
                  missing_evidence=counts["definitive"] - counts["with_evidence"])
    return counts
