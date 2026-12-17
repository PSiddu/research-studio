"""Synthetic witness fixtures for the live selection contract."""
from unittest import TestCase

from schemas import ExclusiveEvidence, ExclusiveFinding, ExclusiveReview
from script_phases import exclusive_scope, guard_exclusive, matches_selection
from script_stages import reconcile


ASSERTION = "Arden is the only district where trains stop."
SCOPE = exclusive_scope(ASSERTION)
CATALOG = {"S3": "https://example.org/transport"}
OTHER = "Benton | district | trains stop"
EXCLUSION = "EXCLUSIVE | Arden | district | trains stop"


def premise(member="Benton", phrase=OTHER, basis="other_member", stance="contradicts", notes=None):
    item = ExclusiveEvidence(source={"url": "S3", "title": "Test"},
                             stance=stance, full_scope=True, member=member, basis=basis,
                             witness_phrase=phrase, passage_or_locator="Table", relevance="Test")
    guard_exclusive(item, SCOPE, notes if notes is not None else phrase + " [S3]", CATALOG)
    return item


class ExclusiveBasisTests(TestCase):
    def test_attachment(self):
        self.assertEqual(SCOPE["subject"], "Arden")
        self.assertEqual(SCOPE["group"], "district")
        self.assertEqual(SCOPE["predicate"], "trains stop")
        self.assertIsNone(exclusive_scope("Arden has only one district."))
        self.assertIsNone(exclusive_scope("Arden is a district where trains stop."))

    def test_only_exact_source_linked_member(self):
        self.assertTrue(premise(notes=OTHER + " [transport]([S3])").full_scope)
        for item in (premise(notes=OTHER + " [S2]"),
                     premise(notes=OTHER + "\nDifferent fact [S3]"),
                     premise(notes="Not " + OTHER + " [S3]"),
                     premise("Arden", "Arden | district | trains stop"),
                     premise("Árden", "Árden | district | trains stop"),
                     premise("Benton", "Benton | county | trains stop"),
                     premise(basis="outside_class"), premise(basis="unknown"),
                     premise(basis="subject_only", stance="supports")):
            self.assertFalse(item.full_scope)
            self.assertEqual(item.stance, "context")

    def test_support_requires_two_classwide_exclusions(self):
        good = premise("Arden", EXCLUSION, "classwide_exclusion", "supports")
        weak = premise("Arden", "Arden | district | trains stop", "subject_only", "supports")
        for checker, critic, expected in ((good, good, "Supported"),
                                           (weak, good, "Insufficient evidence"),
                                           (good, weak, "Insufficient evidence")):
            finding = ExclusiveFinding(claim_id="C1", verdict="Supported", correction=None,
                                       explanation="Test", citation_status="Test", evidence=[checker],
                                       scope_assessment="full")
            review = ExclusiveReview(claim_id="C1", assessment="Test", concerns=[],
                                     needs_research=False, scope_assessment="full",
                                     scope_evidence=[critic])
            reconcile(finding, review, [critic], None, True, exclusive=True)
            self.assertEqual(finding.verdict, expected)

    def test_preserve_distinct_names_and_isolate_one_citation(self):
        phrase = "New Arden | district | trains stop"
        for suffix in (" ([S3])", " ([Table]([S3]))", ". [S3]"):
            self.assertTrue(premise("New Arden", phrase, notes=phrase + suffix).full_scope)
        for suffix in (" [S2] [Table]([S3])", " [Link]([S1]) [Table]([S3])", " [S3] [S2]"):
            self.assertFalse(premise(notes=OTHER + suffix).full_scope)

    def test_explicit_denial_and_qualification(self):
        denial = "LACKS | Arden | district | trains stop"
        self.assertTrue(premise("Arden", denial, "subject_lacks_predicate").full_scope)
        self.assertFalse(premise("Arden", denial, "subject_lacks_predicate",
                                 notes="Evidence missing [S3]").full_scope)
        qualified = "QUALIFIED | Arden | district | trains stop | in winter"
        self.assertTrue(premise("Arden", qualified, "qualifies", "qualifies").full_scope)
        self.assertFalse(premise("Arden", qualified.split(" | in winter")[0],
                                 "qualifies", "qualifies").full_scope)
        for suffix in (" | during storms", "|extra", " [S2]", " [link]([S2])", " S2"):
            self.assertFalse(premise("Arden", qualified + suffix,
                                     "qualifies", "qualifies").full_scope)

    def test_matching_stance_required_for_both_selectors(self):
        support = premise("Arden", EXCLUSION, "classwide_exclusion", "supports")
        finding = ExclusiveFinding(claim_id="C1", verdict="Supported", correction=None,
                                   explanation="Test", citation_status="Test", evidence=[premise()],
                                   scope_assessment="full")
        review = ExclusiveReview(claim_id="C1", assessment="Test", concerns=[],
                                 needs_research=False, scope_assessment="counterexample",
                                 scope_evidence=[support])
        self.assertFalse(matches_selection(finding, finding.evidence, CATALOG))
        self.assertFalse(matches_selection(review, review.scope_evidence, CATALOG))
        for row in (finding, review):
            self.assertTrue(matches_selection(row, [support, premise()], CATALOG))

    def test_different_conditions_with_shared_tail_do_not_agree(self):
        prefix = "QUALIFIED | Arden | district | trains stop | "
        first = premise("Arden", prefix + "weekdays in winter", "qualifies", "qualifies")
        second = premise("Arden", prefix + "weekends in winter", "qualifies", "qualifies")
        finding = ExclusiveFinding(claim_id="C1", verdict="Misleading", correction=None,
                                   explanation="Test", citation_status="Test", evidence=[first],
                                   scope_assessment="qualified")
        review = ExclusiveReview(claim_id="C1", assessment="Test", concerns=[],
                                 needs_research=False, scope_assessment="qualified",
                                 scope_evidence=[second])
        reconcile(finding, review, [second], None, True, exclusive=True)
        self.assertEqual(finding.verdict, "Insufficient evidence")

    def test_canonical_premise_restores_only_the_matching_member_and_source(self):
        notes = "- **Benton**| district  |  trains stop. ([transport]([S3]))"
        item = premise(phrase="selector paraphrase", notes=notes)
        self.assertTrue(item.full_scope)
        self.assertEqual(item.witness_phrase, OTHER)
        for changed in (notes.replace("trains stop", "trains sometimes stop"),
                        notes.replace("Benton", "Canton"), notes.replace("S3", "S4"),
                        notes + " [S3]", notes.replace("district", "county")):
            self.assertFalse(premise(notes=changed).full_scope)

    def test_negated_and_reserved_members(self):
        for member in ("Not Benton", "Unknown member", "EXCLUSIVE", "LACKS", "QUALIFIED"):
            item = premise(member, member + " | district | trains stop")
            self.assertFalse(item.full_scope)


class AnnotationPremiseTests(TestCase):
    def bind(self, notes, annotations, observed=()):
        from types import SimpleNamespace as Obj
        from sources import Registry
        from script_phases import canonical_premises

        spans = [Obj(type="url_citation", url=url, start_index=start, end_index=end)
                 for url, start, end in annotations]
        part = Obj(text=notes, annotations=spans)
        action = Obj(type="search", sources=[Obj(url=url) for url in observed])
        output = [Obj(type="web_search_call", status="completed", action=action),
                  Obj(type="message", status="completed", content=[part])]
        response = Obj(final_output=notes, raw_responses=[Obj(output=output)])
        registry = Registry()
        registry.observe(response, Obj(stage="Critic", ids=("C1",)), 1)
        catalog, mapped = registry.catalog_for_attempt("C1", 1, notes)
        return canonical_premises(SCOPE, mapped, catalog), mapped

    def test_exact_link_or_citation_placeholder(self):
        url = CATALOG["S3"]
        for suffix in (f"[transport]({url})", "[1]", "【1†source】", "citeturn0search1"):
            notes = OTHER + " " + suffix
            candidates, _ = self.bind(notes, [(url, len(OTHER)+1, len(notes))])
            self.assertEqual([c["witness_phrase"] for c in candidates], [OTHER])

    def test_overlap_and_conflicting_target_fail_closed(self):
        url, different = CATALOG["S3"], "https://example.org/other"
        notes = OTHER + f" [transport]({url})"
        start, end = len(OTHER)+1, len(notes)
        for spans in ([(different, start, end)],
                      [(url, start, end), (different, start+1, end)],
                      [(url, notes.index(url)+1, end)]):
            candidates, _ = self.bind(notes, spans, [url])
            self.assertEqual(candidates, [])

    def test_annotation_on_factual_prose_cannot_create_a_citation(self):
        candidates, mapped = self.bind(OTHER, [(CATALOG["S3"], 0, len(OTHER))])
        self.assertEqual(mapped, OTHER)
        self.assertEqual(candidates, [])

    def test_placeholder_preserves_line_boundaries(self):
        notes = OTHER + "\r\n [1]\n"
        candidates, mapped = self.bind(notes, [(CATALOG["S3"], len(OTHER), len(notes))])
        self.assertEqual(candidates, [])
        self.assertEqual(mapped.splitlines(keepends=True)[0], OTHER + "\r\n")
        self.assertTrue(mapped.endswith("\n"))

    def test_conflict_is_local_to_one_occurrence(self):
        url = CATALOG["S3"]
        bad = OTHER + f" [transport]({url})"
        good = "Canton | district | trains stop"
        notes = bad + "\n" + good + f" [transport]({url})"
        spans = [("https://example.org/wrong", len(OTHER)+1, len(bad))]
        candidates, mapped = self.bind(notes, spans, [url])
        self.assertIn("[uncatalogued link]", mapped.splitlines()[0])
        self.assertEqual([c["witness_phrase"] for c in candidates], [good])


class NeutralWitnessQueryTests(TestCase):
    def test_search_uses_positive_relation_and_input_derived_templates(self):
        from script_phases import witness_query
        query = witness_query(SCOPE)
        self.assertNotIn("assertion", query)
        self.assertNotIn("wording", query)
        self.assertNotIn("Arden", query["question"])
        self.assertNotIn("only", query["question"])
        self.assertIn("where trains stop", query["question"])
        self.assertEqual(query["templates"]["different_member"], "MEMBER | district | trains stop")
        self.assertEqual(query["templates"]["explicit_classwide_exclusion"], EXCLUSION)

    def test_inner_only_and_negation_survive_search(self):
        from script_phases import witness_query
        predicate = "trains stop only on Fridays and never on Sundays"
        query = witness_query(exclusive_scope("Arden is the only district where " + predicate + "."))
        self.assertIn(predicate, query["question"])
        self.assertEqual(query["templates"]["different_member"], "MEMBER | district | " + predicate)

    def test_linked_passages_allow_format_repair_without_evidence_retry(self):
        import asyncio
        from orchestrator import fact_checker
        from script_phases import verify
        from scripts import Budget, ScriptRun
        from tests.test_workflow import result, search
        from validation import WorkflowError

        request = {"inventory": [dict(claim_id="C1", assertion=ASSERTION, wording=ASSERTION,
                                      unit={"citations": []})], "scope_by_id": {"C1": ["exclusive"]}}
        url = CATALOG["S3"]
        for malformed in (False, True):
            calls = []
            async def runner(agent, raw, max_turns):
                calls.append(agent.name)
                if agent.name == "Fact Checker":
                    return result(f"General context found. [Source]({url})", search(urls=[url]))
                if malformed and len(calls) == 2:
                    raise WorkflowError("Malformed output")
                return result({"findings": [dict(claim_id="C1", verdict="Supported", evidence=[],
                                                 explanation="Test", citation_status="Test",
                                                 correction=None, scope_assessment="full")]})
            script = ScriptRun([])
            asyncio.run(verify(fact_checker, request, script, Budget(runner, 3), False,
                               retry_unlinked=False))
            self.assertEqual(calls, ["Fact Checker"] + ["Fact Checker selection"] * (1 + malformed))


class ProseWitnessTests(TestCase):
    def test_linked_prose_alone_cannot_establish_a_distinct_member(self):
        for excerpt in ("Benton is a district where trains stop daily.",
                        "**Benton** | Trains stop daily in this district."):
            item = premise(phrase=excerpt, notes="General context. " + excerpt + " ([record]([S3]))")
            self.assertFalse(item.full_scope)
            self.assertIsNone(item.witness_phrase)

    def test_prose_must_be_exact_and_cited_without_losing_qualifiers(self):
        excerpt = "Benton is a district where trains stop daily."
        for notes in (excerpt + " [S4]", excerpt + " [S3] [S4]",
                      excerpt.replace("daily", "weekly") + " [S3]",
                      "It is false that " + excerpt + " [S3]",
                      excerpt + "\nIndependent text [S3]", "https://example.org/transport [S3]"):
            self.assertFalse(premise(phrase=excerpt, notes=notes).full_scope)
        self.assertFalse(premise("Canton", excerpt).full_scope)

    def test_subject_only_is_insufficient_even_with_exclusivity_elsewhere(self):
        phrase = "Arden is the only district where trains stop solely at night."
        self.assertFalse(premise("Arden", phrase, "classwide_exclusion", "supports").full_scope)
