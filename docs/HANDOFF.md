# Research Studio handoff (tool-neutral: Codex or Claude Code)

Updated 2026-12-17 ~01:50 America/Toronto. This is the canonical resume point.
Read `AGENTS.md`, then this file, then `docs/PROJECT_STATE.md`. Read other docs,
reports and tapes only when a task needs them. Implementation and saved artifacts
are authoritative if prose disagrees. This file grants no spending authority.

## Which assistant you are

- **Codex**: development roles are `.codex/agents/{architect,developer,reviewer}.toml`;
  the autonomous loop is `.agents/skills/improve-research-studio/SKILL.md`.
- **Claude Code**: the same roles are in `.claude/agents/*.md`, loaded via `CLAUDE.md`.

Either way, the main conversation is the engineering lead. Delegate selectively,
assign file ownership, get independent review for correctness-critical changes,
and keep development agents offline (no paid API calls).

The historical role and skill text describes a three-cycle cap. For this work
stream the user instructed autonomous continuation until verified or blocked. That
does not reset ledgers or spending: follow the user's newest instructions.

## Where things stand

Research Studio fact-checks YouTube scripts. The three application roles are
Claim Extractor, Fact Checker (search then tool-free selection) and an independent
Critic. Python owns the inventory, provenance, budgets and the report.

1. **Original 150-word calendar script: done and live verified.** Two final-build
   runs scored 10/10 units and 7/7 claims correct. Details are in
   `docs/EVALUATION_RESULTS.md`.
2. **User's real script, "The Intracoastal Waterway"** (`.evals/icw/icw-actual-script.md`,
   the "Actual Script" section of the user's .docx: 1,510 words, 62 units).
   Expectations were pre-registered in `.evals/icw/icw-expected.json` before any run.
   - The full script ran as 13 guarded segments on an older build: 62/62 units
     accounted, 227 calls. Of 21 graded claims, 14 were correct, 4 were safe
     Insufficient misses and 3 were wrong.
   - Fixes since then were re-tested live only on segments 1, 6 and 13, plus four
     fresh short scripts. All re-tested false contradictions became Insufficient,
     and the false minimum-depth claim became Contradicted.
   - The latest build has **never run the whole script in one job**.
3. Latest build: digest of `cat *.py prompts/*.md` at the repo root is
   `b95099339cc29ad5…`. The full suite has 173 tests, all passing with one paid
   test skipped. The dev benchmark keeps exact parity at `--call-limit 96`
   (expected exit 1 from known legacy failures; count deltas `{}`).

Code changed in this work stream (pre-change copies are in
`.evals/pre-calendar-fix-backup-20261217/`): `scripts.py`, `script_stages.py`,
`script_phases.py`, `main.py`, `reporting.py`, `evals/replay.py`,
`evals/benchmark.py`, `prompts/{claim_extractor,script_selection,critic}.md`, and
the tests in `tests/test_calendar_regression.py` plus four adjusted existing tests.
The rationale for each change is in PROJECT_STATE and EVALUATION_RESULTS.

## Commands (run from the repo root)

Offline verification:
```sh
RUN_LIVE=0 .venv/bin/python -m unittest discover -q
.venv/bin/python -m evals.benchmark --split dev --call-limit 96 \
  --baseline .evals/benchmark-20261217T034507820395Z-6a7a389f.json
```

Product use on the user's Mac (normal CLI; no dollar guard, bounded by `--call-limit`):
```sh
OPENAI_MODEL=gpt-4.1-mini OPENAI_SELECTION_MODEL=gpt-4.1-mini OPENAI_REASONING_EFFORT= \
  .venv/bin/python main.py --file SCRIPT.docx   # or .md / .txt; script text only
```

Guarded paid trial: always prefer this for evaluation, because it enforces the
cumulative dollar cap and writes a uniquely named report, telemetry JSON and
sanitized tape into the ledger. Tags are single-use.
```sh
export OPENAI_MODEL=gpt-4.1-mini OPENAI_SELECTION_MODEL=gpt-4.1-mini OPENAI_REASONING_EFFORT=
f=.evals/icw/icw-actual-script.md
.venv/bin/python -m evals.loop live <LEDGER> --case icw-full --diagnostic-run <NEW-TAG> \
  --run-usd <USD> --call-limit 300 --trial-file "$f" --trial-sha256 "$(shasum -a 256 "$f" | cut -d' ' -f1)"
```
On a normal machine (the user's Mac, or Codex running there) a full ~230–300-call
run works in one process. In the Claude cloud sandbox, the device shell is a Linux VM
that kills processes after ~180 s and cannot use the macOS `.venv`. There, run
segments with `PY=<linux python> bash .evals/run-segment.sh NN TAG USD`, after
creating a Linux Python 3.13 venv from `requirements.txt` (e.g. with `uv`).

## Budget and ledgers (check before any paid call)

- The user authorized **$10 total** for this work stream ($6 on 2026-12-16, then
  $4 more on 2026-12-17).
- Retired ledger `.evals/loops/b133f21d45114da9bc472c9ddb4eeba5` reserved $3.779100.
- Active ledger `.evals/loops/bacedb605c024213b76c453da09591fd` has a $6.220900 cap
  and 400 calls per run. It reserved $5.760356, leaving **$0.460544**. That is too
  little for a full-script run (about $3.5–4.5 in reservations).
- Count the actual reservations with:
  `python -c "from pathlib import Path;print(sum(int(p.read_text()) for p in Path('.evals/loops/bacedb605c024213b76c453da09591fd').glob('live-*/request-*.cost'))/1e6)"`
- **Any further paid testing needs a new dollar ceiling from the user.** Record a
  new grant as a new ledger (`evals.loop start`, `grant-comparison`,
  `grant-standing --total-usd X --max-calls 400`) with an `authorization.md` quoting
  the user. Never reuse or reset old ledgers, and preserve all `.evals/` artifacts.
  Reservation figures are conservative upper bounds; the actual invoice is unknown.

## Web editor (added 2026-12-17)

`python -m webapp.server` (add `--demo` for fabricated, offline results) serves the
React editor from `web/dist`; rebuild with `cd web && npm run build`. See REFERENCE
(docs/REFERENCE.md) "Web editor" and ARCHITECTURE "Web editor". It has been exercised in demo mode
only; the first live use will be the user's own, on their key. The Comment
Discussion chat role is a user-approved exception to the three-role rule.
For streaming, `run_script` has an optional read-only `on_script` hook; the build
digest is now `a06ebc929d2652015…` (benchmark parity unchanged).

## Remaining work (prioritized)

1. **Full-script validation on the latest build.** Ideally the user runs the Mac
   CLI command above (it uses their key, outside this task's ledger). Otherwise run
   a guarded full trial after new authorization. Score it against
   `.evals/icw/icw-expected.json` (accept/wrong lists; ungraded items excluded) and
   record the result in EVALUATION_RESULTS.
2. **Blind second opinion.** The escalated Critic check (`script_stages.py`,
   `independent_contradiction_check`) still sees the checker's verdict and evidence.
   Hide those for escalated claims and ask it to seek evidence both ways. This
   would have caught the Cape Cod 1918 false contradiction.
3. **Ambiguous references.** "Which was envisioned in 1763…" resolved to the wrong
   noun. Options: flag ambiguous antecedents as unresolved instead of guessing, or
   strengthen the extraction review.
4. **Too many Insufficient results on true claims** (about 1 in 5; e.g. ICW length,
   St. Lawrence). Improve search queries and selection. Test on several fresh scripts
   with pre-registered answers.
5. **Verify evidence against real pages.** All passages are model-written search
   summaries, which is the root cause of the misread-regulation errors. Fetching
   pages and checking quoted spans is a design change and may need a dependency:
   **get user approval first**.
6. **Housekeeping.**
   - Trim PROJECT_STATE to about 1,000 words.
   - Abbreviation edge cases: "U.S." or "No." at a true sentence end merges two
     sentences.
   - Merged evidence rows drop the merged row's relevance text.
   - The `owed` admission gate is computed before contradiction escalation, so a
     tight call limit can leave an escalated claim Incomplete (fail-safe).
   - Optionally warn when an input looks like drafts or notes rather than a script.

## Rules to keep

- Never hardcode answers, edit expectations to pass, weaken provenance or
  qualifier checks, or hide defects with extra retries or calls.
- Pre-register expected results (with sources) before any live run, and keep them
  out of application input. Cases already used are development evidence, never
  "unseen".
- Preserve `research_report.incomplete.md` and `.evals/calendar-script-incomplete.md`
  (SHA-256 `24dda633…`). Normal CLI runs can overwrite the former; the latter is the
  archive copy.
- Commits, pushes, deployment, destructive operations, major design changes and new
  production dependencies need explicit user approval (`AGENTS.md`).

## Rejected approaches (do not retry without new evidence)

- Gating Contradicted on "non-summary" passages: every passage is a summary, so this
  would disable all contradictions.
- Accepting a lone Critic "full" spelling of a refutation without checker
  corroboration.
- A verbatim fallback with no guards; it is now limited to exclude pronoun-led,
  conditional, causal, framed and continuation units and overruled non-factual
  judgments.
- Skipping the conditional or causal fidelity review.
