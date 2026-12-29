# Research Studio

**A multi-agent AI fact-checker for YouTube scripts.** Paste a script into a Google Docs-style editor. A team of AI agents pulls out every factual claim, researches the claims on the web in parallel, and has an independent critic check its work. Each claim comes back as a margin comment with a verdict, a suggested fix and sources, and you can open a chat about any comment. Attach your own documents and the agents consult them too (**RAG**), or run it from Claude and other AI clients through its **MCP server**.

![Python](https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-7-3178C6?logo=typescript&logoColor=white)
![OpenAI Agents SDK](https://img.shields.io/badge/OpenAI_Agents_SDK-0.27-412991)
![Tests](https://img.shields.io/badge/tests-267_offline_%2B_9_frontend-brightgreen)

> **About two minutes and $0.23 for a 1,500-word script.** On a script with a pre-registered answer key, it caught the script's real errors and never marked a false claim as true.

---

## The problem

Educational YouTube scripts are full of checkable facts: dates, distances, records, laws, "the first", "the only", "the largest". Checking them by hand takes hours, and pasting a script into a chatbot has three problems:

- It skims long scripts and quietly skips claims.
- It cites sources it never actually opened.
- Nothing checks its work.

Research Studio treats fact-checking as a **workflow with roles, evidence and accountability**, not as a single prompt.

## How it works

```mermaid
flowchart LR
    S[Script] --> E["🧾 Claim Extractor<br/><i>lists every factual claim<br/>with its exact wording</i>"]
    E --> P{{"Python<br/>checks each sentence number,<br/>anchors exact offsets,<br/>removes duplicates"}}
    P --> F1["🔎 Fact Checker<br/>claims 1–25"]
    P --> F2["🔎 Fact Checker<br/>claims 26–50"]
    P --> C["⚖️ Critic<br/><i>blind: never sees<br/>the Fact Checkers' verdicts</i>"]
    F1 --> R{{"Python<br/>reconciles verdicts,<br/>checks source provenance,<br/>tracks cost"}}
    F2 --> R
    C --> R
    R --> UI["📝 Editor<br/>margin comments,<br/>live progress, per-claim chat"]
```

| Role | Job | Tools |
|---|---|---|
| **Claim Extractor** | Reads the whole script and lists every checkable claim and the numbered sentence it comes from. Skips opinions, jokes, production notes and links. Stays *truth-neutral*: a false claim must still be extracted exactly as written. | None (structured output) |
| **Fact Checkers** | Research batches of claims **in parallel**. Each returns a verdict (*Supported / Contradicted / Misleading / Insufficient evidence / Non-verifiable*), a one-line explanation, a suggested correction and sources. | Web search, plus passages from your documents if attached |
| **Critic** | Independently reviews **every** claim at the same time as the Fact Checkers, **without seeing their verdicts**, and is told to look for reasons a claim is wrong. | None (its own knowledge) |
| **Comment Discussion** | Each margin comment has its own chat. It can search the web and offer to re-check a paragraph, but **cannot change a verdict**. | Web search |

Python (not an LLM) runs the orchestration. It schedules the agents, enforces call limits, checks every quote and source, and decides what each disagreement means.

## Why agentic, and why that matters

**1. Specialized roles do better than one prompt that does everything.**
One prompt asked to find every claim *and* research it *and* judge it tends to skim. Splitting the work means:
- the Extractor's only job is coverage, so no claim gets quietly skipped;
- each Fact Checker gets a small batch it can actually research;
- each role has its own short, testable instructions (see [`prompts/`](prompts/)).

**2. Independent verification, like a newsroom.**
The Critic is *blind*: its input contains only the script and the claims, never the Fact Checker's conclusion. Because it can't anchor on the first answer, a disagreement actually means something:
- when the two agree and the Fact Checker's own search found a supporting source, the claim is shown as **confirmed**;
- when one calls a claim true and the other calls it false, the editor shows **"Checks disagree"** and asks you to look, instead of quietly picking one.

**3. Parallelism makes it fast.**
The Fact Checkers and the Critic run concurrently. A 1,500-word script finishes in about 2 minutes, down from 20+ minutes in the first, sequential version of this project.

**4. Bounded autonomy.**
The agents decide what to search and how to judge it, but they work inside limits set in code:
- a cap on AI calls per run;
- a cap on searches per call;
- timeouts on every call;
- validated structured outputs, with one automatic retry when an agent skips a claim.

If something fails, the claim is marked *Not finished* with the actual cause (for example "OpenAI's rate limit was reached"), not a silent gap.

## Engineering highlights

- **Document retrieval (RAG) that stays honest.** Attach PDFs, Word files or notes and each claim is matched to its closest passages with hybrid search: OpenAI embeddings for meaning and BM25 for exact words, combined with reciprocal rank fusion. On 14 held-out questions hidden among 350 passages, the right one ranked first every time. Passages follow the document's headings, tables keep their column names, and words split across PDF lines are rejoined. Python accepts only passages it actually supplied and quotes them word for word. Your own notes aren't an independent source, so they never earn a "confirmed" label by themselves, and the Critic never sees them. If embeddings fail, search falls back to exact words.
- **MCP server.** Claude, or any MCP client, can start a check, follow its progress, read the report and search your documents. No tool accepts a file path, one check runs at a time, and each session has a check limit.
- **Source provenance checks.** Models sometimes invent sources. Python compares every cited URL with the search results the model *actually received* in that same call and labels any other source "unverified". Agreement counts as "confirmed" only when a source that genuinely supports the verdict was observed.
- **Sentence-number anchoring, checked by code.** Every agent sees the script once, with numbered sentences. The Extractor names a claim's sentence instead of copying it out, which cut its output by a third and extraction time from 41 s to 28 s. Python validates every number against the script and falls back to matching the claim's wording only when a number is missing; an earlier "auto-correct" step was removed after live runs showed it misplaced claims the Extractor had placed correctly. Outline and note lines that restate a checked claim are labelled "Same claim as Cn" instead of looking unchecked.
- **Graceful rate limiting.** A shared throttle pauses the whole run and halves its concurrency when OpenAI returns a rate limit, then retries with jittered backoff. Throttled requests aren't billed, and an empty account is reported immediately rather than retried.
- **Cost engineering.** The cost per script went from **$0.66 to $0.23** while every claim stayed covered:
  - lower reasoning effort where it doesn't affect accuracy;
  - larger batches, capped searches and shorter structured outputs;
  - duplicate claims checked only once;
  - the script sent once with numbered sentences, instead of copied quotes and overlapping excerpts.

  Every call's token usage is turned into a live cost readout in the editor.
- **Live streaming UI.** Claims appear as *Checking…* comments right after extraction and fill in as verdicts arrive. A progress bar estimates time left from measured timings, so it never shows 100% early.
- **Evaluation with a spending guard.** Live tests run through a guard that books each API request's worst-case cost before sending it, enforces a budget, and records the real cost afterwards. Results are scored against **pre-registered answer keys** that the agents never see.
- **Offline-first tests.** 267 Python tests and 9 frontend tests run against simulated SDK responses. The test package blocks all network access, so no test can make a paid call. A benchmark keeps exact parity checks on the original pipeline.
- **Security-minded.**
  - The server listens on localhost only and rejects requests from other sites.
  - Script text and web pages are treated as untrusted data in every prompt.
  - Inputs containing URLs with embedded credentials are rejected.
  - Logs contain error types, token counts and costs, never script text.

## Results

These were measured on a 1,500-word script about the Intracoastal Waterway, scored against a 21-item answer key written before any run. It is one script, so treat these as indicative rather than a benchmark.

| Version | Graded claims correct | Time | Notes |
|---|---|---|---|
| v1: sentence-by-sentence pipeline on a small model | 14 / 21 (3 wrong) | 20+ min | ~230 sequential calls |
| **Current: three agents (default)** | **16 / 21** (1 arguable wrong), no false claim marked true | **~1.5 min** (est.) | **4 calls, $0.23** |
| Quick mode (one strong-model pass + blind second check) | 19–20 / 21 | ~3.5 min | about $0.25 |

The three-agent mode's misses lean *cautious*: it rates a claim "Misleading" or "Insufficient evidence" rather than approving something false. Full write-ups are in [`docs/EVALUATION_RESULTS.md`](docs/EVALUATION_RESULTS.md).

### How the design evolved

The first version used a cheap model, checked one sentence at a time and made about 230 sequential calls. It was slow and still wrong on 3 of 21 graded claims. Instead of guessing what to fix, I **measured**: a single call to a strong model beat the whole pipeline. That pointed to the model and the size of each request as the bottlenecks, not the multi-agent design itself. So I kept the roles and moved them to a strong model:
- whole-script extraction instead of sentence-by-sentence;
- batched, parallel research;
- a blind Critic in place of sequential review.

Each change was checked with an offline benchmark and a budgeted live test, then reviewed independently. The reasoning behind each choice is in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Quick start

**Requirements:** Python 3.15, Node 22.6+, and an OpenAI API key with access to a model that supports web search.

```sh
git clone https://github.com/PSiddu/research-studio.git
cd research-studio
python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
echo 'OPENAI_API_KEY=sk-...' > .env

cd web && npm install && npm run build && cd ..
.venv/bin/python -m webapp.server        # open http://localhost:8765
```

Try the interface without an API key or any spending:

```sh
.venv/bin/python -m webapp.server --demo  # fabricated, clearly labeled results
```

Or use the command line, which writes a Markdown report:

```sh
.venv/bin/python main.py --file script.docx              # three agents (default)
.venv/bin/python main.py --file script.docx --careful    # Fact Checkers reason more carefully
.venv/bin/python main.py --file script.docx --mode quick # one-pass check + blind second check
.venv/bin/python main.py --file script.docx --docs notes.pdf brief.docx  # consult your documents
.venv/bin/python main.py --file script.docx --mode legacy  # original sentence-level pipeline
.venv/bin/python main.py --stdin < script.md               # read the script from standard input
```

`--call-limit N` caps the AI calls in any mode (up to 400). The command line has no dollar cap of its own, so the call limit is the spending bound.

### Reference documents

In the editor, press **References** and attach `.pdf`, `.docx`, `.txt` or `.md` files. They're used in the default three-agent mode. Their text is sent to OpenAI for embedding, and the closest passages go to the Fact Checkers. The editor keeps files in memory until the server restarts. Scanned PDFs without text aren't supported.

### Use it from Claude (MCP)

**Claude Code** (desktop app or terminal): open this folder. The included [`.mcp.json`](.mcp.json) offers the `research-studio` server; approve it when asked. To use it from other folders too, with the `claude` command installed, run this from the project folder:

```sh
claude mcp add --scope user research-studio -- "$PWD/.venv/bin/python" "$PWD/mcp_server.py"
```

**Claude Desktop chat:** go to Settings → Developer → Edit Config, add this with your own full paths, then restart the app:

```json
{
  "mcpServers": {
    "research-studio": {
      "command": "/full/path/to/research-studio/.venv/bin/python",
      "args": ["/full/path/to/research-studio/mcp_server.py"]
    }
  }
}
```

Then ask Claude to fact-check a script. To attach documents, add `"--docs", "/full/path/to/notes.pdf"` to `args`. To change the limit of 5 checks per session, add `"--max-checks", "2"`. Checks use the OpenAI key in this project's `.env`.

### Check modes

| Mode | What runs | Best for |
|---|---|---|
| **Thorough · 3 agents** (default) | Extractor → parallel Fact Checkers + blind Critic | Every claim researched and independently reviewed |
| Careful checking (toggle) | Same, with more reasoning for the Fact Checkers | Slower; in testing, not measurably more accurate |
| Quick | One strong-model pass + blind re-check of flagged claims | Lowest number of calls |
| Legacy (CLI / API) | The original sentence-level pipeline with strict evidence contracts | Benchmarks and research |

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | — | Required for real checks |
| `OPENAI_STRONG_MODEL` | `gpt-6.2-sol` | Model for all three agents and quick mode |
| `OPENAI_STRONG_EFFORT` | `medium` | Default reasoning effort for strong-model calls (some roles use less) |
| `OPENAI_CHECKER_EFFORT` | `low` | Fact Checker reasoning effort (`medium` = careful) |
| `OPENAI_MODEL` | `gpt-4.1-mini` | Comment chat and legacy pipeline |
| `OPENAI_SELECTION_MODEL`, `OPENAI_REASONING_EFFORT` | `OPENAI_MODEL`, none | Legacy pipeline: evidence-selection model and reasoning effort |

## Project structure

```
main.py             Command-line entry point for every mode; writes a Markdown report
agentic.py          Three-agent orchestration: extraction, parallel research, blind review
library.py          Reference documents: reading, passages, hybrid retrieval
mcp_server.py       MCP server for Claude and other AI clients
quick.py            Shared building blocks: agents, anchoring, throttle, cost, reports
orchestrator.py     Agent invocation with timeouts and sanitized errors
scripts.py          Script input (.docx/.md/.txt), sentence indexing, call budget
script_parts.py     Splitting a script into independently checked parts
validation.py       Shared safety checks: URLs, provenance, publication rules
schemas.py          Structured-output contracts shared by the agents
script_stages.py    Legacy pipeline: per-claim stages, retries and reconciliation
script_phases.py    Legacy pipeline: search, then tool-free evidence selection
sources.py          Legacy pipeline: source and passage tracking
reporting.py        Markdown report rendering
prompts/            One Markdown instruction file per agent role
webapp/             Local HTTP API, job runner, streaming snapshots, comment chat
web/src/            React + TypeScript editor (comments, chat, progress, settings)
evals/              Benchmarks, answer-key scoring, budget-guarded live runs
tests/              Offline test suite (network blocked)
docs/               Architecture, decisions, evaluation results, technical reference
```

## Testing

```sh
RUN_LIVE=0 .venv/bin/python -m unittest discover   # 267 offline tests, ~10 s
cd web && npm test                                 # frontend tests
.venv/bin/python -m evals.benchmark --split dev    # offline pipeline benchmark
```

## Limitations

- Accuracy has been measured on one script with an answer key. More scored scripts would make the numbers more reliable.
- Model-written source notes are summaries, not verified quotations, so check important claims yourself.
- Document retrieval was measured on small labelled sets (20 questions for tuning, 20 held out) among about 350 passages, not on very large collections. PDF tables are read as plain text, and scanned pages are skipped with a warning.
- The Extractor skips personal anecdotes ("our trip took five days"), so those are not checked against your documents.
- The Critic works from its own knowledge to keep costs down. It can flag disagreements but can't add new evidence.
- It runs locally and is not set up for hosted deployment.

## Documentation

- [Architecture](docs/ARCHITECTURE.md): components, data flow, evidence rules
- [Decisions](docs/DECISIONS.md): what was chosen, what was rejected, and why
- [Evaluation results](docs/EVALUATION_RESULTS.md): every scored run, with costs
- [Technical reference](docs/REFERENCE.md): detailed behaviour, limits and evaluation commands
