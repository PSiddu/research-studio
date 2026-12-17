# Script evaluation

## What runs

`python -m evals.benchmark` calls the same `scripts.run_script` used by the
application, reads its structured inventory, stage attempts, registry,
validated findings and reviews, and scores them outside the agent workflow.
Only the script text enters that workflow. No benchmark key, evaluator
feedback or old report is part of an agent request. No new model judges are
used. Model and search execution are simulated unless explicitly authorized.

- Development uses the three-claim, five-claim, linguistics and Columbian Exchange
  scripts. The associated JSON arrays specify ordered assertions per unit,
  including deliberate falsehoods and repeated occurrences. Empty arrays
  mark units with no factual assertion.
- The separate holdout directory contains two scripts. Reserve them for final
  measurement. Keep their content and results out of diagnosis and development.
- Each `.gold.json` maps a one-based unit and assertion position to a verdict,
  a rationale and the expected relationship of each reference to the original
  assertion. These manually curated references are independent of model verdicts.
  They cover only the stated claim and evidence relationship. The development set has
  44 extraction targets and 21 independently scored verdicts. The remaining 23
  have no verdict grade. Do not substitute a guessed answer.
- `.mock.json` files contain deterministic response scenarios separate from
  the key. Observed search aliases are supplied separately from candidate
  evidence. Rows without a scripted verdict return Insufficient evidence.
  The three-claim scenario is a compact reconstruction, with paraphrased
  passages and successful batch transport. It preserves two erroneous stance
  assignments. It is not a recording of API calls, latency or model accuracy.
  The five-claim mock reconstructs evidence gaps from the incomplete
  report with successful transport. It does not replay the original SDK
  exceptions or predict a live verdict. Run the five-claim case with
  `--case five_claims --call-limit 20`. Regression tests inject malformed
  batch output and quotation markers.
- A change to a script, label array, key or mock changes the case fingerprint.
  Keep these fixed during optimization. Review any independently necessary
  dataset revision separately and rebaseline. Scoring changes require a new
  scoring version. Modes, splits, case selection, limits, model, fingerprints
  and scoring version must match for comparisons.

Live runs use separate searches and tool-free selections for each Fact Checker
finding and each scoped Critic review. Each selection records its parent search.
The five-claim script needs at least 18 calls. Use 20 to allow limited recovery.
Set `OPENAI_SELECTION_MODEL` to vary the selector independently. Results are
compared only within the same protocol and model combination. Legacy mock
responses replay a combined call and do not exercise live selection.

## Reading a result

Use the aggregate and per-case counts, rates, risk names, attempts, failed
claim IDs, missing units and claim records. A label such as U4.2 is the second
expected assertion from unit four. A generated claim ID can move after an
extraction failure. Compare by label and hashed normalized URL with a separate
PDF page locator. The JSON omits raw model text and source passages.

| Measure | Interpretation |
| --- | --- |
| Recall and precision | Unit and assertion matching ignores case and whitespace only. Each occurrence matches once. |
| Processing | Expected assertions reaching a final reviewed finding, including insufficient evidence. Missing or unprocessed claims remain in the denominator. |
| Verdict accuracy | Correct verdicts over all labeled assertions and separately over matched labeled assertions. An unprocessed labeled claim earns no credit. |
| Polarity | Correctly attributed stance for known claim and source pairs. A missing replay source fails. An alternate live source remains ungraded. Inspect unmatched and ungraded counts. |
| Grounding | Published evidence traceable to an admitted source for that claim and a valid stage history. A definitive scoped verdict also needs independent full-scope Critic evidence. |
| Incompleteness | Compare unprocessed expected labels with incomplete extracted assertions, failed claims, unaccounted units and incomplete cases. |
| Cost | Application calls, recorded searches, completed searches, retries including follow-ups, elapsed seconds and known SDK token totals. Partial or unavailable usage is explicit. Failed SDK calls may lack search telemetry. |

Unverified passages and likely quotation fields are recorded separately.
Quotation marks are only a heuristic. A source URL or page locator does not
authenticate text, and a clean mock result does not prove live accuracy.
A recovered ModelBehaviorError remains a failure signal. Inspect per-label
failure changes alongside aggregate rate changes. When a known source drops
out of live grading, treat the change as lost grading coverage. A failed
polarity check needs an explicit passing grade to count as recovered.
Holdout console output is aggregate only. Detailed JSON stays local under
the ignored results directory.

## Starting backlog from the latest three-claim report

The saved complete report processed 3/3 assertions in eight application calls
with five recorded search actions and three retries. The earlier incomplete
report is a separate run. Neither report contains complete token accounting.

1. Both verifier stages labeled evidence of a shared linguistic base as
   supporting the original claim of complete unrelatedness. Reconciliation
   could not establish a refutation. The [National Council for Promotion of
   Urdu Language](https://www.urducouncil.nic.in/node/206) provides the reference
   for the opposing relationship. Check stance against the assertion before
   considering any proposed correction. A conflict alone cannot justify
   flipping a verdict.
2. The exclusive province claim has an in-class counterexample under
   [section 45.1(1)(c)](https://laws-lois.justice.gc.ca/eng/acts/O-3.01/section-45.1.html).
   A passage on territories from a wider survey is context only. The report
   got the verdict right while giving that passage the wrong stance. Grade
   the passage individually and preserve the page locator.
3. The failed batch trace ends inside a URL with a repeated character sequence
   and incomplete JSON. The SDK raised ModelBehaviorError. Individual retries
   recovered the three claims. The cause of the generation loop is unknown.
   Do not infer from a recovered run that batched output is now reliable.
4. Five evidence rows contain apparent quotations in the report. The search
   metadata establishes observed links. It provides no authenticated page
   bodies for verbatim comparison. Prefer precise locators and paraphrases.
   Keep the unverified status until source content can independently prove a match.

## Paid mode

The standalone runner requires `--live`, a positive `--live-cases` and an
explicit `--call-limit` between 1 and 96 shared across the selected cases.
These flags do not confer permission. The autonomous skill additionally uses
`evals.loop` to reserve one case and its full call allowance before each paid
attempt, even on failure. Do not run legacy paid commands within the loop.
Stay offline without an explicit enforceable budget. A live run may cite
different sources, which require independent grading before any conclusion
about their semantic correctness.
