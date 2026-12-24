# Architecture

Research Studio runs locally through [main.py](../main.py). User content and web content enter as untrusted data. The application is written in Python with Pydantic contracts and Markdown prompts, using the OpenAI Agents SDK.

## Research paths

| Path | Roles and flow |
| --- | --- |
| Interactive question | Researcher gathers sources, Fact Checker validates claims, Critic independently reviews and Research Manager selects the report content. This path retains its existing combined research and interpretation flow. |
| Script | Claim Extractor proposes assertions. A conditional extraction fidelity pass checks difficult source units. Fact Checker researches each claim, then selects evidence. The Critic independently reviews each claim and uses a fresh search for scopes requiring one. Python reconciles and renders the report. |

The conditional fidelity pass supports the Claim Extractor. The script workflow retains three research roles. Development agents in `.codex/agents/` are separate from the application.

## Script data and evidence

1. [scripts.py](../scripts.py) indexes the input, preserves original spans, constructs the inventory and meters SDK invocations. The application retains original wording alongside any normalized assertion and renders incomplete claims.
2. [script_stages.py](../script_stages.py) routes checks and reviews, scopes comparisons and exclusive assertions, and reconciles independent evidence. Plain review can share a call. In the two-phase path, batches finish their first-pass work before optional research follow-up starts. Required searches use [script_phases.py](../script_phases.py), with search and tool-free structured selection separately metered. A completed search with an empty passage catalog ends its phase with an empty evidence result. Scoped Critic review still requires its own search.
3. [sources.py](../sources.py) registers observed URLs, records where they were observed, and distinguishes search candidates from citation-associated note spans. The passage record ties an ID to the claim, attempt, source, span, and URL locator. Native annotation offsets are translated from their text part only when the final message's joined text exactly matches the notes. Conflicting citation targets on one line prevent binding. The search prompts request native citations or the generic Markdown label `Source`. Other Markdown link labels can contain material qualifiers and prevent binding.
4. [schemas.py](../schemas.py) defines strict claim, review and passage choice contracts. Selection uses the per-attempt catalog and Python checks the source and passage ID pair before binding the evidence. For recognized simple exclusivity claims, a decisive passage must match a complete witness sentence with the comparison class and qualified predicate intact. The matcher rejects literal class decorations of the original subject as distinct witnesses. Other aliases, paraphrases, and semantic entailment remain limitations. Passage text is generated search commentary, and wording remains unverified.
5. [reporting.py](../reporting.py) renders provenance, coverage and warnings. A reviewed claim can have an Insufficient evidence verdict, including when a completed follow-up remains inconclusive. A claim missing required processing is Incomplete. Successful and incomplete script outputs have distinct filenames.

[Evaluation results](EVALUATION_RESULTS.md) describes the synthetic production-path tests and the historical live outcomes. [Recorder and replay](../evals/replay.py) preserve citation offsets and reject mismatched requests, malformed rows and exhausted tapes after application recovery. The tapes are unsigned and support reproducibility with trusted local artifacts.

## Web editor

[webapp/server.py](../webapp/server.py) is a standard-library HTTP server bound to 127.0.0.1. It rejects foreign Host and Origin headers so other sites cannot start paid work. All checks and chats run on one long-lived event loop (the SDK's shared HTTP client is bound to it). A check passes `run_script` an `on_script` hook; the server keeps the live ScriptRun and re-serializes it on each agent call (on the loop thread, between calls), so the editor shows pending claims and preliminary verdicts while it runs. Then [webapp/serialize.py](../webapp/serialize.py) turns the finished ScriptRun into comments with UTF-16 offsets (JavaScript indexing), exposing only reviewed findings and validated evidence URLs. A re-check sends the paragraph (line) containing a comment as a new script and replaces the comments in that range. [webapp/chat.py](../webapp/chat.py) is the Comment Discussion role: structured reply, optional web search, no verdict field. Python drops reply sources not observed in that turn's search or already in the comment's evidence. `--demo` uses [webapp/demo.py](../webapp/demo.py), which fabricates labeled results without network access.

The React app in [web/](../web/) keeps the document, comments and chat threads in local storage. [anchors.ts](../web/src/anchors.ts) moves comment anchors through edits (single changed region), marks a comment outdated when its sentence text changes, and carries a discussion to the overlapping comment after a re-check.

## Reference documents and MCP

[library.py](../library.py) reads attached files (.pdf, .docx, .txt, .md), repairs typesetting (split words, ligatures), removes links that carry credentials, and splits the text into passages of up to 600 characters that never cross a heading. Continued sections repeat a sentence, and continued tables their column names. Passages are ranked for each claim by embedding similarity and BM25, fused by reciprocal rank, and must clear a minimum score. Each claim gets at most 2 passages and each Fact Checker batch at most 24,000 characters. An embedding failure turns embeddings off for that run and falls back to words; the report, editor and MCP answers say so.

In [agentic.py](../agentic.py), batches with passages use `document_checker`: the same Fact Checker with [extra instructions](../prompts/agentic_documents.md) and a `passages` output field. Batches without passages use the unchanged agent and payload. The Critic never receives passages. Python drops passage IDs it did not supply and attaches its own copy of the text. A document counts toward the `documented` label, never `confirmed` or `sourced`. The editor holds documents in process memory only.

[mcp_server.py](../mcp_server.py) exposes agentic mode over MCP (stdio): `start_check`, `get_check`, `get_report`, `cancel_check`, `list_documents` and `search_documents`. Documents are set at launch with `--docs`. No tool takes a path. `get_check` waits up to 45 seconds for the result, so a client needs few calls, and long reports come in parts. Launch problems are returned by the tools, because clients do not show why a server exited. One check runs at a time, up to `--max-checks` per session (default 5).

## Settings and limits

[orchestrator.py](../orchestrator.py) reads `OPENAI_MODEL` (fallback `gpt-4.1-mini`), optional `OPENAI_SELECTION_MODEL` (inherits application model), and optional `OPENAI_REASONING_EFFORT`. These apply to application API calls. Codex development model and effort come from a separate configuration.

Question mode budgets up to seven invocations. Script mode enforces a maximum and default of 96 invocations, configurable downward. First-pass cost depends on extraction fidelity checks, the number of scoped reviews, ordinary review batches, and whether each required search returns a selectable passage. Application call limits count invocations, while a guarded evaluation additionally constrains API requests. See [README](../README.md) and [evaluation guide](../evals/README.md).
