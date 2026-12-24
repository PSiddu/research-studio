"""Local HTTP server for the web editor. Standard library only.

Run: .venv/bin/python -m webapp.server [--port 8765] [--demo]

The server binds to 127.0.0.1, rejects foreign Host and Origin headers (so
other websites cannot spend API credit through it) and serves web/dist.
"""

import argparse
import asyncio
import base64
import binascii
from io import BytesIO
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
import time
import uuid
from xml.etree import ElementTree
import zipfile

from agents import Runner

from library import MAX_DOCUMENTS, Library, openai_embed, read_document
from main import docx_text
from reporting import render_script
from scripts import MAX_AGENT_CALLS, MAX_CHARACTERS, MAX_UNITS, index_units, receipt, run_script
from validation import WorkflowError
from webapp.chat import run_chat
from webapp.serialize import quick_json, script_json
import agentic
import quick

DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
MAX_BODY = 30_000_000
MAX_RUNNING = 3
MAX_JOBS = 50
STAGES = {"Claim Extractor": "Finding claims", "Extraction Reviewer": "Double-checking claim wording",
          "Fact Checker": "Researching claims", "Fact Checker selection": "Weighing evidence",
          "Critic": "Independent review", "Critic selection": "Independent review"}
# agentic: the three roles on the strong model (default). quick: one check call plus a
# batched second check. legacy: the original sentence-level pipeline (API only).
MODES = ("agentic", "quick", "legacy")
RUNNERS = {"agentic": agentic, "quick": quick}


@dataclass
class Job:
    id: str
    text: str
    call_limit: int
    mode: str = "quick"
    status: str = "running"
    used: int = 0
    stage: str = "Starting"
    result: dict | None = None
    error: str | None = None
    script: object = None
    created: float = field(default_factory=time.time)
    future: object = None
    live: object = None
    library: object = None
    partial: dict | None = None

    def snapshot(self):
        """Runs on the event loop thread between agent calls, never concurrently with
        a mutation of the run. The HTTP threads only read the finished dict."""
        if self.live is None:
            return
        try:
            serialize = script_json if self.mode == "legacy" else quick_json
            self.partial = serialize(self.live, self.text, live=True)
        except Exception:  # A display snapshot must never break the check itself.
            pass

    def estimate(self):
        """Percent done and seconds left; None when no estimate is possible."""
        try:
            if self.status != "running":
                return {"percent": 100, "seconds_left": 0} if self.status == "done" else None
            if self.mode in RUNNERS:
                if self.live is None:
                    return {"percent": 1, "seconds_left": None}
                percent, left = RUNNERS[self.mode].time_estimate(self.live)
                return {"percent": percent, "seconds_left": left}
            # Thorough: claims finished so far, projected at the observed rate.
            partial = self.partial or {}
            comments = partial.get("comments") or []
            elapsed = time.time() - self.created
            if not comments:
                return {"percent": 2, "seconds_left": None}
            done = sum(1 for c in comments if c["status"] != "pending")
            if not done:
                return {"percent": 5, "seconds_left": None}
            percent = max(5, min(99, round(5 + 95 * done / len(comments))))
            left = round(elapsed / done * (len(comments) - done))
            return {"percent": percent, "seconds_left": left}
        except Exception:  # An estimate must never break status polling.
            return None

    def view(self):
        return {"estimate": self.estimate(),"id": self.id, "mode": self.mode, "status": self.status, "error": self.error, "result": self.result,
                "partial": self.partial if self.status == "running" else None,
                "progress": {"used": self.used, "limit": self.call_limit, "stage": self.stage}}


class App:
    def __init__(self, runner=Runner.run, chat_runner=Runner.run, demo=False, port=8765):
        self.runner, self.chat_runner, self.demo, self.port = runner, chat_runner, demo, port
        self.jobs: dict[str, Job] = {}
        # Reference documents stay in this process's memory only, in attach order.
        self.documents: dict[str, object] = {}
        self.lock = threading.Lock()
        # One event loop for the whole process. The Agents SDK shares one HTTP
        # client whose pooled connections are bound to the loop that opened
        # them, so a fresh loop per job or chat breaks every later request.
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True, name="agents-loop")
        self.thread.start()

    def submit(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def chat(self, comment, messages):
        future = self.submit(run_chat(comment, messages, self.chat_runner))
        try:
            return future.result(timeout=180)
        except TimeoutError:
            future.cancel()
            raise

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)
        if not self.loop.is_running():
            self.loop.close()

    @property
    def origins(self):
        return {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1")
                for port in (self.port, 5173)}

    def health(self):
        return {"demo": self.demo, "api_key": self.demo or bool(os.getenv("OPENAI_API_KEY")),
                "model": os.getenv("OPENAI_MODEL") or "default",
                "max_calls": MAX_AGENT_CALLS, "max_characters": MAX_CHARACTERS,
                "strong_model": quick.STRONG_MODEL, "modes": list(MODES),
                "quick_default_calls": quick.DEFAULT_CALL_LIMIT,
                "agentic_default_calls": agentic.DEFAULT_CALL_LIMIT,
                "mode_limits": {"agentic": agentic.MAX_CALL_LIMIT, "quick": quick.MAX_CALL_LIMIT,
                                "legacy": MAX_AGENT_CALLS}}

    def document_list(self):
        with self.lock:
            return [{"id": key, "name": d.name, "passages": len(d.passages), "note": d.note}
                    for key, d in self.documents.items()]

    def attach(self, data):
        name, raw = file_bytes(data)
        document = read_document(name, raw)
        with self.lock:
            # Attaching a file again replaces the earlier version.
            kept = {key: d for key, d in self.documents.items() if d.name != document.name}
            if len(kept) >= MAX_DOCUMENTS:
                raise WorkflowError(f"Attach at most {MAX_DOCUMENTS} documents.")
            Library([*kept.values(), document], None)  # Enforces the total size limit.
            self.documents = {**kept, uuid.uuid4().hex: document}

    def detach(self, key):
        with self.lock:
            self.documents.pop(key, None)

    def start(self, text, call_limit, mode="agentic", careful=False):
        with self.lock:
            running = sum(job.status == "running" for job in self.jobs.values())
            if running >= MAX_RUNNING:
                raise WorkflowError("Too many checks are running. Wait for one to finish.")
            for old in sorted(self.jobs.values(), key=lambda j: j.created)[:max(0, len(self.jobs) - MAX_JOBS + 1)]:
                if old.status != "running":
                    del self.jobs[old.id]
            job = Job(uuid.uuid4().hex, text, call_limit, mode)
            job.careful = bool(careful) and mode == "agentic"
            if mode == "agentic" and self.documents:
                job.library = Library(list(self.documents.values()),
                                      None if self.demo else openai_embed, quick.log_problem)
            self.jobs[job.id] = job
            job.future = self.submit(self.execute(job))
        return job

    async def execute(self, job):
        def progress(used, limit, stage):
            job.used, job.stage = used, STAGES.get(stage, stage)
            job.snapshot()

        def started(script):
            job.live = script
            job.snapshot()
        try:
            if job.mode == "quick":
                script = await quick.run_quick(job.text, self.runner, call_limit=job.call_limit,
                                               progress=progress, on_update=started)
                job.result = quick_json(script, job.text)
            elif job.mode == "agentic":
                script = await agentic.run_agentic(job.text, self.runner, call_limit=job.call_limit,
                                                   progress=progress, on_update=started,
                                                   careful=job.careful, library=job.library)
                job.result = quick_json(script, job.text)
            else:
                script = await run_script(job.text, self.runner, call_limit=job.call_limit,
                                          progress=progress, on_script=started)
                job.result = script_json(script, job.text)
            job.script = script
            job.used = script.calls_used
            job.status = "done"
        except asyncio.CancelledError:
            job.status, job.error = "cancelled", "Check cancelled."
        except WorkflowError as exc:
            job.status, job.error = "failed", str(exc)
        except Exception as exc:  # The message may contain model text; report the type only.
            job.status, job.error = "failed", f"Unexpected error ({type(exc).__name__})."

    def cancel(self, job):
        if job.status == "running" and job.future is not None and job.future.cancel():
            # A future cancelled before its task starts never runs execute().
            job.status, job.error = "cancelled", "Check cancelled."


def check_text(text):
    if not isinstance(text, str) or not text.strip():
        raise WorkflowError("Paste or type some text to check.")
    if len(text) > MAX_CHARACTERS:
        raise WorkflowError(f"Text exceeds {MAX_CHARACTERS:,} characters. Split it into parts.")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise WorkflowError("The text contains a broken character. Retype or re-paste it.") from None
    units = len(index_units(text))
    if units > MAX_UNITS:
        raise WorkflowError(f"The text has {units} sentences; the limit is {MAX_UNITS} per check. "
                            "Check it in parts.")
    return text


def parse_limit(value):
    if value is None:
        return MAX_AGENT_CALLS
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_AGENT_CALLS:
        raise WorkflowError(f"Choose a call limit between 1 and {MAX_AGENT_CALLS}.")
    return value


def file_bytes(data):
    name, encoded = data.get("name"), data.get("data")
    if not isinstance(name, str) or not isinstance(encoded, str):
        raise WorkflowError("Choose a file to open.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise WorkflowError("Could not read the file.") from None
    return name, raw


def import_file(data):
    name, raw = file_bytes(data)
    suffix = Path(name).suffix.lower()
    if suffix == ".docx":
        try:
            return docx_text(BytesIO(raw))
        except WorkflowError:
            raise
        except Exception:  # Corrupt, encrypted or unusual archives.
            raise WorkflowError("Could not read the Word document. Save it as .docx, .txt or .md.") from None
    if suffix in (".txt", ".md", ".markdown"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            raise WorkflowError("The file is not UTF-8 text.") from None
        return text.replace("\r\n", "\n").replace("\r", "\n")
    raise WorkflowError("Open a .docx, .txt or .md file.")


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ResearchStudio"

        def log_message(self, format, *args):  # Keep script text and paths out of logs.
            pass

        def send_json(self, status, data):
            body = json.dumps(data).encode()  # ASCII escapes survive any stray surrogate.
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            host = self.headers.get("Host", "")
            if host not in {o.split("//", 1)[1] for o in app.origins}:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": "Unexpected host."})
                return False
            origin = self.headers.get("Origin")
            if self.command == "POST" and origin is not None and origin not in app.origins:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": "Unexpected origin."})
                return False
            return True

        def body(self):
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                raise WorkflowError("Send JSON.")
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                raise WorkflowError("Request is empty or too large.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise WorkflowError("Send a JSON object.")
            return data

        def job(self, key):
            job = app.jobs.get(key)
            if job is None:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown check. The server may have restarted."})
            return job

        def do_GET(self):
            if not self.allowed():
                return
            path = self.path.split("?", 1)[0]
            if path == "/api/health":
                return self.send_json(HTTPStatus.OK, app.health())
            if path == "/api/documents":
                return self.send_json(HTTPStatus.OK, {"documents": app.document_list()})
            match = re.fullmatch(r"/api/checks/([0-9a-f]{32})(/report\.md)?", path)
            if match:
                job = self.job(match[1])
                if job is None:
                    return
                if not match[2]:
                    return self.send_json(HTTPStatus.OK, job.view())
                if job.script is None:
                    return self.send_json(HTTPStatus.CONFLICT, {"error": "No finished report."})
                try:
                    render = {"quick": quick.render_quick, "agentic": agentic.render_agentic}.get(
                        job.mode, render_script)
                    report = render(job.script, receipt(job.text)).encode()
                except WorkflowError as exc:
                    return self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="fact-check-report.md"')
                self.send_header("Content-Length", str(len(report)))
                self.end_headers()
                self.wfile.write(report)
                return
            if path.startswith("/api/"):
                return self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            self.static(path)

        def static(self, path):
            root = DIST.resolve()
            target = (root / path.lstrip("/")).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                target = root / "index.html"
            if not target.is_file():
                body = b"Frontend not built. Run: cd web && npm install && npm run build"
                self.send_response(HTTPStatus.NOT_FOUND)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            # The app can start paid checks, so other sites may not frame it.
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if not self.allowed():
                return
            path = self.path.split("?", 1)[0]
            try:
                data = self.body()
                if path == "/api/checks":
                    text = check_text(data.get("text"))
                    mode = data.get("mode", "agentic")
                    if mode not in MODES:
                        raise WorkflowError("Unknown check mode.")
                    limit = data.get("call_limit")
                    if mode in RUNNERS:
                        runner = RUNNERS[mode]
                        limit = runner.DEFAULT_CALL_LIMIT if limit is None else limit
                        if isinstance(limit, int) and limit > runner.MAX_CALL_LIMIT:
                            raise WorkflowError(f"This mode allows at most {runner.MAX_CALL_LIMIT} calls.")
                    careful = data.get("careful", False)
                    if not isinstance(careful, bool):
                        raise WorkflowError("careful must be true or false.")
                    job = app.start(text, parse_limit(limit), mode, careful)
                    return self.send_json(HTTPStatus.ACCEPTED, job.view())
                match = re.fullmatch(r"/api/checks/([0-9a-f]{32})/cancel", path)
                if match:
                    job = self.job(match[1])
                    if job is not None:
                        app.cancel(job)
                        self.send_json(HTTPStatus.OK, job.view())
                    return
                if path == "/api/documents":
                    app.attach(data)
                    return self.send_json(HTTPStatus.OK, {"documents": app.document_list()})
                match = re.fullmatch(r"/api/documents/([0-9a-f]{32})/remove", path)
                if match:
                    app.detach(match[1])
                    return self.send_json(HTTPStatus.OK, {"documents": app.document_list()})
                if path == "/api/import":
                    return self.send_json(HTTPStatus.OK, {"text": import_file(data)})
                if path == "/api/chat":
                    return self.send_json(HTTPStatus.OK, app.chat(data.get("comment"), data.get("messages")))
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            except (WorkflowError, ValueError) as exc:
                message = str(exc) if isinstance(exc, WorkflowError) else "Invalid request."
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": message})
            except TimeoutError:
                self.send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "The assistant took too long. Try again."})
            except Exception as exc:  # Never echo model or input text.
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR,
                               {"error": f"Unexpected server error ({type(exc).__name__})."})

    return Handler


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer.server_bind calls socket.getfqdn, which can stall on macOS
        # name resolution. The server only listens on 127.0.0.1.
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Research Studio web editor (local only).")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true",
                        help="Fabricated results, no model calls. For trying the interface.")
    args = parser.parse_args(argv)
    if args.demo:
        from webapp.demo import DemoChatRunner, DemoRunner
        app = App(DemoRunner(delay=0.15), DemoChatRunner(), demo=True, port=args.port)
    else:
        app = App(port=args.port)
    server = LocalServer(("127.0.0.1", args.port), handler_for(app))
    mode = " (DEMO: fabricated results, no API calls)" if args.demo else ""
    print(f"Research Studio editor at http://localhost:{args.port}{mode}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.close()


if __name__ == "__main__":
    main()
