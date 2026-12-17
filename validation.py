"""Publication invariants. Search provenance alone never establishes support."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit, unquote

from schemas import Claim, CriticResult, FactCheckResult, FinalReport, ResearchResult


class WorkflowError(Exception):
    """Safe to display. Never include raw prompts, model text or credentials."""


class CoverageError(WorkflowError):
    """A smaller batch may recover individual claims."""


@dataclass(frozen=True)
class Search:
    stage: str
    call_id: str
    status: str
    urls: tuple[str, ...] | None


def searches(stage, result):
    for response in result.raw_responses:
        for item in response.output:
            if item.type != "web_search_call" or item.action.type != "search":
                continue
            sources = getattr(item.action, "sources", None)
            urls = None if sources is None else tuple(s.url for s in sources)
            yield Search(stage, item.id, item.status, urls)


def require_search(stage, calls, *, allow_references=False):
    if not calls:
        raise WorkflowError(f"{stage} did not execute a search.")
    completed = [c for c in calls if c.status == "completed"]
    if not completed:
        raise WorkflowError(f"{stage} search failed or did not complete.")
    if allow_references:
        return
    if all(c.urls is None for c in completed):
        raise WorkflowError(f"{stage} search source telemetry unavailable.")
    if not any(c.urls for c in completed):
        raise WorkflowError(f"{stage} search returned no sources.")


CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
URL_SECRET = re.compile(
    r"(?i)(?:[?&#;](?:[^?&#;=\s]*(?:token|secret|password|signature|api[_-]?key|credential)"
    r"|key|sig|auth|authorization|passwd|pwd)=|sk-[A-Za-z0-9_-]{12,}|://[^/?#\s]*@)"
)


def validate_input(text):
    """Inspect the complete input before segmentation or any model call."""
    for raw in re.findall(r'(?i)https?://[^\s<>"\']+', text):
        decoded = unquote(unquote(raw))
        if URL_SECRET.search(decoded.replace("&amp;", "&")):
            raise WorkflowError("Remove credentials from input URLs before continuing.")


def checked_url(url):
    try:
        parts = urlsplit(url)
        valid = (not CONTROLS.search(url) and parts.scheme in {"http", "https"} and parts.hostname
                 and parts.port != 0
                 and not URL_SECRET.search(unquote(unquote(url)).replace("&amp;", "&"))
                 and parts.username is None and not re.search(r'[\s<>\\\x00-\x1f]', url))
    except ValueError:
        valid = False
    if not valid:
        raise WorkflowError("Unsafe evidence URL.")
    return url


def coverage(ids, expected):
    actual = set(ids)
    unknown = sorted(actual - expected)
    if unknown:
        safe = [k if re.fullmatch(r"[A-Za-z0-9_-]{1,24}", k) else "[redacted]"
                for k in unknown[:5]]
        raise CoverageError("Unknown claim ID — " + ", ".join(safe))
    if len(ids) != len(actual):
        raise CoverageError("Duplicate claim ID.")
    if not ids or actual != expected:
        raise CoverageError("Missing claim IDs.")


def pdf_page(url):
    parts = urlsplit(url)
    if not parts.path.casefold().endswith(".pdf"):
        return None
    match = re.fullmatch(r"(?i)page=([1-9]\d*)", parts.fragment)
    return match[1] if match else None


def source_key(url):
    parts = urlsplit(checked_url(url))
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    if parts.port and parts.port != {"http": 80, "https": 443}[parts.scheme]:
        host += f":{parts.port}"
    query = "&".join(p for p in parts.query.split("&")
                     if not re.match(r"(?i)^(utm_(source|medium|campaign|term|content)|gclid|fbclid)=", p))
    return parts._replace(netloc=host, query=query, fragment="" if pdf_page(url) else parts.fragment).geturl()


def validate_evidence(rows, calls, *, discard_candidates=False):
    observed = {url for call in calls if call.status == "completed"
                for url in call.urls or ()}
    by_key = {}
    for url in sorted(observed):
        try:
            by_key[source_key(url)] = url
        except WorkflowError:
            continue
    dropped = 0
    for row in rows:
        accepted = []
        for evidence in row.evidence:
            url = checked_url(evidence.source.url)
            if url in observed:
                accepted.append(evidence)
                continue
            match = by_key.get(source_key(url))
            if not match:
                if discard_candidates:
                    dropped += 1
                    continue
                raise WorkflowError("Citation absent from completed search records.")
            evidence.source.url = match
            accepted.append(evidence)
        row.evidence = accepted
    return dropped


def validate_research(research: ResearchResult, calls, previous: list[Claim] | None = None):
    ids = [c.claim_id for c in research.claims]
    coverage(ids, set(ids))
    if any(not re.fullmatch(r"C[1-9][0-9]*", key) for key in ids):
        raise WorkflowError("Invalid claim ID.")
    if previous:
        original = {c.claim_id: c.text for c in previous}
        if original != {c.claim_id: c.text for c in research.claims}:
            raise WorkflowError("Follow-up changed the original claim set.")
    dropped = validate_evidence(research.claims, calls, discard_candidates=True)
    return set(ids), dropped


def validate_checks(checks: FactCheckResult, ids, calls):
    coverage([f.claim_id for f in checks.findings], ids)
    validate_evidence(checks.findings, calls)
    for finding in checks.findings:
        stances = {e.stance for e in finding.evidence}
        required = {"Supported": "supports", "Contradicted": "contradicts"}
        if finding.verdict in required and required[finding.verdict] not in stances:
            raise WorkflowError("Missing evidence for definitive verdict.")
        if finding.verdict == "Misleading" and not stances:
            raise WorkflowError("Missing evidence for misleading verdict.")


def validate_review(critique: CriticResult, ids):
    coverage([r.claim_id for r in critique.reviews], ids)
    return any(r.needs_research for r in critique.reviews)


def validate_report(report: FinalReport, ids):
    coverage(report.ordered_ids, ids)
    summary = set(report.summary_ids)
    if not summary or not summary <= ids or len(summary) != len(report.summary_ids):
        raise WorkflowError("Invalid summary claim selection.")
