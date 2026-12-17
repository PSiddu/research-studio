"""Synthetic regression coverage for the search/selection protocol."""
import asyncio
import json
from types import SimpleNamespace as Obj
from unittest import TestCase

from evals.metrics import proof, source_record
from reporting import render_script
from scripts import receipt, run_script
from tests.test_scripts import Simulated
from tests.test_workflow import result, search

TEXT = "All samples are identical."
CHECK = "https://example.org/check"
REFUTE = "https://example.org/review.pdf#page=9"
EXCLUSIVE = "Alder is the only Canadian province where electric buses operate year-round."
WITNESS = "Birch is a Canadian province where electric buses operate year-round."


def annotated_result(sentence, url):
    notes = sentence + " [1]"
    citation = Obj(type="url_citation", url=url, start_index=len(sentence) + 1, end_index=len(notes))
    message = Obj(type="message", status="completed", content=[Obj(text=notes, annotations=[citation])])
    return result(notes, search(urls=[CHECK]), message)


class Phases(Simulated):
    two_phase = True

    def __init__(self, invalid=False):
        super().__init__(labels={"U1": [TEXT]})
        self.invalid = invalid
        self.catalogs = []
        self.queries = []

    async def __call__(self, agent, raw, max_turns):
        if agent.name == "Claim Extractor":
            return await super().__call__(agent, raw, max_turns)
        data = json.loads(raw)
        if agent.tools:
            self.queries.append(data)
            url = CHECK if agent.name == "Fact Checker" else REFUTE
            return result(f"Two observations differ. [Record]({url})", search(urls=[url]))
        fields = agent.output_type.json_schema()["$defs"]["PassageChoice"]["properties"]
        pid = data["passages"][0]["passage_id"]
        self.catalogs.append((fields["source_id"]["enum"], fields["passage_id"]["enum"]))
        def evidence(sid):
            return dict(source_id=sid, passage_id=pid, stance="contradicts", full_scope=True,
                        polarity="denies", membership="inside", qualifiers_preserved=True,
                        basis="direct", member=None, relevance="Different observations")
        common = dict(claim_id="C1", scope_assessment="counterexample")
        if agent.name == "Fact Checker selection":
            return result(dict(findings=[dict(**common, verdict="Contradicted", correction=None,
                                              evidence=[evidence("S1")], explanation="Distinct",
                                              citation_status="New")]))
        sid = "S1" if self.invalid or len(self.catalogs) == 2 else "S2"
        return result(dict(reviews=[dict(**common, assessment="Distinct", concerns=[],
                                         needs_research=False, scope_evidence=[evidence(sid)])]))


class ExclusivePhases(Simulated):
    two_phase = True

    def __init__(self, witness=WITNESS, member="Birch", basis="other_member", assertion=EXCLUSIVE,
                 label=None):
        super().__init__(labels={"U1": [assertion]})
        self.witness, self.member, self.basis = witness, member, basis
        self.label = label

    async def __call__(self, agent, raw, max_turns):
        if agent.name == "Claim Extractor":
            return await super().__call__(agent, raw, max_turns)
        if agent.tools:
            url = CHECK if agent.name == "Fact Checker" else REFUTE
            if self.label is not None:
                return result(f"{self.witness} [{self.label}]({url})", search(urls=[url]))
            return annotated_result(self.witness, url)
        supplied = json.loads(raw)["passages"]
        support = self.basis == "classwide_exclusion"
        evidence = [
            dict(source_id=passage["source_id"], passage_id=passage["passage_id"],
                 stance="supports" if support else "contradicts", full_scope=True,
                 polarity="denies" if self.basis == "subject_lacks_predicate" else "affirms",
                 membership="inside", qualifiers_preserved=True, basis=self.basis,
                 member=self.member, relevance="Synthetic proposed witness")
            for passage in supplied
        ]
        common = dict(claim_id="C1", scope_assessment="full" if support else "counterexample")
        if agent.name == "Fact Checker selection":
            return result(dict(findings=[dict(**common, verdict="Supported" if support else "Contradicted",
                                               correction=None, evidence=evidence,
                                               explanation="Synthetic witness", citation_status="New")]))
        return result(dict(reviews=[dict(**common, assessment="Synthetic witness", concerns=[],
                                          needs_research=False, scope_evidence=evidence)]))


class FirstPassPhases(Simulated):
    two_phase = True

    def __init__(self, count, *, empty=False, fail_review=False, ordinary=()):
        self.claims = [f"All samples in group {n} are identical." for n in range(1, count + 1)]
        for n in ordinary:
            self.claims[n - 1] = self.claims[n - 1].removeprefix("All ").capitalize()
        self.text = "\n\n".join(self.claims)
        super().__init__(labels={f"U{n}": [claim] for n, claim in enumerate(self.claims, 1)})
        self.empty = empty
        self.fail_review = fail_review
        self.stages = []

    async def __call__(self, agent, raw, max_turns):
        if agent.name in ("Claim Extractor", "Extraction Reviewer"):
            return await super().__call__(agent, raw, max_turns)
        data = json.loads(raw)
        if "inventory" in data:
            keys = [entry["claim_id"] for entry in data["inventory"]]
            self.stages.extend((agent.name, key) for key in keys)
            return result(dict(reviews=[dict(claim_id=key, assessment="Unresolved", concerns=[],
                                             needs_research=False) for key in keys]))
        key = data["claim_id"]
        stage = agent.name, key
        self.stages.append(stage)
        if agent.tools:
            notes = ("The search found no admissible record." if self.empty
                     else f"The samples differ. [Source]({CHECK})")
            if self.fail_review and stage == ("Critic", "C2"):
                return result(notes)
            return result(notes, search(urls=[CHECK]))
        if agent.name == "Fact Checker selection":
            return result(dict(findings=[dict(claim_id=key, verdict="Insufficient evidence",
                                              correction=None, evidence=[], explanation="Unresolved",
                                              citation_status="No selection", scope_assessment="partial")]))
        return result(dict(reviews=[dict(claim_id=key, assessment="Unresolved", concerns=[],
                                         needs_research=key == "C1" and self.stages.count(stage) == 1,
                                         scope_evidence=[], scope_assessment="partial")]))


class SelectionTests(TestCase):
    def test_citation_layout_retry_preserves_current_search_proof(self):
        class LayoutRepair(ExclusivePhases):
            def __init__(self, outcome):
                super().__init__()
                self.outcome = outcome
                self.layout_searches = 0

            async def __call__(self, agent, raw, max_turns):
                data = json.loads(raw)
                if agent.name == "Fact Checker" and agent.tools:
                    if "citation_layout" not in data:
                        return result(f"{WITNESS} [Record]({CHECK}) More text.", search(urls=[CHECK]))
                    self.layout_searches += 1
                    if self.outcome == "search error":
                        return result(WITNESS)
                    return annotated_result(WITNESS, REFUTE)
                if agent.name == "Fact Checker selection" and self.outcome == "selection error":
                    return result({"findings": []})
                return await super().__call__(agent, raw, max_turns)

        for outcome in ("success", "search error", "selection error", "no reserve"):
            with self.subTest(outcome=outcome):
                runner = LayoutRepair(outcome)
                script = asyncio.run(run_script(EXCLUSIVE, runner,
                                                call_limit=5 if outcome == "no reserve" else 8))
                self.assertTrue(script.complete)
                self.assertEqual(runner.layout_searches, int(outcome != "no reserve"))
                self.assertTrue(script.attempts[1].empty_catalog)
                self.assertTrue(proof(script, script.inventory[0])[2])
                checker_uses = [row for row in script.registry.uses if row[2] < 5]
                if outcome == "success":
                    self.assertEqual(len(checker_uses), 1)
                    _, source_id, number, direct = checker_uses[0]
                    self.assertEqual((script.registry.urls[source_id], number, direct),
                                     (REFUTE.split("#")[0], 3, True))
                    self.assertEqual(script.attempts[3].parent_search, 3)
                else:
                    self.assertFalse(any(row[2] == 3 and script.attempts[2].stage == "Fact Checker"
                                         for row in checker_uses))
                    if outcome != "no reserve":
                        self.assertIn("C1", script.attempts[2].errors)

    def test_witness_formatting_keeps_every_condition(self):
        for sentence, member, verdict in (
            (f"- **Birch**{WITNESS.removeprefix('Birch')}", "Birch", "Contradicted"),
            ("Another member: " + WITNESS, "Birch", "Contradicted"),
            ("Under one condition: " + WITNESS, "Birch", "Insufficient evidence"),
            (f"- **Birch**{WITNESS.removeprefix('Birch').rstrip('.')} **only during winter**.", "Birch",
             "Insufficient evidence"),
            ("Repor**tedly** " + WITNESS, "Reportedly Birch", "Insufficient evidence"),
        ):
            with self.subTest(sentence=sentence):
                run = asyncio.run(run_script(EXCLUSIVE, ExclusivePhases(witness=sentence, member=member)))
                self.assertEqual(run.runs["C1"].checks.findings[0].verdict, verdict)

    def test_ordinary_critic_followup_distinguishes_review_from_evidence(self):
        class OrdinaryFollowup(FirstPassPhases):
            async def __call__(self, agent, raw, max_turns):
                if agent.name != "Critic":
                    return await super().__call__(agent, raw, max_turns)
                request = json.loads(raw)
                initial = "previous_review" not in request
                evidence = dict(source=dict(title="Synthetic observations", url=CHECK),
                                stance="supports", full_scope=True, relevance="Synthetic support",
                                passage_or_locator="Initial proposal" if initial else "Independent search")
                output = dict(reviews=[dict(claim_id="C1", assessment="Unresolved", concerns=[],
                                            needs_research=initial or self.persistent,
                                            scope_evidence=[evidence])])
                return result(output) if initial else result(output, search(urls=[CHECK]))

        for persistent in (False, True):
            with self.subTest(persistent=persistent):
                runner = OrdinaryFollowup(1, empty=True, ordinary=(1,))
                runner.persistent = persistent
                script = asyncio.run(run_script(runner.text, runner, call_limit=6))
                self.assertTrue(script.complete)
                entry = script.inventory[0]
                finding = script.runs["C1"].checks.findings[0]
                self.assertEqual(finding.verdict, "Insufficient evidence")
                self.assertEqual(len(finding.evidence), 1)
                provenance = proof(script, entry)
                self.assertTrue(provenance[2])
                row = source_record(script, "C1", finding.evidence[0], {}, provenance)
                self.assertTrue(row["grounded"] and row["independent_critic"])
                message = "Further research remained unresolved after follow-up."
                self.assertEqual(message in render_script(script, receipt(runner.text)), persistent)

    def test_format_retry_preserves_later_required_review_calls(self):
        class MalformedFirstSelection(FirstPassPhases):
            async def __call__(self, agent, raw, max_turns):
                response = await super().__call__(agent, raw, max_turns)
                stage = ("Fact Checker selection", "C1")
                if self.stages and self.stages[-1] == stage and self.stages.count(stage) == 1:
                    response.final_output["findings"][0]["claim_id"] = "C9"
                return response

        runner = MalformedFirstSelection(2)
        script = asyncio.run(run_script(runner.text, runner, call_limit=9))
        self.assertEqual(set(script.failed), {"C1"})
        self.assertEqual(set(script.runs), {"C2"})
        self.assertTrue(proof(script, script.inventory[1])[2])
        self.assertEqual(runner.stages.count(("Fact Checker selection", "C1")), 1)

    def test_first_pass_precedes_followup_across_batches(self):
        for limit in (20, 23):
            with self.subTest(limit=limit):
                runner = FirstPassPhases(5, ordinary=(2, 5))
                script = asyncio.run(run_script(runner.text, runner, call_limit=limit))
                self.assertTrue(script.complete)
                self.assertEqual(script.calls_used, 19 if limit == 20 else limit)
                self.assertEqual(len(script.runs), 5)
                self.assertEqual([s for s in runner.stages[:18] if s[0] == "Critic selection"],
                                 [("Critic selection", key) for key in ("C1", "C3", "C4")])
                self.assertEqual(runner.stages[17], ("Critic", "C5"))
                self.assertEqual(runner.stages[18:], [] if limit == 20 else [
                    ("Fact Checker", "C1"), ("Fact Checker selection", "C1"),
                    ("Critic", "C1"), ("Critic selection", "C1"),
                ])
                self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_completed_empty_search_and_failed_required_review_render_differently(self):
        runner = FirstPassPhases(2, empty=True, fail_review=True)
        script = asyncio.run(run_script(runner.text, runner))
        report = render_script(script, receipt(runner.text))
        self.assertIn("**Insufficient evidence** — All samples in group 1", report.split("### C1")[1].split("### C2")[0])
        self.assertIn("**Incomplete**", report.split("### C2")[1])
        self.assertFalse(any(stage.endswith("selection") for stage, _ in runner.stages))
        self.assertEqual(proof(script, script.inventory[0])[:3], ({}, 4, True))
        self.assertFalse(script.registry.admissions)

    def test_last_call_can_complete_empty_required_search(self):
        runner = FirstPassPhases(1, empty=True)
        script = asyncio.run(run_script(runner.text, runner, call_limit=3))
        self.assertTrue(script.complete)
        self.assertEqual(script.calls_used, 3)
        runner = FirstPassPhases(1)
        script = asyncio.run(run_script(runner.text, runner, call_limit=4))
        self.assertIn("insufficient call budget for selection", script.failed["C1"])
        self.assertIsNone(script.attempts[-1].parent_search)
        self.assertFalse(proof(script, script.inventory[0])[2])

    def test_exclusive_passage_requires_complete_proposition_for_selected_member(self):
        for witness, member in (
            ("Electric buses operate year-round in Alder according to a report from Birch province.", "Birch"),
            ("Birch is a province where electric buses operate year-round.", "Birch"),
            ("Birch is a Canadian province where electric buses operate in summer.", "Birch"),
            ("Birch is a Canadian province where electric buses operate year-round if on loan.", "Birch"),
            ("Birch is a territory, and Alder is a Canadian province where electric buses operate year-round.", "Birch"),
            ("It is a rumor that Alder is a Canadian province where electric buses operate year-round.",
             "It is a rumor that Alder"),
        ):
            with self.subTest(witness=witness):
                script = asyncio.run(run_script(EXCLUSIVE, ExclusivePhases(witness, member)))
                self.assertTrue(script.complete)
                finding = script.runs["C1"].checks.findings[0]
                self.assertEqual(finding.verdict, "Insufficient evidence")
                self.assertTrue(finding.evidence)
                self.assertTrue(all(e.stance == "context" and not e.full_scope for e in finding.evidence))

    def test_exclusive_annotation_preserves_affirmation_and_denial_scope(self):
        for sentence, member, basis, claim, verdict in (
            (WITNESS, "Birch", "other_member", EXCLUSIVE, "Contradicted"),
            (EXCLUSIVE.replace("only", "sole"), "Alder", "classwide_exclusion", EXCLUSIVE, "Supported"),
            ("Alder is a Canadian province, but does not meet the condition: where electric buses operate year-round.",
             "Alder", "subject_lacks_predicate", EXCLUSIVE, "Contradicted"),
            ("Alder is a Canadian province where electric buses operate year-round, but not on diesel.",
             "Alder", "subject_lacks_predicate", EXCLUSIVE, "Insufficient evidence"),
            (WITNESS.replace("operate year-round", "never operate"),
             "Birch", "other_member", EXCLUSIVE.replace("operate year-round", "never operate"), "Contradicted"),
        ):
            with self.subTest(sentence=sentence):
                script = asyncio.run(run_script(claim, ExclusivePhases(sentence, member, basis, claim)))
                self.assertTrue(script.complete)
                self.assertEqual(script.runs["C1"].checks.findings[0].verdict, verdict)
                self.assertEqual({p.kind for p in script.registry.passages.values()}, {"annotation"})

    def test_class_decorations_and_clause_prefix_are_not_distinct_members(self):
        for member in ("Alder Province", "Alder-Province", "The Province of Alder",
                       "Alder Canadian Province", "The Canadian Province of Alder", "In Alder"):
            with self.subTest(member=member):
                runner = ExclusivePhases(WITNESS.replace("Birch", member), member)
                script = asyncio.run(run_script(EXCLUSIVE, runner))
                self.assertTrue(script.complete)
                self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")

    def test_literal_link_cannot_hide_a_witness_qualifier(self):
        for label, verdict in (("only if chargers are available", "Insufficient evidence"),
                               ("but never in winter", "Insufficient evidence"),
                               ("Record", "Contradicted"), ("1", "Contradicted")):
            with self.subTest(label=label):
                runner = ExclusivePhases(WITNESS.removesuffix("."), label=label)
                script = asyncio.run(run_script(EXCLUSIVE, runner))
                self.assertTrue(script.complete)
                self.assertEqual(script.runs["C1"].checks.findings[0].verdict, verdict)
                self.assertEqual(bool(script.registry.passages), verdict == "Contradicted")

    def test_overlapping_sentence_annotation_conflicts_with_trailing_literal(self):
        from scripts import Attempt
        from sources import Registry

        uncontested = "Another record can be checked."
        notes = f"{WITNESS} [Record]({CHECK})\n{uncontested} [Record]({CHECK})"
        attempt = Attempt("Fact Checker", ("C1",), False)
        for annotation_url, expected in ((REFUTE, [uncontested]), (CHECK, [WITNESS, uncontested])):
            citation = Obj(type="url_citation", url=annotation_url, start_index=0, end_index=len(WITNESS))
            msg = Obj(type="message", status="completed", content=[Obj(text=notes, annotations=[citation])])
            registry = Registry()
            registry.observe(result(notes, search(urls=[CHECK]), msg), attempt, 1)
            registry.catalog_for_attempt("C1", 1, notes, bind=True)
            self.assertEqual([p.text for p in registry.passages.values()], expected)

    def test_retry_uses_current_search_only(self):
        runner = Phases()
        script = asyncio.run(run_script(TEXT, runner))
        self.assertTrue(script.complete)
        self.assertEqual(len(runner.queries), 2)
        self.assertNotIn("verification", runner.queries[1])
        self.assertEqual(runner.catalogs, [(["S1"], ["P2_0"]),
                                          (["S2"], ["P4_0"]),
                                          (["S2"], ["P4_0"])])
        self.assertEqual(script.registry.passages["P4_0"].url, REFUTE)
        self.assertEqual(script.calls_used, 6)
        self.assertEqual([a.parent_search for a in script.attempts], [None, None, 2, None, 4, 4])
        self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Contradicted")
        self.assertEqual(script.registry.admissions[-1][-1], "9")
        self.assertTrue(proof(script, script.inventory[0])[2])
        for attempt in script.attempts[4:]:
            attempt.parent_search = 2
        self.assertFalse(proof(script, script.inventory[0])[2])

    def test_inherited_id_cannot_establish_independent_disproof(self):
        script = asyncio.run(run_script(TEXT, Phases(invalid=True)))
        self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Insufficient evidence")
        self.assertEqual(len(script.searches), 2)
