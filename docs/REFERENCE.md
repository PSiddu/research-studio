# Research Studio: technical reference

Detailed behaviour, limits and evaluation commands. For an overview, see the [README](../README.md).

Research Studio researches questions and fact-checks YouTube scripts. It tracks
evidence, citations and review coverage for each claim and writes a local Markdown report.

For a fresh development session, start with [project state](PROJECT_STATE.md).
Use [architecture](ARCHITECTURE.md), [decisions](DECISIONS.md),
[roadmap](ROADMAP.md) and [evaluation results](EVALUATION_RESULTS.md)
when relevant.

Use a Python virtual environment (tested with Python 3.15.2). Install the pinned
packages with `python -m pip install -r requirements.txt`. Configure
`OPENAI_API_KEY` in your environment or an untracked local `.env`. Optionally
set `OPENAI_MODEL` (code fallback `gpt-4.1-mini`). The installed environment
or local .env can override it. Configure reasoning effort with
`OPENAI_REASONING_EFFORT` when the selected model supports it. The model must support hosted
web search, source inclusion and structured outputs. Run `python main.py`
and enter a research question in an interactive terminal. Live runs incur API charges.
Only successful reports replace `research_report.md` in the current directory.

In question mode Python runs Researcher, Fact Checker, Critic and Research Manager in sequence.
The first two stages each require a completed search with source metadata.
The Critic may request one further full research and review pass preserving
the claim IDs and text. Each invocation has a 120-second deadline and four
SDK turns. Question mode permits at most seven invocations. These limits do not cap billed tokens
or individual hosted search calls within a turn.

The application checks all response items for search actions. A call ID and
status establish execution only. Candidate URLs absent from completed search
records are removed and counted. Unobserved final evidence blocks publication.
Source matching normalizes common tracking parameters, host case, default ports and PDF page locators. A URL match
does not establish that the source supports the claim. The Critic assesses
this relationship. The Manager selects and orders reviewed claims by ID,
and Python renders the final findings with their inline sources. Save or
inspect the returned Run object for full per-stage source lists. The report
contains only the call metadata and evidence used. Treat model-generated prose,
titles, passages and links as untrusted. Verify important claims manually.

## Thorough mode (three agents, default)

The editor's default check, and `python main.py --file script.docx` on the command line, runs three AI agents on a strong model (`gpt-6.2-sol` by default; override with `OPENAI_STRONG_MODEL`):

1. A **Claim Extractor** lists every factual claim with its exact wording.
2. **Fact Checkers** research the claims in parallel with web search.
3. An independent **Critic** re-checks every claim at the same time, without seeing the Fact Checkers' verdicts. Disagreements are flagged as "Checks disagree".

Python locates every claim in your text, labels sources the model's own search did not return as "unverified", and enforces a call limit. A 1,500-word script takes about 10 calls. The original sentence-by-sentence pipeline is still available as `--mode legacy`.

## Quick mode

The editor's default check, and `python main.py --quick --file script.docx` on the command line, uses a strong model (`gpt-6.2-sol` by default; override with `OPENAI_STRONG_MODEL`):

- One call checks the whole script with web search.
- Every quoted claim is located in your text.
- Cited pages are marked "unverified" unless the model's own search returned them.
- One blind second call re-checks every claim marked false or misleading, and disagreements are flagged.

It normally takes 2 calls and a few minutes. The original claim-by-claim pipeline is still available as Thorough mode (⚙ in the editor, or omit `--quick`).

## Web editor

A local, Google Docs-style editor for scripts. Paste or type a script (or open a
.docx, .txt or .md file), press **Check facts**, and each factual claim gets a
highlighted comment in the margin with its verdict, explanation, suggested fix,
sources and the independent reviewer's notes. Reply to any comment to discuss
that claim with the research assistant. It can search the web, but never
changes a verdict itself; when it thinks a verdict may be wrong it offers a
**Re-check**, which reruns the full pipeline on that paragraph. Editing a
checked sentence marks its comment as outdated. Results stream in while a check runs:
claims appear as "Checking…" and fill in with preliminary verdicts, which can still
change until the check finishes.

```sh
cd web && npm install && npm run build && cd ..   # once, and after frontend changes
.venv/bin/python -m webapp.server                 # then open http://localhost:8765
```

Add `--demo` to try the interface with fabricated results and no API calls.
Real checks and chat messages use `OPENAI_API_KEY` and incur charges; the
settings menu caps AI calls per check (default and maximum 400). The server
listens on 127.0.0.1 only and refuses requests from other sites. Documents,
comments and chats are kept in the browser's local storage, not on the server.
For frontend development run the server, then `cd web && npm run dev`
(http://localhost:5173, which forwards /api to the server). Frontend tests:
`cd web && npm test`.

## Full-script verification

Use any of these commands from the project directory.

- `python main.py --file script.md` reads a UTF-8 .md, .markdown or .txt file, or a Word .docx
  (paragraph text only). Put only the script you will read in the file: drafts, notes, source
  lists and music credits are fact-checked too and add calls.
- `python main.py --stdin` accepts multiline text. Finish with Ctrl-D on a new line.
- `python main.py < script.txt` automatically treats piped input as a script.

Question and script input are checked for credential-bearing HTTP(S) URLs
before any model request. Remove private information before use. These
checks detect common URL credential patterns, not all sensitive data.
The CLI prints a receipt before sending accepted text to the configured API. Scripts
over 100,000 characters or containing a URL over 1,800 characters are
rejected before model calls, without truncation. Both output filenames are
reserved in the working directory to protect the input file. Avoid private data.
The tool-free Claim Extractor reads up to eight indexed units per call.
Python splits lines at sentence boundaries and chunks long passages at
1,800 characters. This heuristic can split abbreviations or depend on context
outside a batch. Every unit needs a disposition. Omitted, duplicated or
invalid units get one retry and appear as unaccounted if unresolved.
When both assertion and wording exactly reproduce a single atomic source
unit, Python accepts it directly. This shortcut is conservative about
compound subjects, punctuation, conditional language and causal connectors. Otherwise a
tool-free Extraction Reviewer compares proposed assertions and
exclusions against the full units, checking omitted clauses, changed
qualifications and unsupported additions. Extraction is truth-neutral.
False claims, negations, quantifiers, causal links and their components must
survive for fact-checking. The reviewer must cite an exact source phrase
and, for a changed assertion, an exact proposed phrase and assertion index.
An invalid review retries only the reviewer. A valid mismatch permits one
re-extraction. Unresolved proposals appear separately and receive no claim ID.
Both textual comparison and extraction can still miss semantic errors.
Exact wording must match the source at the specified occurrence. Character
offsets count Unicode code points, starting at zero and excluding the end.
The normalized assertion may clarify pronouns. Several assertions may share
a compound source span, and repeated occurrences retain separate IDs.

The script workflow permits up to 192 indexed units and 400 agent invocations
total, including extraction, independent review, follow-ups and recovery. A
1,500-word script (~60 units) used about 230 calls in live testing. Set a lower
ceiling with `--call-limit 120` (allowed range 1–400). The CLI has no dollar
guard; the call ceiling is the cost bound. A progress line is shown on a terminal. The report
records each stage attempt, unit or claim IDs, errors, retries, search IDs
and remaining calls.
Over-limit unit counts yield an incomplete report and no model calls.
Exhaustion records remaining units or claims as incomplete. These limits
count agent invocations, not individual billable requests or tokens.

Python assigns sequential IDs in source order. For live scripts the Fact Checker
searches separately for each claim, then selects a source and passage ID in a
tool-free structured call. Passage text comes from citation-associated search
notes and carries unverified wording. Scoped Critic reviews use the same two steps with an independent
search. The Critic search uses the original assertion or its scope question
without the checker's verdict.
Both steps count against the agent budget. A completed search with an empty
passage catalog records an empty evidence result without calling the selector.
Ordinary Critic reviews can still share a call across claims in a group of four.
Use a 20-call ceiling for the five-claim evaluation. The offline benchmark keeps its
historical 96-call ceiling for comparability. Selection formatting failures get one retry
against the same research notes without repeating the search.
Set OPENAI_SELECTION_MODEL to compare a different structured selection model.
By default both steps use OPENAI_MODEL. The development benchmark's offline
fixtures simulate the earlier combined verifier. The separate recording and
replay path exercises the two-phase protocol with saved SDK-shaped responses.
A Critic request for additional evidence permits one full follow-up for the
affected claims after first-pass work across the script. A completed review
that lacks enough evidence can yield Insufficient evidence. A claim with
missing required processing is Incomplete. The coverage counts refer to the last validated pass and exclude
abandoned attempts. Search activity includes all attempts. Python builds the summary from reviewed IDs in source order and renders every extracted ID once in source order, including
failed IDs with the stage and reason. Missing units, no claims, or failed
claims yield a nonzero exit and `research_report.incomplete.md`, preserving the
last successful report. A complete report means pipeline coverage, not proof
that the model identified every factual proposition.

Script mode uses English-language patterns to flag exclusivity, universal
statements, comparisons, rankings, absolute assertions and causal claims.
The Critic receives a separate required-search invocation per flagged ID.
A missing completed search makes the claim incomplete. Support requires
full-scope assessments and direct evidence from both Fact Checker and Critic.
A directly refuting counterexample from the Critic's own observed search
changes the verdict to Contradicted. Partial evidence cannot justify a
definitive verdict. Scope detection is heuristic. The model still judges
whether a source actually entails a claim. Search metadata cannot prove it.

The script source registry exists in memory for one run. Stable S IDs
reference URLs observed in completed searches, URL citation annotations,
and completed open-page or find-in-page actions. An annotation or page
action alone cannot satisfy a mandatory search. Every source use records
its claim, stage, attempt and whether it was observed then or inherited.
Only IDs already visible in that claim's input catalog can be reused.
The registry retains original observed links and normalizes host case,
default ports, known tracking parameters and PDF page fragments for matching.
PDF page numbers are separate locators. Other paths, queries and fragments
remain significant. Rejected references generate sanitized diagnostics
and do not discard valid siblings. Missing support lowers the verdict to
Insufficient evidence. Inherited evidence alone cannot establish an
independent counterexample.

Source accounting lists explicit HTTP(S) links by location. A URL in a unit
is a possible citation for its assertions. Python determines its presence
from source offsets and its observed status from completed batch searches.
Script reports omit model-written citation-status labels. Original wording
is displayed as escaped preformatted text, preserving internal spacing. The workflow does not resolve
footnotes or infer support from proximity. Independently observed URLs show
their search stages and whether they also appear in the script. Search metadata
cannot authenticate quotations. All passages remain unverified verbatim.

## Verification

- `python -m unittest discover -v` runs offline tests with simulated responses.
- `RUN_LIVE=1 python -m unittest tests.test_live -v` runs one paid Researcher
  smoke test and prints real search call status and source counts.
- `python -m evals.script_coverage` checks the multi-paragraph Columbian Exchange
  fixture with 13 manually specified assertions. Its placeholder URL and mocked
  evidence test pipeline behavior only. Add `--live` to pay for extraction
  only. Exact recall compares wording and source units, counting repetitions.
- `python -m evals.script_coverage --fixture three_claims` checks the original
  three-sentence input. `python -m unittest tests.test_three_claims -v`
  simulates five calls and zero retries with observed sources, then tests
  rejected and inherited sources separately. These are control-flow checks, not live accuracy results.
- `python -m evals.script_coverage --fixture linguistics` checks a reconstructed
  10-unit, 23-assertion script. Labels describe the author's propositions,
  including false ones. They are not verified factual verdicts. Run
  `python -m unittest tests.test_linguistics -v` for simulated failures, scope
  challenges and retry checks. All examples use mocked searches. The paid
  model-based extraction evaluation is disabled unless `--live` is provided.
- `python -m evals.run_evals` validates the seed cases offline.
- `python -m evals.run_evals --live --grade` runs all paid workflows and prompts
  for manual source grading. Omit `--grade` for unattended verdict evaluation.
  The command exits nonzero for workflow failures, missed claims, incorrect
  verdicts or negative grades. It never overwrites the CLI report.

The five seed labels are provisional, not human-validated benchmarks. Review
them before adopting quality thresholds. Exact wording measures preservation of
input claims, so a paraphrase counts as a miss. Evidence relevance uses only
manually graded items. Offline tests exercise safeguards and hostile content
handling, but cannot prove model resistance to prompt injection or factual accuracy.

## Optional factual evaluation

`python -m evals.linguistics_factual` is disabled by default. Adding `--live`
runs the full paid script workflow in memory. Use `--call-limit` to lower
the ceiling. No CLI reports are written. The exit status checks completion,
the Quebec exclusivity verdict, an independent Critic search, and a
New Brunswick counterexample referencing section 16(2) in observed evidence.
This targeted regression check uses textual markers. It cannot verify the
actual source contents or measure general factual accuracy. Agent calls,
retries, and completed search counts are usage indicators, not dollar costs.
Offline unit tests exercise the evaluator against simulated responses only.

Scoped claims with unresolved contrary evidence from current or earlier
research cannot receive a Supported verdict. A Critic counterexample must
have both a matching assessment and direct refuting evidence. Partial context
alone cannot establish a Misleading verdict. Work prevented by the call
ceiling appears as unstarted and does not count as a failed model invocation.

A scoped Misleading verdict requires both Fact Checker and Critic to select
`qualified` with direct, full-scope `qualifies` evidence for the material
limitation. Conflicting evidence prevents this verdict. The Critic must
independently evaluate whether the evidence addresses the same condition.

## Autonomous improvement

Start a fresh Codex session in this repository and read [project state](PROJECT_STATE.md)
before selecting a workflow. For a new qualifying task without an active
invocation, use the improvement skill with the following instruction.

```text
$improve-research-studio Run the offline improvement loop. Use up to three cycles. No paid API calls.
```

Or start it from a terminal in the project directory. Keep the single quotes
so the shell passes the skill name intact.

```sh
codex exec --sandbox workspace-write -C "$PWD" '$improve-research-studio Run the offline improvement loop. Use up to three cycles. No paid API calls.'
```

Delegation follows the task scope and AGENTS.md. The application runs offline
evaluations by default.
The lead uses one invocation ID from `python -m evals.loop start` and
`python -m evals.loop begin ID` before each implementation pass. Cycle tickets
and paid case reservations are kept under `.evals/loops/`. The ledger rejects
a fourth cycle and refuses paid work by default. It does not control other
shell commands. Follow the skill for authorization and live reservations.
An invocation budget does not bound billable tokens, tools or dollars.

### Run the checks directly

```sh
RUN_LIVE=0 .venv/bin/python -m unittest discover -v
.venv/bin/python -m evals.benchmark --split dev
.venv/bin/python -m evals.benchmark --case three_claims --call-limit 16
```

The benchmark runs the script pipeline with simulated SDK responses by default.
It leaves the CLI reports untouched. Exit 0 means the configured checks passed,
1 means measured failures with an artifact, and 2 indicates a configuration or
runner problem. The three-claim replay deliberately retains reported evidence
errors. Inspect the failures even when all claims were processed.

The runner prints a new path under `.evals/` and automatically compares to
the latest compatible JSON in that directory. For a pinned comparison,
pass `--baseline` followed by the path printed on the initial run, keeping
the same case selection, mode, model and limits. Use
`.venv/bin/python -m evals.benchmark --split holdout` once after tuning.
See [evaluation design and known defects](../evals/README.md) for interpretation.
