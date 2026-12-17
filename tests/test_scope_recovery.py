"""Synthetic scoped evidence recovery, separate from paid evaluations."""
import asyncio
from unittest import TestCase

from orchestrator import fact_checker, scope_critic
from scripts import run_script
from tests.test_scripts import Simulated
from tests.test_three_claims import evidence
from tests.test_workflow import result, search

TEXT = "All samples are identical."
CHECK = "https://example.org/check"
OBSERVED = "https://example.org/independent"


class Recovery(Simulated):
    def __init__(self, mode):
        super().__init__(labels={"U1": [TEXT]})
        self.mode = mode
        self.reviews = 0

    async def __call__(self, agent, raw, max_turns):
        response = await super().__call__(agent, raw, max_turns)
        data = response.final_output
        if agent is fact_checker:
            data["findings"][0].update(verdict="Contradicted", scope_assessment="full",
                                       evidence=[evidence(CHECK)])
            return result(data, search(urls=[CHECK]))
        if agent is not scope_critic:
            return response
        self.reviews += 1
        row = data["reviews"][0]
        row.update(scope_assessment="counterexample")
        if self.reviews == 1:
            if self.mode == "conflict":
                row.update(scope_evidence=[evidence(CHECK, "supports")], concerns=["Conflict"])
            elif self.mode == "rejected":
                row.update(scope_evidence=[evidence("https://example.org/rejected")])
            return result(data, search(urls=[OBSERVED]))
        if self.mode == "failure":
            raise RuntimeError("Synthetic failure")
        row.update(scope_evidence=[evidence("S2")])
        return result(data, search(urls=[CHECK if self.mode == "inherited" else OBSERVED]))


class ScopeRecoveryTests(TestCase):
    def test_fresh_search_and_filtered_catalog(self):
        for mode in ("missing", "rejected", "inherited", "failure", "conflict"):
            with self.subTest(mode=mode):
                runner = Recovery(mode)
                run = asyncio.run(run_script(TEXT, runner))
                self.assertTrue(run.complete)
                self.assertEqual(runner.reviews, 2)
                self.assertEqual(run.counts["Critic"], 1)
                self.assertEqual(sum(a.retry for a in run.attempts), 1)
                self.assertEqual(runner.inputs[-1][1]["sources_by_id"], {"C1": {"S2": OBSERVED}})
                self.assertEqual(run.runs["C1"].searches, run.searches)
                expected = "Contradicted" if mode in ("missing", "rejected") else "Insufficient evidence"
                self.assertEqual(run.runs["C1"].checks.findings[0].verdict, expected)
                if mode == "conflict":
                    self.assertIn("Conflict", run.runs["C1"].critique.reviews[0].concerns)

    def test_no_spare_calls(self):
        runner = Recovery("missing")
        run = asyncio.run(run_script(TEXT, runner, call_limit=3))
        self.assertTrue(run.complete)
        self.assertEqual(runner.reviews, 1)
        self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")
