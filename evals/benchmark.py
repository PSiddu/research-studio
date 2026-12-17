"""Run the script benchmark. Offline by default, with no report writes."""

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from agents import Runner

from evals.datasets import OfflineRunner, load_cases
from evals.metrics import GATES, RATIOS, SCORING_VERSION, rates, score, tally
from orchestrator import MODEL, SELECTION_MODEL, REASONING_EFFORT
from scripts import run_script

# Benchmark comparability is pinned to the historical ceiling.
MAX_AGENT_CALLS = 96


TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens")


def usage_of(result):
    """Prefer the SDK run total. Never add it to per-response usage."""
    usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
    values = [usage] if usage is not None else [
        getattr(r, "usage", None) for r in getattr(result, "raw_responses", ())]
    rows = []
    for item in values or [None]:
        row = {field: getattr(item, field, None) for field in TOKEN_FIELDS}
        row["cached_input_tokens"] = getattr(getattr(item, "input_tokens_details", None), "cached_tokens", None)
        row["reasoning_output_tokens"] = getattr(getattr(item, "output_tokens_details", None), "reasoning_tokens", None)
        if getattr(item, "requests", None) == 0 and not any(row.values()):
            row = dict.fromkeys(TOKEN_FIELDS)
        if row["total_tokens"] is None and None not in (row["input_tokens"], row["output_tokens"]):
            row["total_tokens"] = row["input_tokens"] + row["output_tokens"]
        row.setdefault("cached_input_tokens", None)
        row.setdefault("reasoning_output_tokens", None)
        rows.append(row)
    return rows


def tokens(rows):
    sums = {}
    for field in TOKEN_FIELDS:
        known = [r[field] for r in rows if r[field] is not None]
        sums[field] = sum(known) if known else None
    for field in ("cached_input_tokens", "reasoning_output_tokens"):
        known = [r.get(field) for r in rows if r.get(field) is not None]
        sums[field] = sum(known) if known else None
    partial = any(any(r.get(field) is None for field in TOKEN_FIELDS) for r in rows)
    sums["status"] = ("unknown" if all(v is None for v in sums.values()) else
                      "partial" if partial else "complete")
    return sums


class Meter:
    def __init__(self, runner, limit):
        self.runner = runner
        self.limit = limit
        self.calls = 0
        self.usage = []

    async def __call__(self, *args, **kwargs):
        if self.calls >= self.limit:
            raise RuntimeError("Agent call budget exhausted")
        self.calls += 1
        response = None
        try:
            response = await self.runner(*args, **kwargs)
            return response
        finally:
            self.usage.extend(usage_of(response))


def failure_type(reason):
    for marker, tag in (("ModelBehaviorError) — structured_output", "structured_output"),
                        ("ModelBehaviorError", "model_behavior"), ("budget", "budget"),
                        ("timed out", "timeout"), ("search", "search"), ("Missing", "missing"),
                        ("Duplicate", "duplicate"), ("Unknown", "unknown_id"),
                        ("ValidationError", "invalid_output")):
        if marker in reason:
            return tag
    return "workflow"


def attempt_record(attempt):
    diagnostics = {}
    codes = {"Contradicted verdict conflicts": "polarity_conflict",
             "No independent scope evidence": "missing_independent_scope_evidence",
             "No linked exclusive premise": "missing_linked_premise",
             "No linked search passage": "missing_linked_passage",
             "Invalid source and passage pair": "invalid_source_passage",
             "Passage scope or polarity unresolved": "unresolved_passage",
             "Exclusive selection mismatch": "exclusive_selection_mismatch",
             "Unobserved reference": "unobserved_source",
             "Unsafe evidence URL": "unsafe_source",
             "ID was not in the supplied catalog": "unknown_source_id",
             "No admissible evidence": "missing_evidence"}
    for detail in attempt.diagnostics:
        key, _, message = detail.partition(" · ")
        code = next((tag for prefix, tag in codes.items() if message.startswith(prefix)), "other")
        diagnostics.setdefault(key if key in attempt.ids else "other", []).append(code)
    row = {"stage": attempt.stage, "parent_search": getattr(attempt, "parent_search", None),
            "ids": list(attempt.ids), "retry": attempt.retry,
            "searches": attempt.searches, "diagnostic_count": len(attempt.diagnostics),
            "diagnostics": diagnostics,
            "errors": {k: failure_type(v) for k, v in attempt.errors.items()}}
    if getattr(attempt, "handoff", None):
        row["handoff"] = dict(attempt.handoff)
    return row


async def evaluate(cases, config, *, live_runner=None):
    results, usage = [], []
    totals = Counter()
    remaining = config["call_limit"]
    started = perf_counter()
    for case in cases:
        start = perf_counter()
        runner = ((Runner.run if live_runner is None else live_runner) if config["mode"] == "live"
                  else OfflineRunner(case.name))
        recorder = None
        record_dir = os.getenv("RESEARCH_STUDIO_RECORD_DIR")
        if record_dir and config["mode"] == "live":
            from evals.replay import Recorder
            recorder = Recorder(runner)
            runner = recorder
        meter = Meter(runner, remaining)
        meter.two_phase = config["mode"] == "live"
        script = None
        failure = None
        if not remaining:
            failure = "budget_unstarted"
        else:
            try:
                script = await run_script(case.text, meter, call_limit=remaining)
            except Exception:
                # No raw prompts, exception text, model output or credentials in artifacts.
                failure = "workflow_exception"
        if recorder is not None:
            directory = Path(record_dir)
            directory.mkdir(parents=True, exist_ok=True)
            recorder.save(directory / f"{case.name}-{uuid4().hex}.json")
        remaining -= meter.calls
        usage.extend(meter.usage)
        record = score(case, script, live=config["mode"] == "live")
        if failure:
            record["risks"].append(failure)
        attempts = [attempt_record(a) for a in script.attempts] if script else []
        searches = script.searches if script else []
        record["counts"].update(agent_calls=meter.calls, searches=len(searches),
                                completed_searches=sum(s.status == "completed" for s in searches),
                                retries=sum(a["retry"] for a in attempts))
        record.update(name=case.name, latency_seconds=perf_counter() - start, attempts=attempts,
                      remaining_calls=remaining, usage=tokens(meter.usage),
                      stage_counts=script.counts if script else {},
                      failed_claims={k: failure_type(v) for k, v in script.failed.items()} if script else {},
                      unaccounted={k: failure_type(v) for k, v in script.unaccounted.items()} if script else {})
        results.append(record)
        totals.update(record["counts"])
    return {"configuration": config, "cases": results, "counts": dict(totals),
            "rates": rates(totals), "usage": tokens(usage), "remaining_calls": remaining,
            "latency_seconds": perf_counter() - started,
            "passed": bool(results) and all(not r["risks"] for r in results)}


def baseline(directory, requested, config):
    paths = [requested] if requested else sorted(directory.glob("benchmark-*.json"), reverse=True)
    for path in paths:
        try:
            candidate = json.loads(path.read_text(encoding="utf-8"))
            json.dumps(candidate, allow_nan=False)
            if not isinstance(candidate, dict) or candidate.get("configuration") != config:
                continue
            if [row["name"] for row in candidate["cases"]] != [c["name"] for c in config["fixtures"]]:
                continue
            required = set(GATES) | {k for pair in RATIOS.values() for k in pair}
            required.update(("agent_calls", "searches", "completed_searches", "retries"))
            for row in [candidate, *candidate["cases"]]:
                counts = row["counts"]
                if (not required.issubset(counts)
                        or any(type(v) is not int or v < 0 for v in counts.values())
                        or any(counts[n] > counts[d] for n, d in RATIOS.values())
                        or row["rates"] != rates(counts)):
                    raise ValueError("Invalid baseline metrics")
            aggregate = Counter()
            for row, fixture in zip(candidate["cases"], config["fixtures"]):
                records = row["records"]
                ids = [r["label_id"] for r in records]
                if (len(ids) != len(set(ids))
                        or any(r["match"] not in ("matched", "extra", "missing") for r in records)
                        or [r["label_id"] for r in records if r["match"] != "extra"] != fixture["labels"]
                        or any(row["counts"].get(k) != v for k, v in tally(records).items())):
                    raise ValueError("Invalid baseline records")
                aggregate.update(row["counts"])
            if dict(aggregate) != candidate["counts"]:
                continue
            # Exercise the comparison shape before starting any paid invocation.
            differences(candidate, candidate)
            return path, candidate
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    if requested:
        raise ValueError("Explicit baseline is unreadable or incompatible")
    return None, None


def failed_ids(case):
    failed = set()
    for record in case["records"]:
        label = record["label_id"]
        if record["match"] != "matched":
            failed.add(f"{label}/{record['match']}")
        if not record["processed"]:
            failed.add(f"{label}/unprocessed")
        if record["expected_verdict"] and (not record["processed"] or record["expected_verdict"] != record["verdict"]):
            failed.add(f"{label}/verdict")
        if record["has_required_evidence"] is False:
            failed.add(f"{label}/evidence")
        for item in record["source_checks"]:
            if item["correct"] is False:
                failed.add(f"{label}/stance/{item['url_hash']}#{item['page'] or '-'}")
        for item in record["evidence"]:
            if not item["grounded"]:
                failed.add(f"{label}/grounding/{item['url_hash']}#{item['page'] or '-'}")
    return failed


def source_grades(case):
    return {f"{r['label_id']}/stance/{s['url_hash']}#{s['page'] or '-'}": s["correct"]
            for r in case["records"] for s in r["source_checks"]}


def differences(current, previous):
    if previous is None:
        return None
    def changes(now, old):
        return {key: value - old[key] if value is not None and old.get(key) is not None else None
                for key, value in now.items()}
    by_name = {row["name"]: row for row in previous["cases"]}
    case_deltas = {}
    for row in current["cases"]:
        old = by_name[row["name"]]
        now_risks = set(row["risks"])
        old_risks = set(old["risks"])
        current_ids, old_ids = failed_ids(row), failed_ids(old)
        current_grades, old_grades = source_grades(row), source_grades(old)
        lost = {k for k, v in old_grades.items() if v is not None and current_grades.get(k) is None}
        recovered = old_risks - now_risks
        if lost & old_ids:
            recovered.discard("missed_sources")
        case_deltas[row["name"]] = {
            "rates": changes(row["rates"], old["rates"]),
            "counts": changes(row["counts"], old["counts"]),
            "new_failure_ids": sorted(current_ids - old_ids),
            "lost_grading_ids": sorted(lost),
            "recovered_ids": sorted(old_ids - current_ids - lost),
            "new_failures": sorted(now_risks - old_risks),
            "recoveries": sorted(recovered)}
    return {"cases": case_deltas,
            "rates": changes(current["rates"], previous["rates"]),
            "counts": changes(current["counts"], previous["counts"]),
            "latency_seconds": current["latency_seconds"] - previous["latency_seconds"],
            "tokens": changes({k: current["usage"][k] for k in TOKEN_FIELDS},
                              previous["usage"]) if current["usage"]["status"] ==
                              previous["usage"]["status"] == "complete" else None}


def report(data, path):
    print(f"Result {path}")
    print("PASS" if data["passed"] else "FAIL", data["configuration"]["mode"],
          data["configuration"]["split"])
    print(" ".join(f"{key}={val:.1%}" if val is not None else f"{key}=n/a"
                   for key, val in data["rates"].items()))
    print("Counts", json.dumps(data["counts"], sort_keys=True))
    print(f"Elapsed {data['latency_seconds']:.3f}s · token usage", json.dumps(data["usage"]))
    dev = data["configuration"]["split"] == "dev"
    for case in data["cases"] if dev else ():
        print(case["name"], "risks", ", ".join(case["risks"]) or "none",
              "ungraded sources", case["counts"].get("ungraded_sources", 0),
              "unverified quotes", case["counts"].get("unverified_quotes", 0))
    if data["baseline"]:
        print("Changes vs", data["baseline"] if dev else "compatible baseline")
        deltas = data["delta"]["cases"]
        print("Lost graded source checks", sum(len(d["lost_grading_ids"]) for d in deltas.values()))
        for name, delta in deltas.items() if dev else ():
            print(name, "new failures", delta["new_failures"], "recoveries", delta["recoveries"])
            if delta["new_failure_ids"] or delta["recovered_ids"]:
                print("New IDs", delta["new_failure_ids"], "recovered IDs", delta["recovered_ids"])
            if delta["lost_grading_ids"]:
                print("Lost grading IDs", delta["lost_grading_ids"])
        print("Metric deltas", json.dumps(data["delta"]["rates"], sort_keys=True))
        print("Count deltas", json.dumps({k: v for k, v in data["delta"]["counts"].items() if v}))
    else:
        print("No compatible baseline.")


def main(argv=None, *, live_runner_context=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--case")
    parser.add_argument("--output-dir", type=Path, default=Path(".evals"))
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--call-limit", type=int)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--live-cases", type=int)
    args = parser.parse_args(argv)
    if live_runner_context is not None and not args.live:
        parser.error("A guarded runner requires live mode")
    if args.live and (args.call_limit is None or not args.live_cases or args.live_cases < 1):
        parser.error("--live requires explicit positive --live-cases and --call-limit")
    if not args.live and args.live_cases is not None:
        parser.error("--live-cases requires --live")
    limit = MAX_AGENT_CALLS if args.call_limit is None else args.call_limit
    if not 1 <= limit <= MAX_AGENT_CALLS:
        parser.error(f"--call-limit must be 1–{MAX_AGENT_CALLS}")
    try:
        cases = [c for c in load_cases(args.split) if args.case is None or c.name == args.case]
        if not cases:
            parser.error("No matching case in the selected split")
        if args.live and len(cases) > args.live_cases:
            parser.error("Selected cases exceed --live-cases. Narrow selection or set a larger limit.")
        config = {"mode": "live" if args.live else "offline", "split": args.split,
                  "model": MODEL, "call_limit": limit,
                  "protocol": ("guarded-search-select" if live_runner_context is not None
                               else "search-select" if args.live else "legacy-replay"),
                  "selection_model": SELECTION_MODEL if args.live else None,
                  "reasoning_effort": REASONING_EFFORT if args.live else None, "live_cases": args.live_cases,
                  "scoring_version": SCORING_VERSION,
                  "fixtures": [{"name": c.name, "digest": c.digest,
                                "labels": [f"{u}.{i}" for u, texts in c.labels.items()
                                           for i in range(1, len(texts)+1)]} for c in cases]}
        args.output_dir.mkdir(parents=True, exist_ok=True)
        path, previous = baseline(args.output_dir, args.baseline, config)
        if live_runner_context is None:
            result = asyncio.run(evaluate(cases, config))
        else:
            async def evaluate_guarded():
                async with live_runner_context() as runner:
                    if not callable(runner):
                        raise ValueError("Guarded live runner is unavailable")
                    return await evaluate(cases, config, live_runner=runner)
            result = asyncio.run(evaluate_guarded())
        now = datetime.now(timezone.utc)
        result.update(created_utc=now.isoformat(), baseline=str(path) if path else None,
                      delta=differences(result, previous))
        filename = f"benchmark-{now:%Y%m%dT%H%M%S%fZ}-{uuid4().hex[:8]}.json"
        destination = args.output_dir / filename
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
        report(result, destination)
        return 0 if result["passed"] else 1
    except Exception:
        print("Benchmark failed. Check dataset, baseline compatibility and output directory.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
