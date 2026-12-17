"""Guard tests use dummy credentials and an in-process HTTP transport."""

import asyncio
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from agents import AgentOutputSchema
import httpx2
from openai.types.shared import Reasoning

from evals import controlled, loop
from evals.cost import reservation_microdollars
import orchestrator
from schemas import SelectedChecks


class ComparisonTests(TestCase):
    def test_public_trial_renders_the_normal_two_phase_report(self):
        from tests.test_selection import FirstPassPhases

        @asynccontextmanager
        async def fake_guard(arm, model, limit):
            yield FirstPassPhases(1)

        with TemporaryDirectory() as temp, patch.object(controlled, "guarded_runner", fake_guard), \
                redirect_stdout(StringIO()):
            arm = Path(temp)
            self.assertEqual(controlled.run_trial(arm, "gpt-4.1-mini", 200000, "sample", 8,
                                                 FirstPassPhases(1).text), 0)
            output = (arm / "trial-sample.md").read_text()
            self.assertIn("Fact Checker selection", output)
            self.assertIn("Critic selection", output)
            self.assertIn("Fully reviewed — 1/1", output)
            telemetry = (arm / "trial-sample.json").read_text()
            rows = json.loads(telemetry)["attempts"]
            self.assertTrue(any(row.get("handoff", {}).get("bound_passages") for row in rows))
            self.assertNotIn("https://", telemetry)
            self.assertNotIn(FirstPassPhases(1).text, telemetry)

    def test_public_trial_pins_input_and_uses_remaining_standing_budget(self):
        model = "gpt-4.1-mini"
        with TemporaryDirectory() as temp, patch.object(loop, "ROOT", Path(temp)), \
                patch.multiple(orchestrator, MODEL=model, SELECTION_MODEL=model, REASONING_EFFORT=None), \
                patch.object(controlled, "run_trial", return_value=0) as run_trial, \
                redirect_stderr(StringIO()):
            session = loop.start()
            arm = Path(temp) / session / f"live-{model}"
            arm.mkdir()
            (arm / "request-0.cost").write_text("2543276")
            loop.main(["grant-comparison", session, "--case", "five_claims", "--call-limit", "20",
                       "--mini-usd", "0.682", "--sol-usd", "2.318"])
            loop.main(["grant-standing", session, "--total-usd", "3"])
            path = Path(temp) / "trial.md"
            text = "Synthetic public facts for a trial.\n"
            path.write_text(text)
            digest = sha256(path.read_bytes()).hexdigest()
            base = ["live", session, "--case", "trial-a", "--call-limit", "12", "--diagnostic-run", "trial-a",
                    "--trial-file", str(path), "--trial-sha256", digest, "--run-usd"]
            with self.assertRaises(SystemExit):
                loop.main([*base, "0.456725"])
            with self.assertRaises(SystemExit):
                path.write_text("Substituted input.\n")
                loop.main([*base, "0.20"])
            path.write_text(text)
            self.assertEqual(loop.main([*base, "0.20"]), 0)
            with self.assertRaises(SystemExit):
                loop.main([*base, "0.20"])
            run_trial.assert_called_once_with(arm, model, 2743276, "trial-a", 12, text)
            ticket = json.loads((arm / "diagnostic-trial-a.json").read_text())
            self.assertEqual(ticket["fixture_sha256"], digest)

    def test_standing_increase_keeps_original_grant_and_counts_all_prior_reservations(self):
        model = "gpt-4.1-mini"
        with TemporaryDirectory() as temp, patch.object(loop, "ROOT", Path(temp)), \
                patch.multiple(orchestrator, MODEL=model, SELECTION_MODEL=model, REASONING_EFFORT=None), \
                patch.object(controlled, "run_benchmark", return_value=0) as run_benchmark, \
                redirect_stderr(StringIO()):
            session = loop.start()
            directory = Path(temp) / session
            for arm_name, cost in ((model, 2_900_000), ("gpt-6.2-sol", 93_268)):
                arm = directory / f"live-{arm_name}"
                arm.mkdir()
                (arm / "request-0.cost").write_text(str(cost))
            loop.main(["grant-comparison", session, "--case", "five_claims", "--call-limit", "20",
                       "--mini-usd", "0.682", "--sol-usd", "2.318"])
            loop.main(["grant-standing", session, "--total-usd", "3"])
            original = (directory / "standing.json").read_bytes()
            increase = ["grant-standing-increase", session, "--additional-usd", "3"]
            self.assertEqual(loop.main(increase), 0)
            with self.assertRaises(SystemExit):
                loop.main(increase)
            self.assertEqual((directory / "standing.json").read_bytes(), original)
            ticket = json.loads((directory / "standing-increase.json").read_text())
            self.assertEqual(ticket, dict(previous_total_microdollars=3_000_000,
                                          prior_reserved_microdollars=2_993_268,
                                          total_microdollars=6_000_000))
            live = ["live", session, "--case", "five_claims", "--call-limit", "20",
                    "--diagnostic-run", "extended", "--run-usd"]
            with self.assertRaises(SystemExit):
                loop.main([*live, "3.006733"])
            self.assertEqual(loop.main([*live, "3.006732"]), 0)
            run_benchmark.assert_called_once_with(directory / f"live-{model}", model, 5_906_732,
                                                  "five_claims", "dev", 20)

    def test_holdout_requires_frozen_digest_and_one_ticket_per_case(self):
        model = "gpt-4.1-mini"
        fake = SimpleNamespace(name="unseen", digest="a" * 64)
        with TemporaryDirectory() as temp, patch.object(loop, "ROOT", Path(temp)), \
                patch.object(controlled, "load_cases", return_value=[fake]), \
                patch.multiple(orchestrator, MODEL=model, SELECTION_MODEL=model, REASONING_EFFORT=None), \
                patch.object(controlled, "run_benchmark", return_value=1) as benchmark, \
                redirect_stderr(StringIO()):
            session = loop.start()
            ledger = Path(temp) / session
            arm = ledger / f"live-{model}"
            holdout = ["grant-holdout", session, "--case", "unseen"]
            live = ["live", session, "--split", "holdout", "--case", "unseen", "--call-limit", "10",
                    "--run-usd", "0.25", "--diagnostic-run"]
            with self.assertRaises(SystemExit):
                loop.main(holdout)
            loop.main(["grant-comparison", session, "--case", "five_claims", "--call-limit", "20",
                       "--mini-usd", "0.682", "--sol-usd", "2.318"])
            loop.main(["grant-standing", session, "--total-usd", "3"])
            with self.assertRaises(SystemExit):
                loop.main(live + ["before-freeze"])
            self.assertEqual(loop.main(holdout), 0)
            self.assertEqual(json.loads((ledger / "standing-holdout.json").read_text()),
                             {"fixtures": {"unseen": "a" * 64}})
            with self.assertRaises(SystemExit):
                loop.main(holdout)
            with patch.object(fake, "digest", "b" * 64), self.assertRaises(SystemExit):
                loop.main(live + ["mutated"])
            self.assertEqual(loop.main(live + ["final"]), 1)
            with self.assertRaises(SystemExit):
                loop.main(live + ["second"])
            benchmark.assert_called_once_with(arm, model, 250000, "unseen", "holdout", 10)
            self.assertEqual(json.loads((arm / "holdout-unseen.json").read_text())["fixture_sha256"], "a" * 64)

    def test_standing_runs_share_prior_reservations_and_disable_comparison_routes(self):
        model = "gpt-4.1-mini"
        with TemporaryDirectory() as temp, patch.object(loop, "ROOT", Path(temp)), \
                patch.multiple(orchestrator, MODEL=model, SELECTION_MODEL=model, REASONING_EFFORT=None), \
                redirect_stderr(StringIO()):
            session = loop.start()
            ledger = Path(temp) / session
            mini, sol = ledger / f"live-{model}", ledger / "live-gpt-6.2-sol"
            for arm, request_cost in ((mini, "300000"), (sol, "400000")):
                arm.mkdir()
                (arm / "request-0.cost").write_text(request_cost)
            loop.main(["grant-comparison", session, "--case", "five_claims", "--call-limit", "20",
                       "--mini-usd", "0.682", "--sol-usd", "2.318"])
            grant = ["grant-standing", session, "--total-usd", "3"]
            loop.main(grant)
            with self.assertRaises(SystemExit):
                loop.main(grant)
            self.assertEqual(json.loads((ledger / "standing.json").read_text())["prior_reserved_microdollars"],
                             700000)
            live = ["live", session, "--case", "five_claims", "--call-limit", "20"]

            def record(arm, model_id, limit, case, split, calls):
                number = len(list(arm.glob("request-*.cost")))
                charge = limit - controlled.reserved_cost(arm)
                with (arm / f"request-{number}.cost").open("x") as request:
                    request.write(str(charge))
                return 1

            with patch.object(controlled, "run_benchmark", side_effect=record) as run:
                with self.assertRaises(SystemExit):
                    loop.main(live)
                with controlled.live_lock(ledger), self.assertRaises(SystemExit):
                    loop.main(live + ["--diagnostic-run", "concurrent", "--run-usd", "0.50"])
                self.assertEqual(loop.main(live + ["--diagnostic-run", "one", "--run-usd", "0.50"]), 1)
                with self.assertRaises(SystemExit):
                    loop.main(live + ["--diagnostic-run", "one", "--run-usd", "0.50"])
                with self.assertRaises(SystemExit):
                    loop.main(live + ["--diagnostic-run", "over-cap", "--run-usd", "1.800001"])
                self.assertEqual(loop.main(live + ["--diagnostic-run", "two", "--run-usd", "1.80"]), 1)
                with self.assertRaises(SystemExit):
                    loop.main(live + ["--diagnostic-run", "exhausted", "--run-usd", "0.000001"])
                self.assertEqual(run.call_count, 2)
            self.assertEqual(controlled.reserved_cost(mini) + controlled.reserved_cost(sol), 3_000_000)
            ticket = json.loads((mini / "diagnostic-two.json").read_text())
            self.assertEqual(ticket["prior_reserved_microdollars"], 1_200_000)

    def test_explicit_fresh_run_shares_the_original_dollar_reservations(self):
        with TemporaryDirectory() as temp, patch.object(loop, "ROOT", Path(temp)):
            session = loop.start()
            checkout = Path(temp) / session
            model = "gpt-4.1-mini"
            arm = checkout / f"live-{model}"
            arm.mkdir()
            (arm / "request-0.cost").write_text("9000")
            report = Path(temp) / "failed.json"
            config = dict(mode="live", protocol="guarded-search-select", split="dev", model=model,
                          selection_model=model, call_limit=20)
            row = dict(name="five_claims", attempts=[dict(stage="Claim Extractor", searches=0,
                                                           errors={"U1": "workflow"})])
            report.write_text(json.dumps(dict(configuration=config, cases=[row], passed=False,
                                              usage={"status": "unknown"})))
            digest = sha256(report.read_bytes()).hexdigest()
            self.assertEqual(loop.main(["grant-comparison", session, "--case", "five_claims",
                                       "--call-limit", "20", "--mini-usd", "0.682", "--sol-usd", "2.318"]), 0)
            command = ["live", session, "--case", "five_claims", "--call-limit", "20",
                       "--fresh-after", str(report), "--approved-result-sha256"]
            with patch.multiple(orchestrator, MODEL=model, SELECTION_MODEL=model, REASONING_EFFORT=None), \
                    patch.object(loop.benchmark, "main", return_value=1) as benchmark, \
                    redirect_stderr(StringIO()), redirect_stdout(StringIO()):
                with self.assertRaises(SystemExit):
                    loop.main([*command, "0" * 64])
                self.assertEqual(loop.main([*command, digest]), 1)
                with self.assertRaises(SystemExit):
                    loop.main([*command, digest])
                benchmark.assert_called_once()
            ticket = json.loads((arm / "fresh-run.json").read_text())
            self.assertEqual(ticket["prior_reserved_microdollars"], 9000)
            self.assertEqual(controlled.reserved_cost(arm), 9000)

    def test_grant_and_exclusive_arm_reservations(self):
        with TemporaryDirectory() as temp, patch.object(loop, "ROOT", Path(temp)):
            session = loop.start()
            directory = Path(temp) / session
            before = (directory / "limits.json").read_bytes()
            grant = ["grant-comparison", session, "--case", "five_claims", "--call-limit", "20",
                     "--mini-usd", "1", "--sol-usd", "5"]
            live = ["live", session, "--case", "five_claims", "--call-limit", "20"]
            self.assertEqual(loop.main(grant), 0)
            self.assertEqual((directory / "limits.json").read_bytes(), before)
            self.assertEqual(json.loads((directory / "comparison.json").read_text())["budgets"],
                             {"gpt-4.1-mini": 1_000_000, "gpt-6.2-sol": 5_000_000})
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                loop.main(grant)
            with self.assertRaisesRegex(ValueError, "guarded reservations"):
                loop.reserve(session, case="five_claims", calls=20)

            with patch.object(loop.benchmark, "main", return_value=1) as benchmark, \
                    redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                for model, effort in controlled.EFFORT.items():
                    with patch.multiple(orchestrator, MODEL=model, SELECTION_MODEL=model,
                                        REASONING_EFFORT=effort):
                        with self.assertRaises(SystemExit):
                            loop.main(live[:-1] + ["19"])
                        with patch.object(orchestrator, "REASONING_EFFORT", "high"), \
                                self.assertRaises(SystemExit):
                            loop.main(live)
                        self.assertEqual(loop.main(live), 1)
                        with self.assertRaises(SystemExit):
                            loop.main(live)
                    self.assertTrue((directory / f"live-{model}").is_dir())
                self.assertEqual(benchmark.call_count, 2)
                for call in benchmark.call_args_list:
                    self.assertTrue(call.kwargs["live_runner_context"])


class RequestGuardTests(TestCase):
    def request(self, model, **override):
        body = {
            "model": model, "store": False, "service_tier": "default", "max_output_tokens": 2000,
            "input": [{"role": "user", "content": "synthetic only"}],
        }
        if model == "gpt-6.2-sol":
            body.update(reasoning={"effort": "medium"}, prompt_cache_options={"mode": "explicit"})
        body.update(override)
        return httpx2.Request("POST", controlled.RESPONSES_URL, json=body)

    def test_rejects_request_mutations_before_spend(self):
        model = "gpt-6.2-sol"
        invalid = (
            {"service_tier": "priority"}, {"reasoning": {"effort": "high"}},
            {"prompt_cache_options": {"mode": "implicit"}}, {"conversation": "synthetic"},
            {"previous_response_id": "synthetic"}, {"input": [{"type": "item_reference", "id": "item"}]},
            {"input": [{"role": "user", "content": [{"type": "input_image", "image_url": "image"}]}]},
            {"tools": [{"type": "web_search", "return_token_budget": "unlimited"}], "max_tool_calls": 1},
            {"tools": [{"type": "web_search"}], "max_tool_calls": 2},
            {"background": True}, {"max_output_tokens": True},
        )
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            guard = controlled.request_guard(directory, model, 50_000)
            for variant in invalid:
                with self.subTest(variant=variant), self.assertRaisesRegex(ValueError, "outside"):
                    asyncio.run(guard(self.request(model, **variant)))
            self.assertEqual(controlled.reserved_cost(directory), 0)
            with self.assertRaisesRegex(ValueError, "outside"):
                asyncio.run(guard(httpx2.Request("POST", controlled.RESPONSES_URL, content=b"[null]")))
            valid = self.request(model)
            asyncio.run(guard(valid))
            charge = controlled.reserved_cost(directory)
            self.assertGreater(charge, 0)
            with self.assertRaisesRegex(ValueError, "exhausted"):
                asyncio.run(guard(valid))
            self.assertEqual(controlled.reserved_cost(directory), charge)

    def test_real_sdk_serializes_search_and_selection_under_guard(self):
        async def exercise(directory, model, effort):
            bodies = []
            calls = []
            search = orchestrator.fact_checker.clone(
                model=model, output_type=None, instructions="Synthetic research",
                model_settings=replace(orchestrator.fact_checker.model_settings,
                                       reasoning=Reasoning(effort=effort) if effort else None),
            )
            selector = search.clone(
                tools=[], model_settings=replace(search.model_settings, tool_choice=None,
                                                 response_include=None),
                output_type=AgentOutputSchema(SelectedChecks),
            )

            async def transport(request):
                body = json.loads(request.content)
                bodies.append(body)
                calls.append(len(list(directory.glob("request-*.cost"))))
                return httpx2.Response(200, json={
                    "id": "resp_dummy", "created_at": 0, "model": model, "object": "response",
                    "output": [{"type": "message", "role": "assistant", "id": "msg_dummy",
                                "status": "completed", "content": [{"type": "output_text",
                                    "text": "notes" if body["tools"] else '{"findings":[]}',
                                    "annotations": []}]}],
                    "parallel_tool_calls": False, "temperature": 1, "tool_choice": "auto",
                    "tools": [], "top_p": 1, "status": "completed",
                })

            with patch.dict("os.environ", {"OPENAI_API_KEY": "offline-test-placeholder"}):
                async with controlled.guarded_runner(
                        directory, model, 1_000_000, transport=httpx2.MockTransport(transport)) as runner:
                    await runner(search, "synthetic", 1)
                    await runner(selector, "synthetic", 1)
            self.assertEqual(calls, [1, 2])
            self.assertEqual([b["service_tier"] for b in bodies], ["default", "default"])
            self.assertEqual(bodies[0]["max_tool_calls"], 1)
            self.assertNotIn("max_tool_calls", bodies[1])
            self.assertEqual(bodies[1]["text"]["format"]["type"], "json_schema")
            self.assertEqual([b.get("reasoning") for b in bodies],
                             [{"effort": effort} if effort else None] * 2)
            self.assertEqual([b.get("prompt_cache_options") for b in bodies],
                             [{"mode": "explicit"} if effort else None] * 2)

        for model, effort in controlled.EFFORT.items():
            with self.subTest(model=model), TemporaryDirectory() as temp:
                asyncio.run(exercise(Path(temp), model, effort))

    def test_sol_search_reserves_full_hosted_context(self):
        without = reservation_microdollars("gpt-6.2-sol", 36000, 2000, 0)
        with_search = reservation_microdollars("gpt-6.2-sol", 36000, 2000, 1)
        self.assertGreaterEqual(with_search - without, 131072 * 2 + 10000)
