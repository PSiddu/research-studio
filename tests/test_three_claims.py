"""Offline simulation of the three-claim failure, using synthetic source data."""

import asyncio
import json
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as Obj
from unittest import TestCase

from evals.script_coverage import load_fixture
from main import main
from orchestrator import critic, fact_checker, scope_critic, fidelity_reviewer, run_research
from reporting import render_script
from scripts import receipt, run_script
from sources import diagnostic_url
from tests.test_scripts import Simulated
from tests.test_workflow import result, search
from validation import WorkflowError, source_key, pdf_page


TEXT, LABELS = load_fixture("three_claims")
LAW = "https://law.example.org/act?section=45.1"
PDF = "https://publications.example.org/study.pdf"
NEW = "https://source.example.org/other"
LOST = "https://publisher.example.org/book.pdf#page=23"


def evidence(url, stance="contradicts"):
    return dict(source=dict(url=url, title="Simulated reference"), stance=stance,
                full_scope=True, passage_or_locator="Section 45.1", relevance="Mock refutation")


def annotation(url):
    return Obj(type="message", content=[Obj(annotations=[Obj(type="url_citation", url=url)])])


def page(url):
    return Obj(type="web_search_call", status="completed", id="page",
               action=Obj(type="open_page", url=url))


class Replay(Simulated):
    def __init__(self, mode="normal"):
        super().__init__(labels=LABELS)
        self.mode = mode

    async def __call__(self, agent, raw, max_turns):
        output = await super().__call__(agent, raw, max_turns)
        if agent is fact_checker:
            if len(output.final_output["findings"]) == 1:
                if self.mode == "page_only":
                    return result(output.final_output, page(LAW), annotation(NEW))
                row = output.final_output["findings"][0]
                row.update(verdict="Insufficient evidence", evidence=[],
                           explanation="Targeted search found no usable source.")
                return result(output.final_output, search(urls=[NEW]))
            a, b, c = output.final_output["findings"]
            a["evidence"] = [] if self.mode in ("empty", "insufficient") else [evidence(LOST, "supports")]
            if self.mode == "insufficient":
                a["verdict"] = "Insufficient evidence"
            if self.mode == "guess":
                a["evidence"] = [evidence("S1", "supports")]
            b.update(verdict="Contradicted", scope_assessment="full", evidence=[evidence(NEW)])
            c.update(verdict="Contradicted", scope_assessment="full",
                     evidence=[evidence(LAW), evidence(PDF + "#page=24"),
                               evidence("https://bad.example.org/book?token=private123")])
            calls = [search(urls=[LAW, NEW]), annotation(PDF + "?utm_source=openai")]
            if self.mode == "valid":
                calls.append(annotation(LOST))
                c["evidence"].pop()
            if self.mode == "page_only":
                calls = [page(LAW), annotation(NEW)]
            return result(output.final_output, *calls)
        if agent is scope_critic:
            key = json.loads(raw)["inventory"][0]["claim_id"]
            row = output.final_output["reviews"][0]
            if key == "C2":
                row.update(scope_assessment="counterexample", scope_evidence=[evidence(NEW)])
                return result(output.final_output, search(urls=[]), page(NEW))
            row.update(assessment="Contradicted", needs_research=True, scope_assessment="full",
                       scope_evidence=[evidence(LAW), evidence("S3")])
            return result(output.final_output, search(urls=[NEW if self.mode == "inherited" else LAW]))
        return output


class ThreeClaims(TestCase):
    def test_all_references_observed(self):
        run = asyncio.run(run_script(TEXT, Replay("valid")))
        self.assertTrue(run.complete)
        self.assertEqual([r.checks.findings[0].verdict for r in run.runs.values()],
                         ["Supported", "Contradicted", "Contradicted"])
        self.assertEqual(run.calls_used, 5)
        self.assertFalse(any(a.retry or a.errors or a.diagnostics for a in run.attempts))
        section = render_script(run, receipt(TEXT)).split("### C1")[1].split("### C2")[0]
        self.assertIn("Observed in URL annotation by Fact Checker", section)
        self.assertNotIn("Observed in search", section)

    def test_input_credentials_rejected_before_model_and_output(self):
        for url in ("https://fixture.example/path?api_key=SyntheticPassword",
                    "https://fixture.example/?a=1&access%5Ftoken=SyntheticPassword",
                    "https://user:SyntheticPassword@fixture.example/"):
            text = f"Test [reference]({url})"
            for workflow in (run_script, run_research):
                runner = AsyncMock()
                with self.assertRaises(WorkflowError) as caught:
                    asyncio.run(workflow(text, runner))
                runner.assert_not_awaited()
                self.assertNotIn("SyntheticPassword", str(caught.exception))
            for script_mode in (True, False):
                with patch("main.read_input", return_value=(text, script_mode)), \
                        patch("main.run_script") as script, patch("main.run_research") as question, \
                        patch("main.save_report") as save, redirect_stdout(StringIO()) as output:
                    self.assertEqual(main([]), 1)
                    self.assertNotIn("SyntheticPassword", output.getvalue())
                    script.assert_not_called()
                    question.assert_not_called()
                    save.assert_not_called()

    def test_rejected_critic_counterexample_blocks_supported(self):
        def reject(agent, output):
            if agent is critic:
                output["reviews"][0].update(scope_assessment="counterexample",
                                            assessment="Contradicted", scope_evidence=[evidence(LOST)])
        script = asyncio.run(run_script(TEXT, Simulated(reject, LABELS)))
        run = script.runs["C1"]
        self.assertEqual(run.checks.findings[0].verdict, "Insufficient evidence")
        self.assertFalse(run.critique.reviews[0].confirmed_findings)

    def test_conditionals_and_causal_sources_require_review(self):
        for sentence in ("The storm led to flooding.", "Ice melts if heated.",
                         "The plant survives unless water freezes."):
            run = asyncio.run(run_script(sentence, Simulated(labels={"U1": [sentence]})))
            self.assertEqual(run.attempts[1].stage, fidelity_reviewer.name)

    def test_pdf_path_required(self):
        url = "https://fixture.example/download?file=sample.pdf#page=7"
        self.assertIsNone(pdf_page(url))
        self.assertEqual(source_key(url), url)
        self.assertEqual(pdf_page(PDF + "?file=test#page=7"), "7")

    def test_first_pass(self):
        replay = Replay()
        script = asyncio.run(run_script(TEXT, replay))
        self.assertEqual(receipt(TEXT), "Received 162 characters · 24 words · 7 lines · 3 paragraphs")
        self.assertTrue(script.complete)
        self.assertEqual([a.stage for a in script.attempts],
                         ["Claim Extractor", "Fact Checker", "Critic", "Critic", "Critic"])
        self.assertFalse(any(a.retry for a in script.attempts))
        self.assertEqual(list(script.runs), ["C1", "C2", "C3"])
        self.assertEqual([r.checks.findings[0].verdict for r in script.runs.values()],
                         ["Insufficient evidence", "Contradicted", "Contradicted"])
        self.assertEqual([r.kind for r in script.registry.seen["S3"]], ["annotation"])
        self.assertEqual(script.registry.urls["S3"], PDF + "?utm_source=openai")
        self.assertIn(("C3", "S3", 5, False), script.registry.uses)
        self.assertIn(("C3", "S1", 5, True), script.registry.uses)
        report = render_script(script, receipt(TEXT))
        self.assertIn("PDF page 24", report)
        self.assertIn("annotation #2", report)
        self.assertIn("inherited", report)
        self.assertIn("publisher.example.org/book.pdf#page=23", report)
        self.assertNotIn("private123", report)
        self.assertNotIn("Observed in search by  ·", report)
        self.assertEqual(len(script.runs["C3"].checks.findings[0].evidence), 3)

    def test_guessed_id_does_not_trigger_search_retry(self):
        run = asyncio.run(run_script(TEXT, Replay("guess")))
        self.assertEqual(run.calls_used, 5)
        self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_empty_proposal_retries_only_missing_claim_once(self):
        for mode in ("empty", "insufficient"):
            run = asyncio.run(run_script(TEXT, Replay(mode)))
            self.assertTrue(run.complete)
            self.assertEqual(run.calls_used, 6)
            self.assertEqual([(a.stage, a.ids) for a in run.attempts if a.retry],
                             [("Fact Checker", ("C1",))])
            self.assertEqual(run.counts["Fact Checker"], 3)
            self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_inherited_evidence_cannot_prove_counterexample(self):
        replay = Replay("inherited")
        # Remove the separate request for further research to isolate the scope gate.
        original = replay.__call__
        async def simulate(agent, raw, max_turns):
            output = await original(agent, raw, max_turns)
            if agent is scope_critic:
                output.final_output["reviews"][0]["needs_research"] = False
            return output
        run = asyncio.run(run_script(TEXT, simulate))
        self.assertEqual(run.runs["C3"].checks.findings[0].verdict, "Insufficient evidence")

    def test_page_and_annotation_are_not_searches(self):
        run = asyncio.run(run_script(TEXT, Replay("page_only")))
        self.assertFalse(run.complete)
        self.assertFalse(run.runs)

    def test_source_identity(self):
        self.assertEqual(source_key(PDF), source_key(
            "https://PUBLICATIONS.example.org:443/study.pdf?utm_medium=x#page=23"))
        for changed in ("?document=3", "#table", "/section", "?document=4", "#page=0"):
            self.assertNotEqual(source_key(PDF), source_key(PDF + changed))
        self.assertNotEqual(source_key(NEW), source_key(NEW + "#page=2"))
        self.assertNotIn("private", diagnostic_url("https://site.example/sample?q=private"))
        self.assertIn("q=", diagnostic_url("https://site.example/sample?q=private"))
        self.assertNotIn("private", diagnostic_url("https://private@site.example/sample"))

    def test_conditional_review_and_dropped_qualifier(self):
        from orchestrator import extractor, fidelity_reviewer
        def change(agent, output):
            if agent is extractor:
                output["units"][0]["assertions"][0]["assertion"] = "Quebec is a province."
        run = asyncio.run(run_script(TEXT, Simulated(change, LABELS)))
        # The distorted proposal is never admitted. The deterministic rejection
        # stays recorded and only the exact source sentence is checked.
        errors = [a.errors.get("U3", "") for a in run.attempts]
        self.assertTrue(any("Missing qualifier only" in e for e in errors))
        self.assertNotIn("Quebec is a province.", [c.assertion for c in run.inventory])
        self.assertIn("Verbatim fallback", run.dispositions["U3"].reason)
        self.assertEqual([a.ids for a in run.attempts if a.stage == fidelity_reviewer.name],
                         [("U3",), ("U3",)])
        text = "A and B are large and both have two moons."
        run = asyncio.run(run_script(text, Simulated(labels={"U1": [text]})))
        self.assertIn(fidelity_reviewer.name, [a.stage for a in run.attempts])

    def test_ranked_diagnostics(self):
        from sources import Registry
        from scripts import Attempt
        registry = Registry()
        attempt = Attempt("Fact Checker", ("C1",), False)
        urls = [f"https://a.example/path{i}" for i in range(4)] + [
            "https://target.example/actual.pdf?edition=private"]
        registry.observe(result({}, search(urls=urls)), attempt, 1)
        raw = "https://target.example/request.pdf?edition=private#page=3"
        registry.admit([Obj(source=Obj(url=raw))], "C1", 1, attempt)
        message = attempt.diagnostics[0]
        self.assertIn("actual.pdf", message)
        self.assertIn("request.pdf", message)
        self.assertIn("edition=", message)
        self.assertIn("#page=3", message)
        self.assertNotIn("private", message)
