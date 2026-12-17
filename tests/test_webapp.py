"""Web editor backend. All model calls use offline fakes."""

import asyncio
import base64
from http.client import HTTPConnection
from io import BytesIO
import json
import threading
import time
from unittest import TestCase
import zipfile

from scripts import run_script
from validation import WorkflowError
from tests.test_workflow import URL, result, search
from webapp.chat import discussion, run_chat
from webapp.demo import DemoChatRunner, DemoRunner
from webapp.serialize import script_json
from scripts import MAX_UNITS
from webapp.server import App, LocalServer, handler_for

TEXT = ("Intro 🎉 hook.\n\nThe Eiffel Tower was completed in 1889 in Paris. "
        "I think it is lovely. Mount Everest is the tallest mountain on Earth.\n")

COMMENT = {"wording": "The tower was finished in 1889.", "assertion": "The tower was finished in 1889.",
           "verdict": "Supported", "status": "reviewed", "explanation": "Dates match.",
           "correction": None, "review": None,
           "evidence": [{"title": "Fixture", "url": URL, "stance": "supports",
                         "passage": "Built 1887-1889", "relevance": "Date"}]}


def utf16(text, index):
    return len(text[:index].encode("utf-16-le")) // 2


class ChatRunner:
    def __init__(self, output, *calls):
        self.output, self.calls, self.inputs = output, calls, []

    async def __call__(self, agent, raw, max_turns):
        self.inputs.append((agent, json.loads(raw)))
        return result(self.output, *self.calls)


class SerializeTests(TestCase):
    def test_offsets_are_utf16_and_cover_comments_and_skips(self):
        script = asyncio.run(run_script(TEXT, DemoRunner()))
        data = script_json(script, TEXT)
        self.assertTrue(data["complete"])
        self.assertEqual(len(data["comments"]), len(script.inventory))
        js = TEXT.encode("utf-16-le")
        for item, entry in zip(data["comments"], script.inventory):
            self.assertEqual(item["start"], utf16(TEXT, entry.start))
            self.assertEqual(js[item["start"] * 2:item["end"] * 2].decode("utf-16-le"), item["wording"])
            self.assertEqual(item["status"], "reviewed")
            self.assertTrue(item["evidence"])
        kinds = {s["text"]: s["kind"] for s in data["skipped"]}
        self.assertEqual(kinds["I think it is lovely."], "non-factual")

    def test_failed_claims_are_incomplete_without_verdict(self):
        script = asyncio.run(run_script(TEXT, DemoRunner(), call_limit=2))
        data = script_json(script, TEXT)
        self.assertFalse(data["complete"])
        self.assertTrue(all(c["status"] == "incomplete" and c["verdict"] is None for c in data["comments"]))


class ChatTests(TestCase):
    def ask(self, output, *calls, messages=None):
        runner = ChatRunner(output, *calls)
        messages = [{"role": "user", "content": "Why?"}] if messages is None else messages
        return asyncio.run(run_chat(COMMENT, messages, runner)), runner

    def test_discussion_role_searches_but_has_no_verdict_output(self):
        self.assertTrue(discussion.tools)
        self.assertNotIn("verdict", discussion.output_type.model_fields)

    def test_unobserved_sources_are_removed(self):
        other = "https://example.net/found"
        output = dict(reply="Here is why.", recheck_suggested=True, sources=[
            dict(title="Observed", url=other), dict(title="Existing", url=URL),
            dict(title="Invented", url="https://invented.example/page")])
        reply, runner = self.ask(output, search(urls=(other,)))
        self.assertEqual([s["url"] for s in reply["sources"]], [other, URL])
        self.assertEqual([s["observed"] for s in reply["sources"]], [True, False])
        self.assertEqual(reply["removed_sources"], 1)
        self.assertTrue(reply["searched"] and reply["recheck_suggested"])
        payload = runner.inputs[0][1]
        self.assertEqual(payload["question"], "Why?")
        self.assertEqual(payload["comment"]["verdict"], "Supported")
        self.assertNotIn("Why?", json.dumps(payload["conversation"]))

    def test_invalid_conversations_are_rejected(self):
        output = dict(reply="x", recheck_suggested=False, sources=[])
        for messages in ([], [{"role": "assistant", "content": "x"}],
                         [{"role": "system", "content": "x"}], [{"role": "user", "content": " "}],
                         [{"role": "user", "content": "x" * 5000}],
                         [{"role": "user", "content": "see https://a.example/?api_key=secret123"}]):
            with self.subTest(messages=str(messages)[:40]), self.assertRaises(WorkflowError):
                self.ask(output, messages=messages)

    def test_extra_comment_fields_are_not_forwarded(self):
        runner = ChatRunner(dict(reply="x", recheck_suggested=False, sources=[]))
        asyncio.run(run_chat({**COMMENT, "secret": "do not send"}, [{"role": "user", "content": "Hi"}], runner))
        self.assertNotIn("do not send", json.dumps(runner.inputs[0][1]))


class LoopRecorder(DemoRunner):
    """Records which event loop each model call runs on."""

    def __init__(self, delay=0.0):
        super().__init__(delay)
        self.loops = set()

    async def __call__(self, agent, raw, max_turns):
        self.loops.add(id(asyncio.get_running_loop()))
        return await super().__call__(agent, raw, max_turns)


class ChatLoopRecorder(DemoChatRunner):
    def __init__(self, loops):
        self.loops = loops

    async def __call__(self, agent, raw, max_turns):
        self.loops.add(id(asyncio.get_running_loop()))
        return await super().__call__(agent, raw, max_turns)


class ServerTests(TestCase):
    def setUp(self):
        self.app = App(DemoRunner(), DemoChatRunner(), demo=True, port=0)
        self.server = LocalServer(("127.0.0.1", 0), handler_for(self.app))
        self.app.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.close()

    def wait(self, job_id):
        for _ in range(200):
            status, job = self.call("GET", f"/api/checks/{job_id}")
            if job["status"] != "running":
                return job
            time.sleep(0.05)
        self.fail("job did not finish")

    def call(self, method, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        base = {"Host": f"localhost:{self.app.port}"}
        if body is not None:
            base["Content-Type"] = "application/json"
            body = json.dumps(body)
        connection.request(method, path, body=body, headers={**base, **(headers or {})})
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        kind = response.getheader("Content-Type", "")
        return response.status, json.loads(raw) if kind.startswith("application/json") else raw

    def test_check_lifecycle_and_report(self):
        status, job = self.call("POST", "/api/checks", {"text": TEXT, "call_limit": 50, "mode": "legacy"})
        self.assertEqual(status, 202)
        job = self.wait(job["id"])
        self.assertEqual(job["status"], "done")
        self.assertEqual(len(job["result"]["comments"]), 2)
        status, report = self.call("GET", f"/api/checks/{job['id']}/report.md")
        self.assertEqual(status, 200)
        self.assertIn(b"# Script verification", report)

    def test_foreign_host_and_origin_are_refused(self):
        status, _ = self.call("GET", "/api/health", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.call("POST", "/api/checks", {"text": TEXT},
                              headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertFalse(self.app.jobs)

    def test_requests_are_validated(self):
        self.assertEqual(self.call("POST", "/api/checks", {"text": "  "})[0], 400)
        self.assertEqual(self.call("POST", "/api/checks", {"text": TEXT, "call_limit": 0})[0], 400)
        self.assertEqual(self.call("POST", "/api/checks", {"text": TEXT, "call_limit": True})[0], 400)
        self.assertEqual(self.call("GET", "/api/checks/" + "0" * 32)[0], 404)
        status, reply = self.call("POST", "/api/chat", {"comment": COMMENT,
                                                       "messages": [{"role": "user", "content": "Why?"}]})
        self.assertEqual(status, 200)
        self.assertIn("DEMO", reply["reply"])

    def test_import_docx_and_text(self):
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml",
                             '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                             "<w:body><w:p><w:r><w:t>First paragraph.</w:t></w:r></w:p>"
                             "<w:p><w:r><w:t>Second.</w:t></w:r></w:p></w:body></w:document>")
        encoded = base64.b64encode(buffer.getvalue()).decode()
        status, data = self.call("POST", "/api/import", {"name": "script.docx", "data": encoded})
        self.assertEqual((status, data["text"]), (200, "First paragraph.\n\nSecond.\n"))
        encoded = base64.b64encode("Plain ✓".encode()).decode()
        self.assertEqual(self.call("POST", "/api/import", {"name": "a.md", "data": encoded})[1]["text"], "Plain ✓")
        self.assertEqual(self.call("POST", "/api/import", {"name": "a.exe", "data": encoded})[0], 400)

    def test_jobs_and_chats_share_one_event_loop(self):
        # The SDK's shared HTTP client breaks if calls move between event loops.
        runner = LoopRecorder()
        self.app.runner, self.app.chat_runner = runner, ChatLoopRecorder(runner.loops)
        for _ in range(2):
            job = self.call("POST", "/api/checks", {"text": TEXT})[1]
            self.assertEqual(self.wait(job["id"])["status"], "done")
        self.call("POST", "/api/chat", {"comment": COMMENT, "messages": [{"role": "user", "content": "Why?"}]})
        self.assertEqual(runner.loops, {id(self.app.loop)})

    def test_cancel_stops_a_running_check(self):
        self.app.runner = DemoRunner(delay=0.5)
        job = self.call("POST", "/api/checks", {"text": TEXT})[1]
        status, view = self.call("POST", f"/api/checks/{job['id']}/cancel", {})
        self.assertEqual((status, view["status"]), (200, "cancelled"))
        time.sleep(0.6)
        self.assertEqual(self.wait(job["id"])["status"], "cancelled")

    def test_too_many_sentences_are_rejected_before_any_call(self):
        text = " ".join(f"Sentence number {i} is here." for i in range(MAX_UNITS + 1))
        status, data = self.call("POST", "/api/checks", {"text": text})
        self.assertEqual(status, 400)
        self.assertIn(str(MAX_UNITS), data["error"])
        self.assertFalse(self.app.jobs)

    def test_static_pages_refuse_framing_and_traversal(self):
        connection = HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        connection.request("GET", "/../../.env", headers={"Host": f"localhost:{self.app.port}"})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        self.assertNotIn(b"OPENAI", body)
        if response.status == 200:
            self.assertEqual(response.getheader("X-Frame-Options"), "DENY")

    def test_quick_mode_lifecycle_report_and_partials(self):
        self.app.runner = DemoRunner(delay=0.05)
        text = ("The canal opened in 1829 after many years.\n\nI think boats are fun.\n\n"
                "The river runs two thousand miles long.\n")
        self.assertEqual(self.call("POST", "/api/checks", {"text": text, "mode": "bogus"})[0], 400)
        status, job = self.call("POST", "/api/checks", {"text": text, "call_limit": 20, "mode": "quick"})
        self.assertEqual((status, job["mode"]), (202, "quick"))
        partials = []
        for _ in range(400):
            view = self.call("GET", f"/api/checks/{job['id']}")[1]
            if view["status"] != "running":
                break
            if view["partial"]:
                partials.append(view["partial"])
            if view["estimate"]:
                self.assertTrue(1 <= view["estimate"]["percent"] <= 99)
            time.sleep(0.02)
        self.assertEqual(view["status"], "done")
        result = view["result"]
        self.assertEqual(result["mode"], "quick")
        self.assertEqual(view["estimate"], {"percent": 100, "seconds_left": 0})
        self.assertEqual(len(result["comments"]), 2)
        for c in result["comments"]:
            self.assertEqual(text[c["start"]:c["end"]], c["wording"])
            self.assertFalse(c["preliminary"])
        self.assertTrue(any(s["text"] == "I think boats are fun." for s in result["skipped"]))
        self.assertTrue(all(p["live"] and not p["complete"] for p in partials))
        status, report = self.call("GET", f"/api/checks/{job['id']}/report.md")
        self.assertEqual(status, 200)
        self.assertIn(b"quick mode", report)

    def test_agentic_is_default_with_three_roles(self):
        self.app.runner = DemoRunner(delay=0.05)
        text = ("The canal opened in 1829 after many years.\n\nI think boats are fun.\n\n"
                "The river runs two thousand miles long.\n")
        status, job = self.call("POST", "/api/checks", {"text": text})
        self.assertEqual((status, job["mode"]), (202, "agentic"))
        for _ in range(400):
            view = self.call("GET", f"/api/checks/{job['id']}")[1]
            if view["status"] != "running":
                break
            time.sleep(0.02)
        self.assertEqual(view["status"], "done")
        result = view["result"]
        self.assertEqual((result["mode"], result["calls_used"]), ("agentic", 3))
        self.assertTrue(result["complete"])
        for c in result["comments"]:
            self.assertEqual(text[c["start"]:c["end"]], c["wording"])
            self.assertEqual(c["status"], "reviewed")
            self.assertIn("Critic:", c["review"]["assessment"])
        status, report = self.call("GET", f"/api/checks/{job['id']}/report.md")
        self.assertIn(b"three-agent check", report)
        self.assertEqual(self.call("POST", "/api/checks", {"text": text, "call_limit": 500})[0], 400)

    def test_text_import_normalizes_line_endings(self):
        encoded = base64.b64encode(b"One.\r\nTwo.\rThree.").decode()
        data = self.call("POST", "/api/import", {"name": "a.txt", "data": encoded})[1]
        self.assertEqual(data["text"], "One.\nTwo.\nThree.")

    def test_running_check_streams_partial_results(self):
        self.app.runner = DemoRunner(delay=0.1)
        text = "\n".join(f"Fact number {i} is stated here plainly." for i in range(9))
        job = self.call("POST", "/api/checks", {"text": text, "mode": "legacy"})[1]
        seen = []
        for _ in range(400):
            view = self.call("GET", f"/api/checks/{job['id']}")[1]
            if view["status"] != "running":
                break
            if view["partial"]:
                self.assertTrue(view["partial"]["live"])
                self.assertFalse(view["partial"]["complete"])
                self.assertTrue(all(c["preliminary"] for c in view["partial"]["comments"]))
                seen.append(tuple(c["status"] for c in view["partial"]["comments"]))
            time.sleep(0.02)
        self.assertEqual(view["status"], "done")
        self.assertIsNone(view["partial"])
        self.assertFalse(any(c["preliminary"] for c in view["result"]["comments"]))
        self.assertTrue(any("pending" in s for s in seen))
        self.assertTrue(any("reviewed" in s and "pending" in s for s in seen))
