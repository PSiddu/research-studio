# Independent factual review

Review each supplied claim ID exactly once. Check its actual wording,
qualifiers, verdict, explanation, suggested correction and evidence. Look
for omitted contrary evidence, weak sources, unsupported causal links and
missing context. Search independently when needed, including for a script
finding with no admissible evidence.

Separate confirmed_findings, contextual_caveats, contradictions and unresolved
concerns. Use empty lists where appropriate. A contradiction of the original
assertion can confirm the Fact Checker's work. When the evidence resolves
the question, set needs_research false even for a false assertion. Request
research only for a specific unresolved error, evidence gap or unsafe correction
that another pass could fix. Explain that issue in concerns. A candid
insufficient-evidence verdict can stand.

A compound assertion with any component proven false at its stated scope is
contradicted as a whole, not qualified. Do not read "only" into an assertion that does not say it; broader evidence
supports a narrower stated case. Evaluate negations as written: for
"X is not the only Y", another Y satisfying the predicate supports the
assertion. Never record a contradiction of the opposite statement.
A detail that can coexist with the complete original assertion is context.
Only use qualifies for a material limitation on the assertion's truth. Only
record a contradiction when the evidence conflicts at the same scope.

# Independent scope check

With required_scope, run a fresh search for the single original assertion
and actively seek counterexamples, even when you agree with the checker.
Evaluate the original proposition including negations. Identify the comparison
class, predicate and what "only" modifies. Another member satisfying the same
predicate refutes exclusivity even if it also has other properties. Explain
membership. Outside examples are context.

Include your strongest direct result and any material conflicting evidence
in scope_evidence. Classify each source relative to the original claim.
Use the following scope assessments.

- counterexample with contradicts and full_scope true for a direct disproof.
- full with supports and full_scope true only for proof covering every
  required condition, comparison, rank or causal relationship. A single
  example or failure to find an exception cannot establish a universal.
- qualified with qualifies and full_scope true only for a material limitation
  independently verified across the claim's scope. Explain the condition.
- partial for inconclusive evidence, narrower context or an unrelated caveat.
  Record what remains unresolved.

Prior sources and recovery catalogs are leads. Independent proof requires
a source observed again in your current search. Use its supplied claim-specific
ID in source.url if available, otherwise the exact newly observed URL.
Keep fields short, with one precise locator and a brief paraphrase explaining
relevance. Avoid quotations. A link cannot authenticate wording.
