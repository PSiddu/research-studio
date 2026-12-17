"""Reserve improvement cycles and live case/call allowances for one Codex invocation."""

import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
from uuid import uuid4

from evals import benchmark
from evals.datasets import SPLITS, load_cases
from scripts import MAX_AGENT_CALLS

ROOT = Path(".evals/loops")
MAX_CYCLES = 3


def snapshot():
    return {c.name: c.digest for c in load_cases("dev")}


def start(cycles=MAX_CYCLES, cases=0, calls=0):
    if not 1 <= cycles <= MAX_CYCLES or min(cases, calls) < 0 or bool(cases) != bool(calls):
        raise ValueError("Specify 1–3 cycles and either both live limits or neither")
    initial = dict(cycles=cycles, live_cases=cases, live_calls=calls, fixtures=snapshot())
    invocation = uuid4().hex
    directory = ROOT / invocation
    directory.mkdir(parents=True)
    with (directory / "limits.json").open("x") as f:
        json.dump(initial, f)
    return invocation


def read_limits(invocation):
    if not re.fullmatch("[0-9a-f]{32}", invocation):
        raise ValueError("Invalid invocation ID")
    directory = ROOT / invocation
    limits = json.loads((directory / "limits.json").read_text())
    if limits["fixtures"] != snapshot():
        raise ValueError("Development data changed during the invocation")
    return directory, limits


def microdollars(amount):
    if not amount.is_finite() or not 0 < amount <= 100:
        raise ValueError("Invalid dollar budget")
    micros = amount * 1_000_000
    if micros != int(micros):
        raise ValueError("Dollar budget accepts up to six decimal places")
    return int(micros)


def grant_comparison(invocation, case, calls, mini_usd, sol_usd):
    directory, limits = read_limits(invocation)
    if (limits["live_cases"] != 0 or limits["live_calls"] != 0
            or any(directory.glob("live-*.json"))):
        raise ValueError("Comparison requires a ledger without a generic live allocation")
    if case not in limits["fixtures"] or not 1 <= calls <= MAX_AGENT_CALLS:
        raise ValueError("Invalid development case or call limit")
    amounts = {"gpt-4.1-mini": microdollars(mini_usd), "gpt-6.2-sol": microdollars(sol_usd)}
    plan = dict(case=case, split="dev", calls=calls, budgets=amounts)
    with (directory / "comparison.json").open("x") as f:
        json.dump(plan, f)


def grant_standing(invocation, total, max_calls):
    from evals import controlled

    directory, limits = read_limits(invocation)
    if (limits["live_cases"] or limits["live_calls"] or not (directory / "comparison.json").is_file()
            or not 1 <= max_calls <= MAX_AGENT_CALLS):
        raise ValueError("Standing authorization requires an existing guarded comparison ledger")
    ceiling = microdollars(total)
    with controlled.live_lock(directory):
        spent = sum(controlled.reserved_cost(p) for p in directory.glob("live-*") if p.is_dir())
        if spent >= ceiling:
            raise ValueError("Standing authorization leaves no remaining budget")
        with (directory / "standing.json").open("x") as f:
            json.dump(dict(total_microdollars=ceiling, prior_reserved_microdollars=spent,
                           max_calls=max_calls, fixtures=limits["fixtures"]), f)


def grant_holdout(invocation, cases):
    from evals import controlled

    directory, _ = read_limits(invocation)
    with controlled.live_lock(directory):
        if not (directory / "standing.json").is_file():
            raise ValueError("Holdout verification requires standing authorization")
        fixtures = controlled.holdout_digests(cases)
        with (directory / "standing-holdout.json").open("x") as f:
            json.dump(dict(fixtures=fixtures), f)


def grant_standing_increase(invocation, additional):
    from evals import controlled

    directory, _ = read_limits(invocation)
    with controlled.live_lock(directory):
        plan = json.loads((directory / "standing.json").read_text())
        path = directory / "standing-increase.json"
        if path.exists():
            raise ValueError("A standing dollar increase already exists")
        base = controlled.standing_ceiling(directory, plan)
        ceiling = base + microdollars(additional)
        spent = sum(controlled.reserved_cost(p) for p in directory.glob("live-*") if p.is_dir())
        if ceiling > 100_000_000 or spent > base:
            raise ValueError("Invalid standing dollar increase or prior reservations exceed the original grant")
        with path.open("x") as f:
            json.dump(dict(previous_total_microdollars=base, total_microdollars=ceiling,
                           prior_reserved_microdollars=spent), f)


def reserve(invocation, case=None, calls=0, split="dev"):
    """Append a ticket before work. An interrupted or failed call spends its reservation."""
    directory, limits = read_limits(invocation)
    if case is None:
        kind, limit, ticket = "cycle", min(MAX_CYCLES, limits["cycles"]), {}
    else:
        if (directory / "comparison.json").exists():
            raise ValueError("Comparison plans require guarded reservations")
        if case not in SPLITS[split] or not 1 <= calls <= MAX_AGENT_CALLS:
            raise ValueError("Invalid live case or call limit")
        kind, limit, ticket = "live", limits["live_cases"], dict(split=split, case=case, calls=calls)
    remaining = limits["live_calls"]
    for n in range(1, limit + 1):
        path = directory / f"{kind}-{n}.json"
        if kind == "live" and calls > remaining:
            raise ValueError("Live calls exceed the remaining allocation")
        try:
            with path.open("x") as f:
                json.dump(ticket, f)
            return n
        except FileExistsError:
            # Exclusive creation prevents simultaneous workers using the same slot.
            if kind == "live":
                remaining -= json.loads(path.read_text())["calls"]
    raise ValueError(f"No remaining {kind} reservations")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("start")
    create.add_argument("--cycles", type=int, default=MAX_CYCLES)
    create.add_argument("--live-cases", type=int, default=0)
    create.add_argument("--live-calls", type=int, default=0)
    sub.add_parser("begin").add_argument("invocation")
    grant = sub.add_parser("grant-comparison")
    grant.add_argument("invocation")
    grant.add_argument("--case", required=True)
    grant.add_argument("--call-limit", type=int, required=True)
    grant.add_argument("--mini-usd", type=Decimal, required=True)
    grant.add_argument("--sol-usd", type=Decimal, required=True)
    standing = sub.add_parser("grant-standing")
    standing.add_argument("invocation")
    standing.add_argument("--total-usd", type=Decimal, required=True)
    standing.add_argument("--max-calls", type=int, default=20)
    standing_increase = sub.add_parser("grant-standing-increase")
    standing_increase.add_argument("invocation")
    standing_increase.add_argument("--additional-usd", type=Decimal, required=True)
    holdout = sub.add_parser("grant-holdout")
    holdout.add_argument("invocation")
    holdout.add_argument("--case", action="append", required=True)
    live = sub.add_parser("live")
    live.add_argument("invocation")
    live.add_argument("--case", required=True)
    live.add_argument("--split", default="dev", choices=tuple(SPLITS))
    live.add_argument("--call-limit", type=int, required=True)
    live.add_argument("--fresh-after", type=Path, metavar="FAILED_RESULT")
    live.add_argument("--approved-result-sha256")
    live.add_argument("--diagnostic-run", metavar="TAG")
    live.add_argument("--run-usd", type=Decimal)
    live.add_argument("--trial-file", type=Path)
    live.add_argument("--trial-sha256")
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            print(start(args.cycles, args.live_cases, args.live_calls))
        elif args.command == "begin":
            print("Cycle", reserve(args.invocation))
        elif args.command == "grant-comparison":
            grant_comparison(args.invocation, args.case, args.call_limit, args.mini_usd, args.sol_usd)
        elif args.command == "grant-standing":
            grant_standing(args.invocation, args.total_usd, args.max_calls)
        elif args.command == "grant-standing-increase":
            grant_standing_increase(args.invocation, args.additional_usd)
        elif args.command == "grant-holdout":
            grant_holdout(args.invocation, args.case)
        else:
            if bool(args.fresh_after) != bool(args.approved_result_sha256):
                raise ValueError("A fresh run requires the approved failed result and its SHA-256")
            if ((args.diagnostic_run is None) != (args.run_usd is None)
                    or (args.diagnostic_run is not None and args.fresh_after is not None)):
                raise ValueError("A diagnostic run requires a unique tag and explicit dollar ceiling")
            if ((args.trial_file is None) != (args.trial_sha256 is None)
                    or (args.trial_file is not None
                        and (args.diagnostic_run is None or args.split != "dev"))):
                raise ValueError("A public trial requires a diagnostic tag, development split and input SHA-256")
            directory, limits = read_limits(args.invocation)
            comparison = directory / "comparison.json"
            if comparison.exists():
                from evals import controlled

                if limits["live_cases"] != 0 or limits["live_calls"] != 0:
                    raise ValueError("Comparison conflicts with a generic live allocation")
                return controlled.run(directory, comparison, args.case, args.split, args.call_limit,
                                      fresh_after=args.fresh_after, digest=args.approved_result_sha256,
                                      diagnostic=args.diagnostic_run,
                                      allowance=None if args.run_usd is None else microdollars(args.run_usd),
                                      trial_path=args.trial_file, trial_digest=args.trial_sha256)
            if args.fresh_after is not None or args.diagnostic_run is not None:
                raise ValueError("A fresh or diagnostic run requires an existing guarded arm")
            reserve(args.invocation, args.case, args.call_limit, args.split)
            return benchmark.main(["--live", "--live-cases", "1", "--call-limit", str(args.call_limit),
                                   "--split", args.split, "--case", args.case])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
