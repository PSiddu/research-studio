"""Private scoring keys and independent, deterministic SDK response doubles.

Only case.text goes to run_script. Replays read their own predictions file,
never an answer key, and use the inventory IDs provided by production code.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace as Obj
from typing import get_args

from schemas import Verdict
from validation import checked_url

ROOT = Path(__file__).parent
SPLITS = {"dev": ("three_claims", "linguistics", "columbian_exchange", "five_claims"),
          "holdout": ("satellites", "orbits")}


@dataclass(frozen=True)
class Case:
    name: str
    text: str
    digest: str
    labels: dict[str, list[str]]
    gold: dict[tuple[str, str], dict]


def load_cases(split):
    cases = []
    for name in SPLITS[split]:
        folder = ROOT / "fixtures" / split
        base = (ROOT if split == "dev" else folder) / name
        text = base.with_suffix(".md").read_text(encoding="utf-8")
        labels = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
        if not isinstance(labels, list) or not labels or any(
                not isinstance(row, list) or any(not isinstance(s, str) or not s.strip() for s in row)
                for row in labels):
            raise ValueError(f"Invalid labels for {name}")
        units = {f"U{i}": row for i, row in enumerate(labels, 1)}
        # One-based source unit + assertion position. Do not dynamically
        # re-index the key when production segmentation changes.
        raw = (folder / f"{name}.gold.json").read_text(encoding="utf-8")
        gold = {}
        for row in json.loads(raw):
            unit, index = row["unit"], row["index"]
            if not 1 <= index <= len(units[unit]):
                raise ValueError(f"Unmatched label in {name}")
            key = unit, units[unit][index-1]
            if (key in gold or row["verdict"] not in get_args(Verdict) or not row["reference"]
                    or not row["sources"]):
                raise ValueError(f"Invalid or duplicate reference in {name}")
            for url, stance in row["sources"].items():
                checked_url(url)
                if stance not in {"context", "supports", "contradicts", "qualifies"}:
                    raise ValueError(f"Unknown evidence stance for {name}")
            gold[key] = row
        if not gold:
            raise ValueError(f"No scored claims in {name}")
        mock = (folder / f"{name}.mock.json").read_text(encoding="utf-8")
        digest = sha256(json.dumps([text, labels, raw, mock], ensure_ascii=False).encode()).hexdigest()
        cases.append(Case(name, text, digest, units, gold))
    return cases


class OfflineRunner:
    """Scripted model output, including errors. No SDK inference or network."""
    def __init__(self, name):
        split = next(k for k, names in SPLITS.items() if name in names)
        self.data = json.loads((ROOT / "fixtures" / split / f"{name}.mock.json")
                               .read_text(encoding="utf-8"))
        self.calls = 0

    async def __call__(self, agent, raw, max_turns):
        self.calls += 1
        payload = json.loads(raw)
        result, urls = {}, []
        if agent.name == "Claim Extractor":
            result["units"] = []
            for u in payload["units"]:
                key, text = u["unit_id"], u["text"]
                assertions = self.data["decompose"].get(key, [text])
                result["units"].append(dict(
                    unit_id=key, reason="Simulated extraction",
                    disposition="claims" if assertions else "heading",
                    assertions=[dict(wording=text, assertion=a, occurrence=1) for a in assertions]))
        elif agent.name == "Extraction Reviewer":
            result["decisions"] = [dict(unit_id=u["unit_id"], mismatches=[]) for u in payload["units"]]
        elif agent.name in {"Fact Checker", "Critic"}:
            checker = agent.name == "Fact Checker"
            rows = result["findings" if checker else "reviews"] = []
            for item in payload["inventory"]:
                key = item["claim_id"]
                observation = self.data["observations"].get(key, {})
                verdict = observation.get("verdict", "Insufficient evidence")
                evidence = []
                citations = observation.get("evidence", [])
                if not checker:
                    citations = observation.get("review", citations)
                # Search observations are independent of proposed citations.
                observed = observation.get("observed", [])
                if not checker:
                    observed = observation.get("review_observed", observed)
                urls.extend(self.data["links"][alias] for alias in observed)
                for alias, stance, detail in citations:
                    url = self.data["links"][alias]
                    evidence.append(dict(source=dict(url=url, title="Offline source"),
                                         stance=stance, full_scope=stance != "context",
                                         passage_or_locator=detail, relevance=detail))
                if checker:
                    rows.append(dict(claim_id=key, verdict=verdict, correction=None,
                                     citation_status="Simulated", evidence=evidence,
                                     explanation="Offline observation",
                                     scope_assessment=observation.get("scope", "full")))
                else:
                    rows.append(dict(claim_id=key, assessment=observation.get("assessment", verdict),
                                     concerns=[], needs_research=False, scope_evidence=evidence,
                                     scope_assessment=observation.get("scope", "full")))
        else:
            raise AssertionError("Unexpected stage in the script benchmark")
        actions = []
        if agent.name == "Fact Checker" or "required_scope" in payload or urls and agent.name == "Critic":
            sources = [Obj(type="url", url=url) for url in dict.fromkeys(urls)]
            actions.append(Obj(id=f"mock-{self.calls}", type="web_search_call", status="completed",
                               action=Obj(type="search", sources=sources)))
        return Obj(final_output=result, raw_responses=[Obj(output=actions)])
