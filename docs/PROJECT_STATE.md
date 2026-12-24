# Project state

Research Studio is a local Python research and fact-checking tool for YouTube scripts. It uses the OpenAI Agents SDK, Pydantic and Markdown prompts. Begin with [AGENTS.md](../AGENTS.md) and the tool-neutral [handoff](HANDOFF.md), then this file. Use [README](../README.md) for setup and read other documents as needed.

## Current state

The command line supports interactive research questions and full scripts from stdin or files. Script mode tracks original wording and claim IDs through extraction, checking, independent review and reporting. The current script path binds citation-associated passage IDs to the original search and labels the wording as unverified. Phase 1 passed independent offline review. See [architecture](ARCHITECTURE.md) for the evidence contract.

Local research and selection resolve to `gpt-6.2-sol` with no explicit reasoning effort. The code fallback is `gpt-4.1-mini`. The guarded Sol arm requires medium reasoning. Application settings come from the environment and `.env`.

Claude Code can load the equivalent development roles from `.claude/agents/`
through `CLAUDE.md`. See [Claude handoff](CLAUDE_HANDOFF.md) for setup, source
role mappings, verified artifacts, budget continuity and pending work. The
conversion was checked statically; Claude CLI loading was unavailable here.

## Verified results

- Archived guarded mini had 3/5 reviewed and 2/5 correct in 20 calls. The fresh guarded mini then had 4/5 reviewed and 0/5 correct in 14. See [comparison history](EVALUATION_RESULTS.md#authorized-fresh-live-run).
- Guarded live `five_claims` passed at 5/5 reviewed, 5/5 correct and 21/21 grounded rows in 19 calls. Quebec had a directly sourced full-scope counterexample and separate Critic admission on the Library of Parliament map, PDF page 24. Both unseen cases passed on the same frozen build at 4/4 correct and 10/10 grounded rows in 12 calls combined. See [live acceptance and limitations](EVALUATION_RESULTS.md#live-acceptance).
- The independent reviewer found no blockers. The full offline suite ran 138 tests with one paid skip. The legacy development replay kept exact per-case parity, including 44/44 processed, 17/21 correct, 16/25 source grades and 21/21 grounded. Its known failures still cause exit 1. The simulated holdout passed at 4/4.

## Calendar-script repair (2026-12-17) — live verified on development and fresh scripts

The input was rebuilt as `.evals/calendar-script-reconstructed.md` (SHA-256 `bdc6fe9a…`). It matches every offset in the preserved report, which still hashes `24dda633…`. Expectations are kept outside application input: `.evals/calendar-script-expected.json` and `.evals/short-script-expected/*.json`.

Fixes (`scripts.py`, `script_stages.py`, `script_phases.py`, prompts, `evals/replay.py`):
1. Provably invalid objections to an exact whole-unit copy are rejected.
2. Verbatim fallback. A unit the extractor finally classifies as a claim, but that fidelity disputes still leave unaccounted after the bounded retries, is checked as its exact sentence and labeled. Excluded: conditional or causal units, framing, pronoun-led units, chunk continuations, and final non-factual judgments that no valid omission objection overturned.
3. A framing guard for imagine…, I think… and similar openings.
4. Review-first scheduling.
5. A targeted Critic selection retry when a "full" label conflicts with contradicting evidence.
6. Prompt rules: the extractor stays truth-neutral; a compound with a false component is contradicted; negations are evaluated as written.
7. The tape recorder no longer turns a refusal to record an unsafe URL into an application failure.

Live results (ledger `b133f21d…`, gpt-4.1-mini, guarded):
- Calendar, a development case: frozen-2 got 5/7 correct with U4 dropped; frozen-3 7/7; calendar-final 6/7, with U7 negation downgraded; iter3 7/7, with 10/10 units accounted every time from frozen-3 on.
- Fresh scripts on build `a88dd218`: 18/19 units correct (11/12 claim units). The Kilimanjaro compound came out Insufficient.
- Fresh scripts on the final build `47a204eb` (independently scored): places-food 4/4 units, negations 4/4 on the rerun (the first negations run hit the recorder defect), arctic-fuji 5/5 (hook excluded; the resolved reference keeps its content). The true-compound control rerun was 3/3 Supported, so no over-labeling.
- Hooks and opinions were excluded in every run. No false claim was ever labeled Supported; all misses failed safe to Insufficient.

166 offline tests pass with one paid skip, and dev replay parity holds (count deltas `{}`).

Open issues:
- The Kilimanjaro-type compound (superlative plus a false location) is still Insufficient on the dev rerun. The selector labels the evidence per component.
- U2-style reference resolution sometimes drops specifics.
- The verbatim fallback fires often on compounds, because the reviewer contests split wording, so checks get coarser and cost more calls.
- Results vary between runs (U7 passed in 2 of 3 iterations).
- Quotations remain unverified.

## Phase 1 changes and limits

Cycles 2 and 3 fixed false witnesses that misassigned predicates, changed qualifiers or repeated the original subject with a class decoration. Python now requires the complete scoped sentence for those exclusivity forms. Loose entity and class co-occurrence admitted false counterexamples. The exact sentence rule can leave valid paraphrases unresolved, and entity aliases beyond literal class decorations remain model-dependent. The source registry fails closed on conflicting same-line attribution and non-generic Markdown link labels. Titled links can reduce live citation yield. The search prompts still request inline citations, which can produce those titles.

Synthetic SDK-shaped tests exercise two-phase selection, annotation offsets and admissions. Replays fail closed on request mismatch, malformed responses and exhaustion. Capture rejects percent-encoded credential URL parameters.

## Resume here

0. Next action: address the compound-polarity failure (consider deterministic splitting of "X, and it Y" compounds with independent review), then validate on new fresh scripts. Remaining fresh-ledger funds are recorded below.
1. The append-only evaluation ledger uses a bounded HTTP Responses provider with per-request cost reservations. See [guard implementation](EVALUATION_RESULTS.md#guard-and-reservation-implementation).
2. P0 translates native citation offsets only when the assembled final message matches the search notes. Later live diagnostics confirmed that provider hostname labels also needed a narrow exception for exact native URL annotation. Typed fixtures still reject ambiguous spans, lookalikes and conditional labels. Exact witness templates derive from the assertion. See [handoff results](EVALUATION_RESULTS.md#search-handoff-diagnostics).
3. P1 defers optional follow-up until after first-pass reviews and protects later work from retries. A completed empty catalog may satisfy search processing with no evidence. Inconclusive completed follow-up is Insufficient evidence. Required processing that cannot finish remains Incomplete. This calendar run exposes the remaining first-pass scheduling gap.

The prior task left uncommitted application, prompt, test and evaluation work in `script_phases.py`, `script_stages.py`, `sources.py`, `schemas.py`, `orchestrator.py`, `prompts/`, `evals/` and `tests/`. This checkout has no Git HEAD and the inspected project files are untracked. Preserve the workspace and its local ignored artifacts across sessions.

## Web editor (2026-12-17) — verified offline only

`python -m webapp.server` serves a Google Docs-style editor (React app in `web/`, built to `web/dist`). Claims become margin comments; each comment has its own chat with the user-approved Comment Discussion role (`webapp/chat.py`, `prompts/comment_chat.md`), which may search but never changes verdicts and can offer a paragraph re-check. `--demo` fabricates labeled results with no API calls. Results stream in: `run_script` gained an optional read-only `on_script` hook (the only pipeline change; benchmark parity unchanged), and the server snapshots the live run on every agent call. Claims appear as "Checking…" after extraction and fill in as preliminary verdicts until the check finishes. Build digest (`cat *.py prompts/*.md`) is now `a06ebc929d2652015…`. 189 Python tests pass (16 in `tests/test_webapp.py`, one paid skip), 10 frontend tests pass (`cd web && npm test`), dev benchmark parity holds. The independent review found a blocking defect, now fixed: per-job event loops would break the SDK's shared HTTP client after the first call, so all jobs and chats now run on one long-lived loop. Its other fixes cover discussion loss on re-check, wrong incomplete messages, CRLF files, chat poisoning, framing headers and the sentence cap. Exercised in a browser in demo mode only; no live check or chat has run through the web app yet. Known gap: typing a character that matches the start of a highlighted sentence, immediately before it, can falsely mark that comment outdated (single-region diff).

## Reference documents (RAG) and MCP server (2026-12-24) — both live verified, small tests

Fact Checkers can consult passages from the author's own files (`library.py`, `prompts/agentic_documents.md`): editor **References** button, CLI `--docs`, MCP `--docs`. `mcp_server.py` lets MCP clients run checks, and `.mcp.json` offers it to Claude Code in this folder. Design is in [architecture](ARCHITECTURE.md#reference-documents-and-mcp), rationale in [decisions](DECISIONS.md).

- An independent review found the first version weak on realistic files. Fixed: passages crossing headings, PDF hyphenation and accents, `1,500` against `1500`, tables cut mid-row, documents refused over one link with a token, silent fallback to exact words, duplicate files, scanned pages, paid vectors lost on a later failure, MCP polling, missing key and empty runs reported as done, and launch errors the client could not see.
- Held-out retrieval: right passage first for 14/14. Live check through MCP: 6/6 correct, $0.061. See [results](EVALUATION_RESULTS.md). All ledgers are retired; no budget is authorized.
- 268 Python tests run, one paid skip (41 in `tests/test_library.py`); frontend 9/9; dev benchmark parity exact; editor flow exercised in demo mode.
- The Claude client bundled with the desktop app connects and lists all six tools. Not verified: Claude itself choosing and calling the tools in a conversation. That needs the user to approve the server in the app.
- Decided (user, 2026-12-24): the Extractor keeps skipping personal anecdotes, even with documents attached.
- Known limits: PDF tables are read as running text; scanned pages are skipped with a warning; second-best passages can be dropped at 24,000 characters per batch.

## Agentic mode (2026-12-17) — the default; latest live run 16/21, $0.23, ~1.5 min

The user wanted the three-role design kept, but fast and accurate. `agentic.py` runs the three roles on `gpt-6.2-sol` at medium reasoning:
1. A **Claim Extractor** lists every claim with its exact quote. It has no search and works on the whole script, split only above 30k characters with context passed along. Python anchors each quote.
2. **Fact Checkers** research the claims in groups of 10, several at once, with web search (`prompts/agentic_checker.md`).
3. A blind **Critic** (`prompts/agentic_critic.md`) reviews **every** claim in groups of 15. It runs at the same time as the checkers and never sees their verdicts. `quick.reconcile` labels each claim confirmed, disputed, unconfirmed or resolved.
4. Missing answers are retried once, then marked incomplete. Defaults: 40 calls, at most 120. A 1,500-word script takes about 10 calls.

First live run (`icw-agentic-1`): the extractor over-split the script into 104 claims, and the $1 guard stopped the run after 30 claims were fully checked (26 confirmed, 4 unconfirmed). Fixed in the extractor prompt. Second run (`icw-agentic-2`): 49 claims, 186 s, $0.66 measured. Graded 15 correct, 1 miss, 1 arguable wrong; 4 keys unchecked because the last research batch hit two API errors and the guard refused the retry. All checked script errors were caught. Next: a clean complete run, or test in the editor; the guard now logs error status codes.

**Cost and rate-limit rework (2026-12-17, after user feedback; offline verified only):** the user's editor runs failed with `RateLimitError` and cost too much (target under $0.25 per script, with no hard stop).
- Rate limits: every call retries transient errors (rate limit, server, connection) up to 4 more times, waiting 10/30/60/90 s. A shared `quick.Throttle` pauses the whole run and halves concurrency (down to 1) on each rate limit. Retries do not count against the call limit. Default concurrency is 4. The server terminal logs `[check]` lines (agent and error type only). The editor names the real cause instead of blaming the call limit.
- Cost: extractor on low reasoning; Fact Checkers in batches of 25 with at most 3 searches each and shorter outputs; the Critic in one call without search on low reasoning, still blind and covering every claim. `agentic.agreement` gives confirmed only when the Fact Checker's search saw a source; Supported against false is disputed; the Critic never overrides. Estimated $0.15–0.22 for the ICW script, **not yet measured**. The editor shows the cost of each run ("about $X") from reported usage.
- Two CLI tests that ran the default mode were pinned to `--mode legacy`; one had been reaching the blocked network.

**Latest verified (2026-12-17, `icw-agentic-3`, cost-reworked build):** complete, 48 claims, 4 calls, 122 s, $0.251. Graded 16 correct, 3 misses, 2 arguable wrong; no false claim Supported. Quick mode scores better on the same script (19–20/21) at the same cost. `OPENAI_CHECKER_EFFORT=medium` is the untested accuracy lever. A second independent review's fixes are applied: placed duplicates are kept and repeats labeled, `insufficient_quota` is not treated as a rate limit, an `agreed` label was added, stance-fitting sources are required, and Critic retries are reserved. Known: with very small call limits (about 4) the Critic is skipped.

**Sentence-number anchoring (2026-12-18, live verified once, `icw-agentic-5`):** every agent gets the script once with numbered sentences ([S12]); the Extractor names a claim's sentences (plus an exact clause only when a sentence holds several claims) instead of copying quotes. Result: $0.230 vs $0.251, extraction 28 s vs 41 s, 16/4/1 vs 16/3/2, 3/3 script errors flagged.
- Placement now trusts the Extractor's numbers; word matching is only a fallback when no usable number is given. A word-overlap "correction" step misplaced 3 claims across 3 live runs (the user's editor run on the full waterway document moved both Cape Cod "1620s" claims onto the 4-canals sentence) while the Extractor's numbers were right every time, so it was removed.
- `quick.repeat_of` labels outline/notes lines that restate checked claims as "Same claim as Cn" (exact copies, or one to three claims' wording with every number covered; all-caps notes, non-identical questions and short lines never match). Replayed on the user's two editor reports: 16 and 7 repeats found, no false matches; two dense outline lines still show as no-claim.
- 227 offline tests pass; frontend 9/9; dev benchmark parity exact.

**Careful toggle (2026-12-17):** in the editor and with CLI `--careful`, Fact Checkers use medium reasoning. Live result `icw-agentic-4`: 15/4/2, $0.27, 204 s; no measurable gain over the default (16/3/2, $0.25, 122 s).

Agentic mode is the default in the editor ("Thorough · 3 agents"), the API and the CLI (`--mode agentic|quick|legacy`). Quick mode remains the cheaper option. The original pipeline is `legacy`, which the editor no longer offers.

Offline:
- 210 tests pass (`tests/test_agentic.py` has 8) with one paid skip.
- Dev benchmark parity is exact.

**Incident:** while I was making agentic the CLI default, an existing CLI test that expected the old pipeline ran the new mode with the real OpenAI client. `.env` supplied the key, so two offline suite runs probably made unguarded paid calls, estimated at $0.3–0.6 total and not recorded in any ledger. Fix: `tests/__init__.py` now sets a fake key, an unreachable base URL and disabled tracing unless `RUN_LIVE=1`. The test is pinned to `--mode legacy`.

## Quick mode (2026-12-17) — simplified; live verified on one script

The first quick design was measured live (see EVALUATION_RESULTS "Quick mode live run"). It split the script into about 10-sentence parts and ran per-claim second opinions. Its accuracy matched the single Sol call, but a full run would cost about $2.5 and was no faster. The user then chose the simpler design that `quick.py` now implements:

1. One `gpt-6.2-sol` call (medium reasoning, web search, 20k output cap) checks the whole script. Only scripts over 30,000 characters are split at paragraph breaks, with the previous 1,200 characters passed as context.
2. Python:
   - anchors each quote to exact offsets, listing quotes it cannot place;
   - lists every sentence without a claim;
   - labels a cited source "unverified" unless that call's completed search returned it.
3. One blind batched second check (`prompts/second_opinion.md`, up to 30 claims per call, 12k output cap) re-examines every Contradicted or Misleading verdict. It is not told the first verdict. `reconcile()` labels each claim confirmed, disputed ("Checks disagree"), unconfirmed or failed. Supported and Insufficient verdicts are not re-checked.
4. Defaults: 12 calls, at most 60. A normal script takes 2 calls.
5. Progress: `quick.time_estimate()` projects percent and time left from script length using today's measured timings (check about 25 s + 0.016 s per character; second check about 20 s + 1.8 s per flagged claim) and corrects itself once the check call ends. It never shows 100% early. The editor shows a progress bar with the time left. Thorough mode's estimate uses the rate at which claims finish.

Verified offline:
- 200 tests pass (`tests/test_quick.py` has 11) with one paid skip.
- Dev benchmark parity is exact.
- Frontend tests pass at 9/9 and the build succeeds.
- A guard dry run made 2 calls.

Live ICW run (`icw-quick-2`): 19 correct, 1 miss and 1 arguable wrong out of 21; all 3 script errors caught; complete in 217 s for $0.25 (see EVALUATION_RESULTS). The ledger `391a53d1…` now has $2.50 granted and $1.8701 charged. Next options: 👍/👎 feedback capture to grow an evaluation set, and testing on a second script.

## Baseline comparison and speed (2026-12-17)

A single gpt-6.2-sol call with one search scored 18/21 correct, 0 wrong and flagged all 3 script errors in ~3 min for ~$0.16; the app's last full run scored 14/21 with 3 wrong in ~20+ min (see EVALUATION_RESULTS "Single-call baselines"). gpt-4.1-mini single calls approved every claim. Product direction is pending the user's decision. Speed-up work is paused: `script_parts.py` (paragraph splitter that only cuts at standalone paragraphs, plus a concurrent runner) exists but is untested and not wired into the server or CLI. Live per-request latency measured from ledger timestamps: median 3.4 s, mean 5.1 s, all sequential.

## Long-script round (2026-12-17, user's Intracoastal Waterway script)

Input: the "Actual Script" section of the user's .docx (1,510 words, 62 units), `.evals/icw/`. Pre-registered expectations are in `.evals/icw/icw-expected.json`. The device sandbox kills any process after 180 s, so the live run used 13 consecutive guarded segments split at paragraph breaks; on the user's Mac one CLI run works. An offline single-run simulation of all 62 units completed in 181 calls.

Changes:
- 400-call ceiling; the benchmark stays pinned at 96.
- `.docx` input (stdlib only) and a TTY progress line.
- Abbreviation-safe sentence splitting ("St. Lawrence" had split in two).
- Unique wording ignores a wrong `occurrence` number. This was the real cause of compound splits being rejected and of the fallback overuse.
- Repeated evidence rows are merged in reports.
- Reference resolution carries over the referenced sentence's specifics.
- minimum/maximum/at least/at most claims are universal-scoped.
- Prompt rules: part-for-whole, no implied "only", and broader evidence supports a narrower stated case.

Live results, independently reviewed (see EVALUATION_RESULTS):
- Full script on build 66b55d18: 62/62 units accounted, 55/56 claims reviewed, 227 calls, all production notes and opinions excluded. Of 21 graded claims, 14 were correct, 4 were safe Insufficient misses and 3 were wrong. One wrong verdict marked false min-depth/width claims Supported (part-for-whole evidence).
- After the scope fix, the min-depth claim was correctly Contradicted. Fresh scope-trap and broad/narrow scripts were 8/8.
- Contradiction escalation (an unscoped Contradicted verdict needs independent Critic confirmation) turned all three re-tested false contradictions into Insufficient on segments 1 and 13.
- Remaining errors:
  - The marker-direction claim was Contradicted because the search model misread 33 CFR 62.49's "regardless of the aid's color" as "regardless of direction".
  - An ambiguous "Which was envisioned…" referent was resolved to the wrong noun.
  - Cape Cod's "taken over by the government in 1918" was judged Contradicted (defensibly Misleading).

## Invocation and approval boundaries

Fresh task ledger `b133f21d45114da9bc472c9ddb4eeba5`: the user authorized $6 cumulative on 2026-12-16 (see `authorization.md`). Across 15 guarded trials, ledger `b133f21d…` reserved $3.779100 (an upper bound; the actual invoice is unavailable) and is now retired. On 2026-12-17 the user added $4, for a task total of $10. Continuation ledger `bacedb605c024213b76c453da09591fd` was funded with the remaining $6.220900 (400 calls per run) and has reserved $5.760356, leaving $0.460544 (task total $9.539456 of $10). Historical ledgers (`59be2166…` and others) are unchanged. To rerun checks, use `PY=<python> bash .evals/run-live-validation.sh`; tags are single-use, so edit them first.

Preserve the configured three script research roles, citation safeguards and approval boundaries. Major architecture, production dependencies, live spend, destructive operations, commits, pushes and deployment require approval as specified in AGENTS.md.
