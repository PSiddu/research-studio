import asyncio
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from evals.run_evals import evaluate
from tests.test_workflow import fixture, URL
from orchestrator import run_research
from validation import WorkflowError


def sample_run():
    outputs = fixture()

    async def fake(*args, **kwargs):
        return outputs.pop(0)

    return asyncio.run(run_research("Sample claim", fake))


class GradingTests(TestCase):
    def test_manual_grading_display_and_status(self):
        case = {"claim": "Sample claim", "verdict": "Supported"}
        for answer, status, metric in (("y", 0, "Relevant evidence 1/1"),
                                       ("n", 1, "Relevant evidence 0/1"),
                                       ("skip", 0, "Evidence quality ungraded")):
            with patch("evals.run_evals.run_research", return_value=sample_run()), \
                    patch("builtins.input", return_value=answer) as prompt, \
                    redirect_stdout(StringIO()) as out:
                self.assertEqual(asyncio.run(evaluate([case], True)), status)
                prompt.assert_called_once()
                self.assertIn(f"C1 supports Fixture {URL} Section A", out.getvalue())
                self.assertIn(metric, out.getvalue())

    def test_failed_run_missing_claim_and_wrong_verdict(self):
        case = {"claim": "Sample claim", "verdict": "Supported"}
        cases = [case, dict(case, claim="Different"), dict(case, verdict="Contradicted"), case]
        runs = [sample_run(), sample_run(), sample_run(), WorkflowError("Failure")]
        with patch("evals.run_evals.run_research", side_effect=runs), \
                patch("builtins.input", side_effect=["y", "skip", "n"]), \
                redirect_stdout(StringIO()) as out:
            self.assertEqual(asyncio.run(evaluate(cases, True)), 1)
        self.assertIn("Published 3/4 | exact claim recall 2/4", out.getvalue())
        self.assertIn("Correct verdicts on matched claims 1/2", out.getvalue())
        self.assertIn("Relevant evidence 1/2", out.getvalue())
