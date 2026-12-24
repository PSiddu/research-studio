# Evaluation results

[Evaluation guide](../evals/README.md) describes fixtures, gold labels and scoring. [Benchmark runner](../evals/benchmark.py) tracks coverage, verdict accuracy, source provenance, polarity where independently graded, tool actions, timing and token usage. Gold answers stay in the scorer. Current holdout names are `satellites` and `orbits`. Their expected results belong to final verification.

## Saved outcomes

| Evaluation artifact | Coverage | Correct verdicts | Grounded rows | Calls / searches | Qualification |
| --- | ---: | ---: | ---: | ---: | --- |
| [Latest historical live, 20:30 UTC](../.evals/benchmark-20261215T203008433383Z-19766dda.json) | 5/5 | 4/5 | 12/12 | 18 / 8 | Quebec insufficient. Ran with the subsequently removed prose fallback. Zero gradeable source matches. 95,803 reported tokens, ~58 s. |
| [Prior live, 20:28 UTC](../.evals/benchmark-20261215T202808240734Z-60b89720.json) | 5/5 | 4/5 | 16/16 | 18 / 8 | Both Quebec searches failed to supply linked premises. Zero gradeable source matches. 94,297 reported tokens, ~62 s. |
| [Offline development baseline](../.evals/benchmark-20261215T204042579027Z-6c0d48a3.json) | 44/44 | 17/21 graded | 21/21 | 76 / 62 simulated | Legacy mocked protocol. Four wrong verdicts, nine missed or incorrect source grades. Zero incomplete claims. |

[Latest complete saved CLI report](../research_report.md) is a separate three-claim run with 3/3 reviewed. The [incomplete CLI report](../research_report.incomplete.md) is the original five-claim failure with 4/5 reviewed and two Critic errors for the Moon claim. Both predate the new passage work.

## Failure history and evidence limits

The strongest historical confirmation is at the handoff. Live console notes included ordinary cited prose about New Brunswick and specific languages. The strict premise parser required exact pipe-delimited lines. No premise survived in the Critic stage on the latest live run, and reconciliation kept Quebec insufficient. Some earlier runs returned the wrong Supported verdict, and one historical run got 5/5 but still failed the model-error gate. The failure is not reproducibly resolved. No full raw historical Responses API tape or portable annotation trace was found. Status codes and prior console notes cannot reconstruct exact response spans.

## Phase 1 offline verification

| Check | Result |
| --- | --- |
| `RUN_LIVE=0 .venv/bin/python -m unittest discover` | 123 tests ran, with one paid smoke test skipped. Synthetic production-path tests cover valid annotation and literal citations, ambiguous binding, incomplete predicates, same-member aliases, and recorder/replay failure handling. |
| [Pinned development baseline](../.evals/benchmark-20261216T013007204218Z-e2e735e7.json) and [final development comparison](../.evals/benchmark-20261216T013450598532Z-babf3b1a.json) | Exact per-case parity, including 44/44 processed, 17/21 graded verdicts, 16/25 graded source checks, 21/21 grounded evidence rows, and zero incomplete claims. Both exited 1 for the same four incorrect verdicts and nine missed source grades. Each recorded 76 simulated calls, 62 searches and 26 retries. Token usage was unavailable. |
| [Final offline holdout](../.evals/benchmark-20261216T013503425863Z-9b7bd2f7.json) | Exit 0. Four of four assertions, verdicts, graded sources and observed evidence rows passed. Six simulated calls, four searches, zero retries, and zero incomplete claims. |

Independent review reproduced the corrected production behavior with separate positive and negative controls, ran the full suite and confirmed the pinned development comparison. The directed regressions exercise the search-and-selection production code with synthetic SDK responses. The development and holdout benchmarks use the earlier simulated protocol. The recorded passage and its citation association can be reproduced offline. This provides neither authenticated source text nor a live accuracy measurement. A schema-valid modification to an unsigned local tape can still change the replayed output.

[Replay](../evals/replay.py) captures an allowlisted projection of SDK output for public fixtures, with request fingerprints and secret checks. The annotation round trip preserves note offsets, exact passages and admitted locators. Tests reject final-row fingerprint mismatches, malformed or missing responses and percent-encoded credential URL parameters. Recorded SDK errors preserve the error type, which can lose the original structured-output diagnostic subtype. The complete historical live response is unavailable for exact replay.

The historical $1 pass reserved $0.478206 over two live runs. Actual invoice cost was unavailable. The Phase 1 checks consumed zero paid API calls.

## Controlled comparison plan

Run the development fixture `five_claims` once per arm, with at most 20 application invocations per arm including retries. Use `gpt-4.1-mini` with reasoning unset, and `gpt-6.2-sol` with medium reasoning. Set the research and selection models explicitly for each arm. Keep processing, prompts, scoring, fixture digest, request limits and search setup identical. Compare claim coverage, verdicts, missing or incomplete items, observed grounding, source polarity and manually verified evidence meaning. Preserve unknown grades and track agent invocations, retry use, searches, token usage, latency and reserved cost. Treat differences as results for this single case. The comparison permits no additional runs outside the two arms. OpenAI lists January 14, 2027 as the GPT-4.1 mini shutdown date. [Deprecation schedule](https://developers.openai.com/api/docs/deprecations)

The reviewed application and prompts have combined SHA-256 `d11695dccce9cf284b3cd7a7a60189a0589f1b3ede78e2b06ccd1f09f689fa09`, computed from every root Python file, `prompts/*.md` and `requirements.txt`, in sorted path order. For each entry the hash input is its UTF-8 relative path, a NUL byte and the binary SHA-256 of the file. The benchmark records the fixture digest and scoring version separately.

Standard input and output prices per million tokens are $0.40 and $1.60 for GPT-4.1 mini, and $2 and $10 for short-context GPT-6.2 Sol. Non-preview web search adds $0.01 per call. Search content on GPT-4.1 mini adds a fixed 8,000 billed input tokens. Sol bills search content at model input rates. At the current request-size and output limits, the guard reserves up to $0.0308 for a mini search request and $0.102 for a Sol search request. The Sol value excludes the search input tokens. Allowing for up to the documented 128K search context would add about $0.263 per Sol search when rounded up to 131,072 tokens as a conservative planning allowance under Standard short-context pricing. Verify the applicable billing bound in the guard before execution. Proposed ceilings are $1 for mini and $5 for Sol, with a cumulative $6 ceiling. Caps can end an arm early. [GPT-4.1 mini pricing](https://developers.openai.com/api/docs/models/gpt-4.1-mini) · [GPT-6.2 Sol pricing](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [Tool pricing](https://developers.openai.com/api/docs/pricing) · [Web search limits](https://developers.openai.com/api/docs/guides/tools-web-search)

An offline rehearsal replaced the API client and benchmark and exercised the actual guard for both arms. It enforced endpoint, model, request bytes, output ceiling, continuation exclusion, one-search limit and cumulative local reservations. The guard accepted an injected priority tier and mismatched reasoning effort. It needs to enforce the intended settings and reserve for billed Sol search content before its dollar cap can be trusted. The invocation has no live grant mechanism after initialization, and the skill requires the live operation to go through `evals.loop live`.

The user approved one `five_claims` case run per arm, up to 20 application invocations per arm including retries, and the $1 mini, $5 Sol and $6 total ceilings conditional on enforceable controls. The original invocation `e7d1b199b9a0462eafb4f24f0b76c52e` remains exhausted for implementation with zero live allocation and zero live tickets. The user separately authorized the guard and reservation work under invocation `89979c108a8049c397bef7e8601218a6`.

### Guard and reservation implementation

The guarded `evals.loop live` route reads an exclusive comparison grant and consumes a separate, nonrefundable arm ticket before a benchmark can start. The Agents SDK uses an explicitly constructed HTTP Responses provider. Each request reserves cost before dispatch. The guard checks the exact model and reasoning, Standard processing, stateless text, one hosted web search per response and a 2,000-output-token ceiling. Sol requests use explicit cache mode with no breakpoints, which disables cache writes. Search reservations include 8,000 hosted input tokens for mini or 131,072 for Sol. The guard adds an 8,192-token framing allowance to the request bytes. At the request-size ceiling, per-request reservations are $0.020877 without search and $0.034077 with search for mini, and $0.108384 and $0.380529 for Sol. The caps limit conservative reservations, and final invoices remain separate. [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create) · [Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)

The offline suite ran 127 tests with one paid skip. The SDK mock transport verified that both search and structured selection reach transport only after a reservation. The [development comparison](../.evals/benchmark-20261216T014349885916Z-6d1548c1.json) matched its pinned baseline per case with the same exit 1 and no metric, usage-count or source-grade deltas. The [final simulated holdout](../.evals/benchmark-20261216T014353937952Z-fbd4a673.json) passed at 4/4 with no deltas.

### Live comparison results

| Model and report | Extracted | Completed | Correct of 5 | Observed grounding | Calls / retries | Total tokens | Time | Reserved USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [GPT-4.1 mini](../.evals/benchmark-20261216T014534089618Z-1e83f0f0.json) | 5/5 | 3/5 | 2/5 | 2/2 | 20 / 4 | 94,769 | 45.8 s | $0.292423 |
| [GPT-6.2 Sol, medium](../.evals/benchmark-20261216T014707099098Z-4bf79900.json) | 5/5 | 2/5 | 0/5 | 3/3 | 20 / 5 | 100,032 | 84.5 s | $3.336801 |

Both arms exited 1 and used all 20 application calls. Each sent 20 individually reserved HTTP requests and recorded nine completed search actions. Sol recorded three additional unfinished search actions and used 911 reasoning output tokens. Mini returned correct Supported verdicts for the English and Norman Conquest assertions, left the Hindi–Urdu assertion insufficient, and left Quebec and the Moon incomplete. Sol completed the English and Norman Conquest assertions with insufficient evidence and left the other three incomplete. Both arms reported missing source-linked passages repeatedly. The artifacts preserve diagnostics and omit raw search notes, so they cannot establish which link formats caused the misses. Sol additionally retried one extraction fidelity review.

Mini had one correct gradable reference-source check and six reference sources absent. Sol had no gradable reference-source matches. All five evidence rows across the arms had observed provenance, and their semantic relevance and wording remain unverified. No follow-up paid attempts were run. The upper-bound reservation was $3.629224 within the $6 approval. Invoice cost is unknown. The pilot favors mini on this fixture under the fixed call ceiling. It supplies one run per model and no evidence of a general accuracy advantage.

## P0 evidence handoff replay

The pinned SDK joins text parts from the final message without separators. In the offline reproducer, the citation marker was its own part. The earlier binder rejected its offsets because the marker part did not equal the full notes. Both required searches completed, zero passages bound, and the replay verdict was Insufficient evidence. The repaired path translated both local offsets, bound two passages from the appropriate Fact Checker and Critic searches, preserved the Critic PDF page locator, and produced Contradicted on the same five simulated application calls. Controls kept prior-message citations from binding and rejected final text mismatches and out-of-part spans. Existing controls for conflicting sources, unsafe literal citation labels, and altered scope still pass. This reproducer is synthetic and the archived live pilot lacks the raw response needed to attribute its failures to this defect.

The targeted suite ran 32 tests. The full offline suite ran 128 tests with one paid skip. The [pinned baseline](../.evals/benchmark-20261216T015806319882Z-20dd4e7f.json) and [P0 development comparison](../.evals/benchmark-20261216T015956811132Z-65357cd5.json) had no per-case changes. Both exited 1 with 44/44 assertions processed, 17/21 correct verdicts, 16/25 correct source grades, 21/21 grounded evidence rows, and zero incomplete claims. The [final simulated holdout](../.evals/benchmark-20261216T015956810794Z-c9acb96d.json) passed at 4/4. No paid requests were sent.

## P1 review scheduling and empty catalogs

The synthetic two-phase reproducer used 20 calls to review 4/5 claims after an earlier batch ran its follow-up. The fixed schedule reviewed 5/5 in 19 calls with the same cap and selectable passages. At 23 calls it performed the requested follow-up after the fifth initial review. An invalid first selection yielded an incomplete claim when no retry fit while preserving the later claim's required review. Completed empty searches produced Insufficient evidence without selector calls. A failed required Critic search produced Incomplete. Independent review verified a mixed empty-checker and directly sourced Critic counterexample in four simulated calls with the PDF locator preserved.

The [pinned baseline](../.evals/benchmark-20261216T020353684479Z-974061a4.json) and [final development comparison](../.evals/benchmark-20261216T073758938852Z-8391d234.json) had exact per-case parity and both exited 1 for known simulated failures. Both recorded 44/44 processed, 17/21 correct verdicts, 16/25 source grades, 21/21 grounded evidence rows, zero incomplete claims, 76 calls, 62 completed searches and 26 retries. The [simulated holdout](../.evals/benchmark-20261216T073844353604Z-9557af72.json) passed at 4/4. The P1 full suite ran 132 tests with one paid skip. These simulated checks establish processing and evidence handling for the supplied responses.

The independent reviewer specified three new synthetic expectations before running the two-phase workflow. It returned Supported for corroborated archive exclusivity, Contradicted for a distinct station satisfying a negated predicate with the time qualifier intact, and Insufficient evidence for a limited weekday observation that could not establish a universal claim. All three were reviewed in 12 application calls with six completed mock searches and a conditional fidelity audit. The directly sourced counterexample preserved its independent PDF page. The simulation tested the workflow and binding with controlled responses. Live unseen-claim accuracy remains open.

The [guarded live attempt](../.evals/benchmark-20261216T073844414999Z-f0347c1e.json) stopped in extraction after two request attempts. The sandbox could not resolve the API hostname. An approved unauthenticated connectivity check returned HTTP 401 outside the sandbox. Automatic approval review rejected the subsequent paid retry because it required explicit approval for that external dispatch. The mini arm ticket remains consumed with $0.016977 reserved and no returned usage. Its actual invoice cost is unavailable. No Sol attempt was dispatched. The temporary retry implementation was removed after review found its evidence did not establish the connection failure for the specific arm. Live accuracy and the Quebec counterexample remain unverified.

### Authorized fresh live run

The [fresh GPT-4.1 mini result](../.evals/benchmark-20261216T074523861844Z-97b461cf.json) extracted 5/5 and completed all first-pass reviews before either follow-up. The final report counted 4/5 processed, 0/5 correct, and 1/2 evidence rows grounded. The archived mini run on the same fixture and limits had 3/5 processed, 2/5 correct, and 2/2 grounded. Calls fell from 20 to 14, completed searches rose from 9 to 12, and retries remained at 4. Quebec was Insufficient evidence with empty catalogs in both required phases. New Brunswick is a counterexample under section 16(2) of the Canadian Charter. The application bound no passage establishing it in this run. [Constitution Acts](https://laws-lois.justice.gc.ca/eng/Const/FullText.html)

Ten phased searches completed with empty catalogs. The guarded report keeps attempt diagnostics and source hashes, so the exact handoff reason is unknown. Both Norman Conquest follow-up stages completed, but the Critic still requested research. The application treated that result as incomplete. A separate synthetic reproduction confirmed that an ordinary Critic could inherit an empty search's observed URL and later retain the ungrounded row alongside evidence from its own follow-up search. The live artifact lacks admission details needed to confirm that origin for its ungrounded row.

The offline follow-through keeps a completed inconclusive follow-up as Insufficient evidence and prevents the ordinary Critic from inheriting an empty catalog's URL. It can still supply evidence from its own verified search. Both assertions failed before the change and passed after. The final suite ran 134 tests with one paid skip, the [development comparison](../.evals/benchmark-20261216T074641108443Z-0a018bd4.json) retained exact per-case parity, and the [simulated holdout](../.evals/benchmark-20261216T074710486647Z-a5993116.json) passed at 4/4. This implementation has no live result yet.

The fresh run reported 111,072 tokens and reserved $0.282386 for its 14 requests. Together with the DNS failure, the arm reserved $0.299363 of the $3.00 task ceiling. The invoice is unavailable. The authorized fresh-run ticket was consumed, and the approved artifact digest and both attempts' reservations are recorded under the existing invocation. The Sol arm was unused.

### Search handoff diagnostics

The [instrumented baseline](../.evals/benchmark-20261216T075652766436Z-9666a627.json) extracted and reviewed 5/5 in 11 calls, with 0/5 correct. All eight phased searches returned source rows, a completed message, and 23 valid citation annotations wrapping observed literal URLs. All 23 anchors reached the non-generic link label rejection. None reached structured selection. The [hostname experiment](../.evals/benchmark-20261216T075842375580Z-f6127d1e.json) again reviewed 5/5 with 0/5 correct. It classified 19 labels as matching source hostnames, but their annotations did not exactly equal the isolated Markdown link. One other label remained non-generic, and one anchor had trailing text. Both runs were real GPT-4.1 mini responses. Structural diagnostics retain only fixed-name integer counters, without prose, URLs, annotation titles, or credentials.

The benchmark uses the standing $3.00 ledger on the same invocation. The prior $0.299363 and both diagnostic runs bring reservations to $0.731931 before the URL-span experiment. Pending cumulative and per-run limits are enforced before each request. The legacy development simulation uses combined-verifier doubles, so it cannot exercise these SDK citation layouts. Typed Responses fixtures now exercise safe provider hostname labels, URL-only annotation coverage, enclosing punctuation, unrelated labels, hostname-like qualifiers, and Unicode lookalikes.

The [URL-span experiment](../.evals/benchmark-20261216T080037685925Z-37f8b851.json) accepted native coverage of the observed URL in place of an exact match to the whole rendered Markdown link. It bound 18 passages across seven of eight phased searches and reached 5/5 reviewed and 3/5 correct in 17 calls. All 18 admitted evidence rows had observed provenance, and wording remained unverified. Quebec reached both selections, which kept its two evidence items as context under the exclusivity guard. The Moon's Critic returned two citations on one line, and both failed the boundary check. This experimental run included a parenthetical sentence boundary rule that was removed after offline review. Cumulative reserved cost reached $0.989932.

The [strict boundary experiment](../.evals/benchmark-20261216T080327624425Z-bd6ed32e.json) reviewed 5/5 and returned 4/5 correct in 18 calls, with 16/16 grounded evidence rows. The Moon's independent review supplied admissible evidence. Both Quebec selections returned a full-scope, affirmative other-member proposal, and the notes ended with the complete group, relation and predicate. Neither note began with the selected member followed by the required verb. Both rows remained contextual and both pointed to PDF page 24. The run preceded a normalization-order fix that now applies uncertainty checks before and after stripping presentation syntax. It brought total reservations to $1.256640.

Independent fixture review confirmed all five expected verdicts against external sources. Quebec's claim is contradicted by section 16(2) of the Charter. PDF page 24 is a map of official language status. Page 9 contains both territorial context and a direct statement about New Brunswick. The source grade keyed to page 9 represents the contextual excerpt, so page-only scoring cannot classify every statement on that page. The live scorer leaves the page-24 rows ungraded. The source key has no effect on the incorrect Quebec verdict. The fixture, replay and thresholds were preserved. [Justice Canada on section 16](https://justice.canada.ca/eng/csj-sjc/rfc-dlc/ccrf-ccdl/check/art16.html) · [Library of Parliament PDF, page 9](https://publications.gc.ca/collections/collection_2025/bdp-lop/ym32-10/YM32-10-2011-66-2025-eng.pdf#page=9)

The [primary-witness experiment](../.evals/benchmark-20261216T080641326627Z-4b32cdc6.json) reviewed 5/5 and returned 3/5 correct in 18 calls, with 24/24 grounded rows. The checker grouped all four English citations on one line, so none bound. The six Quebec checker choices fit their chosen member's complete literal sentence, but none was marked `full_scope`. The Critic supplied a complete literal sentence and marked it in-class, affirmative and full-scope, but used a different basis from `other_member`. The next search explicitly requests a different member and supplies the selector a candidate cue derived solely by matching bound note text. Guard checks still apply. The cumulative reservation reached $1.522882 before that run.

The [distinct-member experiment](../.evals/benchmark-20261216T081059448025Z-c9a3cf25.json) reviewed 5/5 and returned 4/5 correct in 19 calls with 23/23 grounded rows. Both Quebec roles admitted a decisive counterexample. The independent Critic's evidence identity matched the Library of Parliament's PDF page 24, which identifies English and French as New Brunswick's official languages. English alone remained Insufficient evidence after the report retained both supporting and qualifying rows. The exact notes were not retained. The follow-up to test treats compatible detail as context while preserving the verifier's existing requirement to respect material qualifications. Cumulative reservations reached $1.800768. [Library of Parliament PDF, page 24](https://publications.gc.ca/collections/collection_2025/bdp-lop/ym32-10/YM32-10-2011-66-2025-eng.pdf#page=24)

The [context-versus-qualification experiment](../.evals/benchmark-20261216T081321948033Z-007072b1.json) reviewed 5/5 and returned 3/5 correct in 19 calls, with 28/28 grounded rows. English still retained a qualification. Both Quebec notes began with the selected distinct member and ended with the expected predicate. Neither preserved the entire comparison class and relative phrase as written, and the strict guard retained context only. The next run supplies the actual assertion-derived sentence template and asks general searches to omit immaterial background. Cumulative reservations reached $2.080512 before that run.

### Live acceptance

The [final development live run](../.evals/benchmark-20261216T081557418890Z-c29b51a1.json) passed at 5/5 reviewed, 5/5 correct, and 21/21 grounded evidence rows in 19 calls and eight completed searches. One call was recorded as a retry. Quebec's checker admitted a reference source at the expected polarity. The Critic independently admitted a distinct full-scope counterexample at the Library of Parliament map's PDF page 24. The other observed source rows had unknown reference grades. Four development evidence fields and two holdout evidence fields were flagged as quotation-like, with wording unverified. [Library of Parliament PDF, page 24](https://publications.gc.ca/collections/collection_2025/bdp-lop/ym32-10/YM32-10-2011-66-2025-eng.pdf#page=24)

The two live unseen cases passed on the frozen application, each with 2/2 reviewed and 2/2 correct in six calls. Combined citation grounding was 10/10, with four completed searches and zero retries. Reference-source polarity was ungraded for these alternative sources. Reserve future accuracy claims to the tested cases and settings. The application and prompt SHA-256 was `c68e3a6a26fe62d9cb447e29d89389afc26d8b77983aa1406d0eaef165f55a5f`. [First holdout](../.evals/benchmark-20261216T165903144059Z-905c1f15.json) · [Second holdout](../.evals/benchmark-20261216T165940485140Z-fb8071c4.json)

Independent final review found no blockers and reran 48 focused tests and the full suite of 138 with one paid skip. The [last development simulation](../.evals/benchmark-20261216T165906019429Z-d52297eb.json) reproduced its historical failures at exact parity. The [offline holdout](../.evals/benchmark-20261216T165906013440Z-42e971f3.json) passed 4/4. The independent three-claim synthetic probe above supplies the separate Insufficient evidence control.

The final live development run reserved $0.280360 and the two holdouts reserved $0.182404 combined. Total reservations across the task were $2.543276 of $3.00. Actual billed cost is unavailable.

## Live short-script follow-up

The first [rotation trial](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-short-rotation.md) accounted for 4/4 units and reviewed 2/2 claims in seven calls. It excluded the imagined hook and opinion and correctly contradicted the Mercury claim. Venus remained Insufficient evidence because its normalized assertion still began “That happens.” The [reference repair run](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-rotation-repaired.md) resolved the antecedent, but selected unrelated rotation background; a [focused retest](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-rotation-focus.md) still failed to admit a full comparison.

The [final trial](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-rotation-pressure.md) accounted for 4/4 units, reviewed 2/2, and achieved 1/2 correct verdicts in 12 calls. It correctly contradicted the universal water-boiling claim. Venus's checker catalog was empty, and independent review admitted directly relevant support, but the scoped verdict requires checker support as well. These were live model results. The run also spent two calls repairing a punctuation-only fidelity objection. No relaxed acceptance rule was applied.

The guarded input-only trial route checks the authorized file digest and uses the existing cumulative reservation lock. No reference answers were sent to the application. The four runs reserved $0.449992, taking the total to $2.993268 of $3.00. The remaining $0.006732 is below the guard's minimum search reservation. The 143-test offline suite passed with one paid check skipped, and the pinned development replay had exact per-case parity. The real calendar report was preserved byte-for-byte. Consistency on realistic scripts remains unverified.

### Venus citation repair and fresh scripts

The additional $3 grant is appended to the same ledger with $6 cumulative authorization. The diagnostic rerun and bounded layout retry still produced abstentions. Sanitized capture of the public Venus script then established the direct cause: a correct 243-day versus 225-day sentence was followed by its native annotated hostname citation and explanatory prose on the same line. The original binder dropped the paragraph because its citation was followed by words. The repair retains the complete exact paragraph, including citation and every trailing qualifier, only for a single observed native citation with a complete preceding sentence and a recognized explanatory continuation. Extra links, competing sources, invalid labels and multiline tails are rejected. The selector must establish the claim from the pre-citation text and preserve any tail conditions. An abandoned multi-citation split was removed after review found loss-of-context hazards.

Offline binding of actual captured responses restored the correct Venus comparison for both roles. The [Venus live retest](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-venus-full-paragraph.md) returned Supported with independent comparative evidence. Its water control abstained because multiple citations on one line were still rejected. Numeric contradictions between solar and sidereal intervals are explicitly addressed in selection instructions. The exact-span and trailing-qualifier regression passes.

The subsequent [Jupiter and ice](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-fresh-jupiter-ice.md), [sound and ocean](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-fresh-sound-ocean.md), and [octopuses and whales](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-fresh-hearts-whales.md) trials returned 6/6 correct, with all units accounted, all factual claims reviewed, and opinion excluded. Calls were 11, 12, and 8. The first and third resolved rhetorical antecedents and rejected imagined hooks. Independent replay reproduced all three reports byte-for-byte, with 28/28 grounded evidence rows. The whales explanation overgeneralized fish as cold-blooded, while the whale classification verdict was correct. Cumulative reservation after the three runs was $4.264944.

A Venus confirmation then reproduced a second layout failure, with two separately annotated citations sharing one paragraph. The refined binder admits only the exact prefix attributed to the first native citation. It carries the full original paragraph separately as search-note context through selection, ordinary Critic payloads, and rendering. That context may constrain the evidence but cannot supply additional proof. Recognized exact exclusivity claims with mixed context remain downgraded. This supersedes the earlier blanket rejection of all multi-citation lines without slicing away qualifiers.

The final frozen candidate passed three consecutive live scripts, 6/6 correct and 6/6 reviewed, including [Venus and pressure](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-venus-context-preserved.md), [new trench and pressure script](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-final-fresh-pressure.md), and [new capital-city script](../.evals/loops/59be2166d4f84025bc272ef57d3bb62d/live-gpt-4.1-mini/trial-final-fresh-capitals.md). Calls were 12, 12, and 7. All 12 source units were accounted, with zero incomplete assertions and correct non-factual dispositions. Expected factual results were established outside application input using NASA, NOAA, IAPWS/Purdue and the Canadian and Australian governments. Verdict success does not authenticate every generated explanatory aside or quote.

Independent review found no blocker for the targeted repair. The 147-test suite passed with one paid skip. The [final pinned development comparison](../.evals/benchmark-20261217T034507820395Z-6a7a389f.json) reproduced legacy failures at exact parity, and [simulated holdout](../.evals/benchmark-20261217T034625374894Z-f92ba78b.json) passed 4/4. The final short-script review noted one compatible standard-pressure example mislabeled as contradicting the universal, alongside valid counterexamples establishing the correct verdict. Two runs also repeated a Critic selection because its full-scope contradiction spelling conflicted with the retry predicate. These are outstanding polarity/efficiency limitations. The original 150-word calendar script still requires a separate final run. No original fixtures, historical reports, or source-provenance gates were weakened.

Final cumulative request reservations were $4.769904 of the amended $6 ceiling. This invocation's additional authorized $3 funded $1.776636 in reservations. Actual invoice expenditure is unavailable. The remaining reservation allowance is $1.230096.

## Calendar-script repair (offline, 2026-12-17)

Input reconstruction: `.evals/calendar-script-reconstructed.md` reproduces the preserved report's receipt (929 characters, 150 words, 9 lines, 5 paragraphs), all ten unit offsets and every claim span. Expectations (`.evals/calendar-script-expected.json`, sourced from USNO, timeanddate.com, legislation.gov.uk and others):
- U1, U9 and U10 are non-factual.
- U2 (with its reference resolved), U3, U5, U6 and U7 are Supported.
- U4 and U8 are Contradicted. For U8, a split is acceptable: 13 months Supported, each exactly thirty days Contradicted.

The offline replay of the recorded failure pattern (`tests/test_calendar_regression.py`) now admits both false claims verbatim. It resolves U2's reference and excludes the hook and both opinions, with every span matching the source. The same tests fail on the pre-change code (three failures and two import errors), and the two scheduling tests each fail when their fix is reverted. Full suite: 159 tests, one paid skip. Dev replay parity: `.evals/benchmark-20261217T045132591447Z-11f9bb35.json`, count deltas `{}`, still 17/21 verdicts, 16/25 sources and 21/21 grounded (known legacy failures, exit 1). The simulated holdout was not rerun because no holdout-relevant path changed, and holdouts are not unseen.

Fresh validation scripts, never used before: `.evals/short-script-trials/{moon-everest,banana-bones,wall-amazon}.md`, with expectations in `.evals/short-script-expected/fresh-trials-expected.json`. Across them, 12 factual units contain 5 false claims, two of them compounds with one false half, plus hooks, a reference and opinions.

Live status: the network was opened later the same night, and the guarded runs below followed.

### Guarded live validation (ledger `b133f21d…`, gpt-4.1-mini, 2026-12-17)

All reports, telemetry JSON and sanitized tapes are in `.evals/loops/b133f21d45114da9bc472c9ddb4eeba5/live-gpt-4.1-mini/`, named by tag. The independent reviewer scored these units blind against the expected files:

| Run | Build | Units correct | Calls | Notes |
| --- | --- | --- | --- | --- |
| calendar-frozen-2 (dev) | iteration 1 | 8/10 | 26 | U4: reordered proposal, whole-sentence objection, then a truth-judged withdrawal; U8 Critic polarity |
| calendar-frozen-3 (dev) | iteration 2, pre-fix | 10/10 | 31 | both false claims Contradicted |
| calendar-final (dev) | a88dd218 | 9/10 | 32 | U7 negation inverted by the Critic; U2 resolution lost the date jump |
| calendar-iter3 (dev) | 47a204eb | 10/10 | 34 | |
| fresh moon-everest / banana-bones / wall-amazon / true-compounds | a88dd218 | 5/5, 5/5, 4/5, 4/4 | 12/15/13/14 | Kilimanjaro compound Insufficient; banana U2 resolution dropped the radiation referent |
| fresh2 places-food / negations (rerun) / final arctic-fuji | 47a204eb | 4/4, 4/4, 5/5 | 12/15/17 | the first negations run was 3/4 (recorder defect, harness-only fix) |
| dev wall-amazon / final true-compounds control | 47a204eb | 4/5, 4/4 | 13/14 | Kilimanjaro still Insufficient (selector labeled contradicting passages Supports) |

Totals: calendar runs 37/40 (development). Fresh on a88dd218: 18/19 units, 4/5 deliberately false claims caught. Fresh on 47a204eb: 13/13 units, 3/3 false claims caught. No false claim was ever labeled Supported. Duplicate evidence rows remain common. Every passage is a labeled search summary with unverified wording. Reservations: $3.779100 of $6.

## User script: Intracoastal Waterway (ledger `bacedb60…`, 2026-12-17)

Expectations were pre-registered in `.evals/icw/icw-expected.json` before any run (27 claims: 21 graded, 6 ungraded). Reports are `trial-icw-partNN.md` in `.evals/loops/bacedb605c024213b76c453da09591fd/live-gpt-4.1-mini/`. The full script ran as 13 consecutive segments on build 66b55d18: 62/62 units accounted, 55/56 claims reviewed, 227 calls, $3.637306 reserved. One Critic call hit a structured-output failure and stayed Incomplete.

Graded: 14 correct, 4 safe misses (Insufficient), 3 wrong:
- False 12 ft minimum depth and 125 ft minimum width came back Supported, from part-for-whole Gulf-section evidence.
- "Envisioned in 1763 by George Washington" was resolved to "the chain of canals" and Contradicted.
- Cape Cod "taken over by the government in 1918" was Contradicted.

The outdated Great Loop record (12d 18h 10m, superseded 18 Sept 2026 by 11d 21h 51m per Guinness) was correctly Contradicted. Production notes, opinions, rhetorical questions and the sign-off were all excluded.

After the fixes (development reruns of segment 6):
- scopefix: depth Contradicted, but "yellow squares to port going south" falsely Contradicted, from a search summary claiming "regardless of direction".
- final2 (build cd19bb99): southbound markers Supported, depth Contradicted, width and speed Insufficient. "Reversed when going north" was falsely Contradicted, from the same misreading of 33 CFR 62.49 ("regardless of the aid's number, color, or light color").

Fresh controls on the final rules: scope-traps 4/4 claims plus the non-factual line; broad-narrow 4/4 plus the non-factual line. Segments other than 6 were not rerun on the final build.

Contradiction escalation (build b95099339cc29ad5): an unscoped claim the checker calls Contradicted now needs independent Critic confirmation. In the segment 13 rerun, the two false contradictions (the Toronto route and open-ocean exposure) became Insufficient, with no false Contradicted. In the segment 1 rerun, the false "imagined decades before the US existed" contradiction became Insufficient, with 5/5 reviewed and no Incomplete. Final ledger reservations were $5.760356 of $6.220900. The task total is $9.539456 of the user's $10.

## Single-call baselines (ledger `391a53d1…`, $1 user grant, 2026-12-17)

Question: does the multi-agent pipeline beat pasting the script into one chat call? `evals/baseline.py` sent the ICW script (no answer key) in one guarded Responses call per arm, asking for a verdict on every factual claim. Scores against the same 21 graded keys; details in `.evals/loops/391a53d1803c485685b4bdd7ef6f3a42/scores.md`. Reserved $0.774 (upper bound), estimated actual ≈ $0.30.

| Arm | Correct | Miss | Wrong | Errors flagged (of 3) | Time |
|---|---|---|---|---|---|
| App, full run on older build | 14 | 4 | 3 | 2 | ~20+ min |
| gpt-4.1-mini, no search | 15 | 4 | 2 | 0 | 40 s |
| gpt-4.1-mini, search allowed (used none) | 17 | 2 | 2 | 0 | 41 s |
| gpt-6.2-sol medium, no search | 17 | 4 | 0 | 2 | 198 s |
| gpt-6.2-sol medium, 1-search cap | 18 | 3 | 0 | 3 | 185 s |

Confirmed: the mini baselines rubber-stamp (every claim Supported); because the key is mostly true claims, raw "correct" counts flatter them. A single Sol call matched or beat the app on every metric here, including finding the September 2026 Guinness record. Baseline sources are unverified: two arms cited 20–33 URLs without performing any search. Limits: one run per arm, lead-scored, one script; the app figure predates the latest fixes.

## Quick mode live run (ledger `391a53d1…`, user added $1, 2026-12-17)

One guarded run of `quick.py` on the ICW script (`evals/quick_live.py`, tag `icw-quick-1`). Each request reserved its worst case before dispatch and was then trued down to its usage-based cost in `request-N.actual`. Details: `.evals/loops/391a53d1803c485685b4bdd7ef6f3a42/scores.md` and `quick-icw-quick-1/`.

- First pass: 17 correct, 3 safe misses (Misleading nuances) and 1 wrong-listed split on the 4,800 km claim; the lenient score is 18/3/0. It caught all 3 script errors. That accuracy is the same tier as the single Sol call.
- Second checks: 6 of 38 ran; 32 were refused by the dollar guard, so the run is incomplete.
- Cost: $0.85 actual for 13 calls. A full run would project to about $2.5, roughly 15× the single call, mostly from second checks at about $0.05 each.
- Speed: part calls took 60–125 s each, because reasoning time does not shrink much with a smaller input. Total time was 317 s under guard-limited concurrency. An unguarded run is estimated at about 3 min, which is no faster than the single call's 185 s.
- Conclusion (lead-scored, one run): splitting plus per-claim second checks did not improve accuracy or speed over one strong call, and it costs far more.

## Simplified quick mode live run (tag `icw-quick-2`, user added $0.50, 2026-12-17)

The run used 1 check call and 1 batched blind second check, and finished complete in 217 s for $0.249 actual.

Lead-scored on 21 graded claims:

| Result | Count | Claims |
|---|---|---|
| Correct | 19 | includes all 3 script errors |
| Miss | 1 | 4,800 km rated Misleading as "not one continuous route" |
| Wrong-listed | 1 | Gallatin's "four canals" rated Contradicted, because the Dismal Swamp canal already operated in 1808. Defensible, but against the key. Both checks relied on memory, so it is labeled "unconfirmed". |

Compared with the single Sol call (18/3/0, $0.16, 185 s) and the old pipeline (14/4/3, over 20 min), this is the best accuracy so far at a modest cost. The second check adds about $0.085 and 49 s and flags uncertainty, with 2 disputes and 8 unconfirmed. Many sources were memory-only. This is one run on one script; variance is unmeasured.

## Editor run by the user (quick mode, 2026-12-17)

The user ran the full ICW .docx in the editor: planning notes, the actual script, sources and music credits, 15,247 characters in all. The run was complete in 2 calls with 57 claims. The report is in the user's Downloads (`fact-check-report.md`); it is not copied here.

Lead-scored on the 21 graded keys, this was the best result so far: 20 correct, 0 misses, 1 wrong-listed and all 3 script errors caught.

- The wrong-listed claim is Gallatin's "only four canals", rated Contradicted on both checks and confirmed in both live quick runs. The objection is that the Dismal Swamp canal already operated in 1808. The key may be too strict here, but it was left unchanged per the evaluation rules.
- Issues seen:
  - Duplicated note sentences are labeled "No checkable factual claim identified" even when the same fact was checked elsewhere.
  - The music-credit lines were fact-checked (Q56, Q57).

## Agentic mode live run (tag `icw-agentic-1`, $1 user grant, 2026-12-17): incomplete

The extractor over-split the ICW script into 104 claims, about twice as many as the other modes found. At roughly $0.08 per research call, the $1 guard covered only the extraction and 6 research calls ($0.567 actual), so 74 claims were not finished and the run cannot be scored.

- Timing: extraction took 72 s; each research batch took 50–70 s.
- Results so far: of the 30 claims both agents checked, 26 were confirmed with sources and 4 were unconfirmed.
- Fix: the extractor now groups related facts (`prompts/agentic_extractor.md`), and research outputs are capped at 10k tokens.
- Projection after the fix (not measured): about 55 claims, 11 calls, about $0.85 and about 4 minutes at the editor's concurrency of 6.

## Agentic mode live run (tag `icw-agentic-2`, +$1.50 user grant), lead-scored

The extractor fix held: 49 claims, about 1 per 184 characters (previously 104). Calls: 1 extraction plus 11 research/Critic calls, 186 s.
- Measured cost: $0.657 across 8 settled calls. Two research requests returned errors (status not logged), so the guard kept their worst-case bookings and the upper bound is $1.577.
- The last Fact Checker batch, C41-C49, failed twice. After the errors the dollar guard refused the retry, so those 9 claims have no fact check. The Critic answered 5 of them, all Supported.
- Graded keys (21): 15 correct, 1 miss, 1 wrong-listed, 4 not fact-checked.
  - Miss: 4,800 km was rated Misleading as "not one continuous route", the same as quick mode.
  - Wrong-listed: Gallatin's "only 4 canals" was Contradicted because Dismal Swamp already existed in 1808. Both agents agreed and it is arguable; quick mode made the same call.
  - Not fact-checked: Mississippi, St. Lawrence and Chicago canal (the Critic alone was correct on all 3) and the Great Loop record.
- All 3 checked script errors were caught: depth/width and speed limit Contradicted, Cape Cod 1918 Misleading. The record claim was not checked.
- Agreement: 26 confirmed, 12 unconfirmed (the Critic answered from memory), 1 disputed (D&R 1690s: Misleading vs Supported), 1 resolved (Dismal Swamp 1826).
- Timing: extraction 43 s; research batches about 56 s; the guard limited concurrency. Time-estimate constants were updated from these figures.

## User editor run: French-education script, three-agent check after the cost rework (2026-12-17)

Input: the user's 2,670-word script (outline, then "ACTUAL SCRIPT", then sources), 18,215 characters. There is no answer key, so these are lead spot-checks.
- The run completed: 69 claims, 7 calls, 0 failures, no rate-limit failures. The report did not include cost; a cost line was added afterwards.
- Verdicts: 38 Supported, 18 Insufficient, 7 Misleading, 5 Contradicted, 1 Disputed.
- Agreement: 54 confirmed, 14 unconfirmed, 1 disputed.
- Good catches:
  - Section 93 does not cover territories.
  - The Official Languages Act's September 9, 1969 date is its coming into force.
  - "French is the only language besides English on every continent" is false (Spanish).
  - There is no universal 50% immersion minimum.
  - The census rate for immigrants is a different population.
  - 7.1% was Supported with a StatCan source.
- Weaknesses:
  - Over-strict: Newfoundland's quote was called Contradicted where Misleading at most fits; there were nitpicky Misleading calls on C63 and C66.
  - Many Insufficient verdicts on the narrator's speculation and opinions.
  - The two intro claims were anchored in the outline, not the final script, so the final sentences showed as "no claim".
  - Claim IDs were out of order across parts.
  - The memory Critic cast doubt on sourced statistics (the 7.1% claim was labeled unconfirmed).
- Fixes: the extractor prefers the final script and skips hedged speculation; the checker uses Non-verifiable for opinions; claims are numbered by position; a new `sourced` label applies when the Critic is unsure but the Fact Checker has an observed source; the report shows the estimated cost.

## User editor run 2, French script (2026-12-17): $0.53, complete

- Run: 55 claims, 6 calls, complete; the estimated cost was $0.53, above the user's $0.25 target.
- Unchecked sentences: the 74 listed were all notes, links, questions, opinions or the narrator's anecdotes. There were no failures; the editor wording ("not fact-checked") made them read as misses.
- Defects:
  - The same claims were extracted and checked twice (outline plus final script).
  - The intro sentences were skipped as hedged ("more than likely").
- Fixes:
  - Extraction now runs as one call up to 30k characters.
  - Duplicate claims are checked once, at the last occurrence.
  - Fact Checker: low reasoning (`OPENAI_CHECKER_EFFORT` restores medium), 2 searches, one source per claim, and short notes and explanations; the Critic's explanations are also shorter.
  - The server terminal logs each call's cost and tokens.
  - The editor labels non-claims as "nothing to fact-check".
- Estimate after the fixes, **not measured**: about $0.25 for this 2,670-word document and about $0.15 for a 1,500-word script.

## Agentic mode live run (tag `icw-agentic-3`, +$0.75 guard headroom; user approved the test run), lead-scored

This is the cost-reworked build: extractor and Critic on low reasoning, the Critic without search, Fact Checkers on low reasoning in batches of 25. The guard capped research calls at 1 search; production allows 2.
- Run: complete, 48 claims, 4 calls, 122 s. Actual cost $0.251: extraction $0.042, Critic $0.036, two Fact Checker calls at $0.087 and $0.086.
- Graded keys (21): 16 correct, 3 misses, 2 wrong-listed (both arguable).
  - Misses: 4,800 km (Misleading, as in every mode); D&R 1830-34 (Misleading, because the compound's "1690s" part was judged to imply interest began then; disputed by the Critic); Great Loop record (Insufficient: the checker knew the record changed in Sept 2026 but hedged on the video date).
  - Wrong-listed: Gallatin's "only 4 canals" (Contradicted, as in every mode); Cape Cod 1909-1916 (Contradicted because the canal links Cape Cod *Bay*, not Cape Cod, to Buzzards Bay).
- Script errors: depth/width and speed limit were caught; the record was a safe miss. No false claim was marked Supported.
- Agreement labels: 26 confirmed, 18 unconfirmed, 4 disputed. The unconfirmed ones were mostly cases where both agents agreed from memory, so the new `agreed` label was added.
- Compared with other modes on the same script: quick mode in the editor scored 20/0/1 at about $0.25 and quick-2 scored 19/1/1 at $0.25 in 217 s. At equal cost the three-agent mode is faster but somewhat less accurate. `OPENAI_CHECKER_EFFORT=medium` is the accuracy lever, estimated at about $0.35.

## Careful mode live run (tag `icw-agentic-4`, Fact Checker on medium reasoning), lead-scored

- Run: complete, 47 claims, 4 calls, 204 s. Cost $0.273: extraction $0.041, Critic $0.035, Fact Checkers $0.107 + $0.090.
- Graded keys (21): 15 correct, 4 misses, 2 wrong-listed (both arguable: Gallatin's four canals and Cape Cod "to Buzzards Bay", the same two as the low-reasoning run).
- Misses:
  - 4,800 km rated Misleading;
  - the marker rule rated Misleading (the Critic disputed it), which counts for 2 keys;
  - the Great Loop record rated Insufficient.
- Compared with low reasoning (`icw-agentic-3`, 16/3/2, $0.251, 122 s): no measurable accuracy gain, and it took 67% longer. One run each, so the difference is within run-to-run variation.
- Decision (user): low reasoning stays the default; careful is an editor toggle and the CLI `--careful` flag.


## Sentence-number anchoring live run (tag `icw-agentic-5`, +$0.25 guard headroom; user allowed one paid test), lead-scored

Change tested: the Extractor names numbered sentences instead of copying quotes (Python checks each number against the claim), and the Fact Checkers and Critic receive the script once instead of per-claim quotes and excerpts. The user's rule: keep it only if it is not the same or worse.
- $0.230 vs $0.251 for `icw-agentic-3` (−8%): Extractor output −34% (2,376 vs 3,618 tokens), Critic input −34% (5,555 vs 8,400). Fact Checker cost unchanged ($0.170 vs $0.173); search text dominates their input.
- Extraction 28 s vs 41 s. App critical path estimated from per-call durations: 74 s vs 83 s. The guard serialized calls, so wall time is not comparable.
- 16 correct / 4 misses / 1 wrong vs 16/3/2. Script errors flagged 3/3 vs 2/3. No false claim Supported. One run each.
- Placement: all 47 sentence numbers the model gave were right; the safeguard wrongly moved one short sentence and was then fixed (0 of 95 placements across both runs moved after the fix). Details in the ledger's scores.md.
- Kept.

## Reference document live run (tag `rag-rideau-1`, 2026-12-24), lead-scored

Test: a synthetic 8-claim Rideau Canal script with a 7-passage notes file, written for this test. Expected answers were registered first (`.evals/rag/rideau-expected.json`) and not edited afterwards. The notes repeat one script error on purpose (UNESCO listing dated 1997; it was 2007). Ledger `f10fede8…`, $0.50 authorized, $0.0525 charged.
- Complete, 3 calls, 24.9 s. Embeddings cost $0.00002. The Fact Checker cost $0.043, including the passage text. Its output was capped at 8,000 tokens so the worst case fit the budget; it used 1,064.
- All 6 extracted claims got the expected verdict. **The planted error was caught**: Contradicted from UNESCO's own page, with the notes' passage shown as conflicting.
- 2 of 8 expected claims were never extracted (boats counted while filming, length of the author's trip). The Extractor prompt excludes the narrator's personal anecdotes, so this is existing behaviour that the answer key overlooked. They were the only claims resting on the document alone, so the `documented` label is still unproven live.
- Retrieval: for the 4 extracted claims with a matching passage, it was in the top 2 every time (first for 3). Everest got no passages, and the gear and baking passage was never offered. Weakly related passages were offered for the other claims, but the Fact Checker cited none that did not fit.
- Limits: one run on one small, purpose-written script. It does not measure accuracy on real scripts or large documents, and there was no matching run without the document.

## Document search repair and MCP live run (2026-12-24), lead-scored

An independent review of the first version found that it worked on tiny files but not on realistic ones. This round fixed that and measured it. Ledger `57760a90…`: capped at $0.44, $0.0620 charged. Files, scripts and expected answers are in `.evals/rag/v2/` (ignored by Git).

Retrieval, scored by whether the passage holding the answer was offered (top 2), hidden among about 350 passages of this project's own docs. Each set has 14 answerable and 6 unanswerable questions. The held-out set, on another topic, was written before any tuning and scored once.

| Set | Search | Right passage first | In top 2 | Passages offered when none fit |
|---|---|---|---|---|
| Development, before | exact words | 8/14 | 8/14 | 2/6 |
| Development, after | exact words | 8/14 | 10/14 | 0/6 |
| Development, after | meaning and words | 11/14 | 13/14 | 0/6 |
| Held-out, after | exact words | 12/14 | 12/14 | 2/6 |
| Held-out, after | meaning and words | 14/14 | 14/14 | 2/6 |

- On the development set, right passages had a similarity of 0.31 or more and unanswerable questions 0.22 or less, so `MIN_SIMILARITY` is 0.30. The old version was not measured with embeddings.
- The haystack includes this project's notes about earlier test scripts, so unanswerable questions can share words with it.

Full check (tag `rag-mcp-1`) through the MCP server as a separate process, driven by an MCP client, with a typeset PDF and a Word table:
- Complete: 6/6 claims with the expected verdict and label, 21.7 s, 3 calls, $0.061. Output was capped at 6,000 tokens to fit the budget; at most 990 were used.
- A wrong UNESCO year repeated by the PDF was Contradicted from UNESCO's page.
- Two claims about an invented survey, which only the Word table could settle, came out Supported and Contradicted as expected, both labelled `documented`, never confirmed.
- Limits: one small purpose-written script, and one run.
