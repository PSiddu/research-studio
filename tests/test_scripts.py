"""End-to-end simulated script processing. No fixture evidence is factual."""

import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from agents import AgentOutputSchema

from evals.script_coverage import load_fixture, score
from main import main
from orchestrator import critic, extractor, fact_checker, fidelity_reviewer, scope_critic
from reporting import render_script
from scripts import MAX_UNITS, extract_script, index_units, receipt, run_script
from validation import WorkflowError
from tests.test_workflow import URL, result, search


TEXT, LABELS = load_fixture()
USER_URL = "https://example.org/fixture"


class Simulated:
    def __init__(self, change=None, labels=LABELS):
        self.labels = labels
        self.change = change
        self.inputs = []

    async def __call__(self, agent, raw, max_turns):
        data = json.loads(raw)
        self.inputs.append((agent.name, data))
        if agent is extractor:
            units = []
            for unit in data["units"]:
                key = unit["unit_id"]
                claims = self.labels[key]
                wording = unit["text"].split(" [Reference]")[0]
                assertions = [dict(wording=wording, occurrence=1, assertion=c) for c in claims]
                units.append(dict(unit_id=key, disposition="claims" if claims else "heading",
                                  assertions=assertions, reason="Fixture"))
            output = dict(units=units[::-1])
        elif agent is fidelity_reviewer:
            output = dict(decisions=[dict(unit_id=u["unit_id"], mismatches=[])
                                     for u in data["units"]])
        else:
            inventory = data["inventory"]
            ids = [entry["claim_id"] for entry in inventory]
            evidence = dict(source=dict(url=URL, title="Fixture source"), stance="supports",
                            passage_or_locator='"Sample quotation"', relevance="Mock support")
            if agent is fact_checker:
                output = dict(findings=[dict(claim_id=k, explanation="Test", verdict="Supported",
                                             citation_status="Checked", evidence=[evidence],
                                             correction=None) for k in ids])
            elif agent in (critic, scope_critic):
                output = dict(reviews=[dict(claim_id=k, assessment="Reviewed", concerns=[],
                                            confirmed_findings=["Positive"], contradictions=[],
                                            contextual_caveats=["Context"], needs_research=False)
                                       for k in ids])
        if self.change:
            self.change(agent, output)
        return result(output, search()) if agent in (fact_checker, scope_critic) else result(output)


def execute(change=None):
    return asyncio.run(run_script(TEXT, Simulated(change)))


class ScriptTests(TestCase):
    def test_inventory_and_rendering(self):
        self.assertFalse(extractor.tools)
        self.assertTrue(AgentOutputSchema(extractor.output_type).json_schema())
        run = execute()
        self.assertTrue(run.complete)
        with redirect_stdout(StringIO()):
            self.assertEqual(score(run, LABELS), 0)
        self.assertEqual(list(run.counts.values()), [13] * 2)
        self.assertEqual(run.inventory[0].wording, run.inventory[1].wording)
        self.assertNotEqual(run.inventory[0].assertion, run.inventory[1].assertion)
        for entry in run.inventory:
            self.assertEqual(entry.wording, TEXT[entry.start:entry.end])
        self.assertEqual(run.inventory[5].assertion, run.inventory[-1].assertion)
        self.assertNotEqual(run.inventory[5].start, run.inventory[-1].start)
        report = render_script(run, receipt(TEXT))
        self.assertEqual(re.findall(r"^### (C\d+)$", report, re.M), [f"C{i}" for i in range(1, 14)])
        self.assertIn("User citation missing", report)
        self.assertIn(f"<{USER_URL}>", report)
        self.assertIn("Observed in search by Fact Checker", report)
        self.assertIn("verbatim text unverified", report)
        self.assertIn("Confirmed — Positive", report)
        self.assertNotIn("Unresolved — Positive", report)

    def test_file_and_multiline_stdin(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "script.md"
            path.write_text(TEXT, encoding="utf-8")
            for argv in (["--mode", "legacy", "--file", str(path)], ["--mode", "legacy", "--stdin"],
                         ["--mode", "legacy"]):
                with patch("sys.stdin", StringIO(TEXT)), patch("main.save_report") as save, \
                        patch("main.run_script", return_value=execute()) as process, \
                        redirect_stdout(StringIO()) as out:
                    self.assertEqual(main(argv), 0)
                    process.assert_awaited_once_with(TEXT)
                    self.assertIn(receipt(TEXT), out.getvalue())
                    self.assertEqual(save.call_args.args[1], Path("research_report.md"))

    def test_source_coverage_and_unicode(self):
        text = "  Élan. Next sentence!\r\n\r\n" + "猫" * 2000
        units = index_units(text)
        self.assertEqual("".join(u.text for u in units), "".join(text.split()).replace("Nextsentence", "Next sentence"))
        for u in units:
            self.assertEqual(u.text, text[u.start:u.start + len(u.text)])

    def test_missing_middle_last_and_duplicate_extraction(self):
        def omit(agent, output):
            if agent is extractor:
                rows = output["units"]
                output["units"] = [r for r in rows if r["unit_id"] not in ("U5", "U12")]
                output["units"] += [r for r in rows if r["unit_id"] == "U3"]

        simulated = Simulated(omit)
        run = asyncio.run(run_script(TEXT, simulated))
        self.assertEqual(set(run.unaccounted), {"U3", "U5", "U12"})
        self.assertEqual(sum(a == extractor.name for a, _ in simulated.inputs), 4)
        self.assertFalse(run.complete)
        report = render_script(run, receipt(TEXT))
        self.assertIn("Unaccounted", report)
        self.assertIn("Maize originated", report)
        with patch("main.run_script", return_value=run), patch("main.save_report") as save, \
                patch("sys.stdin", StringIO(TEXT)), redirect_stdout(StringIO()):
            self.assertEqual(main(["--mode", "legacy"]), 1)
            self.assertEqual(save.call_args.args[1], Path("research_report.incomplete.md"))

    def test_missing_and_duplicate_stage_ids(self):
        for target, field, index in ((fact_checker, "findings", 1),
                                      (critic, "reviews", -1)):
            for mode in ("missing", "duplicate", "first_only"):
                def change(agent, output):
                    if agent is target:
                        rows = output[field]
                        if mode == "missing":
                            rows.pop(min(index, len(rows)-1))
                        elif mode == "duplicate":
                            rows.append(rows[0])
                        else:
                            output[field] = rows[:1]
                run = execute(change)
                if mode == "first_only":
                    self.assertTrue(run.complete)
                    continue
                self.assertFalse(run.complete)
                self.assertTrue(all(target.name in reason for reason in run.failed.values()))
                self.assertIn("**Incomplete**", render_script(run, receipt(TEXT)))

    def test_persistent_single_id_failure_and_render_validation(self):
        def omit(agent, output):
            if agent is critic:
                output["reviews"] = [r for r in output["reviews"] if r["claim_id"] != "C7"]

        run = execute(omit)
        self.assertEqual(list(run.failed), ["C7"])
        self.assertEqual(len(run.runs), 12)
        report = render_script(run, receipt(TEXT))
        self.assertIn("Rendered claims including incomplete entries — 13/13", report)
        self.assertIn("## Executive summary", report)
        run.inventory.reverse()
        with self.assertRaises(WorkflowError):
            render_script(run, receipt(TEXT))

    def test_rediscovered_script_citation(self):
        text = TEXT.replace(USER_URL, URL)
        run = asyncio.run(run_script(text, Simulated()))
        report = render_script(run, receipt(text))
        self.assertIn("User supplied at U2", report)
        self.assertIn("rediscovered", report)
        self.assertIn("Observed by Fact Checker", report)

    def test_independent_fidelity_audit(self):
        self.assertFalse(fidelity_reviewer.tools)
        self.assertTrue(AgentOutputSchema(fidelity_reviewer.output_type).json_schema())
        def alter(agent, output):
            if agent is extractor:
                for row in output["units"]:
                    if row["unit_id"] == "U2":
                        row["assertions"] = [dict(wording="Columbus", occurrence=1,
                                                  assertion="Earth is round.")]
            if agent is fidelity_reviewer:
                for row in output["decisions"]:
                    if row["unit_id"] == "U2":
                        row.update(mismatches=[dict(kind="unrelated", source_text="Columbus",
                                                proposed_text="Earth", assertion_index=1)])
        simulated = Simulated(alter)
        run = asyncio.run(run_script(TEXT, simulated))
        self.assertFalse(run.complete)
        self.assertIn("unrelated", run.unaccounted["U2"])
        audits = [p for name, p in simulated.inputs if name == fidelity_reviewer.name]
        self.assertEqual(len(audits), 2)
        self.assertEqual(len(audits[1]["units"]), 1)
        self.assertIn("Caribbean", audits[1]["units"][0]["text"])
        self.assertEqual(audits[1]["proposed"][0]["assertions"][0]["wording"], "Columbus")

    def test_repaired_extraction(self):
        def flag_once(agent, output):
            if agent is fidelity_reviewer and len(output["decisions"]) > 1:
                output["decisions"][1]["mismatches"].append(dict(kind="omitted", source_text="and reached", proposed_text=None, assertion_index=None))
        self.assertTrue(execute(flag_once).complete)

    def test_extraction_context_crosses_batch_boundaries_without_owning_spans(self):
        lines = ["Section."] * 7 + ["Imagine losing a day.", "That happened in the trial."]
        text = "\n".join(lines)
        simulated = Simulated(labels={f"U{i}": [] for i in range(1, 9)} | {
            "U9": ["The trial lost a day."],
        })
        run = asyncio.run(extract_script(text, simulated))
        payloads = [p for _, p in simulated.inputs if [u["unit_id"] for u in p["units"]] == ["U9"]]
        self.assertEqual(len(payloads), 2)
        for payload in payloads:
            self.assertEqual(payload["context_by_unit"], {"U9": [
                {"unit_id": "U8", "text": "Imagine losing a day."},
            ]})
        claim, = run.inventory
        self.assertEqual(claim.assertion, "The trial lost a day.")
        self.assertEqual(text[claim.start:claim.end], "That happened in the trial.")

    def test_opening_reference_requires_self_contained_assertion(self):
        script = "Imagine a shipment arriving early. That happened in the trial."
        for repair in (False, True):
            seen = 0

            def extract(agent, output):
                nonlocal seen
                if agent is extractor:
                    seen += 1
                    if repair and seen == 2:
                        output["units"][0]["assertions"][0]["assertion"] = (
                            "A shipment arrived early in the trial.")

            runner = Simulated(extract, labels={"U1": [], "U2": ["That happened in the trial."]})
            run = asyncio.run(extract_script(script, runner))
            self.assertEqual(seen, 2)
            retry = next(p for name, p in runner.inputs if name == extractor.name and "retry_reasons" in p)
            self.assertIn("Resolve the opening reference", retry["retry_reasons"]["U2"])
            if repair:
                claim, = run.inventory
                self.assertEqual(claim.wording, "That happened in the trial.")
                self.assertEqual(claim.assertion, "A shipment arrived early in the trial.")
            else:
                self.assertEqual(run.inventory, [])
                self.assertIn("U2", run.unresolved)

    def test_invalid_fidelity_retry_receives_rejected_reason_and_stays_fail_closed(self):
        # A normalized (non-verbatim) assertion still needs a valid review.
        # Verbatim whole-unit copies are covered by the calendar regression.
        sentence = "Every sample is identical, without exception."
        normalized = "Every sample is identical without exception."
        for retry_valid in (False, True):
            with self.subTest(retry_valid=retry_valid):
                attempts = []

                def change(agent, output):
                    if agent is fidelity_reviewer:
                        attempts.append(agent)
                        if len(attempts) == 1 or not retry_valid:
                            output["decisions"][0]["mismatches"].append({
                                "kind": "changed_qualifier", "source_text": "without exception",
                                "proposed_text": "identical", "assertion_index": 1,
                            })

                simulated = Simulated(change, labels={"U1": [normalized]})
                run = asyncio.run(extract_script(sentence, simulated))
                reviews = [p for name, p in simulated.inputs if name == fidelity_reviewer.name]
                self.assertEqual(reviews[1]["review_errors"], {"U1": "Quoted source phrase already present."})
                self.assertEqual(reviews[0]["proposed"], reviews[1]["proposed"])
                if retry_valid:
                    self.assertEqual([claim.assertion for claim in run.inventory], [normalized])
                else:
                    # The unreviewed normalized proposal is never admitted.
                    self.assertNotIn(normalized, [claim.assertion for claim in run.inventory])
                    self.assertEqual([claim.assertion for claim in run.inventory], [sentence])
                    self.assertIn("Verbatim fallback", run.dispositions["U1"].reason)
                    self.assertTrue(any(a.errors.get("U1") == "Quoted source phrase already present."
                                        for a in run.attempts))

    def test_budget_and_preflight(self):
        simulated = Simulated()
        run = asyncio.run(run_script(TEXT, simulated, call_limit=5))
        self.assertEqual(len(simulated.inputs), 5)
        self.assertFalse(run.complete)
        self.assertEqual(len(run.runs), 4)
        self.assertEqual(len(run.failed), 9)
        self.assertIn("budget exhausted", run.failed["C5"])
        self.assertIn("Agent calls — 5/5", render_script(run, receipt(TEXT)))
        simulated = Simulated()
        run = asyncio.run(run_script("Text.\n" * (MAX_UNITS+1), simulated))
        self.assertEqual(len(run.unaccounted), MAX_UNITS+1)
        self.assertEqual(simulated.inputs, [])

    def test_source_spacing_and_citation_status(self):
        def change(agent, output):
            if agent is fact_checker:
                for row in output["findings"]:
                    row["citation_status"] = "Existing citations invented"
        text = TEXT.replace("The voyages", "The   voyages")
        report = render_script(asyncio.run(run_script(text, Simulated(change))), receipt(text))
        self.assertIn("The   voyages", report)
        self.assertNotIn("Existing citations invented", report)
        self.assertIn("Not observed in batch search", report)

    def test_long_links_are_never_truncated(self):
        url = "https://example.org/" + "x" * 1700
        units = index_units("a" * 1000 + "[" + url + "]")
        self.assertEqual([c.url for u in units for c in u.citations], [url])
        with self.assertRaisesRegex(WorkflowError, "URL exceeds"):
            index_units(url + "x" * 200)

    def test_file_cannot_be_replaced_by_output(self):
        from contextlib import chdir
        with TemporaryDirectory() as directory, chdir(directory), redirect_stdout(StringIO()):
            for name in ("research_report.md", "research_report.incomplete.md"):
                Path(name).write_text(TEXT)
                with patch("main.run_script") as process:
                    self.assertEqual(main(["--file", name]), 1)
                    process.assert_not_called()
                self.assertEqual(Path(name).read_text(), TEXT)

    def test_unobserved_user_url_and_missing_evidence(self):
        for mode in ("missing", "user"):
            def change(agent, output):
                if agent is fact_checker:
                    row = output["findings"][0]
                    if mode == "missing":
                        row["evidence"] = []
                    else:
                        row["evidence"][0]["source"]["url"] = USER_URL
            run = execute(change)
            self.assertTrue(run.complete)
            self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_followup_and_contradictions(self):
        requested = False

        def change(agent, output):
            nonlocal requested
            if agent is critic and not requested:
                requested = True
                output["reviews"][0].update(needs_research=True, contradictions=["Counterexample"])

        simulated = Simulated(change)
        run = asyncio.run(run_script(TEXT, simulated))
        self.assertTrue(run.complete)
        inputs = [d["inventory"] for a, d in simulated.inputs if a == fact_checker.name]
        self.assertEqual(inputs[0][:1], inputs[1])
        self.assertIn("Counterexample", render_script(run, receipt(TEXT)))
