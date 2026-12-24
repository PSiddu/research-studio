# Technical decisions

| Decision | Rationale and evidence |
| --- | --- |
| Retain Python, Pydantic, Markdown prompts and the OpenAI Agents SDK | Python owns claim identity, provenance, execution limits and rendering. Existing roles support independent review without another orchestration framework. |
| Freeze script wording and keep coverage separate from accuracy | Earlier runs silently omitted claims or reported high coverage with wrong verdicts. All expected claims remain in evaluation denominators. |
| Treat observed URLs, source-linked summaries and verified quotations as separate facts | Previously observed and admitted URLs can still be irrelevant or incorrectly interpreted. The SDK annotation offsets refer to generated text. Verbatim source authentication remains open. |
| Split search from structured interpretation | Combined search and JSON output produced malformed replies and URL reconstruction errors. Several historical two-phase runs had zero model behavior errors and complete coverage, with inconsistent factual accuracy. |
| Use a passage ID alongside a source ID | Records the span selected by the model and allows Python to reject mismatched IDs. Independent offline tests exercise the production path with annotation and literal-source controls. |
| Preserve conservative exclusivity and independent counterexample review | The relevant predicate in the Quebec fixture is having French as an official language. Additional official languages do not exclude a province. Evidence about the named subject alone does not establish exclusivity. Keep exact class, predicate and qualifier checks. |
| Require a complete witness sentence for simple exclusivity | A prior fallback could promote negated or outside-class language. Binding a note to a source still allowed false witnesses until the guard checked the complete predicate, class and member. Valid paraphrases may remain unresolved. |
| Avoid mandatory pipe-delimited search output as the sole handoff | Hosted search repeatedly returned useful cited prose despite neutral templates. Both selectors received no valid structured premises, and retries on unchanged notes could not repair that upstream gap. |
| Complete empty catalogs locally after a validated search | A selector cannot choose evidence from an empty catalog. Record completion for coverage and keep the search outside citation grounding. A failed required search still leaves the claim incomplete. |
| Schedule optional two-phase follow-up after first-pass reviews | The earlier batch loop could spend the remaining budget on an earlier claim before reaching later claims. Preserve an inconclusive reviewed result when the budget cannot start its follow-up. |
| Compare models on the reviewed pipeline | Historical runs changed prompts and models between iterations. The controlled comparison uses the same application, fixture, scoring and application-call ceiling in both arms. |
| Reserve comparison arms and request cost before dispatch | The earlier cost hook could be bypassed by the SDK's WebSocket transport and omitted Sol search input costs. The guarded path forces HTTP and Standard pricing, records a separate arm ticket, and prices the maximum admitted hosted search context. |
| Web editor with a fourth, discussion-only role (user-approved 2026-12-17) | Authors want to question individual findings. The role cannot set verdicts; a re-check reruns the unchanged three-role pipeline, so evaluation results still describe the verdict path. |
| Standard-library backend, Vite + React frontend | No new Python production dependencies. `HTTPServer.server_bind` is overridden because `socket.getfqdn` stalled startup on macOS. |
| One long-lived asyncio loop for all web jobs and chats | The Agents SDK shares one HTTP client whose pooled connections bind to their creating loop; a loop per job failed on the second request (independent review reproduction). |
| Re-check a whole paragraph, not a sentence | Extraction resolves references ("It was…") from nearby sentences in the same line; a lone sentence loses that context. |

Supporting artifacts and test status are recorded in [evaluation results](EVALUATION_RESULTS.md).

## Codex resource recommendations pending approval

The handoff inspected project role files and selected user-level settings without changing them. The user-level configuration has `gpt-6.2-sol`, medium reasoning and the default service tier. The project has no `.codex/config.toml`. The architect and reviewer set high reasoning and omit a model. The developer omits both. Standard custom-agent inheritance fills unspecified settings from the parent when no spawn override or agent default applies. Historical research-studio logs also show GPT-6.3 Astra with low and high effort, so saved preferences are insufficient to identify each historical role's effective settings. No explicit concurrency cap or depth was found in the inspected configuration. [Codex subagent configuration](https://learn.chatgpt.com/docs/agent-configuration/subagents)

Keep Sol at medium for the lead and inherit it for delegated implementation. Keep high available for architecture and correctness-critical review, with medium for bounded routine reviews. Keep the normal tier. Prefer top-level delegation with one active worker, or two only for required independent investigations. Send scoped files, expected output and the pinned findings. Avoid loading old traces or repeating full suite checks per role without a distinct verification purpose. If a configuration cap is wanted, validate the documented concurrency key against the installed client before applying it. Savings are unmeasured.

The active skill on disk still describes an unconditional three-role loop for significant work and full verification on each cycle. The updated AGENTS.md favors single-agent routine work, targeted testing and reassessment after two failed attempts. Align the mode triggers and verification handoffs before relying on automatic delegation. Maintain one authoritative skill and keep role files focused on role-specific behavior.

## Quick mode as the default (2026-12-17)

- Decision: the user chose a strong-model pass with Python verification over continued pipeline tuning, after one `gpt-6.2-sol` call scored 18/21 with 0 wrong in ~3 min against the pipeline's 14/21 with 3 wrong in over 20 min on the ICW script.
- Kept: Python-owned anchoring, source observation, call ceilings and reports. Second opinions are blind, so the second check cannot anchor on the first verdict. Disagreement is surfaced rather than resolved by a third vote.
- Rejected:
  - Majority voting: it costs more calls and hides real uncertainty.
  - Splitting only at "standalone" paragraphs: on the ICW script that produced a 32-unit part, and preceding text passed as context covers the same need.
  - Dropping thorough mode: it is still the only path with quote-level evidence contracts and benchmark coverage.

## Quick mode simplified (2026-12-17)

- Decision: check the whole script in one strong call, then run one batched blind second check, only for Contradicted or Misleading verdicts. The live per-part, per-claim design matched single-call accuracy but would cost about $2.5 per script against $0.16, and was no faster: part calls still took 60–125 s each.
- Rejected:
  - Re-checking Insufficient verdicts or Supported verdicts without an observed source: this was most of the cost, and those verdicts do not prompt script changes. Sources the model's own search did not return are labeled unverified instead.
  - Parallel parts for normal scripts: they are kept only above 30,000 characters.

## Agentic mode replaces the original pipeline as the default (2026-12-17)

- The user wants the app agentic, with the three roles. The original pipeline's slowness and errors came from a weak model (gpt-4.1-mini), about 230 sequential calls and sentence-sized context, not from the roles themselves.
- Decision: keep the roles, run them on the strong model with whole-script extraction and batched, parallel research. The Critic is blind and reviews every claim, concurrently with the Fact Checkers.
- Kept: legacy pipeline (benchmark coverage, quote-level evidence contracts).
- Lesson: changing a CLI default can turn an offline test into a paid live call. Offline tests now block the network and tracing in `tests/__init__.py`.

## Agentic mode cost target and rate limits (2026-12-17)

- The user requires under $0.25 per script with no hard stop. They chose a Critic without search over a Critic limited to doubtful claims. Trade-off: the Critic can only flag disagreements and no longer independently confirms with sources; the Fact Checker's observed sources carry the evidence.
- Rate limits are handled by waiting it out with backoff, and the run halves its concurrency on each rate limit. Failing fast was rejected because the user's account hit rate limits at 6 concurrent calls.

## Reference documents (RAG) and MCP server (2026-12-24)

- The user approved building both, with hybrid retrieval (embeddings plus keywords), the `mcp` and `pypdf` dependencies, and document support in the editor, CLI and MCP.
- Documents are the author's own material and may be where a script's mistake came from. They inform the Fact Checker but never count as independent confirmation, and web search stays on.
- Plain Python retrieval over in-memory vectors was enough for a 1,000,000-character limit, so no vector database or RAG framework was added.
- The Critic does not see documents: it stays blind, and a shared wrong document cannot sway both reviewers.
- MCP tools take text, not file paths, so a client cannot be steered into reading other local files. The session check limit bounds spending.
- The Extractor keeps skipping the narrator's personal anecdotes when documents are attached (user, after the live test skipped two such claims).
- Lesson: the first live test used a notes file so small that weak retrieval still passed. Test retrieval on a labelled set hidden among unrelated passages, with a held-out set, before calling it working.
