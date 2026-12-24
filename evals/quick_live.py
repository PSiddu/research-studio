"""One guarded live quick-mode run, charged to a baseline ledger.

Every request is checked against the authorized shape and its worst-case cost
is reserved (request-N.cost) before dispatch. After the response, the
usage-based cost is written to request-N.actual and replaces the reservation in
the running total. A request that does not fit the remaining grant waits for
in-flight requests to settle; if none are in flight it is refused.

    .venv/bin/python -m evals.quick_live <LEDGER> --file F --sha256 H --tag icw-quick-1

The script is the only input. Expected answers are never read here.
"""

import argparse
import asyncio
from dataclasses import asdict, replace
from hashlib import sha256
import json
import math
from pathlib import Path
import time

from dotenv import load_dotenv
import httpx2 as httpx

from evals.baseline import ROOT, URL, locked
from evals.cost import estimate, reservation_microdollars

MODEL = "gpt-6.2-sol"
EFFORT = "medium"
OUTPUT_LIMITS = {20000, 16000, 12000, 10000, 8000, 6000}  # normal caps, plus two for small live tests
MAX_REQUEST_BYTES = 60_000
EMBED_URL = "https://api.openai.com/v1/embeddings"
MARGIN = 50_000  # microdollars: one extra search fee plus context beyond the bound.


def charged(directory):
    """Settled cost where known, otherwise the pre-dispatch reservation."""
    total = 0
    for cost in directory.glob("request-*.cost"):
        actual = cost.with_suffix(".actual")
        total += int((actual if actual.exists() else cost).read_text())
    return total


def approve_embedding(request):
    """Reservation for one document-search request. A token is at least one byte."""
    from library import EMBED_DIMENSIONS, EMBED_MODEL, EMBED_PRICE
    body = json.loads(request.content)
    if (request.method != "POST" or len(request.content) > MAX_REQUEST_BYTES
            or body.get("model") != EMBED_MODEL or body.get("dimensions") != EMBED_DIMENSIONS):
        raise ValueError("Request outside the authorized quick run")
    return max(1, math.ceil(len(request.content) * EMBED_PRICE))


def approve(request):
    if str(request.url) == EMBED_URL:
        return approve_embedding(request)
    if request.method != "POST" or str(request.url) != URL or len(request.content) > MAX_REQUEST_BYTES:
        raise ValueError("Request outside the authorized quick run")
    body = json.loads(request.content)
    tools = body.get("tools") or []
    if (body.get("model") != MODEL or body.get("reasoning", {}).get("effort") not in (EFFORT, "low")
            or body.get("max_output_tokens") not in OUTPUT_LIMITS
            or body.get("store") is not False or body.get("service_tier") != "default"
            or body.get("stream")):
        raise ValueError("Request outside the authorized quick run")
    if tools:  # A research call: exactly one web search tool, one tool call.
        if body.get("max_tool_calls") != 1 or len(tools) != 1 or tools[0].get("type") != "web_search":
            raise ValueError("Request outside the authorized quick run")
        searches = 1
    else:      # The Claim Extractor: no tools at all.
        if "max_tool_calls" in body or body.get("include"):
            raise ValueError("Request outside the authorized quick run")
        searches = 0
    return reservation_microdollars(MODEL, len(request.content), body["max_output_tokens"], searches) + MARGIN


class Guard:
    def __init__(self, directory, limit):
        self.directory, self.limit = directory, limit
        self.changed = asyncio.Condition()
        self.inflight = 0
        self.settled = []

    async def on_request(self, request):
        charge = approve(request)
        async with self.changed:
            while charged(self.directory) + charge > self.limit:
                if not self.inflight:
                    raise ValueError("Quick run dollar budget exhausted")
                await self.changed.wait()
            index = len(tuple(self.directory.glob("request-*.cost")))
            with (self.directory / f"request-{index}.cost").open("x") as stream:
                stream.write(str(charge))
            self.inflight += 1
        request.extensions["ledger_index"] = index

    async def on_response(self, response):
        index = response.request.extensions.get("ledger_index")
        if index is None:
            return
        try:
            await response.aread()
            if response.status_code == 200:
                data = response.json()
                usage = data["usage"]
                if str(response.request.url) == EMBED_URL:
                    from library import EMBED_PRICE
                    micro = max(1, math.ceil(usage["total_tokens"] * EMBED_PRICE))
                    (self.directory / f"request-{index}.actual").write_text(str(micro))
                    self.settled.append({"request": index, "usd": micro / 1e6,
                                         "embedding_tokens": usage["total_tokens"]})
                    return
                searches = sum(1 for item in data.get("output", ()) if item.get("type") == "web_search_call")
                cost = estimate(MODEL, input_tokens=usage["input_tokens"],
                                output_tokens=usage["output_tokens"], searches=searches,
                                cached_input_tokens=usage["input_tokens_details"]["cached_tokens"])
                micro = max(1, round(cost * 1_000_000))
                (self.directory / f"request-{index}.actual").write_text(str(micro))
                self.settled.append({"request": index, "usd": round(cost, 6), "searches": searches,
                                     "input": usage["input_tokens"], "output": usage["output_tokens"]})
            else:  # Error responses keep their full reservation (conservative).
                self.settled.append({"request": index, "status": response.status_code})
        finally:
            async with self.changed:
                self.inflight -= 1
                self.changed.notify_all()


async def guarded_quick(directory, limit, text, *, transport=None, concurrency=4, call_limit=12,
                        progress=None, mode="quick", careful=False, documents=(), found=None,
                        output_cap=None):
    from agents import OpenAIProvider, RunConfig, Runner
    from openai import AsyncOpenAI
    import quick

    guard = Guard(directory, limit)
    http = httpx.AsyncClient(event_hooks={"request": [guard.on_request], "response": [guard.on_response]},
                             follow_redirects=False, trust_env=False, transport=transport, timeout=600)
    async with http, AsyncOpenAI(base_url="https://api.openai.com/v1", http_client=http,
                                 max_retries=0) as client:
        config = RunConfig(model_provider=OpenAIProvider(openai_client=client, use_responses=True,
                                                         use_responses_websocket=False),
                           tracing_disabled=True)

        async def run_agent(agent, raw, max_turns):
            extra = {"service_tier": "default"}
            if agent.tools:
                extra["max_tool_calls"] = 1
            settings = replace(agent.model_settings, store=False, extra_body=extra)
            if output_cap:
                settings = replace(settings, max_tokens=min(output_cap, settings.max_tokens))
            bounded = agent.clone(model_settings=settings)
            return await Runner.run(bounded, raw, max_turns=max_turns, run_config=config)

        if mode == "agentic":
            import agentic
            library = None
            if documents:
                from library import Library, embed_with
                library = Library(documents, lambda texts: embed_with(client, texts), quick.log_problem)
                search = library.search

                async def recorded(queries, **options):  # Keeps what was retrieved, for scoring.
                    answer = await search(queries, **options)
                    if found is not None:
                        found.extend({"claim": q, "passages": [[p.locator, p.text] for p in rows]}
                                     for q, rows in zip(queries, answer))
                    return answer
                library.search = recorded
            run = await agentic.run_agentic(text, run_agent, concurrency=concurrency,
                                            call_limit=call_limit, progress=progress,
                                            careful=careful, library=library)
        else:
            run = await quick.run_quick(text, run_agent, concurrency=concurrency,
                                        call_limit=call_limit, progress=progress)
    return run, guard


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("ledger")
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--mode", choices=("quick", "agentic"), default="quick")
    parser.add_argument("--doc", type=Path, help="Reference document, pinned as doc_sha256 in the grant")
    parser.add_argument("--output-cap", type=int, choices=(8000, 6000),
                        help="Lower output limit, so a small test fits a small budget")
    parser.add_argument("--careful", action="store_true")
    parser.add_argument("--call-limit", type=int, default=12)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args(argv)
    load_dotenv()
    import quick
    from scripts import receipt

    directory = ROOT / args.ledger
    grant = json.loads((directory / "baseline-grant.json").read_text())
    authorized = grant.get("quick_live", {})
    if authorized.get("single_use_tag") != args.tag or authorized.get("mode", "quick") != args.mode:
        raise SystemExit("Tag is not authorized for this ledger")
    if quick.STRONG_MODEL != MODEL or quick.STRONG_EFFORT != EFFORT:
        raise SystemExit("Strong model settings differ from the authorization")
    raw = args.file.read_bytes()
    if sha256(raw).hexdigest() != args.sha256:
        raise SystemExit("Script differs from its pinned SHA-256")
    text = raw.decode("utf-8")
    documents, found = [], []
    if args.doc or authorized.get("doc_sha256"):
        from library import read_document
        content = args.doc.read_bytes() if args.doc else b""
        if args.mode != "agentic" or sha256(content).hexdigest() != authorized.get("doc_sha256"):
            raise SystemExit("Document differs from its pinned SHA-256")
        documents = [read_document(args.doc.name, content)]
    out = directory / f"quick-{args.tag}"
    with locked(directory):
        out.mkdir()  # Fails if the tag already ran.
        before = charged(directory)
        started = time.monotonic()

        def progress(used, limit, stage):
            print(f"[{time.monotonic() - started:6.1f}s] calls {used}/{limit} · {stage} · "
                  f"charged ${charged(directory) / 1e6:.4f}", flush=True)
        error, run, guard = None, None, None
        try:
            run, guard = asyncio.run(guarded_quick(
                directory, grant["total_microdollars"], text, progress=progress, mode=args.mode,
                call_limit=args.call_limit, concurrency=args.concurrency, careful=args.careful,
                documents=documents, found=found, output_cap=args.output_cap))
        except Exception as exc:  # Type only; messages can echo request text.
            error = type(exc).__name__
        seconds = round(time.monotonic() - started, 1)
        record = {"tag": args.tag, "input_sha256": args.sha256, "seconds": seconds, "error": error,
                  "output_cap": args.output_cap, "charged_microdollars": charged(directory) - before}
        if run is not None:
            record.update(complete=run.complete, calls_used=run.calls_used, parts=len(run.parts),
                          failed_parts=run.failed_parts, settled=guard.settled,
                          cost_usd=run.cost_usd, problems=run.problems, retrieved=found,
                          documents=getattr(run, "documents", None),
                          findings=[asdict(f) for f in run.findings])
            label = ("quick mode" if args.mode != "agentic"
                     else "three-agent check, careful" if args.careful else "three-agent check")
            (out / "report.md").write_text(quick.render_quick(run, receipt(text), mode=label))
        (out / "run.json").write_text(json.dumps(record, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in record.items() if k not in ("findings", "settled", "retrieved")}, indent=1))


if __name__ == "__main__":
    main()
