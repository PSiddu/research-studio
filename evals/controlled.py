"""Apply the transport and dollar limits of an approved comparison arm."""

from contextlib import asynccontextmanager, contextmanager
import asyncio
from dataclasses import replace
import fcntl
from hashlib import sha256
import json
import os
import re

from agents import OpenAIProvider, RunConfig, Runner
import httpx2
from openai import AsyncOpenAI

from evals import benchmark
from evals.cost import reservation_microdollars
from evals.datasets import load_cases
import orchestrator
from reporting import render_script
from scripts import receipt, run_script
from validation import URL_SECRET, WorkflowError, validate_input

RESPONSES_URL = "https://api.openai.com/v1/responses"
EFFORT = {"gpt-4.1-mini": None, "gpt-6.2-sol": "medium"}
MAX_REQUEST_BYTES = 36000
MAX_OUTPUT_TOKENS = 2000
REQUEST_FIELDS = frozenset({
    "include", "input", "instructions", "max_output_tokens", "max_tool_calls", "model",
    "parallel_tool_calls", "prompt_cache_key", "prompt_cache_options", "reasoning",
    "service_tier", "store", "text", "tool_choice", "tools",
})


def plain_input(items):
    """Accept the SDK's text message form, with no server-side input references."""
    if not isinstance(items, list) or not items:
        return False
    for item in items:
        if (not isinstance(item, dict) or set(item) - {"role", "content", "type"}
                or item.get("type", "message") != "message"
                or item.get("role") not in ("user", "assistant", "developer", "system")):
            return False
        content = item.get("content")
        if isinstance(content, str):
            continue
        if not isinstance(content, list) or any(
                not isinstance(part, dict) or set(part) != {"type", "text"}
                or part["type"] != "input_text" or not isinstance(part["text"], str)
                for part in content):
            return False
    return True


def approve_request(request, model):
    """Return the cost reservation before dispatch, or reject the complete request."""
    denied = "Request outside authorized limits"
    if (request.method != "POST" or str(request.url) != RESPONSES_URL
            or len(request.content) > MAX_REQUEST_BYTES):
        raise ValueError(denied)
    try:
        body = json.loads(request.content)
    except (ValueError, RecursionError):
        raise ValueError(denied) from None
    if not isinstance(body, dict) or set(body) - REQUEST_FIELDS:
        raise ValueError(denied)

    effort = EFFORT[model]
    reasoning = {"effort": effort} if effort else None
    cache = {"mode": "explicit"} if effort else None
    output = body.get("max_output_tokens")
    if (body.get("model") != model or body.get("reasoning") != reasoning
            or body.get("prompt_cache_options") != cache or body.get("service_tier") != "default"
            or body.get("store") is not False or type(output) is not int
            or not 1 <= output <= MAX_OUTPUT_TOKENS
            or not isinstance(body.get("instructions", ""), str)
            or not plain_input(body.get("input"))):
        raise ValueError(denied)
    tools = body.get("tools", [])
    if not isinstance(tools, list) or len(tools) > 1:
        raise ValueError(denied)
    if tools:
        tool = tools[0]
        if (not isinstance(tool, dict)
                or set(tool) - {"type", "filters", "user_location", "search_context_size"}
                or tool.get("type") != "web_search"
                or tool.get("filters") is not None or tool.get("user_location") is not None
                or tool.get("search_context_size", "medium") != "medium"
                or type(body.get("max_tool_calls")) is not int
                or body["max_tool_calls"] != 1):
            raise ValueError(denied)
    elif "max_tool_calls" in body:
        raise ValueError(denied)
    return reservation_microdollars(model, len(request.content), output, len(tools))


def reserved_cost(directory):
    return sum(int(path.read_text()) for path in directory.glob("request-*.cost"))


@contextmanager
def live_lock(directory):
    # Keep the lock file's inode stable for every process using this ledger.
    with (directory / "live.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another guarded evaluation owns this ledger") from None
        yield


def holdout_digests(names):
    available = {case.name: case.digest for case in load_cases("holdout")}
    if not names or len(set(names)) != len(names) or any(name not in available for name in names):
        raise ValueError("Specify distinct existing holdout cases")
    return {name: available[name] for name in names}


def standing_ceiling(directory, plan):
    base = plan["total_microdollars"]
    if type(base) is not int or not 0 < base <= 100_000_000:
        raise ValueError("Invalid standing dollar ceiling")
    path = directory / "standing-increase.json"
    if not path.exists():
        return base
    amendment = json.loads(path.read_text())
    ceiling = amendment["total_microdollars"]
    if (amendment["previous_total_microdollars"] != base
            or type(ceiling) is not int or not base < ceiling <= 100_000_000):
        raise ValueError("Invalid standing dollar increase")
    return ceiling


def reserve_standing(directory, grant_path, case, split, calls, tag, allowance, model, *, trial_digest=None):
    plan = json.loads(grant_path.read_text())
    ceiling = standing_ceiling(directory, plan)
    if (split not in {"dev", "holdout"} or model != "gpt-4.1-mini"
            or not 1 <= calls <= plan["max_calls"] or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", tag)
            or not 0 < allowance <= ceiling):
        raise ValueError("Requested diagnostic run differs from the standing grant")
    if trial_digest is not None:
        if split != "dev" or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", case):
            raise ValueError("Invalid public trial name or split")
        fixtures = {case: trial_digest}
        ticket_name = f"diagnostic-{tag}.json"
    elif split == "holdout":
        grant = directory / "standing-holdout.json"
        if not grant.is_file():
            raise ValueError("Holdout verification requires an append-only fixture grant")
        fixtures = json.loads(grant.read_text())["fixtures"]
        if case not in fixtures or fixtures != holdout_digests(tuple(fixtures)):
            raise ValueError("Requested holdout differs from the frozen grant")
        # A fixture is unseen only before its first dispatch. Changing a tag
        # cannot claim another reservation for that same fixture.
        ticket_name = f"holdout-{case}.json"
    else:
        fixtures = plan["fixtures"]
        if case not in fixtures:
            raise ValueError("Requested development case differs from the standing grant")
        ticket_name = f"diagnostic-{tag}.json"
    arm = directory / f"live-{model}"
    earlier = reserved_cost(arm)
    spent = sum(reserved_cost(p) for p in directory.glob("live-*") if p.is_dir())
    if allowance > ceiling - spent:
        raise ValueError("Diagnostic run exceeds the remaining cumulative dollar budget")
    arm.mkdir(exist_ok=True)
    with (arm / ticket_name).open("x") as ticket:
        json.dump(dict(case=case, fixture_sha256=fixtures[case], split=split, tag=tag, model=model, calls=calls,
                       run_microdollars=allowance, prior_reserved_microdollars=spent), ticket)
    return arm, earlier + allowance


def request_guard(directory, model, limit):
    async def guard(request):
        charge = approve_request(request, model)
        costs = tuple(directory.glob("request-*.cost"))
        if sum(int(path.read_text()) for path in costs) + charge > limit:
            raise ValueError("Arm dollar budget exhausted")
        # Exclusive numbering makes a racing writer fail before dispatch.
        with (directory / f"request-{len(costs)}.cost").open("x") as stream:
            stream.write(str(charge))
    return guard


@asynccontextmanager
async def guarded_runner(directory, model, limit, *, transport=None):
    http = httpx2.AsyncClient(
        event_hooks={"request": [request_guard(directory, model, limit)]},
        follow_redirects=False, trust_env=False, transport=transport,
    )
    async with http, AsyncOpenAI(
            base_url="https://api.openai.com/v1", http_client=http, max_retries=0) as client:
        config = RunConfig(
            model_provider=OpenAIProvider(openai_client=client, use_responses=True,
                                         use_responses_websocket=False),
            tracing_disabled=True,
        )

        async def run_agent(agent, raw, max_turns):
            extra = {"service_tier": "default"}
            if agent.tools:
                extra["max_tool_calls"] = 1
            if EFFORT[model]:
                extra["prompt_cache_options"] = {"mode": "explicit"}
            bounded = agent.clone(model_settings=replace(
                agent.model_settings, max_tokens=MAX_OUTPUT_TOKENS, store=False, extra_body=extra,
            ))
            return await Runner.run(bounded, raw, max_turns=max_turns, run_config=config)

        yield run_agent


def reserve_fresh_run(arm, path, digest, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Failed result differs from the approved artifact")
    report = json.loads(raw)
    config = report["configuration"]
    row, = report["cases"]
    attempts = row["attempts"]
    if (any(config.get(k) != v for k, v in expected.items() if k != "case")
            or row["name"] != expected["case"] or report["passed"] is not False
            or report["usage"]["status"] != "unknown" or not 1 <= len(attempts) <= 2
            or len(list(arm.glob("request-*.cost"))) != len(attempts)
            or any(a["stage"] != "Claim Extractor" or a["searches"]
                   or set(a["errors"].values()) != {"workflow"} for a in attempts)):
        raise ValueError("Approved artifact must show an extraction-only failure with no returned usage")
    with (arm / "fresh-run.json").open("x") as ticket:
        json.dump({**expected, "prior_result": path.name, "prior_sha256": digest,
                   "prior_reserved_microdollars": reserved_cost(arm)}, ticket)


def reserve_comparison(directory, plan_path, case, split, calls, model, fresh_after, digest):
    plan = json.loads(plan_path.read_text())
    if (plan["case"] != case or plan["split"] != split or plan["calls"] != calls):
        raise ValueError("Requested case or calls differ from the approved comparison")
    if not {"gpt-4.1-mini", "gpt-6.2-sol"} == set(plan["budgets"]):
        raise ValueError("Invalid comparison arm budgets")
    limit = plan["budgets"][model]
    if type(limit) is not int or not 0 < limit <= 100_000_000:
        raise ValueError("Invalid arm dollar limit")
    # A failed run or crash consumes the arm. mkdir is exclusive across processes.
    arm = directory / f"live-{model}"
    if fresh_after is None:
        arm.mkdir()
    else:
        expected = dict(case=case, split=split, mode="live", protocol="guarded-search-select",
                        model=model, selection_model=model, call_limit=calls)
        reserve_fresh_run(arm, fresh_after, digest, expected)
    return arm, limit


def load_trial(path, digest):
    if not path.is_file() or path.suffix.lower() != ".md":
        raise ValueError("A public trial must be a short Markdown file")
    with path.open("rb") as stream:
        raw = stream.read(12001)
    if len(raw) > 12000 or sha256(raw).hexdigest() != digest:
        raise ValueError("Public trial is too large or differs from its pinned SHA-256")
    text = raw.decode("utf-8")
    if not text.strip() or URL_SECRET.search(text):
        raise ValueError("Public trial is empty or contains a credential-like value")
    try:
        validate_input(text)
    except WorkflowError as exc:
        raise ValueError(str(exc)) from None
    return text


def run(directory, plan_path, case, split, calls, *, fresh_after=None, digest=None,
        diagnostic=None, allowance=None, trial_path=None, trial_digest=None):
    """Reserve the run before dispatch and share one budget lock across all routes."""
    if ((trial_path is None) != (trial_digest is None)
            or (trial_path is not None and (diagnostic is None or fresh_after is not None))):
        raise ValueError("A public trial requires a diagnostic tag and input SHA-256")
    model = orchestrator.MODEL
    if (model not in EFFORT or orchestrator.SELECTION_MODEL != model
            or orchestrator.REASONING_EFFORT != EFFORT[model]):
        raise ValueError("Requested model settings differ from the guarded configuration")
    with live_lock(directory):
        grant = directory / "standing.json"
        if diagnostic is None:
            if grant.exists():
                raise ValueError("Standing authorization supersedes the earlier comparison routes")
            arm, limit = reserve_comparison(directory, plan_path, case, split, calls, model,
                                            fresh_after, digest)
        else:
            trial = load_trial(trial_path, trial_digest) if trial_path is not None else None
            arm, limit = reserve_standing(directory, grant, case, split, calls, diagnostic,
                                          allowance, model, trial_digest=trial_digest)
            if trial is not None:
                return run_trial(arm, model, limit, diagnostic, calls, trial)
        return run_benchmark(arm, model, limit, case, split, calls)


def run_trial(arm, model, limit, tag, calls, trial):
    from evals.replay import Recorder
    captured = None
    async def execute():
        nonlocal captured
        async with guarded_runner(arm, model, limit) as runner:
            runner.two_phase = True
            captured = Recorder(runner)
            return await run_script(trial, runner=captured, call_limit=calls)

    path = arm / f"trial-{tag}.md"
    try:
        script = asyncio.run(execute())
        with path.with_suffix(".json").open("x", encoding="utf-8") as telemetry:
            json.dump({"attempts": [benchmark.attempt_record(attempt) for attempt in script.attempts]},
                      telemetry, indent=2)
        with path.open("x", encoding="utf-8") as report:
            report.write(render_script(script, receipt(trial)))
        print("Report", path)
        print(f"Source units {len(script.dispositions)}/{len(script.units)} · "
              f"Reviewed {len(script.runs)}/{len(script.inventory)} · Calls {script.calls_used}/{calls}")
        return 0 if script.complete else 1
    finally:
        if captured is not None:
            captured.save(arm / f"trial-{tag}.tape.json")
        print("Reserved upper bound USD", reserved_cost(arm) / 1_000_000)


def run_benchmark(arm, model, limit, case, split, calls):
    try:
        # Controlled comparisons keep raw tapes off, irrespective of the shell.
        prior_record_dir = os.environ.pop("RESEARCH_STUDIO_RECORD_DIR", None)
        try:
            return benchmark.main(
                ["--live", "--live-cases", "1", "--call-limit", str(calls),
                 "--split", split, "--case", case],
                live_runner_context=lambda: guarded_runner(arm, model, limit),
            )
        finally:
            if prior_record_dir is not None:
                os.environ["RESEARCH_STUDIO_RECORD_DIR"] = prior_record_dir
    finally:
        print("Reserved upper bound USD", reserved_cost(arm) / 1_000_000)


if __name__ == "__main__":
    raise SystemExit("Use evals.loop live with an approved comparison plan.")
