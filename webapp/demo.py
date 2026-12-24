"""Offline demo runner for trying the interface without model calls.

Every result it produces is fabricated and labeled as a demo. It exists only
to exercise the editor, comments and chat UI. It never reaches the network.
"""

import json
from types import SimpleNamespace as Obj
import zlib

from orchestrator import critic, extractor, fact_checker, fidelity_reviewer, scope_critic

DEMO_URL = "https://example.com/demo-source"
VERDICTS = ("Supported", "Contradicted", "Misleading", "Insufficient evidence")
OPINION = ("i think", "i believe", "imagine", "in my opinion", "let's", "subscribe")


def outcome(output, searched=False):
    calls = []
    if searched:
        calls.append(Obj(type="web_search_call", id="ws_demo", status="completed",
                         action=Obj(type="search", sources=[Obj(url=DEMO_URL)])))
    return Obj(final_output=output, raw_responses=[Obj(output=calls)])


def factual(text):
    lowered = text.casefold()
    return (len(text.split()) >= 5 and not text.rstrip().endswith("?")
            and not lowered.startswith(OPINION))


def verdict(claim_id, assertion):
    return VERDICTS[zlib.crc32(assertion.encode()) % len(VERDICTS)]


class DemoRunner:
    def __init__(self, delay=0.0):
        self.delay = delay

    async def __call__(self, agent, raw, max_turns):
        if self.delay:
            import asyncio
            await asyncio.sleep(self.delay)
        data = json.loads(raw)
        if agent is extractor:
            units = []
            for unit in data["units"]:
                text = unit["text"]
                if factual(text):
                    units.append(dict(unit_id=unit["unit_id"], disposition="claims", reason="Demo",
                                      assertions=[dict(wording=text, occurrence=1, assertion=text)]))
                else:
                    units.append(dict(unit_id=unit["unit_id"], disposition="non-factual",
                                      reason="Demo: opinion, question or short framing.",
                                      assertions=[]))
            return outcome(dict(units=units))
        if agent is fidelity_reviewer:
            return outcome(dict(decisions=[dict(unit_id=u["unit_id"], mismatches=[])
                                           for u in data["units"]]))
        import agentic
        if agent is agentic.extractor:
            import re
            claims = [dict(sentences=[int(n)], clause=None, claim=body.strip())
                      for n, body in re.findall(r"\[S(\d+)\] ([^\[]*)", data["script"])
                      if factual(body.strip())]
            return outcome(dict(claims=claims))
        with_documents = agent in (agentic.document_checker, agentic.careful_document_checker)
        if with_documents or agent in (agentic.fact_checker, agentic.careful_checker, agentic.critic):
            rows = []
            for item in data["claims"]:
                salt = item["claim"].encode()[::-1] if agent is agentic.critic else item["claim"].encode()
                label = VERDICTS[zlib.crc32(salt) % len(VERDICTS)]
                row = dict(id=item["id"], verdict=label,
                           explanation=f"DEMO RESULT, not a real check. Simulated verdict: {label}.",
                           sources=[dict(title="Demo source (not real)", url=DEMO_URL,
                                         stance="context", note="Simulated note")])
                if agent is not agentic.critic:
                    row["correction"] = ("DEMO: a suggested rewording would appear here."
                                         if label in ("Contradicted", "Misleading") else None)
                if with_documents:
                    row["passages"] = [dict(id=p, stance="context", note="Simulated use of your document")
                                       for p in item["passages"][:1]]
                rows.append(row)
            key = "opinions" if agent is agentic.critic else "results"
            return outcome({key: rows}, searched=True)
        if agent.name == "Quick Checker":
            from scripts import sentence_spans
            claims = []
            for line in data["script"].splitlines():
                for start, end in sentence_spans(line):
                    text = line[start:end]
                    if factual(text):
                        label = verdict(None, text)
                        claims.append(dict(
                            quote=text, claim=text, verdict=label,
                            explanation=f"DEMO RESULT, not a real check. Simulated verdict: {label}.",
                            correction=("DEMO: a suggested rewording would appear here."
                                        if label in ("Contradicted", "Misleading") else None),
                            sources=[dict(title="Demo source (not real)", url=DEMO_URL,
                                          stance="context", note="Simulated note")]))
            return outcome(dict(claims=claims), searched=True)
        if agent.name == "Second Opinion":
            opinions = [dict(id=item["id"],
                             verdict=VERDICTS[zlib.crc32(item["quote"].encode()[::-1]) % len(VERDICTS)],
                             explanation="DEMO second check, not a real check.",
                             sources=[dict(title="Demo source (not real)", url=DEMO_URL,
                                           stance="context", note="Simulated note")])
                        for item in data["claims"]]
            return outcome(dict(opinions=opinions), searched=True)
        ids = {entry["claim_id"]: entry["assertion"] for entry in data["inventory"]}
        if agent is fact_checker:
            findings = []
            for key, assertion in ids.items():
                label = verdict(key, assertion)
                stance = {"Supported": "supports", "Contradicted": "contradicts",
                          "Misleading": "qualifies"}.get(label, "context")
                findings.append(dict(
                    claim_id=key, verdict=label, citation_status="Demo",
                    explanation=f"DEMO RESULT, not a real check. Simulated verdict: {label}.",
                    correction=("DEMO: a suggested rewording would appear here."
                                if label in ("Contradicted", "Misleading") else None),
                    evidence=[dict(source=dict(url=DEMO_URL, title="Demo source (not real)"),
                                   stance=stance, passage_or_locator="Simulated passage",
                                   relevance="Demo only")]))
            return outcome(dict(findings=findings), searched=True)
        if agent in (critic, scope_critic):
            reviews = [dict(claim_id=key, assessment="DEMO review, not a real check.",
                            concerns=[], confirmed_findings=[], contradictions=[],
                            contextual_caveats=["Demo mode fabricates all results."],
                            needs_research=False) for key in ids]
            return outcome(dict(reviews=reviews), searched=agent is scope_critic)
        raise RuntimeError(f"Demo runner does not support {agent.name}.")


class DemoChatRunner:
    async def __call__(self, agent, raw, max_turns):
        data = json.loads(raw)
        question = data["question"]
        recheck = any(word in question.casefold() for word in ("wrong", "source", "recheck", "re-check"))
        return outcome(dict(
            reply=("DEMO reply, no model was called. In a real session the discussion agent "
                   "would answer your question about this claim using its evidence"
                   + (" and might suggest a re-check." if recheck else ".")),
            recheck_suggested=recheck, sources=[]))
