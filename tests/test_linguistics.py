"""Synthetic stage responses test control flow only. No network or model calls."""

import asyncio
from unittest import TestCase

from agents import AgentOutputSchema
from evals.script_coverage import load_fixture
from orchestrator import (critic, extractor, fact_checker, fidelity_reviewer, manager,
                          scope_critic)
from reporting import render_script
from script_stages import scope_for
from scripts import receipt, run_script
from tests.test_scripts import Simulated
from tests.test_workflow import URL, result, search


TEXT, LABELS = load_fixture("linguistics")
EXCLUSIVE = LABELS["U9"][0]
CHARTER = "https://example.org/mock-charter"


def single(change=None, labels=None, runner_type=Simulated):
    labels = labels or {"U1": [EXCLUSIVE]}
    return asyncio.run(run_script(labels["U1"][0], runner_type(change, labels)))


class LinguisticsTests(TestCase):
    def test_false_claims_and_causal_relationships_preserved(self):
        self.assertEqual(receipt(TEXT), "Received 1058 characters · 160 words · 14 lines · 7 paragraphs")
        simulated = Simulated(labels=LABELS)
        script = asyncio.run(run_script(TEXT, simulated))
        self.assertTrue(script.complete)
        self.assertEqual(len(script.dispositions), 10)
        self.assertEqual([c.assertion for c in script.inventory], sum(LABELS.values(), []))
        for key, run in script.runs.items():
            self.assertEqual(run.research.claims[0].text, script.inventory[int(key[1:])-1].assertion)
        for name, data in simulated.inputs:
            if name == critic.name and "required_scope" in data:
                self.assertEqual(len(data["inventory"]), 1)
        self.assertIn("causal", scope_for(LABELS["U10"][-1]))
        self.assertIn("ranking", scope_for(LABELS["U3"][0]))
        self.assertIn("comparative", scope_for(LABELS["U3"][1]))
        self.assertIn("absolute", scope_for(LABELS["U7"][0]))
        self.assertIn("universal", scope_for(LABELS["U6"][0]))
        self.assertIn("exclusive", scope_for(EXCLUSIVE))

    def test_invalid_rebuttal_retries_reviewer_only(self):
        def rebut(agent, output):
            if agent is fidelity_reviewer:
                output["decisions"][0]["mismatches"] = [
                    dict(kind="unrelated", source_text="This is incorrect", proposed_text="Quebec",
                         assertion_index=1)]
        run = single(rebut, {"U1": [EXCLUSIVE, "Quebec"]})
        self.assertEqual([a.stage for a in run.attempts][:3],
                         [extractor.name, fidelity_reviewer.name, fidelity_reviewer.name])
        # The unreviewed two-assertion proposal is never admitted; only the
        # exact sentence is checked, labeled as a fallback.
        self.assertEqual([c.assertion for c in run.inventory], [EXCLUSIVE])
        self.assertIn("Verbatim fallback", run.dispositions["U1"].reason)
        self.assertIn("Verbatim fallback", render_script(run, receipt(EXCLUSIVE)))

    def test_qualifier_repair_uses_source_spans(self):
        first = True
        def repair(agent, output):
            nonlocal first
            if agent is extractor and first:
                output["units"][0]["assertions"][0]["assertion"] = "Quebec is a Canadian province."
            if agent is fidelity_reviewer and first:
                first = False
                output["decisions"][0]["mismatches"] = [
                    dict(kind="changed_qualifier", source_text="the only", proposed_text="a",
                         assertion_index=1)]
        run = single(repair)
        self.assertTrue(run.complete)
        self.assertEqual(run.inventory[0].assertion, EXCLUSIVE)
        self.assertEqual(sum(a.stage == extractor.name for a in run.attempts), 2)

    def test_research_cannot_rewrite(self):
        schema = AgentOutputSchema(fact_checker.output_type).json_schema()
        self.assertNotIn("text", schema["$defs"]["Finding"]["properties"])
        def rewrite(agent, output):
            if agent is fact_checker:
                output["findings"][0]["text"] = "Changed"
        run = single(rewrite)
        self.assertFalse(run.complete)
        self.assertIn("Fact Checker", run.failed["C1"])

    def test_quebec_only_evidence_is_partial(self):
        def partial(agent, output):
            if agent is fact_checker:
                output["findings"][0]["evidence"][0]["relevance"] = "French is official in Quebec."
            if agent is scope_critic:
                output["reviews"][0].update(assessment="Supported", confirmed_findings=["Supported"])
        run = single(partial)
        self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")
        self.assertNotIn("Supported", render_script(run, receipt(EXCLUSIVE)))

    def test_counterexample_requires_independent_evidence(self):
        class CharterRunner(Simulated):
            async def __call__(self, agent, raw, max_turns):
                response = await super().__call__(agent, raw, max_turns)
                if agent is scope_critic:
                    return result(response.final_output, search(urls=[CHARTER]))
                return response

        def counter(agent, output):
            if agent is scope_critic:
                output["reviews"][0].update(scope_assessment="counterexample", scope_evidence=[
                    dict(source=dict(url=CHARTER, title="Mock Charter"), stance="contradicts",
                         full_scope=True, passage_or_locator="Charter 16(2)",
                         relevance="French is also official in New Brunswick.")])
        self.assertEqual(single(counter).runs["C1"].checks.findings[0].verdict, "Insufficient evidence")
        run = single(counter, runner_type=CharterRunner)
        self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Contradicted")
        report = render_script(run, receipt(EXCLUSIVE))
        self.assertIn("New Brunswick", report)
        self.assertIn("Charter 16", report)
        self.assertIn(CHARTER, report)

    def test_missing_critic_search_is_incomplete(self):
        class NoSearch(Simulated):
            async def __call__(self, agent, raw, max_turns):
                response = await super().__call__(agent, raw, max_turns)
                return result(response.final_output) if agent is scope_critic else response
        run = single(runner_type=NoSearch)
        self.assertIn("did not execute", run.failed["C1"])
        self.assertEqual(sum(a.stage == fact_checker.name for a in run.attempts), 1)
        self.assertFalse(any(a.stage == manager.name for a in run.attempts))

    def test_failed_id_retried_without_replaying_valid_stages(self):
        def omit(agent, output):
            if agent is fact_checker and len(output["findings"]) > 1:
                output["findings"].pop()
        run = single(omit, {"U1": ["Quebec", "French"]})
        self.assertTrue(run.complete)
        self.assertEqual(sum(a.stage == critic.name for a in run.attempts), 1)
        retries = [a for a in run.attempts if a.retry]
        self.assertEqual([(a.stage, a.ids) for a in retries], [("Fact Checker", ("C2",))])
        self.assertIn("Missing claim ID C2", render_script(run, receipt(EXCLUSIVE)))

    def test_unknown_and_duplicate_ids_are_distinct(self):
        for key, reason in (("C1", "Duplicate claim ID C1"), ("C999", "Unknown claim ID — C999")):
            def add(agent, output):
                if agent is fact_checker:
                    output["findings"].append(dict(output["findings"][0], claim_id=key))
            self.assertIn(reason, single(add).failed["C1"])

    def test_partial_refutation_is_not_definitive(self):
        def partial(agent, output):
            if agent is fact_checker:
                row = output["findings"][0]
                row["verdict"] = "Contradicted"
                row["evidence"][0]["stance"] = "contradicts"
        self.assertEqual(single(partial).runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_positive_full_scope_requires_two_assessments(self):
        def establish(agent, output):
            if agent is fact_checker:
                row = output["findings"][0]
                row["scope_assessment"] = "full"
                row["evidence"][0]["full_scope"] = True
            if agent is scope_critic:
                output["reviews"][0].update(scope_assessment="full", scope_evidence=[
                    dict(source=dict(url=URL, title="Mock complete comparison"), stance="supports",
                         full_scope=True, passage_or_locator="Table A", relevance="Complete domain.")])
        run = single(establish, {"U1": ["Only one object appears in this hypothetical table."]})
        self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Supported")

    def test_current_or_prior_researcher_opposition_prevents_support(self):
        for followup in (False, True):
            first = True
            def conflict(agent, output):
                nonlocal first
                if agent is fact_checker and first:
                    item = output["findings"][0]["evidence"][0]
                    item.update(stance="contradicts", full_scope=True)
                if agent is fact_checker:
                    row = output["findings"][0]
                    row["scope_assessment"] = "full"
                    row["evidence"][0]["full_scope"] = True
                if agent is scope_critic:
                    output["reviews"][0].update(
                        needs_research=first and followup, scope_assessment="full",
                        scope_evidence=[dict(source=dict(url=URL, title="Mock table"),
                                             stance="supports", full_scope=True,
                                             passage_or_locator="Table A", relevance="Complete")])
                    first = False
            run = single(conflict)
            self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_partial_assessment_cannot_establish_counterexample_or_misleading(self):
        for scenario in ("counter", "context"):
            def conflict(agent, output):
                if agent is fact_checker and scenario == "context":
                    row = output["findings"][0]
                    row.update(verdict="Misleading", scope_assessment="partial")
                    row["evidence"][0]["stance"] = "context"
                if agent is scope_critic and scenario == "counter":
                    output["reviews"][0].update(scope_assessment="partial", scope_evidence=[
                        dict(source=dict(url=URL, title="Mock table"), stance="contradicts",
                             full_scope=True, passage_or_locator="Table A", relevance="Partial")])
            run = single(conflict)
            self.assertEqual(run.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_attempt_accuracy_at_budget_boundary(self):
        run = asyncio.run(run_script(TEXT, Simulated(labels=LABELS), call_limit=6))
        self.assertEqual(len(run.attempts), 6)
        for attempt in run.attempts:
            self.assertLessEqual(set(attempt.errors), set(attempt.ids))
        self.assertIn("Not started", run.failed["C4"])
        self.assertNotIn("C4", run.attempts[-1].errors)

    def test_unexpected_extraction_and_review_ids_record_errors(self):
        for target, field in ((extractor, "units"), (fidelity_reviewer, "decisions")):
            def modify(agent, output):
                if agent is target:
                    output[field][0]["unit_id"] = "U99"
            run = single(modify, {"U1": [EXCLUSIVE, "Quebec"]})
            if target is extractor:
                self.assertFalse(run.complete)
            else:
                # The extractor did classify U1 as factual; no review passed.
                self.assertEqual([c.assertion for c in run.inventory], [EXCLUSIVE])
                self.assertIn("Verbatim fallback", run.dispositions["U1"].reason)
            for attempt in run.attempts:
                if attempt.stage == target.name:
                    self.assertIn("Unexpected", attempt.errors["U1"])

    def test_opt_in_factual_scoring(self):
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        from evals.linguistics_factual import main, score_factual
        with patch("evals.linguistics_factual.run_script") as live, redirect_stdout(StringIO()):
            self.assertEqual(main([]), 0)
            live.assert_not_called()
        def counter(agent, output):
            if agent is scope_critic and output["reviews"][0]["claim_id"] == "C20":
                output["reviews"][0].update(scope_assessment="counterexample", scope_evidence=[
                    dict(source=dict(url=URL, title="Mock Charter"), stance="contradicts",
                         full_scope=True, passage_or_locator="Section 16(2)",
                         relevance="New Brunswick is a counterexample.")])
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(score_factual(asyncio.run(run_script(TEXT, Simulated(counter, LABELS)))), 0)
            self.assertEqual(score_factual(asyncio.run(run_script(TEXT, Simulated(labels=LABELS)))), 1)
        self.assertIn("completed searches", out.getvalue())

    def test_material_qualification_requires_agreement_and_direct_evidence(self):
        for scenario in ("agreed", "disagreement", "context", "partial", "conflict"):
            with self.subTest(scenario=scenario):
                def qualify(agent, output):
                    item = dict(source=dict(url=URL, title="Mock comparison"),
                                stance="qualifies", full_scope=True,
                                passage_or_locator="Table B", relevance="Only at equal load.")
                    if agent is fact_checker:
                        output["findings"][0].update(verdict="Misleading",
                            scope_assessment="qualified", evidence=[item],
                            explanation="The comparison omits the equal-load condition.")
                    if agent is scope_critic:
                        if scenario == "context":
                            item["stance"] = "context"
                        if scenario == "partial":
                            item["full_scope"] = False
                        output["reviews"][0].update(
                            scope_assessment="partial" if scenario == "disagreement" else "qualified",
                            scope_evidence=[item])
                    if agent is fact_checker and scenario == "conflict":
                        output["findings"][0]["evidence"].append(dict(item, stance="supports"))
                run = single(qualify, {"U1": ["Device A uses less power than device B."]})
                verdict = run.runs["C1"].checks.findings[0].verdict
                self.assertEqual(verdict, "Misleading" if scenario == "agreed" else "Insufficient evidence")
