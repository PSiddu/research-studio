"""Allowlisted SDK response tapes for public fixtures. No implicit network fallback."""
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

from validation import checked_url, validate_input, URL_SECRET, WorkflowError

VERSION = 1


def safe_text(value):
    if not isinstance(value, str) or len(value) > 100_000 or URL_SECRET.search(value):
        raise ValueError("Unsafe or oversized recording")
    try:
        validate_input(value)
    except WorkflowError:
        raise ValueError("Unsafe or oversized recording") from None
    return value


def scrub(value):
    if isinstance(value, str):
        return safe_text(value)
    if value is None or type(value) in (bool, int, float):
        return value
    if isinstance(value, list):
        return [scrub(x) for x in value]
    if isinstance(value, dict):
        return {safe_text(k): scrub(v) for k, v in value.items()}
    raise ValueError("Unsupported recording value")


def identity(agent, raw, max_turns):
    return {"stage": agent.name, "input_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            "max_turns": max_turns}


def pack(response):
    final = response.final_output
    if hasattr(final, "model_dump"):
        final = final.model_dump(mode="json")
    items = []
    for r in response.raw_responses:
        for item in r.output:
            if item.type == "web_search_call":
                action = item.action
                row = {"type": item.type, "status": item.status, "id": safe_text(item.id),
                       "action": {"type": action.type}}
                if action.type == "search":
                    sources = getattr(action, "sources", None)
                    row["action"]["sources"] = None if sources is None else [
                        {"url": checked_url(s.url)} for s in sources]
                elif getattr(action, "url", None):
                    row["action"]["url"] = checked_url(action.url)
                items.append(row)
            elif item.type == "message":
                parts = []
                for part in getattr(item, "content", ()):
                    annotations = []
                    for ann in getattr(part, "annotations", None) or ():
                        if ann.type == "url_citation":
                            annotations.append({"type": "url_citation", "url": checked_url(ann.url),
                                                "start_index": getattr(ann, "start_index", None),
                                                "end_index": getattr(ann, "end_index", None)})
                    parts.append({"text": getattr(part, "text", None), "annotations": annotations})
                items.append({"type": "message", "status": getattr(item, "status", "completed"),
                              "content": parts})
    return scrub({"final": final, "output": items})


def namespace(value):
    if isinstance(value, dict):
        return SimpleNamespace(**{k: namespace(v) for k, v in value.items()})
    if isinstance(value, list):
        return [namespace(v) for v in value]
    return value


class Recorder:
    two_phase = True
    def __init__(self, runner):
        self.runner, self.rows = runner, []

    async def __call__(self, agent, raw, max_turns):
        key = identity(agent, raw, max_turns)
        try:
            response = await self.runner(agent, raw, max_turns=max_turns)
        except Exception as exc:
            # Preserve category only, never exception text.
            self.rows.append({**key, "error": type(exc).__name__})
            raise
        try:
            packed = pack(response)
        except Exception:  # Category only; recording must never alter the app call.
            # Recording safety must not change application behavior. The app
            # applies its own URL safety checks; the tape withholds the row.
            self.rows.append({**key, "error": "UnsafeRecording"})
            return response
        self.rows.append({**key, "result": packed})
        return response

    def save(self, path):
        # Caller must explicitly select a private, ignored output location.
        with Path(path).open("x", encoding="utf-8") as f:
            json.dump({"version": VERSION, "rows": self.rows}, f, indent=2, allow_nan=False)


class Replay:
    two_phase = True
    def __init__(self, path):
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        if obj.get("version") != VERSION or not isinstance(obj.get("rows"), list):
            raise ValueError("Unsupported recording")
        self.rows, self.index = obj["rows"], 0
        self.invalid = None

    async def __call__(self, agent, raw, max_turns):
        if self.invalid:
            raise RuntimeError(self.invalid)
        if self.index >= len(self.rows):
            self.invalid = "Replay exhausted"
            raise RuntimeError(self.invalid)
        row = self.rows[self.index]
        if not isinstance(row, dict) or any(
                row.get(k) != v for k, v in identity(agent, raw, max_turns).items()):
            self.invalid = "Replay request mismatch"
            raise RuntimeError(self.invalid)
        try:
            if "error" in row:
                if "result" in row or not re.fullmatch(r"[A-Za-z_]\w*", row["error"]):
                    raise ValueError("Invalid recorded error")
            else:
                result = scrub(row["result"])
                response = SimpleNamespace(final_output=result["final"],
                                           raw_responses=[SimpleNamespace(output=namespace(result["output"]))])
                if pack(response) != result:
                    raise ValueError("Invalid recorded response")
        except (AttributeError, KeyError, TypeError, ValueError, WorkflowError):
            self.invalid = "Malformed replay row"
            raise RuntimeError(self.invalid) from None
        if row.get("error") == "UnsafeRecording":
            # The live call succeeded but its content was withheld from the tape.
            self.invalid = "Recording withheld an unsafe response"
            raise RuntimeError(self.invalid)
        self.index += 1
        if "error" in row:
            from agents.exceptions import ModelBehaviorError
            if row["error"] == "ModelBehaviorError":
                raise ModelBehaviorError("Recorded model failure")
            raise RuntimeError("Recorded workflow failure")
        return response

    def assert_consumed(self):
        if self.invalid:
            raise ValueError(self.invalid)
        if self.index != len(self.rows):
            raise ValueError("Replay contains unused calls")


def main():
    import argparse
    import asyncio
    from evals.datasets import load_cases
    from scripts import run_script

    p = argparse.ArgumentParser(description="Replay a recorded public fixture without network.")
    p.add_argument("tape", type=Path)
    p.add_argument("--case", required=True)
    p.add_argument("--split", choices=("dev", "holdout"), default="dev")
    p.add_argument("--call-limit", type=int, default=96)
    a = p.parse_args()
    case = next((c for c in load_cases(a.split) if c.name == a.case), None)
    if case is None:
        p.error("Unknown fixture")
    replay = Replay(a.tape)
    script = asyncio.run(run_script(case.text, replay, call_limit=a.call_limit))
    replay.assert_consumed()
    from evals.metrics import score
    data = score(case, script)
    print(json.dumps({"case": case.name, "counts": data["counts"], "risks": data["risks"]}))
    return 0 if not data["risks"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
