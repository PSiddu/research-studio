"""Contracts shared by the agents and the local publication checks."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True,
                              str_min_length=1, strict=True)


class Source(Record):
    title: str
    url: str


class Evidence(Record):
    source: Source
    stance: Literal["supports", "contradicts", "context", "qualifies"]
    passage_or_locator: str
    relevance: str
    full_scope: bool = Field(default_factory=bool)


class Claim(Record):
    claim_id: str
    text: str
    evidence: list[Evidence]


class ResearchResult(Record):
    claims: list[Claim]


Verdict = Literal["Supported", "Contradicted", "Misleading",
                  "Insufficient evidence", "Non-verifiable"]


ScopeAssessment = Literal["full", "partial", "counterexample", "qualified"]


class Finding(Record):
    claim_id: str
    verdict: Verdict
    explanation: str
    citation_status: str
    evidence: list[Evidence]
    correction: str | None
    scope_assessment: ScopeAssessment = Field(default_factory=lambda: "partial")


class FactCheckResult(Record):
    findings: list[Finding]


class Review(Record):
    claim_id: str
    assessment: str
    concerns: list[str]
    needs_research: bool
    confirmed_findings: list[str] = Field(default_factory=list)
    contextual_caveats: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    scope_assessment: ScopeAssessment = Field(default_factory=lambda: "partial")
    scope_evidence: list[Evidence] = Field(default_factory=list)


class CriticResult(Record):
    reviews: list[Review]


class FinalReport(Record):
    # Synthesis by selection and ordering avoids adding unreviewed assertions.
    summary_ids: list[str]
    ordered_ids: list[str]


class Assertion(Record):
    wording: str
    occurrence: int
    assertion: str


class UnitDisposition(Record):
    unit_id: str
    disposition: Literal["claims", "non-factual", "citation", "heading"]
    reason: str
    assertions: list[Assertion]


class Extraction(Record):
    units: list[UnitDisposition]


class Mismatch(Record):
    kind: Literal["omitted", "changed_qualifier", "changed_relation", "unrelated"]
    source_text: str
    proposed_text: str | None
    assertion_index: int | None


class FidelityDecision(Record):
    unit_id: str
    mismatches: list[Mismatch]


class FidelityResult(Record):
    decisions: list[FidelityDecision]


# Extra fields are requested only for an unambiguously parsed exclusive
# assertion. The ordinary research and selection contracts stay unchanged.
class ExclusiveEvidence(Evidence):
    basis: Literal["subject_only", "classwide_exclusion", "other_member", "outside_class",
                   "subject_lacks_predicate", "qualifies", "unknown"]
    member: str | None
    witness_phrase: str | None


class ExclusiveFinding(Finding):
    evidence: list[ExclusiveEvidence]


class ExclusiveReview(Review):
    scope_evidence: list[ExclusiveEvidence]


class ExclusiveFactCheckResult(FactCheckResult):
    findings: list[ExclusiveFinding]


class ExclusiveCriticResult(CriticResult):
    reviews: list[ExclusiveReview]


class PassageChoice(Record):
    """Selection carries references and judgments only, never a URL or passage."""
    source_id: str
    passage_id: str
    stance: Literal["supports", "contradicts", "context", "qualifies"]
    full_scope: bool
    polarity: Literal["affirms", "denies", "unclear"]
    membership: Literal["inside", "outside", "unresolved", "not_applicable"]
    qualifiers_preserved: bool
    basis: Literal["direct", "subject_only", "classwide_exclusion", "other_member",
                   "outside_class", "subject_lacks_predicate", "qualifies", "unknown"]
    member: str | None
    relevance: str


class SelectedFinding(Finding):
    evidence: list[PassageChoice]


class SelectedReview(Review):
    scope_evidence: list[PassageChoice]


class SelectedChecks(FactCheckResult):
    findings: list[SelectedFinding]


class SelectedReviews(CriticResult):
    reviews: list[SelectedReview]


class BoundEvidence(Evidence):
    search_note_context: str | None = None
    source_id: str
    passage_id: str
    basis: str
    member: str | None
    witness_phrase: str | None
    polarity: str
    membership: str
    qualifiers_preserved: bool
