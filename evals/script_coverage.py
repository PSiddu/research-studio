"""Compare extraction against manually specified assertions, without running search."""

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path

from scripts import extract_script, index_units


def load_fixture(name="columbian_exchange"):
    stem = Path(__file__).with_name(name)
    text = stem.with_suffix(".md").read_text(encoding="utf-8")
    labels = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"))
    units = index_units(text)
    if len(labels) != len(units) or sum(map(len, labels)) < (3 if name == "three_claims" else 12):
        raise ValueError("Script labels and indexed source units disagree")
    return text, {unit.unit_id: row for unit, row in zip(units, labels)}


def score(script, labels):
    expected = Counter((key, value) for key, row in labels.items() for value in row)
    actual = Counter((e.unit.unit_id, e.assertion) for e in script.inventory)
    matched = (actual & expected).total()
    print(f"Source units {len(script.dispositions)}/{len(script.units)}")
    print(f"Exact assertion recall {matched}/{expected.total()} · extracted {actual.total()}")
    return int(bool(script.unaccounted) or actual != expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Paid extraction only")
    parser.add_argument("--fixture", choices=["columbian_exchange", "linguistics", "three_claims"],
                        default="columbian_exchange")
    args = parser.parse_args()
    text, labels = load_fixture(args.fixture)
    if args.live:
        raise SystemExit(score(asyncio.run(extract_script(text)), labels))
    print(f"Validated {len(labels)} units and {sum(map(len, labels.values()))} assertions.")
