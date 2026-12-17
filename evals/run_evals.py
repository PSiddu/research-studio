"""Opt-in paid evaluation, with provisional labels and manual evidence grading."""

import argparse
import asyncio
import json
from pathlib import Path

from orchestrator import run_research
from reporting import plain, render
from schemas import Verdict
from typing import get_args
from validation import WorkflowError, checked_url


def load_cases():
    cases = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
    for case in cases:
        if not case["claim"].strip() or case["verdict"] not in get_args(Verdict):
            raise ValueError("Invalid evaluation case")
    return cases


async def evaluate(cases, grade):
    completed = matched = correct = graded = relevant = 0
    for case in cases:
        request = "Verify this single claim verbatim. " + case["claim"]
        if "citation" in case:
            request += " Existing citation " + case["citation"]
        try:
            run = await run_research(request)
        except WorkflowError as exc:
            print(plain(case["claim"]), exc)
            continue
        completed += 1
        print(render(run))
        ids = {c.claim_id for c in run.research.claims if c.text == case["claim"]}
        if len(ids) == 1:
            matched += 1
            finding = next(f for f in run.checks.findings if f.claim_id in ids)
            correct += finding.verdict == case["verdict"]
        if grade:
            for finding in run.checks.findings:
                for evidence in finding.evidence:
                    print(finding.claim_id, evidence.stance, plain(evidence.source.title),
                          checked_url(evidence.source.url), plain(evidence.passage_or_locator))
                    answer = input("Does the source substantiate this evidence relationship? [y/n/skip] ")
                    if answer in ("y", "n"):
                        graded += 1
                        relevant += answer == "y"
    print(f"Published {completed}/{len(cases)} | exact claim recall {matched}/{len(cases)}")
    print(f"Correct verdicts on matched claims {correct}/{matched}" if matched else "No matched claims")
    print(f"Relevant evidence {relevant}/{graded}" if graded else "Evidence quality ungraded")
    return int(completed != len(cases) or correct != len(cases) or relevant != graded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Run paid API evaluations")
    parser.add_argument("--grade", action="store_true", help="Manually grade evidence")
    args = parser.parse_args()
    cases = load_cases()
    if args.live:
        raise SystemExit(asyncio.run(evaluate(cases, args.grade)))
    print(f"Validated {len(cases)} provisional cases. Use --live to execute.")
