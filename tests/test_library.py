"""Reference documents (RAG) and the MCP server. Offline: fake embeddings and agents."""

import asyncio
import base64
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tempfile
import threading
from unittest import TestCase
from unittest.mock import patch
import zipfile

from agents import Runner
import httpx2
from mcp import Client, StdioServerParameters
from openai import AsyncOpenAI
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import agentic
from evals import quick_live
import library
from library import Library, read_document, select
import main
from mcp_server import REPORT_PART_CHARS, build_server, split_report
import quick
from tests.test_agentic import OTHER, SCRIPT, claims_for, source
from tests.test_workflow import URL, result, search
from validation import WorkflowError
from webapp.chat import comment_context
from webapp.demo import DemoChatRunner, DemoRunner
from webapp.serialize import quick_json
from webapp.server import App, LocalServer, handler_for

NOTES = (b"The canal opened in 1829 after five years of digging.\n\n"
         + b"Bakers prefer strong flour for sourdough because gluten traps gas. " * 12 + b"\n\n"
         + b"The river runs for 2,000 miles from the mountains to the sea.\n")


def pdf(*pages):
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(300, 300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode() if text else b"")
        page[NameObject("/Contents")] = stream
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


class Embedder:
    """Vectors by topic, so meaning can match without shared words."""
    topics = (("canal", "waterway"), ("flour", "bread"), ("river", "stream"))

    def __init__(self, fail=False):
        self.fail, self.batches = fail, []

    async def __call__(self, texts):
        self.batches.append(list(texts))
        if self.fail:
            raise RuntimeError("secret document text")
        return [[float(any(w in t.casefold() for w in topic)) for topic in self.topics] + [0.01]
                for t in texts], 10 * len(texts)


class Checkers:
    """Three-role fake. Fact Checkers use the first passage offered for each claim."""
    def __init__(self, critic="Supported", web=False, extra=(), stance="supports"):
        self.critic, self.web, self.extra, self.stance = critic, web, extra, stance
        self.calls = []

    async def __call__(self, agent, raw, max_turns):
        data = json.loads(raw)
        self.calls.append((agent, data))
        if agent is agentic.extractor:
            return result(dict(claims=claims_for(data["script"], ["The canal opened in 1829.",
                                                                  "I love boats."])))
        if agent is agentic.critic:
            return result(dict(opinions=[dict(id=c["id"], verdict=self.critic, explanation="critic",
                                              sources=[]) for c in data["claims"]]))
        rows = []
        for c in data["claims"]:
            row = dict(id=c["id"], verdict="Supported", explanation="checked", correction=None,
                       sources=[source()] if self.web else [])
            if "documents" in data:
                row["passages"] = [dict(id=p, stance=self.stance, note="opening year")
                                   for p in [*c["passages"][:1], *self.extra]]
            rows.append(row)
        return result(dict(results=rows), search(urls=(URL, OTHER)))


def run(runner, lib=None, **kw):
    return asyncio.run(agentic.run_agentic(SCRIPT, runner, library=lib, **kw))


def notes(embed=None):
    return Library([read_document("notes.txt", NOTES)], embed)


class ReadingTests(TestCase):
    def test_passages_keep_all_words_within_the_size_limit(self):
        body = " ".join(f"Point number {n} is here." for n in range(300))
        text = f"# Title\n\n{body}\n\n{'x' * 2000}\n\nShort item\n\nOther item\n\nLast line"
        doc = read_document("a.md", text.encode())
        self.assertTrue(all(len(p.text) <= library.PASSAGE_CHARS for p in doc.passages))
        together = "\n".join(p.text for p in doc.passages)
        places = [together.index(f"Point number {n} is here.") for n in range(300)]
        self.assertEqual(places, sorted(places))
        self.assertEqual(together.count("x"), 2000)
        for words in ("Title", "Short item", "Other item", "Last line"):
            self.assertIn(words, together)

    def test_passages_never_cross_headings_and_are_located_by_them(self):
        text = ("# Canals\n\n## Erie Canal\n\n" + "It was finished in 1825 by many hands. " * 14
                + "\n\n## Cape Cod Canal\n\nIt was completed in 1914.\n")
        doc = read_document("a.md", text.encode())
        for p in doc.passages:
            self.assertEqual("1914" in p.text, "Cape Cod" in p.heading, p.locator)
            self.assertFalse("1914" in p.text and "Erie" in p.text)
        self.assertIn("“Cape Cod Canal”", doc.passages[-1].locator)
        found = asyncio.run(Library([doc], None).search(["The Erie Canal was completed in 1825."]))[0]
        self.assertEqual(found[0].heading, "Erie Canal")

    def test_long_sections_repeat_a_sentence_for_context(self):
        text = " ".join(f"Sentence {n} explains one more thing about it." for n in range(40))
        doc = read_document("a.txt", text.encode())
        for before, after in zip(doc.passages, doc.passages[1:]):
            self.assertTrue(before.text.endswith(after.text.split(". ")[0] + "."))

    def test_typeset_text_is_repaired(self):
        text = ("The naviga-\ntion season and UN-\nESCO listing. A well-known route, a well-\nknown one. "
                "From 1909-\n1916 the Anglo-\nAmerican \ufb01rm co\u00adoperated in Montre\u0301al.")
        only = read_document("a.txt", text.encode()).passages[0].text
        for words in ("navigation", "UNESCO", "a well-known one", "1909-1916", "Anglo-American",
                      "firm cooperated", "Montréal"):
            self.assertIn(words, only)

    def test_tables_keep_rows_whole_and_repeat_column_names(self):
        rows = "\n".join(f"| Lock {n} | {n}.5 m | {1800 + n} |" for n in range(60))
        doc = read_document("a.md", f"## Locks\n\n| Station | Lift | Built |\n|---|---|---|\n{rows}\n".encode())
        self.assertGreater(len(doc.passages), 2)
        for p in doc.passages:
            self.assertIn("| Station | Lift | Built |", p.text)
            self.assertTrue(all(line.count("|") == 4 for line in p.text.split("\n") if "Lock " in line))

    def test_word_headings_and_tables(self):
        def para(text, style=""):
            style = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
            return f"<w:p>{style}<w:r><w:t>{text}</w:t></w:r></w:p>"
        table = "".join("<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in row) + "</w:tr>"
                        for row in (("Station", "Lift"), ("Merrickville", "7.6 m")))
        raw = BytesIO()
        with zipfile.ZipFile(raw, "w") as archive:
            archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                             f'wordprocessingml/2006/main"><w:body>{para("Lock data", "Heading1")}'
                             f"{para('Measured in 1990.')}<w:tbl>{table}</w:tbl></w:body></w:document>")
        passage = read_document("a.docx", raw.getvalue()).passages[0]
        self.assertEqual((passage.heading, passage.text),
                         ("Lock data", "Lock data\nMeasured in 1990.\nStation | Lift\nMerrickville | 7.6 m"))

    def test_links_with_credentials_are_removed_not_refused(self):
        doc = read_document("a.txt", b"Old map at https://x.com/?api_key=abcdef123456 and https://x.com/?id=7 here.")
        self.assertEqual(doc.passages[0].text, "Old map at [link removed] and https://x.com/?id=7 here.")

    def test_unreadable_pages_are_reported(self):
        doc = read_document("scan.pdf", pdf("Opened in 1829", "", ""))
        self.assertIn("2 of 3 pages have no readable text", doc.note)
        self.assertIn("scan.pdf: 2 of 3", Library([doc], None).warning)

    def test_pdf_pages_are_located(self):
        doc = read_document("b.pdf", pdf("Opened in 1829", "Closed in 1931"))
        self.assertEqual([(p.locator, p.text) for p in doc.passages],
                         [("page 1", "Opened in 1829"), ("page 2", "Closed in 1931")])

    def test_unreadable_files_have_plain_errors(self):
        for name, raw, message in (("a.pdf", pdf(""), "no readable text"), ("a.pdf", b"junk", "Could not read"),
                                   ("a.docx", b"junk", "Could not read"), ("a.exe", b"x", "Attach a"),
                                   ("a.txt", b"\xff\xfe\xff", "UTF-8"), ("a.txt", b" \n", "empty")):
            with self.subTest(name=name, message=message), self.assertRaisesRegex(WorkflowError, message):
                read_document(name, raw)

    def test_names_are_reduced_to_one_safe_line(self):
        self.assertEqual(read_document("../../etc/a\n# b.txt", b"Hello there.").name, "a# b.txt")


class RetrievalTests(TestCase):
    def find(self, lib, *queries, **kw):
        return asyncio.run(lib.search(list(queries), **kw))

    def test_exact_words_find_the_right_passage_and_nothing_unrelated(self):
        lib = Library([read_document("a.txt", b"The canal opened in 1829.\n"),
                       read_document("b.txt", b"Sourdough needs strong flour.\n")], None)
        found = self.find(lib, "The canal opened in 1829", "Jupiter has 95 moons")
        self.assertEqual([p.document for p in found[0]], ["a.txt"])
        self.assertEqual(found[1], [])

    def test_meaning_finds_passages_without_shared_words(self):
        docs = [read_document("a.txt", b"The canal was dug by hand.\n"),
                read_document("b.txt", b"Sourdough needs strong flour.\n")]
        self.assertEqual(self.find(Library(docs, None), "Labourers excavated this waterway"), [[]])
        found = self.find(Library(docs, Embedder()), "Labourers excavated this waterway")
        self.assertEqual([p.document for p in found[0]], ["a.txt"])

    def test_embedding_failure_falls_back_to_words_without_leaking_text(self):
        lines, embed = [], Embedder(fail=True)
        lib = Library([read_document("a.txt", b"The canal opened in 1829.\n")], embed, lines.append)
        self.assertEqual(len(self.find(lib, "The canal opened in 1829")[0]), 1)
        self.assertEqual(lib.method, "exact words only")
        self.assertIn("only exact words were matched", lib.warning)
        self.assertEqual(len(embed.batches), 1)
        self.assertIn("RuntimeError", lines[0])
        self.assertNotIn("secret", " ".join(lines))

    def test_words_match_across_spelling_differences(self):
        doc = read_document("a.txt", ("Près de 1,500 bateaux, fourteen locks and 7.8 kilometres.\n\n"
                                      "We sold 3 vans for $20,000.\n\n里多运河于1832年开放").encode())
        self.assertEqual(library.terms("Pres 1500 LOCK 14"), ["pres", "1500", "lock", "14"])
        for query in ("It has 14 locks", "1500 bateaux", "里多运河"):
            self.assertEqual(len(self.find(Library([doc], None), query)[0]), 1, query)
        self.assertEqual(self.find(Library([doc], None), "It runs 3,000 miles"), [[]])

    def test_paid_vectors_survive_a_later_failure(self):
        class Flaky(Embedder):
            async def __call__(self, texts):
                if len(self.batches) == 1:
                    self.fail = True
                return await super().__call__(texts)
        text = "\n\n".join(f"# Part {n}\n\nThe canal has part {n}." for n in range(library.EMBED_BATCH + 5))
        doc = read_document("a.md", text.encode())
        with patch.object(library, "EMBED_AT_ONCE", 1):
            lib = Library([doc], Flaky())
            self.find(lib, "canal")
        self.assertEqual(sum(p.vector is not None for p in doc.passages), library.EMBED_BATCH)
        self.assertEqual(lib.tokens, 10 * library.EMBED_BATCH)

    def test_the_same_text_in_two_files_takes_one_place(self):
        docs = [read_document(name, b"The canal opened in 1829.") for name in ("a.txt", "b.txt")]
        docs.append(read_document("c.txt", b"The canal opened in 1831, not 1829."))
        found = self.find(Library(docs, None), "The canal opened in 1829")[0]
        self.assertEqual([p.document for p in found], ["a.txt", "c.txt"])

    def test_document_vectors_are_computed_once(self):
        doc, embed = read_document("a.txt", b"The canal opened in 1829.\n"), Embedder()
        for _ in range(2):
            self.find(Library([doc], embed), "canal")
        self.assertEqual([len(b) for b in embed.batches], [1, 1, 1])  # passage, query, query

    def test_selection_is_capped_and_gives_every_claim_its_best_first(self):
        rows = [library.Passage("d", "x", "a" * 10, id=f"P{n}") for n in range(4)]
        self.assertEqual(list(select([[rows[0], rows[1]], [rows[2], rows[3]]], 25)), ["P0", "P2"])

    def test_library_limits(self):
        doc = read_document("a.txt", b"Hello there.")
        with self.assertRaises(WorkflowError):
            Library([doc] * (library.MAX_DOCUMENTS + 1))
        with patch.object(library, "MAX_LIBRARY_CHARS", 20), self.assertRaises(WorkflowError):
            Library([doc, doc])


class PipelineTests(TestCase):
    def test_only_fact_checkers_receive_passages(self):
        runner = Checkers()
        run(runner, notes(Embedder()))
        by_agent = {agent.name: (agent, data) for agent, data in runner.calls}
        self.assertNotIn("documents", by_agent["Critic"][1])
        self.assertTrue(all("passages" not in c for c in by_agent["Critic"][1]["claims"]))
        agent, data = by_agent["Fact Checker"]
        self.assertIs(agent, agentic.document_checker)
        canal = next(c for c in data["claims"] if "canal" in c["claim"])
        given = {d["id"]: d for d in data["documents"]}
        self.assertIn("1829", given[canal["passages"][0]]["text"])
        self.assertEqual(next(c for c in data["claims"] if "boats" in c["claim"])["passages"], [])

    def test_runs_without_documents_are_unchanged(self):
        for lib in (None, Library([read_document("a.txt", b"Jupiter has moons.")], None)):
            runner = Checkers()
            out = run(runner, lib)
            agent, data = next((a, d) for a, d in runner.calls if a.name == "Fact Checker")
            self.assertIs(agent, agentic.fact_checker)
            self.assertEqual(set(data), {"script", "claims"})
            self.assertEqual("Your documents" in agentic.render_agentic(out, "r"), lib is not None)

    def test_careful_mode_keeps_medium_reasoning_with_documents(self):
        runner = Checkers()
        run(runner, notes(), careful=True)
        agent = next(a for a, _ in runner.calls if a.name == "Fact Checker")
        self.assertIs(agent, agentic.careful_document_checker)
        self.assertEqual(agent.model_settings.reasoning.effort, "medium")

    def canal(self, runner):
        out = run(runner, notes())
        return out, next(f for f in out.findings if "canal" in f.claim)

    def test_a_document_never_counts_as_independent_confirmation(self):
        self.assertEqual(self.canal(Checkers())[1].agreement, "documented")
        self.assertEqual(self.canal(Checkers("Insufficient evidence"))[1].agreement, "documented")
        self.assertEqual(self.canal(Checkers("Contradicted"))[1].agreement, "disputed")
        self.assertEqual(self.canal(Checkers(web=True))[1].agreement, "confirmed")
        self.assertEqual(self.canal(Checkers(stance="context"))[1].agreement, "agreed")

    def test_invented_passage_ids_are_dropped_and_excerpts_are_word_for_word(self):
        out, finding = self.canal(Checkers(extra=("P999", "https://x.com")))
        self.assertEqual(len(finding.sources), 1)
        self.assertIn(" ".join(finding.sources[0]["excerpt"].split()), " ".join(NOTES.decode().split()))
        report = agentic.render_agentic(out, "r")
        self.assertIn("notes.txt, passage 1 (your document, not an independent source)", report)
        self.assertIn("1 passage used", report)
        comment = next(c for c in quick_json(out, SCRIPT)["comments"] if "canal" in c["assertion"])
        self.assertTrue(comment["evidence"][0]["document"])
        self.assertEqual(comment["evidence"][0]["url"], "")
        self.assertIn("1829", comment_context(comment)["evidence"][0]["excerpt"])

    def test_a_weaker_search_is_visible_everywhere(self):
        out = run(Checkers(), notes(Embedder(fail=True)))
        self.assertIn("only exact words were matched", out.documents["warning"])
        self.assertIn("**Note** — Searching by meaning failed", agentic.render_agentic(out, "r"))
        self.assertIn("warning", quick_json(out, SCRIPT)["documents"])

    def test_nothing_claims_a_search_that_never_ran(self):
        class Broken(Checkers):
            async def __call__(self, *args, **kw):
                raise RuntimeError
        report = agentic.render_agentic(run(Broken(), notes(Embedder())), "r")
        self.assertIn("not searched", report)
        self.assertNotIn("searched by", report)

    def test_embedding_cost_is_included(self):
        embed = Embedder()
        out = run(Checkers(), notes(embed))
        tokens = 10 * sum(len(b) for b in embed.batches)
        self.assertAlmostEqual(out.cost_usd, tokens * library.EMBED_PRICE / 1e6)


class CommandLineTests(TestCase):
    def test_docs_reach_the_run_and_other_modes_refuse_them(self):
        seen = {}

        async def fake(text, **options):
            seen.update(options)
            raise WorkflowError("stop here")
        with tempfile.TemporaryDirectory() as folder:
            script, doc = Path(folder, "s.txt"), Path(folder, "d.txt")
            script.write_text("The canal opened in 1829.")
            doc.write_text("Canal notes.")
            args = ["--file", str(script), "--docs", str(doc)]
            with redirect_stdout(StringIO()) as out, patch.object(agentic, "run_agentic", fake):
                self.assertEqual(main.main(args), 1)
                self.assertEqual(seen["library"].names, ["d.txt"])
                self.assertEqual(main.main([*args, "--mode", "quick"]), 1)
                self.assertEqual(main.main([*args[:3], str(Path(folder, "missing.txt"))]), 1)
        self.assertIn("agentic mode", out.getvalue())
        self.assertRegex(out.getvalue(), r"Could not open .*missing\.txt")


class EditorTests(TestCase):
    def setUp(self):
        self.app = App(DemoRunner(), DemoChatRunner(), demo=True)
        self.server = LocalServer(("127.0.0.1", 0), handler_for(self.app))
        self.app.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.close()

    def ask(self, method, path, body=None, **headers):
        connection = HTTPConnection("localhost", self.app.port, timeout=10)
        connection.request(method, path, None if body is None else json.dumps(body),
                           {"Content-Type": "application/json", **headers})
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def test_attach_check_and_remove(self):
        upload = {"name": "notes.txt", "data": base64.b64encode(NOTES).decode()}
        status, data = self.ask("POST", "/api/documents", upload)
        self.assertEqual((status, data["documents"][0]["name"]), (200, "notes.txt"))
        self.assertEqual(self.ask("POST", "/api/documents", upload, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.ask("POST", "/api/documents", {**upload, "name": "a.exe"})[0], 400)
        again = {**upload, "data": base64.b64encode(NOTES + b"\nThe canal is short.").decode()}
        data = self.ask("POST", "/api/documents", again)[1]
        self.assertEqual(len(data["documents"]), 1)  # A newer version replaces the old one.
        text = "The canal opened in 1829 after digging."
        job = self.app.start(text, 60)
        job.future.result(timeout=10)
        self.assertEqual(job.result["documents"]["method"], "exact words only")
        self.assertTrue(any(e.get("document") for c in job.result["comments"] for e in c["evidence"]))
        self.assertIsNone(self.app.start(text, 12, "quick").library)
        key = data["documents"][0]["id"]
        self.assertEqual(self.ask("POST", f"/api/documents/{key}/remove", {})[1], {"documents": []})
        self.assertEqual(self.ask("GET", "/api/documents")[1], {"documents": []})


class McpTests(TestCase):
    def session(self, steps, **options):
        async def go():
            async with Client(build_server(**{"runner": Checkers(), "embed": None, **options})) as client:
                async def call(name, **arguments):
                    answer = await client.call_tool(name, arguments)
                    return answer, "".join(getattr(c, "text", "") for c in answer.content)
                return await steps(client, call)
        return asyncio.run(go())

    def test_check_progress_and_report(self):
        async def steps(client, call):
            tools = {t.name: t for t in (await client.list_tools()).tools}
            self.assertEqual(set(tools), {"start_check", "get_check", "get_report", "cancel_check",
                                          "list_documents", "search_documents"})
            for tool in tools.values():  # No tool may take a file path.
                self.assertFalse([k for k in tool.input_schema["properties"] if "path" in k or "file" in k])
            started = json.loads((await call("start_check", script=SCRIPT))[1])
            state = json.loads((await call("get_check", check_id=started["check_id"]))[1])
            self.assertEqual((state["status"], state["claims_checked"], len(state["claims"])), ("done", 2, 2))
            self.assertEqual(state["documents"]["method"], "exact words only")
            report = (await call("get_report", check_id=started["check_id"]))[1]
            self.assertIn("your document, not an independent source", report)
        self.session(steps, documents=[read_document("notes.txt", NOTES)])

    def test_limits_cancel_and_errors(self):
        class Slow(Checkers):
            async def __call__(self, *args, **kw):
                await asyncio.sleep(30)

        async def steps(client, call):
            first = json.loads((await call("start_check", script=SCRIPT))[1])["check_id"]
            second, text = await call("start_check", script=SCRIPT)
            self.assertTrue(second.is_error)
            self.assertIn("already running", text)
            self.assertTrue((await call("get_report", check_id=first))[0].is_error)
            state = json.loads((await call("get_check", check_id=first, wait_seconds=0))[1])
            self.assertEqual((state["status"], state.get("claims")), ("running", None))
            self.assertEqual(json.loads((await call("cancel_check", check_id=first))[1])["status"], "cancelled")
            self.assertIn("limit of 1", (await call("start_check", script=SCRIPT))[1])
            self.assertIn("Unknown", (await call("get_check", check_id="nope"))[1])
            self.assertIn("No documents", (await call("search_documents", query="canal"))[1])
        self.session(steps, runner=Slow(), max_checks=1)

    def test_one_call_waits_for_the_result(self):
        class Slow(Checkers):
            async def __call__(self, *args, **kw):
                await asyncio.sleep(0.1)
                return await super().__call__(*args, **kw)

        async def steps(client, call):
            check = json.loads((await call("start_check", script=SCRIPT))[1])["check_id"]
            self.assertEqual(json.loads((await call("get_check", check_id=check))[1])["status"], "done")
        self.session(steps, runner=Slow())

    def test_missing_key_is_refused_before_a_check_starts(self):
        async def steps(client, call):
            answer, text = await call("start_check", script=SCRIPT)
            self.assertTrue(answer.is_error)
            self.assertIn("No OpenAI API key", text)
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            self.session(steps, runner=Runner.run)

    def test_a_check_that_did_nothing_is_incomplete_and_not_counted(self):
        class Broken(Checkers):
            async def __call__(self, *args, **kw):
                raise RuntimeError

        async def steps(client, call):
            for _ in range(2):  # max_checks is 1, but neither run could spend anything.
                check = json.loads((await call("start_check", script=SCRIPT))[1])["check_id"]
                state = json.loads((await call("get_check", check_id=check))[1])
                self.assertEqual(state["status"], "incomplete")
                self.assertTrue(state["problems"])
        self.session(steps, runner=Broken(), max_checks=1)

    def test_unusable_documents_are_reported_through_the_tools(self):
        async def steps(client, call):
            for name, arguments in (("start_check", {"script": SCRIPT}), ("list_documents", {}),
                                    ("search_documents", {"query": "canal"})):
                answer, text = await call(name, **arguments)
                self.assertTrue(answer.is_error)
                self.assertIn("Could not open notes.pdf", text)
        self.session(steps, problem="Could not open notes.pdf")

    def test_long_reports_come_in_parts_that_lose_nothing(self):
        report = "# Title\n\n" + "".join(f"## C{n}\n\n{'word ' * 400}\n\n" for n in range(60))
        parts = split_report(report)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(parts), report)
        self.assertTrue(all(len(p) <= REPORT_PART_CHARS for p in parts))

    def test_document_search(self):
        async def steps(client, call):
            answer = json.loads((await call("search_documents", query="canal opened 1829"))[1])
            self.assertEqual(answer["searched_by"], "exact words only")
            self.assertIn("1829", answer["passages"][0]["text"])
        self.session(steps, documents=[read_document("notes.txt", NOTES)])

    def test_real_process_speaks_clean_mcp_over_stdio(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as folder:
            doc = Path(folder, "notes.txt")
            doc.write_bytes(NOTES)

            async def go():
                launch = StdioServerParameters(
                    command=sys.executable, args=[str(root / "mcp_server.py"), "--docs", str(doc)], cwd=folder,
                    env={"OPENAI_API_KEY": "sk-offline", "OPENAI_BASE_URL": "http://127.0.0.1:9/v1"})
                async with Client(launch) as client:
                    return await client.call_tool("list_documents", {})
            answer = asyncio.run(asyncio.wait_for(go(), 60))
        self.assertIn("notes.txt", json.dumps([c.text for c in answer.content]))


class SpendingGuardTests(TestCase):
    """The live-run guard covers document search. A fake transport stands in for OpenAI."""

    def test_embeddings_are_reserved_settled_and_bounded(self):
        def answer(request):
            count = len(json.loads(request.content)["input"])
            return httpx2.Response(200, json={
                "object": "list", "model": library.EMBED_MODEL, "usage": {"prompt_tokens": 100, "total_tokens": 100},
                "data": [{"object": "embedding", "index": i, "embedding": [1.0, 0.0]} for i in range(count)]})

        async def go(directory, limit):
            guard = quick_live.Guard(directory, limit)
            http = httpx2.AsyncClient(transport=httpx2.MockTransport(answer), event_hooks={
                "request": [guard.on_request], "response": [guard.on_response]})
            async with http, AsyncOpenAI(api_key="x", base_url="https://api.openai.com/v1",
                                         http_client=http, max_retries=0) as client:
                lib = Library([read_document("a.txt", b"The canal opened in 1829.")],
                              lambda texts: library.embed_with(client, texts))
                await lib.search(["The canal opened in 1829"])
                return lib, guard
        with tempfile.TemporaryDirectory() as folder:
            lib, guard = asyncio.run(go(Path(folder), 1000))
            self.assertEqual((lib.method, len(guard.settled)), ("meaning and exact words", 2))
            self.assertEqual(quick_live.charged(Path(folder)), 4)
        with tempfile.TemporaryDirectory() as folder:
            lib, _ = asyncio.run(go(Path(folder), 1))
            self.assertEqual(lib.method, "exact words only")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_other_embedding_models_are_refused(self):
        request = httpx2.Request("POST", quick_live.EMBED_URL, json={"model": "other", "input": ["x"]})
        with self.assertRaises(ValueError):
            quick_live.approve(request)
