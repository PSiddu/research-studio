"""Record and replay tests use synthetic SDK-shaped responses only."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase

from openai.types.responses import ResponseFunctionWebSearch, ResponseOutputMessage

from evals.benchmark import attempt_record
from evals.replay import Recorder, Replay, pack
from scripts import run_script
from tests.test_selection import CHECK, EXCLUSIVE, REFUTE, WITNESS, ExclusivePhases
from tests.test_workflow import result, search


class MultipartSearch(ExclusivePhases):
    prefix = "The search focused on provincial transport.\n"
    marker = "citeturn0search1"
    decoy_url = "https://example.org/earlier"

    def __init__(self, altered_message=False, invalid_span=False):
        super().__init__()
        self.altered_message = altered_message
        self.invalid_span = invalid_span

    async def __call__(self, agent, raw, max_turns):
        if not agent.tools:
            return await super().__call__(agent, raw, max_turns)
        url = CHECK if agent.name == "Fact Checker" else REFUTE
        prose = self.prefix + WITNESS + " "
        notes = prose + self.marker
        # Earlier text can be identical but its URL is unrelated to the final marker.
        earlier_cite = Obj(type="url_citation", url=self.decoy_url,
                           start_index=len(prose), end_index=len(notes))
        earlier = Obj(type="message", status="completed",
                      content=[Obj(text=notes, annotations=[earlier_cite])])
        citation = Obj(type="url_citation", url=url, start_index=0,
                       end_index=len(self.marker) + self.invalid_span)
        final = Obj(type="message", status="completed", content=[
            Obj(text=prose + (" " if self.altered_message else ""), annotations=[]),
            Obj(text=self.marker, annotations=[citation]),
        ])
        response = result(notes, search(urls=[url]), final)
        response.raw_responses.insert(1, Obj(output=[earlier]))
        return response


class ReplayTests(TestCase):
    def test_single_native_citation_retains_entire_explanatory_tail(self):
        from scripts import Attempt
        from sources import Registry
        for tail in ("This means a full turn takes longer than one orbit.",
                     "This means the comparison holds only during winter."):
            notes = f"A full turn takes 243 days and one orbit takes 225 days. ([Source]({CHECK})) {tail}"
            citation = Obj(type="url_citation", url=CHECK, start_index=notes.index(CHECK),
                           end_index=notes.index(CHECK) + len(CHECK))
            msg = Obj(type="message", status="completed", content=[Obj(text=notes, annotations=[citation])])
            registry = Registry()
            registry.observe(result(notes, search(urls=[CHECK]), msg), Attempt("Fact Checker", ("C1",), False), 1)
            registry.catalog_for_attempt("C1", 1, notes, bind=True)
            passage, = registry.passages.values()
            self.assertEqual(passage.text, notes)
            self.assertEqual(notes[passage.start:passage.end], notes)

    def test_separately_annotated_sentences_on_one_line_preserve_scope(self):
        from scripts import Attempt
        from sources import Registry
        for followup, trailing in (("Birch has a separate record.", ""),
                                   ("This is only true in winter.", ""),
                                   ("Only if chargers are available.", ""),
                                   ("Birch has a separate record.", " Except in winter.")):
            with self.subTest(followup=followup):
                first = f"{WITNESS} [Source]({CHECK})"
                second = f"{followup} [Source]({REFUTE})"
                notes = first + " " + second + trailing
                annotations = [Obj(type="url_citation", url=url, start_index=notes.index(url),
                                   end_index=notes.index(url) + len(url)) for url in (CHECK, REFUTE)]
                message = Obj(type="message", status="completed", content=[Obj(text=notes, annotations=annotations)])
                registry = Registry()
                registry.observe(result(notes, search(urls=[CHECK, REFUTE]), message),
                                 Attempt("Fact Checker", ("C1",), False), 1)
                registry.catalog_for_attempt("C1", 1, notes, bind=True)
                passage, = registry.passages.values()
                self.assertEqual(passage.text, WITNESS)
                self.assertEqual(passage.context, notes)
                from script_phases import bind_choices, exclusive_scope
                from schemas import PassageChoice
                choice = PassageChoice(source_id=passage.source_id, passage_id=passage.passage_id,
                                       stance="contradicts", full_scope=True, polarity="affirms",
                                       membership="inside", qualifiers_preserved=True, basis="other_member",
                                       member="Birch", relevance="Synthetic")
                bound, = bind_choices([choice], registry.passages, "C1", 1, "Fact Checker",
                                      exclusive_scope(EXCLUSIVE), Attempt("Fact Checker", ("C1",), False))
                self.assertEqual(bound.stance, "context")
                self.assertEqual(bound.search_note_context, notes)

    def test_typed_sdk_handoff_reports_rejections_without_text_or_urls(self):
        class TypedSearch(ExclusivePhases):
            def __init__(self, label, *, url=CHECK, sentence=WITNESS, wrapper="{}", url_only=False):
                super().__init__()
                self.label = label
                self.url = url
                self.sentence = sentence
                self.wrapper = wrapper
                self.url_only = url_only

            async def __call__(self, agent, raw, max_turns):
                if not agent.tools:
                    return await super().__call__(agent, raw, max_turns)
                unsafe = "https://example.org/private?token=synthetic-secret"
                label = self.label
                mark = f"[{label}]({self.url})"
                citation = self.wrapper.format(mark)
                notes = f"{self.sentence} {citation}"
                span = self.url if self.url_only else citation
                start = notes.index(span, len(self.sentence))
                web = ResponseFunctionWebSearch.model_validate(dict(
                    type="web_search_call", id="ws_synthetic", status="completed",
                    action=dict(type="search", query="synthetic query", sources=[
                        dict(type="url", url=self.url), dict(type="url", url=unsafe)])))
                message = ResponseOutputMessage.model_validate(dict(
                    type="message", id="msg_synthetic", role="assistant", status="completed",
                    content=[dict(type="output_text", text=notes, annotations=[dict(
                        type="url_citation", start_index=start, end_index=start + len(span),
                        url=self.url, title=label)])]))
                return result(notes, web, message)

        for label, accepted in (("Transport report with qualifications", False),
                                ("example.org", True), ("another.example.org", False),
                                ("example.org except on weekends", False)):
            with self.subTest(label=label):
                run = asyncio.run(run_script(EXCLUSIVE, TypedSearch(label), call_limit=5 if accepted else 3))
                handoff = [attempt_record(a)["handoff"] for a in run.attempts if a.handoff is not None]
                self.assertEqual(len(handoff), 2)
                for stats in handoff:
                    self.assertEqual(stats["search_source_rows"], 2)
                    self.assertEqual(stats["unsafe_source_urls"], 1)
                    self.assertEqual(stats["bound_annotation_offsets"], 1)
                    self.assertEqual(stats["annotations_wrapping_urls"], 1)
                    key = "matched_hostname_labels" if accepted else "non_generic_link_labels"
                    self.assertEqual(stats[key], 1)
                    self.assertEqual(stats["bound_passages"], int(accepted))
                    self.assertTrue(all(type(value) is int for value in stats.values()))
                self.assertEqual(run.runs["C1"].checks.findings[0].verdict,
                                 "Contradicted" if accepted else "Insufficient evidence")
                self.assertNotRegex(json.dumps(handoff), r"https://|synthetic-secret|Transport report")
        for runner, reason in (
            (TypedSearch("only-if-chargers.example.org", url="https://only-if-chargers.example.org/",
                         sentence=WITNESS.rstrip(".")), "hostname_labels_without_sentence_end"),
            (TypedSearch("only-if-chargers.example.org", url="https://only-if-chargers.example.org/",
                         sentence=WITNESS.rstrip("."), wrapper="({})."), "hostname_labels_without_sentence_end"),
            (TypedSearch("K.example.org", url="https://k.example.org/"), "non_generic_link_labels"),
        ):
            script = asyncio.run(run_script(EXCLUSIVE, runner))
            self.assertFalse(script.registry.passages)
            self.assertTrue(all(a.handoff[reason] == 1 for a in script.attempts if a.handoff))
        for runner in (TypedSearch("example.org", url_only=True),
                       TypedSearch("example.org", wrapper="({})")):
            script = asyncio.run(run_script(EXCLUSIVE, runner))
            self.assertEqual(script.runs["C1"].checks.findings[0].verdict, "Contradicted")

    def test_multipart_native_citation_binds_only_to_the_exact_final_message(self):
        async def execute(path, runner):
            recorder = Recorder(runner)
            before = await run_script(EXCLUSIVE, recorder)
            recorder.save(path)
            replay = Replay(path)
            after = await run_script(EXCLUSIVE, replay)
            replay.assert_consumed()
            self.assertTrue(before.complete and after.complete)
            self.assertEqual(before.registry.passages, after.registry.passages)
            self.assertEqual(before.registry.admissions, after.registry.admissions)
            return after

        with TemporaryDirectory() as tmp:
            for index, (runner, expected) in enumerate((
                (MultipartSearch(), "Contradicted"),
                (MultipartSearch(altered_message=True), "Insufficient evidence"),
                (MultipartSearch(invalid_span=True), "Insufficient evidence"),
            )):
                with self.subTest(expected=expected, case=index):
                    run = asyncio.run(execute(Path(tmp) / f"multipart-{index}.json", runner))
                    self.assertEqual(run.runs["C1"].checks.findings[0].verdict, expected)
                    self.assertEqual(run.calls_used, 5 if expected == "Contradicted" else 3)
                    self.assertEqual(sum(s.status == "completed" for s in run.searches), 2)
                    if expected == "Contradicted":
                        self.assertEqual({(p.stage, p.url, p.text, p.start) for p in run.registry.passages.values()}, {
                            ("Fact Checker", CHECK, WITNESS, len(runner.prefix)),
                            ("Critic", REFUTE, WITNESS, len(runner.prefix)),
                        })
                        self.assertEqual(run.registry.admissions[-1][-1], "9")
                    else:
                        self.assertFalse(run.registry.passages)
                        self.assertFalse(run.registry.admissions)

    def test_roundtrip_on_real_two_phase_pipeline_and_tampering(self):
        async def execute(path):
            recorder = Recorder(ExclusivePhases())
            before = await run_script(EXCLUSIVE, recorder)
            recorder.save(path)
            replay = Replay(path)
            after = await run_script(EXCLUSIVE, replay)
            replay.assert_consumed()
            self.assertEqual(before.calls_used, after.calls_used)
            self.assertEqual(before.runs["C1"].checks.model_dump(),
                             after.runs["C1"].checks.model_dump())
            self.assertEqual(before.registry.passages, after.registry.passages)
            self.assertEqual(before.registry.annotation_spans, after.registry.annotation_spans)
            self.assertEqual(before.registry.admissions, after.registry.admissions)
            self.assertEqual({p.kind for p in after.registry.passages.values()}, {"annotation"})
            self.assertEqual(after.runs["C1"].checks.findings[0].verdict, "Contradicted")
            original = path.read_text()
            for defect in ("input_sha256", "output", "missing"):
                with self.subTest(defect=defect):
                    tape = json.loads(original)
                    if defect == "input_sha256":
                        tape["rows"][-1][defect] = "bad"
                    elif defect == "output":
                        tape["rows"][-1]["result"][defect] = [None]
                    else:
                        tape["rows"].pop()
                    path.write_text(json.dumps(tape))
                    bad = Replay(path)
                    await run_script(EXCLUSIVE, bad)
                    with self.assertRaisesRegex(ValueError, r"Replay request mismatch|Malformed replay row|Replay exhausted"):
                        bad.assert_consumed()
        with TemporaryDirectory() as tmp:
            asyncio.run(execute(Path(tmp) / "sample.json"))

    def test_rejects_secret_urls(self):
        with self.assertRaises(Exception):
            pack(result({"secret": "sk-" + "X" * 30}, search()))
        with self.assertRaises(Exception):
            pack(result({}, search(urls=["https://example.org/?token=secret"])))
        with self.assertRaisesRegex(ValueError, "^Unsafe or oversized recording$"):
            pack(result("Search returned https://example.org/?%74oken=PLACEHOLDER", search()))
