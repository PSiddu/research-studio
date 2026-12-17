"""Offline regression for the 150-word Gregorian/Ethiopian calendar script.

The script text was reconstructed from the preserved incomplete report, whose
source offsets it matches exactly. The simulated agent outputs reproduce the
failure pattern recorded in that report. They contain no factual verdicts.
"""

import asyncio
import json
from unittest import TestCase

from orchestrator import extractor, fidelity_reviewer
from schemas import BoundEvidence, Review, Source
from script_phases import checker_corroborates, matches_selection
from scripts import extract_script, index_units, run_script
from tests.test_scripts import Simulated
from tests.test_selection import FirstPassPhases

UNITS = [
    "Imagine going to sleep on October 4 and waking up the next morning on October 15.",
    "That is exactly what happened in several European countries in 1582 when the Gregorian calendar was introduced.",
    "The Gregorian calendar was introduced by Pope Gregory XIII to correct inaccuracies in the Julian calendar.",
    "Under the Gregorian system, every year divisible by four is a leap year, without exception.",
    "However, not every country adopted the new calendar immediately.",
    "Britain and its American colonies continued using the Julian calendar until 1752.",
    "Even today, the Gregorian calendar is not the only calendar in official use.",
    "Ethiopia uses a calendar containing thirteen months, each of which has exactly thirty days.",
    "Perhaps the most interesting part of all this is how something as seemingly objective as the date can depend on the society you live in.",
    "I think calendars are one of the most fascinating inventions in human history.",
]
TEXT = "\n\n".join(f"{UNITS[i]} {UNITS[i + 1]}" for i in range(0, 10, 2)) + "\n"
OFFSETS = [(0, 81), (82, 193), (195, 301), (302, 393), (395, 459),
           (460, 541), (543, 619), (620, 711), (713, 849), (850, 928)]
RESOLVED_U2 = ("Several European countries skipped from October 4 directly to October 15 "
               "in 1582 when the Gregorian calendar was introduced.")


class CalendarReplay(Simulated):
    """First extraction repeats the recorded proposals; the reviewer repeats its invalid objections."""

    def __init__(self):
        super().__init__(labels={})
        self.extractions = 0

    def disposition(self, key, text, retry):
        verbatim = [dict(wording=text, occurrence=1, assertion=text)]
        if key in ("U1", "U10") and retry:
            return "non-factual", []
        if key == "U9":
            return "non-factual", []
        if key == "U2" and retry:
            return "claims", [dict(wording=text, occurrence=1, assertion=RESOLVED_U2)]
        if key == "U5":
            return "claims", [dict(wording=text, occurrence=1,
                                   assertion="Not every country adopted the new calendar immediately.")]
        return "claims", verbatim

    async def __call__(self, agent, raw, max_turns):
        data = json.loads(raw)
        self.inputs.append((agent.name, data))
        if agent is extractor:
            self.extractions += 1
            retry = "retry_reasons" in data
            units = []
            for unit in data["units"]:
                kind, assertions = self.disposition(unit["unit_id"], unit["text"], retry)
                units.append(dict(unit_id=unit["unit_id"], disposition=kind,
                                  assertions=assertions, reason="Replay"))
            return _result(dict(units=units))
        if agent is fidelity_reviewer:
            decisions = []
            for unit in data["units"]:
                mismatches = []
                if unit["unit_id"] == "U4":
                    mismatches = [dict(kind="changed_qualifier", source_text="without exception",
                                       proposed_text="every year", assertion_index=1)]
                if unit["unit_id"] == "U8":
                    mismatches = [dict(kind="changed_relation", source_text="exactly thirty days",
                                       proposed_text="exactly thirty days", assertion_index=1)]
                decisions.append(dict(unit_id=unit["unit_id"], mismatches=mismatches))
            return _result(dict(decisions=decisions))
        raise AssertionError(f"Unexpected agent {agent.name}")


def _result(output):
    from tests.test_workflow import result
    return result(output)


class CalendarRegression(TestCase):
    def test_reconstruction_matches_report_offsets(self):
        self.assertEqual((len(TEXT), len(TEXT.split()), len(TEXT.splitlines())), (929, 150, 9))
        units = index_units(TEXT)
        self.assertEqual([(u.start, u.start + len(u.text)) for u in units], OFFSETS)
        self.assertEqual([u.text for u in units], UNITS)

    def test_false_verbatim_claims_reach_inventory_and_framing_is_excluded(self):
        runner = CalendarReplay()
        script = asyncio.run(extract_script(TEXT, runner))
        self.assertEqual(script.unaccounted, {})
        self.assertEqual(script.unresolved, {})
        by_unit = {e.unit.unit_id: e for e in script.inventory}
        self.assertEqual(sorted(by_unit, key=lambda k: int(k[1:])),
                         ["U2", "U3", "U4", "U5", "U6", "U7", "U8"])
        # Both deliberately false assertions survive verbatim.
        self.assertEqual(by_unit["U4"].assertion, UNITS[3])
        self.assertEqual(by_unit["U8"].assertion, UNITS[7])
        # The contextual reference is resolved while the literal span is kept.
        self.assertEqual(by_unit["U2"].assertion, RESOLVED_U2)
        for entry in script.inventory:
            self.assertEqual(TEXT[entry.start:entry.end], entry.wording)
        for key in ("U1", "U9", "U10"):
            self.assertEqual(script.dispositions[key].disposition, "non-factual")
        # The conservative review still runs once; its provably invalid
        # objections to exact copies are rejected without a futile retry.
        reviewed = [u["unit_id"] for name, p in runner.inputs if name == fidelity_reviewer.name
                    for u in p["units"]]
        self.assertEqual((reviewed.count("U4"), reviewed.count("U8")), (1, 1))
        notes = [d for a in script.attempts for d in a.diagnostics]
        self.assertTrue(any(d.startswith("U4 · Invalid objection to an exact source copy") for d in notes))
        self.assertTrue(any(d.startswith("U8 · Invalid objection to an exact source copy") for d in notes))
        retries = [p["retry_reasons"] for name, p in runner.inputs
                   if name == extractor.name and "retry_reasons" in p]
        reasons = {k: v for r in retries for k, v in r.items()}
        self.assertIn("opening reference", reasons["U2"])
        self.assertIn("opinion framing", reasons["U1"])
        self.assertIn("opinion framing", reasons["U10"])

    def test_framing_that_persists_stays_unresolved(self):
        class Stubborn(CalendarReplay):
            def disposition(self, key, text, retry):
                if key == "U10":
                    return "claims", [dict(wording=text, occurrence=1, assertion=text)]
                return super().disposition(key, text, retry)

        script = asyncio.run(extract_script(TEXT, Stubborn()))
        self.assertIn("U10", script.unaccounted)
        self.assertNotIn("U10", {e.unit.unit_id for e in script.inventory})


    def test_compound_split_with_unusable_review_checks_exact_sentence(self):
        parts = ["Ethiopia uses a calendar containing thirteen months.",
                 "Each of the thirteen months of the Ethiopian calendar has exactly thirty days."]

        class Split(CalendarReplay):
            def disposition(self, key, text, retry):
                if key == "U8":
                    return "claims", [dict(wording=text, occurrence=1, assertion=a) for a in parts]
                return super().disposition(key, text, retry)

        script = asyncio.run(extract_script(TEXT, Split()))
        self.assertEqual(script.unaccounted, {})
        self.assertFalse({e.assertion for e in script.inventory} & set(parts))
        self.assertEqual([e.assertion for e in script.inventory if e.unit.unit_id == "U8"], [UNITS[7]])
        self.assertIn("Verbatim fallback", script.dispositions["U8"].reason)

    def test_live_reorder_objection_then_truth_judged_withdrawal(self):
        """Replays live run calendar-frozen-2 for U4 (ledger b133f21d)."""
        reordered = ("Every year divisible by four is a leap year under the Gregorian system "
                     "without exception.")

        class Live(CalendarReplay):
            def disposition(self, key, text, retry):
                if key == "U4":
                    if retry:
                        return "non-factual", []
                    return "claims", [dict(wording=text, occurrence=1, assertion=reordered)]
                return super().disposition(key, text, retry)

            async def __call__(self, agent, raw, max_turns):
                if agent is fidelity_reviewer:
                    data = json.loads(raw)
                    self.inputs.append((agent.name, data))
                    decisions = []
                    for unit in data["units"]:
                        mismatches = []
                        if unit["unit_id"] == "U4":
                            proposal = next(p for p in data["proposed"] if p["unit_id"] == "U4")
                            if proposal["assertions"]:
                                mismatches = [dict(kind="changed_qualifier", source_text=unit["text"],
                                                   proposed_text=reordered, assertion_index=1)]
                            else:
                                mismatches = [dict(kind="omitted", source_text=unit["text"],
                                                   proposed_text=None, assertion_index=None)]
                        decisions.append(dict(unit_id=unit["unit_id"], mismatches=mismatches))
                    return _result(dict(decisions=decisions))
                return await super().__call__(agent, raw, max_turns)

        script = asyncio.run(extract_script(TEXT, Live()))
        self.assertEqual(script.unaccounted, {})
        u4 = [e for e in script.inventory if e.unit.unit_id == "U4"]
        self.assertEqual([e.assertion for e in u4], [UNITS[3]])
        self.assertEqual(TEXT[u4[0].start:u4[0].end], UNITS[3])
        self.assertIn("Verbatim fallback", script.dispositions["U4"].reason)

    def test_conditional_units_never_use_the_fallback(self):
        text = "Ice melts if heated, and every glacier would vanish."

        def change(agent, output):
            if agent is fidelity_reviewer:
                output["decisions"][0]["mismatches"] = [dict(
                    kind="changed_qualifier", source_text="every glacier", proposed_text="Ice",
                    assertion_index=1)]
        runner = Simulated(change, labels={"U1": ["Ice melts when heated."]})
        script = asyncio.run(extract_script(text, runner))
        self.assertIn("U1", script.unaccounted)
        self.assertFalse(script.inventory)

    def test_valid_split_review_keeps_decomposition(self):
        parts = ["Ethiopia uses a calendar containing thirteen months.",
                 "Each of the thirteen months of the Ethiopian calendar has exactly thirty days."]

        class SplitAccepted(CalendarReplay):
            def disposition(self, key, text, retry):
                if key == "U8":
                    return "claims", [dict(wording=text, occurrence=1, assertion=a) for a in parts]
                return super().disposition(key, text, retry)

            async def __call__(self, agent, raw, max_turns):
                if agent is fidelity_reviewer:
                    data = json.loads(raw)
                    self.inputs.append((agent.name, data))
                    return _result(dict(decisions=[dict(unit_id=u["unit_id"], mismatches=[])
                                                   for u in data["units"]]))
                return await super().__call__(agent, raw, max_turns)

        script = asyncio.run(extract_script(TEXT, SplitAccepted()))
        self.assertEqual([e.assertion for e in script.inventory if e.unit.unit_id == "U8"], parts)


class FramingRegression(TestCase):
    def test_framing_pattern_spares_factual_openings(self):
        from scripts import FRAMING
        for text in ("Imagine going to sleep on October 4.", "I think calendars are great.",
                     "In my opinion, it matters.", "Personally, I love it.", "Picture this: a city."):
            self.assertTrue(FRAMING.match(text), text)
        for text in ("Imagine Dragons formed in Las Vegas in 2008.",
                     "Picture tubes were used in early televisions.",
                     "Personally identifiable information is regulated.", "Supposedly it rained."):
            self.assertFalse(FRAMING.match(text), text)


class SchedulingRegression(TestCase):
    def test_new_search_does_not_consume_calls_owed_to_review(self):
        runner = FirstPassPhases(2)
        script = asyncio.run(run_script(runner.text, runner, call_limit=6))
        self.assertIn("C1", script.runs)
        self.assertIn(("Critic selection", "C1"), runner.stages)
        self.assertNotIn(("Fact Checker", "C2"), runner.stages)
        self.assertIn("reserved for independent review", script.failed["C2"])
        self.assertLessEqual(script.calls_used, 6)

    def test_new_claim_needs_room_for_its_own_review(self):
        runner = FirstPassPhases(2)
        script = asyncio.run(run_script(runner.text, runner, call_limit=8))
        self.assertNotIn(("Fact Checker", "C2"), runner.stages)
        self.assertIn("reserved for independent review", script.failed["C2"])
        self.assertIn("C1", script.runs)

    def test_skipped_claim_releases_its_reservation_for_review_retries(self):
        class FlakyCriticSelection(FirstPassPhases):
            async def __call__(self, agent, raw, max_turns):
                if agent.name == "Critic selection" and ("Critic selection", "C1") not in self.stages:
                    self.stages.append(("Critic selection", "C1"))
                    return _result({"reviews": []})
                return await super().__call__(agent, raw, max_turns)

        runner = FlakyCriticSelection(2)
        script = asyncio.run(run_script(runner.text, runner, call_limit=7))
        self.assertIn("reserved for independent review", script.failed["C2"])
        self.assertEqual(runner.stages.count(("Critic selection", "C1")), 2)
        self.assertIn("C1", script.runs)

    def test_ample_budget_is_unchanged(self):
        runner = FirstPassPhases(2)
        script = asyncio.run(run_script(runner.text, runner, call_limit=20))
        self.assertTrue(script.complete)


class SelectionRetryRegression(TestCase):
    def evidence(self, stance):
        return BoundEvidence(source=Source(title="t", url="S1"), stance=stance, full_scope=True,
                             passage_or_locator="p", relevance="r", source_id="S1", passage_id="P1_0",
                             basis="direct", member=None, witness_phrase="p", polarity="denies",
                             membership="not_applicable", qualifiers_preserved=True)

    def test_full_spelled_refutation_is_linked_only_when_corroborated(self):
        review = Review(claim_id="C1", assessment="a", concerns=[], needs_research=False,
                        scope_assessment="full", scope_evidence=[self.evidence("contradicts")])
        catalog = {"S1": "https://example.org"}
        self.assertFalse(matches_selection(review, review.scope_evidence, catalog))
        self.assertTrue(matches_selection(review, review.scope_evidence, catalog, corroborated=True))
        support = Review(claim_id="C1", assessment="a", concerns=[], needs_research=False,
                         scope_assessment="counterexample", scope_evidence=[self.evidence("supports")])
        self.assertFalse(matches_selection(support, support.scope_evidence, catalog, corroborated=True))

    def test_corroboration_mirrors_checker_finding(self):
        row = dict(claim_id="C1", verdict="Contradicted", scope_assessment="counterexample",
                   evidence=[dict(stance="contradicts", full_scope=True, basis="direct")])
        request = {"verification": {"findings": [row]}}
        self.assertTrue(checker_corroborates(request, "C1", None))
        self.assertFalse(checker_corroborates(request, "C1", {"subject": "x"}))
        self.assertFalse(checker_corroborates(request, "C2", None))
        row["verdict"] = "Insufficient evidence"
        self.assertFalse(checker_corroborates(request, "C1", None))


class FallbackBoundaries(TestCase):
    """Reviewer probes for the verbatim fallback (iteration 2 review)."""

    def run_units(self, text, labels, change):
        return asyncio.run(extract_script(text, Simulated(change, labels=labels)))

    @staticmethod
    def object_always(agent, output):
        if agent is fidelity_reviewer:
            for row in output["decisions"]:
                row["mismatches"] = [dict(kind="changed_qualifier", source_text="thirteen",
                                          proposed_text="13", assertion_index=1)]

    def test_pronoun_led_unit_is_not_checked_without_referent(self):
        text = "The Ethiopian calendar is used in Ethiopia. It has thirteen months, each lasting thirty days."
        labels = {"U1": [], "U2": ["The Ethiopian calendar has 13 months, each lasting thirty days."]}
        script = self.run_units(text, labels, self.object_always)
        self.assertIn("U2", script.unaccounted)
        self.assertFalse(script.inventory)

    def test_final_non_factual_without_valid_review_is_not_overruled(self):
        text = "Honestly, the Ethiopian calendar is the most beautiful calendar ever made."
        calls = {"extractor": 0, "reviewer": 0}

        class Flip(Simulated):
            async def __call__(self, agent, raw, max_turns):
                if agent is extractor:
                    calls["extractor"] += 1
                    data = json.loads(raw)
                    self.inputs.append((agent.name, data))
                    unit = data["units"][0]
                    if calls["extractor"] == 1:
                        row = dict(unit_id="U1", disposition="claims", reason="r", assertions=[dict(
                            wording=unit["text"], occurrence=1,
                            assertion="The Ethiopian calendar is the most beautiful calendar ever made.")])
                    else:
                        row = dict(unit_id="U1", disposition="non-factual", reason="opinion", assertions=[])
                    return _result(dict(units=[row]))
                if agent is fidelity_reviewer:
                    calls["reviewer"] += 1
                    if calls["reviewer"] == 1:
                        return _result(dict(decisions=[dict(unit_id="U1", mismatches=[dict(
                            kind="omitted", source_text="Honestly", proposed_text=None,
                            assertion_index=None)])]))
                    return _result({"decisions": [dict(unit_id="U99", mismatches=[])]})
                raise AssertionError(agent.name)

        script = asyncio.run(extract_script(text, Flip()))
        self.assertFalse(script.inventory)
        self.assertIn("U1", script.unaccounted)

    def test_chunk_continuation_is_not_checked_alone(self):
        from scripts import UNIT_LIMIT
        head = "If " + "the archive " * 160
        text = head + "were opened, every record would be lost."
        units = index_units(text)
        self.assertGreater(len(units), 1)
        self.assertGreater(UNIT_LIMIT, 0)
        labels = {u.unit_id: [u.text] for u in units}

        def change(agent, output):
            if agent is extractor:
                for row in output["units"]:
                    row["assertions"][0]["assertion"] = row["assertions"][0]["assertion"].replace(
                        "every", "each")
            self.object_always(agent, output)
        script = self.run_units(text, labels, change)
        last = units[-1].unit_id
        self.assertNotIn(last, script.dispositions)


class RetryInstruction(TestCase):
    def test_full_with_only_contradicting_evidence_is_named(self):
        from script_phases import retry_instruction
        e = SelectionRetryRegression().evidence
        review = Review(claim_id="C1", assessment="a", concerns=[], needs_research=False,
                        scope_assessment="full", scope_evidence=[e("contradicts")])
        self.assertIn("counterexample", retry_instruction(review, review.scope_evidence, False))
        mixed = [e("contradicts"), e("supports")]
        self.assertNotIn("counterexample", retry_instruction(review, mixed, False))
        review.scope_assessment = "partial"
        self.assertNotIn("counterexample", retry_instruction(review, review.scope_evidence, False))


class RecorderIsolation(TestCase):
    def test_unsafe_recording_does_not_fail_the_application_call(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from evals.replay import Recorder, Replay
        from tests.test_workflow import result, search
        unsafe = "https://example.org/report?token=synthetic-secret"
        response = result("Notes [Source](https://example.org/a)",
                          search(urls=["https://example.org/a", unsafe]))

        async def runner(agent, raw, max_turns):
            return response

        recorder = Recorder(runner)
        returned = asyncio.run(recorder(extractor, "{}", max_turns=4))
        self.assertIs(returned, response)
        self.assertEqual(recorder.rows[0]["error"], "UnsafeRecording")
        self.assertNotIn("synthetic-secret", json.dumps(recorder.rows))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tape.json"
            recorder.save(path)
            replay = Replay(path)
            with self.assertRaises(RuntimeError):
                asyncio.run(replay(extractor, "{}", max_turns=4))
            with self.assertRaises(ValueError):
                replay.assert_consumed()


class OccurrenceRegression(TestCase):
    """Live tapes (wall-amazon, true-compounds) showed correct splits rejected by bad occurrence numbers."""

    def test_unique_wording_ignores_wrong_occurrence(self):
        from schemas import UnitDisposition
        from scripts import locate
        unit = index_units("Mount Kilimanjaro is the highest mountain in Africa, and it is located in Kenya.")[0]
        decision = UnitDisposition.model_validate({"unit_id": "U1", "disposition": "claims", "reason": "r",
            "assertions": [
                {"wording": "Mount Kilimanjaro is the highest mountain in Africa", "occurrence": 1,
                 "assertion": "Mount Kilimanjaro is the highest mountain in Africa."},
                {"wording": "it is located in Kenya.", "occurrence": 2,
                 "assertion": "Mount Kilimanjaro is located in Kenya."}]})
        spans = locate(unit, decision)
        self.assertEqual([unit.text[s - unit.start:s - unit.start + len(i.wording)] for s, i in spans],
                         ["Mount Kilimanjaro is the highest mountain in Africa", "it is located in Kenya."])

    def test_repeated_wording_still_requires_valid_occurrence(self):
        from schemas import UnitDisposition
        from scripts import locate
        from validation import WorkflowError
        unit = index_units("Maize grew here, and maize grew there.")[0]
        def decision(n):
            return UnitDisposition.model_validate({"unit_id": "U1", "disposition": "claims", "reason": "r",
                "assertions": [{"wording": "grew", "occurrence": n, "assertion": "Maize grew."}]})
        self.assertEqual(locate(unit, decision(2))[0][0], unit.text.rindex("grew"))
        with self.assertRaises(WorkflowError):
            locate(unit, decision(3))


class AbbreviationRegression(TestCase):
    """The user's Intracoastal Waterway script split "St. Lawrence" into two units."""

    def test_abbreviations_do_not_end_units_and_offsets_stay_exact(self):
        text = ("Canadian viewers know the St. Lawrence links Toronto to the Atlantic. "
                "Mt. Everest is tall. The U.S. economy grew. George W. Bush spoke.\n")
        units = index_units(text)
        self.assertEqual([u.text for u in units], [
            "Canadian viewers know the St. Lawrence links Toronto to the Atlantic.",
            "Mt. Everest is tall.", "The U.S. economy grew.", "George W. Bush spoke."])
        for u in units:
            self.assertEqual(text[u.start:u.start + len(u.text)], u.text)


class DocxInput(TestCase):
    def test_word_document_paragraphs_are_read(self):
        import zipfile
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from main import docx_text
        body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                '<w:p><w:r><w:t>First sentence.</w:t></w:r><w:r><w:t xml:space="preserve"> Second.</w:t></w:r></w:p>'
                '<w:p></w:p><w:p><w:r><w:t>Next paragraph.</w:t></w:r></w:p></w:body></w:document>')
        with TemporaryDirectory() as directory:
            path = Path(directory) / "script.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", body)
            self.assertEqual(docx_text(path), "First sentence. Second.\n\nNext paragraph.\n")


class ScopeRegression(TestCase):
    def test_minimum_and_maximum_claims_are_universal(self):
        from script_stages import scope_for
        self.assertIn("universal", scope_for("The minimum depth of the ICW is 12 feet."))
        self.assertIn("universal", scope_for("Its maximum width is 300 feet."))
        self.assertIn("universal", scope_for("Every lock is at least 50 feet wide."))
        self.assertNotIn("universal", scope_for("The canal opened in 1829."))


class ContradictionEscalation(TestCase):
    """Live ICW runs: single-search summaries falsely contradicted true ordinary claims."""

    def runner(self, critic_confirms):
        from tests.test_workflow import result as res, search as srch
        text = "The archive opened in 1990."
        check, refute = "https://example.org/check", "https://example.org/review"

        class Escalation(Simulated):
            two_phase = True

            def __init__(self):
                super().__init__(labels={"U1": [text]})
                self.stages = []

            async def __call__(self, agent, raw, max_turns):
                if agent.name in ("Claim Extractor", "Extraction Reviewer"):
                    return await super().__call__(agent, raw, max_turns)
                data = json.loads(raw)
                self.stages.append(agent.name)
                if "inventory" in data:  # ordinary batched Critic
                    keys = [e["claim_id"] for e in data["inventory"]]
                    return res(dict(reviews=[dict(claim_id=k, assessment="Reviewed", concerns=[],
                                                  needs_research=False) for k in keys]))
                if agent.tools:
                    url = check if agent.name == "Fact Checker" else refute
                    return res(f"The archive opened in 2004, not 1990. [Source]({url})", srch(urls=[url]))
                p = data["passages"][0]
                ev = lambda stance: [dict(source_id=p["source_id"], passage_id=p["passage_id"], stance=stance,
                                          full_scope=stance != "context", polarity="denies",
                                          membership="not_applicable", qualifiers_preserved=True,
                                          basis="direct", member=None, relevance="r")]
                if agent.name == "Fact Checker selection":
                    return res(dict(findings=[dict(claim_id="C1", verdict="Contradicted", correction=None,
                                                   evidence=ev("contradicts"), explanation="e",
                                                   citation_status="c", scope_assessment="counterexample")]))
                if critic_confirms:
                    return res(dict(reviews=[dict(claim_id="C1", assessment="a", concerns=[], needs_research=False,
                                                  scope_evidence=ev("contradicts"),
                                                  scope_assessment="counterexample")]))
                return res(dict(reviews=[dict(claim_id="C1", assessment="a", concerns=[], needs_research=False,
                                              scope_evidence=ev("context"), scope_assessment="partial")]))
        return Escalation(), text

    def test_confirmed_by_independent_search(self):
        runner, text = self.runner(True)
        script = asyncio.run(run_script(text, runner))
        self.assertIn("Critic selection", runner.stages)  # independent search path, not the batched review
        self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Contradicted")

    def test_unconfirmed_contradiction_fails_safe(self):
        runner, text = self.runner(False)
        script = asyncio.run(run_script(text, runner))
        self.assertIn("Critic selection", runner.stages)
        self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")
