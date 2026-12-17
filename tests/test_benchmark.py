"""Benchmark regression tests. All model calls replaced with deterministic data."""

import asyncio
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from evals import benchmark as bench
from evals.metrics import score
from scripts import run_script
from tests.test_scripts import Simulated
from tests.test_workflow import URL


LABEL = "The sample is blue."
LABELS = {"U1": [LABEL]}


def case(name="sample"):
    return Obj(name=name, text=LABEL, digest="synthetic-fixture", labels=LABELS.copy(),
               gold={("U1", LABEL): {"verdict": "Supported", "sources": {URL: "supports"},
                                    "reference": "Synthetic"}})


def simulated():
    return asyncio.run(run_script(LABEL, Simulated(labels=LABELS)))


class BenchmarkTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.config = {"call_limit": 96, "mode": "offline"}

    def cli(self, *args):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            status = bench.main(["--output-dir", str(self.directory), *args])
        return status, out.getvalue()

    def files(self):
        return sorted(self.directory.glob("benchmark-*.json"))

    def test_offline_default_and_immutable_deltas(self):
        with patch.object(bench, "load_cases", return_value=[case()]) as load, \
                patch.object(bench, "OfflineRunner", side_effect=lambda _: Simulated(labels=LABELS)), \
                patch.object(bench.Runner, "run", new_callable=AsyncMock) as live:
            status, text = self.cli()
            self.assertEqual(status, 0, text)
            load.assert_called_once_with("dev")
            path, = self.files()
            original = path.read_bytes()
            self.assertIn(str(path), text)
            self.assertNotIn(LABEL, original.decode())
            self.assertEqual(self.cli()[0], 0)
            self.assertEqual(path.read_bytes(), original)
            latest = json.loads(self.files()[-1].read_text())
            self.assertEqual(latest["baseline"], str(path))
            self.assertEqual(latest["delta"]["counts"]["agent_calls"], 0)
            self.assertIsNone(latest["delta"]["tokens"])
            self.assertEqual(latest["usage"]["status"], "unknown")
            live.assert_not_called()

    def test_comparisons_refuse_incompatible_baselines(self):
        with patch.object(bench, "load_cases", return_value=[case()]), \
                patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            self.assertEqual(self.cli()[0], 0)
            path, = self.files()
            saved = json.loads(path.read_text())
            for key, other in (("split", "holdout"), ("mode", "live"), ("model", "other"),
                               ("scoring_version", -1), ("fixtures", []),
                               ("live_cases", 9), ("call_limit", 8)):
                config = dict(saved["configuration"], **{key: other})
                self.assertEqual(bench.baseline(self.directory, None, config), (None, None))
                with self.assertRaises(ValueError):
                    bench.baseline(self.directory, path, config)
            with patch.object(bench, "run_script", new_callable=AsyncMock) as run:
                self.assertEqual(self.cli("--baseline", str(path), "--call-limit", "10")[0], 2)
                run.assert_not_called()

    def test_split_isolation(self):
        with patch.object(bench, "load_cases", return_value=[case("private_fixture")]) as load, \
                patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)) as offline:
            self.assertEqual(self.cli("--split", "holdout", "--case", "private_fixture")[0], 0)
            load.assert_called_once_with("holdout")
            offline.assert_called_once_with("private_fixture")
            with self.assertRaises(SystemExit):
                self.cli("--split", "holdout", "--case", "sample")
            offline.assert_called_once()

    def test_live_preflight_blocks_invalid_and_over_limit_selections(self):
        with patch.object(bench, "load_cases", return_value=[case(), case("second")]), \
                patch.object(bench.Runner, "run", new_callable=AsyncMock) as live:
            for args in (("--live",), ("--live", "--live-cases", "1"),
                         ("--live", "--call-limit", "1"),
                         ("--live", "--call-limit", "20", "--live-cases", "1"),
                         ("--call-limit", "0"), ("--call-limit", "97"), ("--live-cases", "1")):
                with self.assertRaises(SystemExit):
                    self.cli(*args)
            live.assert_not_called()
            self.assertFalse(self.files())

    def test_shared_budget_preserves_unstarted_case_denominators(self):
        with patch.object(bench, "OfflineRunner", side_effect=lambda _: Simulated(labels=LABELS)):
            result = asyncio.run(bench.evaluate([case(), case("second")], dict(self.config, call_limit=3)))
        self.assertFalse(result["passed"])
        self.assertEqual(result["counts"]["agent_calls"], 3)
        self.assertIn("budget_unstarted", result["cases"][1]["risks"])
        self.assertEqual(result["rates"]["verdict_accuracy_all"], 0.5)
        self.assertEqual(result["rates"]["verdict_accuracy_matched"], 1.0)
        self.assertEqual(result["rates"]["source_polarity"], 0.5)
        self.assertEqual(result["rates"]["claim_recall"], 0.5)
        self.assertEqual(result["remaining_calls"], 0)

    def test_recovered_model_behavior_errors_remain_failures(self):
        class ModelBehaviorError(Exception):
            pass
        wrapped = Simulated(labels=LABELS)
        once = True
        async def mock(*args, **kwargs):
            nonlocal once
            if once:
                once = False
                raise ModelBehaviorError("PRIVATE_RAW_MODEL_TEXT")
            return await wrapped(*args, **kwargs)
        with patch.object(bench, "load_cases", return_value=[case()]), \
                patch.object(bench, "OfflineRunner", return_value=mock):
            status, text = self.cli()
        self.assertEqual(status, 1)
        raw = self.files()[0].read_text()
        self.assertNotIn("PRIVATE_RAW_MODEL_TEXT", raw + text)
        result = json.loads(raw)
        self.assertEqual(result["counts"]["model_behavior_errors"], 1)
        self.assertEqual(result["counts"]["retries"], 1)
        self.assertEqual(result["counts"]["processed"], 1)

    def test_usage_tokens_unknown_partial_complete_and_no_double_count(self):
        used = Obj(input_tokens=3, output_tokens=4, total_tokens=7, requests=1)
        result = Obj(context_wrapper=Obj(usage=used), raw_responses=[Obj(usage=used)])
        rows = bench.usage_of(result)
        self.assertEqual(bench.tokens(rows)["total_tokens"], 7)
        self.assertEqual(bench.tokens(rows)["status"], "complete")
        missing = bench.usage_of(Obj(raw_responses=[]))
        self.assertIsNone(bench.tokens(missing)["total_tokens"])
        self.assertEqual(bench.tokens(missing)["status"], "unknown")
        self.assertEqual(bench.tokens(rows + missing)["status"], "partial")
        fallback = bench.usage_of(Obj(raw_responses=[Obj(usage=used), Obj(usage=used)]))
        self.assertEqual(bench.tokens(fallback)["total_tokens"], 14)

    def test_drops_extra_and_repeated_claims_by_unit(self):
        script = simulated()
        data = case()
        data.labels = {"U1": ["  THE sample IS blue. "], "U2": [LABEL]}
        data.gold = {("U2", LABEL): next(iter(data.gold.values()))}
        result = score(data, script)
        self.assertEqual(result["counts"]["matched"], 1)
        self.assertEqual(result["counts"]["missing"], 1)
        self.assertIsNone(result["rates"]["verdict_accuracy_matched"])
        self.assertEqual(result["rates"]["verdict_accuracy_all"], 0)
        data.labels = {"U2": [LABEL]}
        self.assertIn("extra", score(data, script)["risks"])

    def test_provenance_and_semantic_polarity_are_separate(self):
        data, script = case(), simulated()
        result = score(data, script)
        self.assertEqual(result["counts"]["unverified_quotes"], 1)
        self.assertEqual(result["risks"], [])
        data.gold["U1", LABEL]["sources"][URL] = "contradicts"
        mismatch = score(data, script)
        self.assertEqual(mismatch["rates"]["citation_grounding"], 1)
        self.assertEqual(mismatch["rates"]["source_polarity"], 0)
        self.assertIn("missed_sources", mismatch["risks"])
        data.gold["U1", LABEL]["sources"] = {}
        ungraded = score(data, script)
        self.assertEqual(ungraded["counts"]["ungraded_sources"], 1)
        self.assertIsNone(ungraded["rates"]["source_polarity"])
        script.registry.seen.clear()
        self.assertIn("ungrounded", score(data, script)["risks"])
        script.runs["C1"].checks.findings[0].evidence.clear()
        self.assertIn("missing_evidence", score(data, script)["risks"])

    def test_live_alternatives_are_ungraded_only(self):
        data = case()
        data.gold["U1", LABEL]["sources"] = {"https://example.org/other": "supports"}
        script = simulated()
        offline = score(data, script)
        self.assertIn("missed_sources", offline["risks"])
        live = score(data, script, live=True)
        self.assertEqual(live["risks"], [])
        self.assertEqual(live["counts"]["unmatched_gold_sources"], 1)
        self.assertEqual(live["counts"]["ungraded_sources"], 1)
        self.assertIsNone(live["rates"]["source_polarity"])
        data.gold["U1", LABEL]["sources"][URL] = "contradicts"
        self.assertIn("missed_sources", score(data, script, live=True)["risks"])

    def test_case_recovery_and_regression_identifiers(self):
        with patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            good = asyncio.run(bench.evaluate([case()], self.config))
            with patch.object(bench, "run_script", side_effect=RuntimeError("PRIVATE_INPUT")):
                bad = asyncio.run(bench.evaluate([case()], self.config))
        self.assertNotIn("PRIVATE_INPUT", json.dumps(bad))
        changes = bench.differences(bad, good)["cases"]["sample"]
        self.assertIn("missing", changes["new_failures"])
        self.assertIn("workflow_exception", changes["new_failures"])
        self.assertEqual(changes["rates"]["claim_recall"], -1)
        fixed = bench.differences(good, bad)["cases"]["sample"]
        self.assertEqual(fixed["recoveries"], changes["new_failures"])

    def test_batch_recovery_still_fails_gate(self):
        class ModelBehaviorError(Exception):
            pass
        data = case()
        data.text = LABEL + "\n" + LABEL
        data.labels["U2"] = [LABEL]
        simulated_runner = Simulated(labels=data.labels)
        once = True
        async def fail_batch(agent, raw, max_turns):
            nonlocal once
            if agent.name == "Fact Checker" and once:
                once = False
                raise ModelBehaviorError("malformed " + "1A" * 2000)
            return await simulated_runner(agent, raw, max_turns)
        with patch.object(bench, "OfflineRunner", return_value=fail_batch):
            result = asyncio.run(bench.evaluate([data], self.config))
        self.assertEqual(result["counts"]["model_behavior_errors"], 1)
        self.assertEqual(result["counts"]["processed"], 2)
        self.assertEqual(result["counts"]["retries"], 2)
        self.assertFalse(result["passed"])
        self.assertNotIn("malformed", json.dumps(result))

    def test_only_case_text_reaches_runner(self):
        fixture = case()
        fixture.gold["U1", LABEL]["reference"] = "HIDDEN_GOLD_EXPLANATION"
        replay = Simulated(labels=LABELS)
        with patch.object(bench, "OfflineRunner", return_value=replay):
            data = asyncio.run(bench.evaluate([fixture], self.config))
        self.assertTrue(data["passed"])
        self.assertNotIn("HIDDEN_GOLD_EXPLANATION", json.dumps(replay.inputs))
        self.assertNotIn("HIDDEN_GOLD_EXPLANATION", json.dumps(data))
        self.assertIn(LABEL, json.dumps(replay.inputs))

    def test_grounding_requires_usage_observation_attempt_and_search(self):
        for remove in (lambda s: s.registry.uses.clear(),
                       lambda s: s.attempts.clear(),
                       lambda s: s.searches.clear(),
                       lambda s: s.registry.seen.clear(),
                       lambda s: setattr(s.attempts[1], "ids", ("C999",))):
            script = simulated()
            remove(script)
            scored = score(case(), script)
            self.assertEqual(scored["counts"]["grounded"], 0)
            self.assertIn("ungrounded", scored["risks"])

    def test_inherited_citation_and_current_critic_requirement(self):
        from tests.test_three_claims import TEXT, LABELS as labels, Replay
        data = case()
        data.labels, data.gold = labels, {}
        script = asyncio.run(run_script(TEXT, Replay("valid")))
        self.assertEqual(score(data, script)["risks"], [])
        # The inherited PDF still has legitimate earlier provenance. Remove
        # only the independent Critic's admission of the other URL.
        script.registry.uses.remove(("C3", "S1", 5, True))
        result = score(data, script)
        self.assertNotIn("ungrounded", result["risks"])
        self.assertIn("missing_evidence", result["risks"])

    def test_pdf_page_is_scored_from_admission_not_locator_prose(self):
        from tests.test_workflow import result, search
        from orchestrator import fact_checker
        url = "https://example.org/document.pdf"
        data = case()
        data.gold["U1", LABEL]["sources"] = {url + "#page=9": "supports"}
        class PDFRunner(Simulated):
            async def __call__(self, agent, raw, max_turns):
                response = await super().__call__(agent, raw, max_turns)
                if agent is fact_checker:
                    item = response.final_output["findings"][0]["evidence"][0]
                    item["source"]["url"] = url + "#page=" + page
                    item["passage_or_locator"] = "Model said (PDF page 9)"
                    return result(response.final_output, search(urls=[url]))
                return response
        for page in ("6", "9"):
            script = asyncio.run(run_script(LABEL, PDFRunner(labels=LABELS)))
            offline, live = score(data, script), score(data, script, live=True)
            self.assertEqual(offline["counts"]["correct_sources"], int(page == "9"))
            self.assertEqual(live["counts"]["gold_sources"], int(page == "9"))
            self.assertEqual(live["counts"]["ungraded_sources"], int(page == "6"))

    def test_quote_markers_outside_locators(self):
        script = simulated()
        finding = script.runs["C1"].checks.findings[0]
        finding.explanation = "It says “blue”."
        script.runs["C1"].critique.reviews[0].assessment = "They wrote 'blue'."
        scored = score(case(), script)
        self.assertEqual(scored["counts"]["unverified_quotes"], 3)
        self.assertEqual(scored["records"][0]["explanatory_quotes"], 2)

    def test_explicit_bad_baseline_rejected_before_live_path(self):
        with patch.object(bench, "load_cases", return_value=[case()]), \
                patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            self.assertEqual(self.cli()[0], 0)
            path, = self.files()
            original = path.read_text()
            for corrupt in (lambda d: d["counts"].clear(),
                            lambda d: d["cases"][0]["rates"].clear(),
                            lambda d: d["counts"].pop("grounded"),
                            lambda d: d.update(latency_seconds=float("nan")),
                            lambda d: d.update(latency_seconds=float("inf"))):
                saved = json.loads(original)
                saved["configuration"].update(mode="live", live_cases=1)
                corrupt(saved)
                path.write_text(json.dumps(saved))
                with patch.object(bench, "evaluate", new_callable=AsyncMock) as run:
                    self.assertEqual(self.cli("--live", "--live-cases", "1", "--call-limit", "96",
                                              "--baseline", str(path))[0], 2)
                    run.assert_not_called()

    def test_swapped_label_and_source_failures_have_stable_ids(self):
        from copy import deepcopy
        with patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            clean = asyncio.run(bench.evaluate([case()], self.config))
        records = clean["cases"][0]["records"]
        records.append(dict(deepcopy(records[0]), label_id="U1.2"))
        previous, current = deepcopy(clean), deepcopy(clean)
        for data, index in ((previous, 0), (current, 1)):
            row = data["cases"][0]["records"][index]
            row["verdict"] = "Contradicted"
            row["source_checks"][0]["correct"] = False
        delta = bench.differences(current, previous)["cases"]["sample"]
        self.assertIn("U1.2/verdict", delta["new_failure_ids"])
        self.assertIn("U1.1/verdict", delta["recovered_ids"])
        self.assertTrue(any(k.startswith("U1.2/stance/") for k in delta["new_failure_ids"]))
        self.assertTrue(any(k.startswith("U1.1/stance/") for k in delta["recovered_ids"]))

    def test_ungraded_live_source_is_not_a_recovery(self):
        from copy import deepcopy
        with patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            success = asyncio.run(bench.evaluate([case()], self.config))
        failed, ungraded = deepcopy(success), deepcopy(success)
        failed["cases"][0]["records"][0]["source_checks"][0]["correct"] = False
        failed["cases"][0]["risks"] = ["missed_sources"]
        ungraded["cases"][0]["records"][0]["source_checks"][0]["correct"] = None
        delta = bench.differences(ungraded, failed)["cases"]["sample"]
        self.assertFalse(delta["recovered_ids"])
        self.assertFalse(delta["recoveries"])
        self.assertEqual(len(delta["lost_grading_ids"]), 1)
        fixed = bench.differences(success, failed)["cases"]["sample"]
        self.assertEqual(fixed["recovered_ids"], delta["lost_grading_ids"])
        self.assertEqual(fixed["recoveries"], ["missed_sources"])

    def test_broken_record_sets_are_rejected_before_live(self):
        with patch.object(bench, "load_cases", return_value=[case()]), \
                patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            self.assertEqual(self.cli()[0], 0)
            path, = self.files()
            original = path.read_text()
            for corrupt in (lambda d: d["cases"][0].pop("records"),
                            lambda d: d["cases"][0]["records"].clear(),
                            lambda d: d["cases"][0]["records"].append(d["cases"][0]["records"][0]),
                            lambda d: d["cases"][0]["counts"].update(gold=0),
                            lambda d: d["counts"].update(searches=7)):
                saved = json.loads(original)
                saved["configuration"].update(mode="live", live_cases=1)
                corrupt(saved)
                path.write_text(json.dumps(saved))
                with patch.object(bench, "evaluate", new_callable=AsyncMock) as run:
                    self.assertEqual(self.cli("--live", "--live-cases", "1", "--call-limit", "96",
                                              "--baseline", str(path))[0], 2)
                    run.assert_not_called()

    def test_exhausted_run_can_be_compared(self):
        with patch.object(bench, "load_cases", return_value=[case(), case("second")]), \
                patch.object(bench, "OfflineRunner", side_effect=lambda _: Simulated(labels=LABELS)):
            for _ in range(2):
                self.assertEqual(self.cli("--call-limit", "2")[0], 1)
            path, other = self.files()
            saved = json.loads(other.read_text())
            self.assertEqual(saved["baseline"], str(path))
            self.assertEqual(saved["counts"]["incomplete_extracted"], 1)
            self.assertEqual(saved["counts"]["unprocessed"], 2)
            self.assertEqual(saved["cases"][1]["counts"]["model_behavior_errors"], 0)

    def test_no_evidence_still_requires_workflow_history(self):
        for field in ("attempts", "searches"):
            data, script = case(), simulated()
            data.gold = {}
            finding = script.runs["C1"].checks.findings[0]
            finding.verdict = "Insufficient evidence"
            finding.evidence.clear()
            self.assertEqual(score(data, script)["counts"]["processed"], 1)
            getattr(script, field).clear()
            result = score(data, script)
            self.assertEqual(result["counts"]["processed"], 0)
            self.assertEqual(result["counts"]["incomplete_extracted"], 1)
            self.assertIn("unprocessed", result["risks"])

    def test_holdout_console_aggregate_only_including_deltas(self):
        with patch.object(bench, "load_cases", return_value=[case("private_case")]), \
                patch.object(bench, "OfflineRunner", return_value=Simulated(labels=LABELS)):
            for _ in range(2):
                status, text = self.cli("--split", "holdout")
                self.assertEqual(status, 0)
                self.assertNotIn("private_case", text)
                self.assertNotIn("U1.1", text)
                self.assertIn("claim_recall", text)
            self.assertIn("Metric deltas", text)
            saved = json.loads(self.files()[-1].read_text())
            self.assertIn("private_case", saved["delta"]["cases"])

    def test_diagnostics_are_allowlisted(self):
        from scripts import Attempt
        attempt = Attempt("Fact Checker", ("C1",), False)
        attempt.diagnostics.extend(["C1 · Contradicted verdict conflicts with uniformly supporting evidence",
                                    "C1 · Unobserved reference · https://example.org?secret=PRIVATE",
                                    "PRIVATE · Unsupported model text"])
        safe = bench.attempt_record(attempt)
        self.assertEqual(safe["diagnostics"]["C1"], ["polarity_conflict", "unobserved_source"])
        self.assertNotIn("PRIVATE", json.dumps(safe))
        self.assertNotIn("https", json.dumps(safe))
