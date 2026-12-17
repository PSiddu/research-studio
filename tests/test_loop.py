"""Bounded Codex workflow. All live entry points replaced with mocks."""
from contextlib import chdir, redirect_stderr, redirect_stdout
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from evals import loop


class LoopTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(loop, "ROOT", Path(temp.name)))
        self.run_eval = self.enterContext(patch.object(loop.benchmark, "main", return_value=1))

    def test_hard_cap_and_lower_bound(self):
        for maximum in [1, 3]:
            session = loop.start(maximum)
            for number in range(1, maximum + 1):
                self.assertEqual(loop.reserve(session), number)
            with self.assertRaises(ValueError):
                loop.reserve(session)
        for args in [(4,), (0,), (3, 1, 0), (3, 0, 5), (3, -1, 2)]:
            with self.assertRaises(ValueError):
                loop.start(*args)
        self.run_eval.assert_not_called()

    def test_fixture_change_prevents_work(self):
        session = loop.start()
        with patch.object(loop, "snapshot", return_value={}):
            with self.assertRaises(ValueError):
                loop.reserve(session)

    def test_live_requires_budget_and_charges_failed_attempts(self):
        def run(session, limit):
            return loop.main(["live", session, "--case", "three_claims", "--call-limit", str(limit)])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            run(loop.start(), 1)
        self.run_eval.assert_not_called()
        session = loop.start(cases=2, calls=8)
        self.assertEqual(run(session, 5), 1)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            run(session, 4)
        self.assertEqual(run(session, 2), 1)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            run(session, 1)
        self.assertEqual(self.run_eval.call_count, 2)
        self.run_eval.assert_called_with(["--live", "--live-cases", "1", "--call-limit", "2",
                                          "--split", "dev", "--case", "three_claims"])


class LoopIntegrationTests(TestCase):
    def test_mocked_sdk_meter_and_ledger_share_live_limit(self):
        """Exercise the opt-in path in a temporary directory without an API."""
        simulated = loop.benchmark.OfflineRunner("three_claims")

        async def fake_sdk(*args, **kwargs):
            response = await simulated(*args, **kwargs)
            response.context_wrapper = SimpleNamespace(usage=SimpleNamespace(
                requests=1, input_tokens=4, output_tokens=3, total_tokens=7))
            return response

        with TemporaryDirectory() as temp, chdir(temp), redirect_stdout(StringIO()), \
                patch.object(loop.benchmark.Runner, "run", new=fake_sdk):
            session = loop.start(cases=1, calls=2)
            command = ["live", session, "--case", "three_claims", "--call-limit", "2"]
            self.assertEqual(loop.main(command), 1)
            path, = Path(".evals").glob("benchmark-*.json")
            data = json.loads(path.read_text())
            # The final slot may complete an empty search, but never overspends.
            self.assertEqual(data["counts"]["agent_calls"], 2)
            self.assertEqual(data["remaining_calls"], 0)
            self.assertEqual(data["counts"]["unprocessed"], 3)
            self.assertEqual(data["usage"]["total_tokens"], 7)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                loop.main(command)
            self.assertEqual(simulated.calls, 2)
