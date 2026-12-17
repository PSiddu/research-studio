---
name: improve-research-studio
description: Evaluate, diagnose, repair and independently verify Research Studio using a resource-conscious, bounded and adaptive engineering workflow.
---

# Research Studio Improvement Workflow

## Objective

Improve factual accuracy, claim coverage, citation grounding, reliability and execution efficiency without unnecessary architectural complexity or resource consumption.

AGENTS.md governs engineering requirements, approval boundaries, evaluation integrity and budget authorization.

## 1. Initialize Context

- Read AGENTS.md and docs/PROJECT_STATE.md.
- Load additional documentation only when relevant.
- Inspect current changes, relevant implementation files and existing evaluation artifacts.
- Reuse confirmed findings, execution traces and comparable baselines.
- Avoid repeating repository-wide inspections or previously unsuccessful investigations.
- Distinguish confirmed causes from hypotheses.

## 2. Select Execution Mode

Choose the least resource-intensive mode that satisfies the task and AGENTS.md.

### Mode A: Routine Maintenance

For minor fixes, documentation, configuration changes and straightforward debugging:

- The engineering lead performs the work directly.
- Do not invoke subagents unnecessarily.
- Run targeted offline verification.
- Escalate if significant uncertainty or correctness risk emerges.

### Mode B: Targeted Improvement

For localized reliability issues and bounded implementation changes:

- Diagnose the failure using existing evidence and offline reproduction.
- Define a small, testable change and acceptance criteria.
- The lead may implement minor changes directly.
- Delegate substantial implementation work to the developer when useful.
- Obtain independent reviewer verification for significant or correctness-critical changes.
- Invoke the architect only when architectural uncertainty warrants escalation.

### Mode C: Deep Investigation

For significant failures, unexplained regressions, architectural uncertainty or complex evidence-validation problems:

- Have architect and reviewer investigate independently in parallel.
- Wait for both investigations.
- Consolidate findings and distinguish confirmed causes from hypotheses.
- Define a targeted implementation and regression test task.
- Reserve an improvement cycle before implementation.
- Delegate substantial changes to the developer.
- Have the reviewer independently inspect the implementation and actual results.
- Resolve concrete defects within the remaining cycle allowance.

Execution modes must not bypass mandatory investigation or review requirements in AGENTS.md.

## 3. Establish Baseline

- Reuse the latest verified baseline when the implementation, evaluation configuration, fixtures, limits and scoring rules remain comparable.
- Otherwise, establish a new baseline using the appropriate offline evaluation.
- Prefer saved traces and deterministic replay fixtures for diagnosis.
- Never infer live accuracy from simulated or mocked results.

## 4. Implement and Verify

For each authorized improvement cycle:

1. Identify the failed acceptance criteria.
2. Establish a confirmed cause or explicitly testable hypothesis.
3. Define the smallest meaningful implementation change.
4. Reserve the cycle before implementation.
5. Implement the change and relevant regression tests.
6. Run targeted offline tests first.
7. Obtain independent review where required.
8. Run the full offline regression suite and benchmark when targeted checks pass and broader verification is required.
9. Compare results against the baseline.
10. Record confirmed findings, changes, costs and remaining defects.

Review-driven implementation rework counts as a new improvement cycle.

Do not repeat unchanged evaluations without a meaningful verification purpose.

## 5. Live Evaluation Rules

- Default to offline execution.
- Live evaluations require an explicitly authorized API budget.
- The engineering lead alone manages the invocation ID and live budget.
- Follow the evals.loop procedure and budget requirements in AGENTS.md.
- Prefer a targeted live development case before a full live benchmark when appropriate.
- Count all live cases, retries and cycles against the authorized budget.
- Reserve holdout cases for final verification.
- Stop paid execution when the budget is exhausted or cannot be enforced.
- Continue useful authorized offline work when possible.

Never weaken validation, modify expected answers or hardcode evaluation results to improve scores.

## 6. Resource Efficiency

- Use the minimum necessary subagent invocations.
- Give subagents focused tasks, relevant file paths, known evidence and explicit acceptance criteria.
- Avoid asking multiple agents to perform redundant repository inspections.
- Preserve required independent investigation and review.
- Keep subagent reports concise and actionable.
- Reuse existing findings unless new evidence invalidates them.
- Do not repeat failed approaches without new supporting evidence.
- Reassess after two unsuccessful improvement cycles.
- Proceed with a third cycle only when a materially different, evidence-supported approach exists.

## 7. Acceptance Criteria

- No silently omitted claims.
- Original assertions and qualifiers preserved.
- No invalid citations accepted.
- Correct verdicts on selected evaluation cases.
- No regression in existing functionality.
- All required offline tests pass.
- Evidence polarity, grounding and counterexample scope remain valid.
- Coverage, factual accuracy and citation verification remain separately measurable.
- Execution costs and limitations are accurately reported.

Never claim live accuracy without supporting live evaluation results.

## 8. Stopping Conditions

Stop the improvement loop when:

- Acceptance criteria are satisfied.
- Three improvement cycles have been completed.
- No useful, evidence-supported authorized improvement remains.
- Further progress requires an unapproved major architectural change.
- Progress is blocked by an external dependency.

Stop paid execution immediately when its authorized budget is exhausted.

Never reset the cycle allowance, restart the skill or delegate a separate improvement loop to circumvent limits.

Continue independent authorized offline work when useful.

## 9. Persistent Documentation

Before completing substantial work:

- Update docs/PROJECT_STATE.md with current status, verified results, blockers and recommended next steps.
- Update docs/DECISIONS.md when significant decisions or rejected approaches need recording.
- Update docs/EVALUATION_RESULTS.md when new evaluation results are available.
- Update architecture and roadmap documentation only when relevant changes occur.
- Reference saved reports and traces instead of duplicating their contents.
- Distinguish verified findings from hypotheses and proposed changes.
- Keep documentation concise.

Documentation must not imply approval for paid execution, reset cycle allowances or authorize commits and pushes.

## 10. Final Output

Provide a concise engineering report containing:

- Execution mode and reason for selection.
- Initial failures and confirmed root causes.
- Changes implemented.
- Tests and evaluations executed.
- Before-and-after metrics.
- Improvement cycles and authorized live budget consumed.
- Remaining defects and blockers.
- Recommended next steps.
- Documentation updated.

Never claim success without supporting verification results.