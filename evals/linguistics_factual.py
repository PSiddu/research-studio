"""Opt-in end-to-end linguistics evaluation. No model calls without --live."""

import argparse
import asyncio
import re

from evals.script_coverage import load_fixture
from scripts import MAX_AGENT_CALLS, run_script


def score_factual(script):
    """Check the known exclusivity error, its evidence and independent search."""
    candidates = [e for e in script.inventory if e.unit.unit_id == "U9"
                  and re.search(r"\b(only|sole|exclusiv\w*)\b", e.assertion, re.I)]
    verdict = "missing"
    counterexample = searched = False
    if len(candidates) == 1 and candidates[0].claim_id in script.runs:
        key = candidates[0].claim_id
        run = script.runs[key]
        verdict = run.checks.findings[0].verdict
        review = run.critique.reviews[0]
        searched = any(call.stage == "Critic" and call.status == "completed" for call in run.searches)
        observed = {script.registry.urls[sid] for claim, sid, attempt, direct in script.registry.uses
                    if claim == key and direct and script.attempts[attempt - 1].stage == "Critic"}
        for evidence in review.scope_evidence:
            detail = f"{evidence.passage_or_locator} {evidence.relevance} {evidence.source.title}"
            if (review.scope_assessment == "counterexample" and evidence.full_scope
                    and evidence.stance == "contradicts" and evidence.source.url in observed
                    and re.search(r"New Brunswick|Nouveau-Brunswick", detail, re.I)
                    and re.search(r"16\s*\(2\)", detail)):
                counterexample = True
    print(f"Published claims {len(script.runs)}/{len(script.inventory)} · complete {script.complete}")
    print(f"Quebec exclusivity verdict {verdict} · independent search {searched} · "
          f"New Brunswick 16(2) evidence {counterexample}")
    completed = sum(c.status == "completed" for c in script.searches)
    print(f"Agent calls {script.calls_used}/{script.call_limit} · remaining "
          f"{script.call_limit-script.calls_used} · retry/follow-up calls "
          f"{sum(a.retry for a in script.attempts)} · completed searches "
          f"{completed}/{len(script.searches)}")
    return int(not (script.complete and verdict == "Contradicted" and searched and counterexample))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run the paid multi-stage workflow")
    parser.add_argument("--call-limit", type=int, default=MAX_AGENT_CALLS)
    args = parser.parse_args(argv)
    if not args.live:
        print("Paid factual evaluation disabled. Use --live to run it.")
        return 0
    if not 1 <= args.call_limit <= MAX_AGENT_CALLS:
        parser.error("Call limit out of range.")
    text, _ = load_fixture("linguistics")
    return score_factual(asyncio.run(run_script(text, call_limit=args.call_limit)))


if __name__ == "__main__":
    raise SystemExit(main())
