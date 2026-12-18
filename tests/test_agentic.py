import asyncio
import io
from unittest.mock import patch

import httpx2
import json
import re
import unittest

import agentic
import quick
from tests.test_workflow import URL, result, search
from validation import WorkflowError

OTHER = "https://example.org/other"
SCRIPT = ("The canal opened in 1829. It is 22 miles long.\n\n"
          "I love boats.\n\n"
          "The river is 2,000 miles long. Florida has “many” lakes.\n")
QUOTES = ["The canal opened in 1829.", "It is 22 miles long.",
          "The river is 2,000 miles long.", 'Florida has "many" lakes.']


def source(url=URL, stance="supports"):
    return dict(title="T", url=url, stance=stance, note="n")


def _response(status):
    return httpx2.Response(status, request=httpx2.Request("POST", "https://api.openai.com/v1/responses"))


class Agents:
    """Fake runner for the three roles. Verdicts are looked up by quote."""
    def __init__(self, quotes=QUOTES, checks=None, critic=None, drop_check=(), drop_review=(),
                 fail=(), delay=0.01):
        self.quotes, self.checks, self.critic = quotes, checks or {}, critic or {}
        self.drop_check, self.drop_review, self.fail = set(drop_check), set(drop_review), set(fail)
        self.delay = delay
        self.calls, self.active, self.peak, self.timeline = [], 0, 0, []

    async def __call__(self, agent, payload, max_turns):
        data = json.loads(payload)
        self.calls.append((agent.name, data))
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.timeline.append(("start", agent.name))
        try:
            await asyncio.sleep(self.delay)
            if agent.name in self.fail:
                raise RuntimeError("boom")
            if agent is agentic.extractor:
                return result(dict(claims=claims_for(data["script"], self.quotes)))
            rows = []
            for item in data["claims"]:
                if agent.name == "Fact Checker":
                    if item["claim"] in self.drop_check:
                        continue
                    verdict, url = self.checks.get(item["claim"], ("Supported", URL))
                    rows.append(dict(id=item["id"], verdict=verdict, explanation="checked",
                                     correction=None, sources=[source(url)]))
                else:
                    if item["claim"] in self.drop_review:
                        continue
                    verdict, url = self.critic.get(item["claim"], ("Supported", URL))
                    rows.append(dict(id=item["id"], verdict=verdict, explanation="critic",
                                     sources=[source(url)]))
            key = "results" if agent.name == "Fact Checker" else "opinions"
            return result({key: rows}, search(urls=(URL, OTHER)))
        finally:
            self.active -= 1
            self.timeline.append(("end", agent.name))


def numbered_sentences(script):
    """{number: sentence} from the [S<n>] labels the agents receive."""
    return {int(n): body.strip() for n, body in re.findall(r"\[S(\d+)\] ([^\[]*)", script)}


def claims_for(script, quotes):
    """Fake extraction: name the sentence holding each quote (smart quotes folded)."""
    fold = lambda t: t.replace("“", '"').replace("”", '"')
    out, used = [], set()
    for q in quotes:
        for n, body in numbered_sentences(script).items():
            if fold(q) in fold(body) and (n, q) not in used:
                used.add((n, q))
                clause = None if fold(q) == fold(body) else q
                out.append(dict(sentences=[n], clause=clause, claim=q))
                break
    return out


def run(runner, text=SCRIPT, **kw):
    return asyncio.run(agentic.run_agentic(text, runner, **kw))


class AgenticTests(unittest.TestCase):
    def setUp(self):
        self.saved = agentic.CHECK_BATCH, agentic.CRITIC_BATCH

    def tearDown(self):
        agentic.CHECK_BATCH, agentic.CRITIC_BATCH = self.saved

    def test_three_roles_anchor_and_confirm(self):
        runner = Agents()
        out = run(runner)
        names = [n for n, _ in runner.calls]
        self.assertEqual(names[0], "Claim Extractor")
        self.assertEqual(sorted(names[1:]), ["Critic", "Fact Checker"])
        extract = runner.calls[0][1]
        self.assertEqual(set(extract), {"script", "context_before"})
        self.assertEqual(len(out.findings), 4)
        start = SCRIPT.index("Florida")
        florida = next(f for f in out.findings if f.quote.startswith("Florida"))
        self.assertEqual((florida.start, florida.end), (start, start + len("Florida has “many” lakes.")))
        self.assertTrue(all(f.agreement == "confirmed" for f in out.findings))
        self.assertTrue(out.complete)
        kinds = {u.text: k for u, k, _ in quick.uncovered_units(out)}
        self.assertEqual(kinds, {"I love boats.": "no-claim"})
        report = agentic.render_agentic(out, "receipt")
        self.assertIn("three-agent check", report)
        self.assertIn("**Critic — Supported**", report)

    def test_critic_is_blind_and_runs_alongside_checkers(self):
        runner = Agents(delay=0.05)
        run(runner)
        for name, data in runner.calls[1:]:
            self.assertEqual(set(data), {"script", "claims"})
            for item in data["claims"]:
                self.assertEqual(set(item), {"id", "claim", "sentences"})
        # Both research roles start before either finishes.
        research = runner.timeline[2:]
        self.assertEqual([kind for kind, _ in research[:2]], ["start", "start"])

    def test_disagreements_and_resolution(self):
        runner = Agents(
            checks={"The canal opened in 1829.": ("Contradicted", URL),
                    "It is 22 miles long.": ("Insufficient evidence", URL),
                    "The river is 2,000 miles long.": ("Supported", URL)},
            critic={"The canal opened in 1829.": ("Supported", URL),
                    "It is 22 miles long.": ("Contradicted", URL),
                    "The river is 2,000 miles long.": ("Misleading", URL)})
        out = run(runner)
        by = {f.quote: f for f in out.findings}
        self.assertEqual(by["The canal opened in 1829."].agreement, "disputed")
        # The Critic works from memory, so it never overrides an unsure Fact Checker.
        self.assertEqual(by["It is 22 miles long."].agreement, "unconfirmed")
        self.assertEqual(by["It is 22 miles long."].final_verdict, "Insufficient evidence")
        self.assertEqual(by["The river is 2,000 miles long."].agreement, "disputed")
        self.assertIn("· Disputed", agentic.render_agentic(out, "r"))

    def test_claims_are_numbered_by_position_when_parts_finish_out_of_order(self):
        class SlowFirst(Agents):
            async def __call__(self, agent, payload, max_turns):
                if agent is agentic.extractor and "1829" in json.loads(payload)["script"]:
                    await asyncio.sleep(0.05)
                return await super().__call__(agent, payload, max_turns)
        with patch.object(agentic, "SINGLE_CALL_CHARS", 10), patch.object(agentic, "PART_UNITS", 1):
            out = run(SlowFirst())
        self.assertGreater(len(out.parts), 1)
        starts = [f.start for f in out.findings if f.start is not None]
        self.assertGreater(len(starts), 1)
        self.assertEqual(starts, sorted(starts))
        self.assertEqual([f.id for f in out.findings], [f"C{i}" for i in range(1, len(out.findings) + 1)])

    def test_a_claim_repeated_in_outline_and_script_is_checked_once(self):
        text = ("Outline: The canal opened in 1829.\n\nScript:\n\nThe canal opened in 1829. "
                "It is 22 miles long.\n")
        runner = Agents(quotes=["The canal opened in 1829.", "The canal opened in 1829.", "It is 22 miles long."])
        out = run(runner, text)
        canal = [f for f in out.findings if f.quote == "The canal opened in 1829."]
        self.assertEqual(len(canal), 1)
        self.assertEqual(canal[0].start, text.rindex("The canal opened in 1829."))
        checked = [i["claim"] for n, d in runner.calls if n == "Fact Checker" for i in d["claims"]]
        self.assertEqual(checked.count("The canal opened in 1829."), 1)

    def test_careful_mode_uses_medium_reasoning_for_fact_checkers_only(self):
        self.assertEqual(agentic.careful_checker.model_settings.reasoning.effort, "medium")
        self.assertEqual(agentic.careful_checker.model_settings.extra_body, {"max_tool_calls": 2})
        seen = []

        class Record(Agents):
            async def __call__(self, agent, payload, max_turns):
                seen.append((agent.name, agent.model_settings.reasoning.effort))
                return await super().__call__(agent, payload, max_turns)
        out = run(Record(), careful=True)
        self.assertIn(("Fact Checker", "medium"), seen)
        self.assertIn(("Critic", "low"), seen)
        self.assertIn("three-agent check, careful", agentic.render_agentic(out, "r"))
        self.assertTrue(out.complete)

    def test_agreement_rule(self):
        backs = [{"observed": True, "stance": "supports"}]
        against = [{"observed": True, "stance": "contradicts"}]
        rule = agentic.agreement
        self.assertEqual(rule("Supported", backs, {"verdict": "Supported"}), "confirmed")
        self.assertEqual(rule("Supported", [], {"verdict": "Supported"}), "agreed")
        # A source that contradicts the verdict does not confirm it.
        self.assertEqual(rule("Supported", against, {"verdict": "Supported"}), "agreed")
        self.assertEqual(rule("Contradicted", against, {"verdict": "Misleading"}), "confirmed")
        self.assertEqual(rule("Misleading", against, {"verdict": "Supported"}), "disputed")
        self.assertEqual(rule("Supported", backs, {"verdict": "Insufficient evidence"}), "sourced")
        self.assertEqual(rule("Supported", [], {"verdict": "Insufficient evidence"}), "unconfirmed")
        self.assertEqual(rule("Insufficient evidence", [], {"verdict": "Insufficient evidence"}), "confirmed")
        self.assertIn("Both agents agree", quick.LABEL["agreed"])

    def test_duplicates_keep_a_placed_claim_and_label_the_repeat(self):
        text = "The canal opened in 1829.\n\nRecap: The canal opened in 1829.\n"
        quote = "The canal opened in 1829."

        class Paraphrase(Agents):  # an unplaced paraphrase listed first
            async def __call__(self, agent, payload, max_turns):
                if agent is agentic.extractor:
                    script = json.loads(payload)["script"]
                    named = numbered_sentences(script)
                    return result(dict(claims=[dict(sentences=[], clause=None, claim=quote)]
                                       + [dict(sentences=[n], clause=None if body == quote else quote,
                                               claim=quote) for n, body in sorted(named.items())]))
                return await super().__call__(agent, payload, max_turns)
        out = run(Paraphrase(quotes=[quote]), text)
        self.assertEqual(len(out.findings), 1)
        self.assertEqual(out.findings[0].start, text.rindex(quote))
        rows = {u.start: (kind, why) for u, kind, why in quick.uncovered_units(out)}
        self.assertEqual(rows[0], ("repeat", "Same claim as C1, checked there."))
        # A placed claim at offset 0 beats an unplaced copy.
        out = run(Paraphrase(quotes=[quote]), quote + "\n")
        self.assertEqual([f.start for f in out.findings], [0])

    def test_named_sentences_are_trusted_and_missing_ones_matched(self):
        class Numbers(Agents):
            async def __call__(self, agent, payload, max_turns):
                if agent is agentic.extractor:
                    return result(dict(claims=[
                        # A resolved reference on its sentence stays, despite weak overlap.
                        dict(sentences=[2], clause=None, claim="The canal is 22 miles long."),
                        # A named sentence is kept even when another shares more words.
                        dict(sentences=[3], clause=None, claim="The canal on the river opened in 1829."),
                        # No usable number: matched by wording when it clearly fits...
                        dict(sentences=[99], clause=None, claim="The river is 2,000 miles long."),
                        # ...and unplaced when nothing fits.
                        dict(sentences=[], clause=None, claim="Penguins live in Antarctica.")]))
                return await super().__call__(agent, payload, max_turns)
        out = run(Numbers())
        by = {f.claim: f for f in out.findings}
        self.assertEqual(by["The canal is 22 miles long."].quote, "It is 22 miles long.")
        self.assertEqual(by["The canal on the river opened in 1829."].quote, "I love boats.")
        self.assertEqual(by["The river is 2,000 miles long."].start, SCRIPT.index("The river"))
        self.assertIsNone(by["Penguins live in Antarctica."].start)
        self.assertEqual(out.placement, {"named": 2, "moved": 1, "unplaced": 1})

    def test_a_short_sentence_with_the_claims_names_is_not_moved(self):
        text = ("Virginia to Chicago? No problem! Detroit to Miami? It is doable! "
                "You could take a boat on the Great Loop route to Miami.\n")
        claim = "It is possible to travel by boat from Detroit to Miami using the Great Loop route."

        class Short(Agents):
            async def __call__(self, agent, payload, max_turns):
                if agent is agentic.extractor:
                    return result(dict(claims=[dict(sentences=[3], clause=None, claim=claim)]))
                return await super().__call__(agent, payload, max_turns)
        out = run(Short(), text)
        self.assertEqual(out.findings[0].quote, "Detroit to Miami?")
        self.assertEqual(out.placement["moved"], 0)

    def test_a_clause_narrows_the_highlight_and_is_sent_as_the_quote(self):
        text = "The canal opened in 1829 and the river is 2,000 miles long.\n"
        runner = Agents(quotes=["the river is 2,000 miles long."])
        out = run(runner, text)
        self.assertEqual(out.findings[0].start, text.index("the river"))
        checked = [i for n, d in runner.calls if n == "Fact Checker" for i in d["claims"]]
        self.assertEqual(checked[0]["quote"], "the river is 2,000 miles long.")
        self.assertEqual(checked[0]["sentences"], [1])

    def test_each_batch_sees_only_the_script_sections_of_its_claims(self):
        agentic.CHECK_BATCH = 1
        runner = Agents()
        with patch.object(agentic, "SINGLE_CALL_CHARS", 10), patch.object(agentic, "PART_UNITS", 1):
            out = run(runner)
        self.assertGreater(len(out.parts), 1)
        for name, data in runner.calls:
            if name == "Fact Checker":
                (item,) = data["claims"]
                shown = numbered_sentences(data["script"])
                self.assertTrue(set(item["sentences"]) <= set(shown))
                self.assertLess(len(shown), 5)

    def test_outline_lines_repeating_checked_claims_are_labelled_repeats(self):
        def finding(cid, start, quote, claim):
            return quick.Finding(cid, 0, start, start + len(quote), quote, claim, "Supported", "",
                                 None, [], True)
        found = [finding("C1", 100, "Work on this one began in 1830 and was completed in 1834",
                         "Work on the Delaware and Raritan Canal began in 1830 and was completed in 1834."),
                 finding("C2", 200, "with desire for such a canal going back to the 1690s",
                         "Desire for a canal like the Delaware and Raritan Canal dates back to the 1690s."),
                 finding("C3", 300, "Why do so many graduate without speaking French?",
                         "Many graduates cannot speak French.")]
        ids = lambda text: [f.id for f in quick.repeat_of(text, found)]
        self.assertEqual(ids("Delaware and Raritan Canal - Work began in 1830 and was completed in 1834"), ["C1"])
        self.assertEqual(ids("Delaware and Raritan Canal - work began in 1830, completed in 1834 "
                             "(Envisioned in 1690s)"), ["C1", "C2"])
        self.assertEqual(ids("Why do so many graduate without speaking French?"), ["C3"])  # exact copy
        self.assertEqual(ids("Delaware and Raritan Canal - Work began in 1831 and was completed in 1834"), [])
        self.assertEqual(ids("TALK ABOUT THE DELAWARE AND RARITAN CANAL WORK"), [])
        self.assertEqual(ids("Talk about the canal"), [])

    def test_an_empty_account_is_not_treated_as_a_rate_limit(self):
        import openai

        class Broke(Agents):
            async def __call__(self, agent, payload, max_turns):
                raise openai.RateLimitError("quota", response=_response(429),
                                            body={"code": "insufficient_quota"})
        with patch("sys.stderr", new=io.StringIO()) as err:
            out = run(Broke())
        self.assertNotIn("retrying", err.getvalue())
        self.assertEqual(out.problems, ["your OpenAI account is out of credit or over its spending limit"])

    def test_cost_settings_and_readout(self):
        self.assertEqual(agentic.critic.tools, [])
        self.assertEqual(agentic.critic.model_settings.reasoning.effort, "low")
        self.assertEqual(agentic.extractor.model_settings.reasoning.effort, "low")
        self.assertEqual(agentic.fact_checker.model_settings.extra_body, {"max_tool_calls": 2})
        self.assertEqual(agentic.fact_checker.model_settings.reasoning.effort, "low")
        usage = type("U", (), {"input_tokens": 10_000, "output_tokens": 2_000,
                               "input_tokens_details": type("D", (), {"cached_tokens": 0})()})()
        response = type("R", (), {"usage": usage, "output": [type("W", (), {"type": "web_search_call"})()]})()
        cost = quick.call_cost(type("Res", (), {"raw_responses": [response]})(), "gpt-6.2-sol")
        self.assertAlmostEqual(cost, 0.02 + 0.02 + 0.01)

    def test_batches_and_concurrency(self):
        agentic.CHECK_BATCH, agentic.CRITIC_BATCH = 1, 2
        runner = Agents()
        out = run(runner, concurrency=3)
        names = [n for n, _ in runner.calls]
        self.assertEqual((names.count("Fact Checker"), names.count("Critic")), (4, 2))
        self.assertEqual(out.calls_used, 7)
        self.assertLessEqual(runner.peak, 3)
        self.assertGreater(runner.peak, 1)

    def test_missing_answers_are_retried_then_incomplete(self):
        runner = Agents(drop_check={"It is 22 miles long."}, drop_review={"The canal opened in 1829."})
        out = run(runner)
        by = {f.quote: f for f in out.findings}
        self.assertIsNone(by["It is 22 miles long."].verdict)
        self.assertIn("Not checked", by["It is 22 miles long."].explanation)
        self.assertEqual(by["It is 22 miles long."].agreement, "failed")
        self.assertEqual(by["The canal opened in 1829."].agreement, "failed")
        names = [n for n, _ in runner.calls]
        self.assertEqual((names.count("Fact Checker"), names.count("Critic")), (2, 2))
        self.assertFalse(out.complete)
        self.assertIn("Not checked", agentic.render_agentic(out, "r"))

    def test_extractor_failure_and_call_limit(self):
        out = run(Agents(fail={"Claim Extractor"}))
        self.assertFalse(out.complete)
        self.assertEqual(len(out.failed_parts), 1)
        # Research is prioritized: with room for only the checks, reviews are skipped.
        agentic.CHECK_BATCH, agentic.CRITIC_BATCH = 2, 2
        runner = Agents()
        out = run(runner, call_limit=3)
        self.assertEqual([n for n, _ in runner.calls].count("Critic"), 0)
        self.assertTrue(all(f.verdict and f.agreement == "skipped" for f in out.findings))
        self.assertFalse(out.complete)
        with self.assertRaises(WorkflowError):
            run(runner, call_limit=500)

    def test_cancel_stops_research_calls(self):
        """Cancelling during research leaves no paid calls running."""
        runner = Agents(delay=0.01)
        slow = Agents(delay=5)

        async def call(agent, payload, max_turns):
            return await (runner if agent is agentic.extractor else slow)(agent, payload, max_turns)

        async def go():
            task = asyncio.create_task(agentic.run_agentic(SCRIPT, call))
            while len(slow.calls) < 2:
                await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        self.assertEqual(asyncio.run(go()), [])
        self.assertEqual(slow.active, 0)

    def test_check_retry_is_never_starved_by_the_critic(self):
        runner = Agents(drop_check={"It is 22 miles long."})
        out = run(runner, call_limit=3)  # extraction + check + retry; no room for a review
        names = [n for n, _ in runner.calls]
        self.assertEqual((names.count("Fact Checker"), names.count("Critic")), (2, 0))
        self.assertIn("returned no answer", next(f for f in out.findings if f.quote.startswith("It is")).explanation)

    def test_two_claims_from_one_repeated_sentence_stay_together(self):
        text = "The canal opened in 1829 and cost $2 million.\n\nRecap: The canal opened in 1829 and cost $2 million.\n"
        quote = "The canal opened in 1829 and cost $2 million."
        placer = quick.Placer(text)
        first = placer.place(quote, "The canal opened in 1829.")
        second = placer.place(quote, "The canal cost $2 million.")
        self.assertEqual(first, second)
        self.assertEqual(first[0], 0)
        # The identical claim again is a repetition: it moves to the later occurrence.
        self.assertEqual(placer.place(quote, "The canal cost $2 million.")[0], text.rindex(quote))

    def test_labels_when_the_critic_answers_first_or_the_check_fails(self):
        from webapp.serialize import quick_json
        state = quick.QuickRun(SCRIPT, parts=quick.split_parts(SCRIPT, 10**9))
        state.mode = "agentic"
        f = quick.Finding("C1", 0, 0, 25, QUOTES[0], QUOTES[0], None, "Checking this claim…", None, [],
                          True, second={"verdict": "Contradicted", "explanation": "x", "sources": []},
                          agreement="pending")
        state.findings = [f]
        live = quick_json(state, SCRIPT, live=True)["comments"][0]
        self.assertEqual(live["status"], "pending")
        self.assertNotIn("still running", live["review"]["assessment"])
        f.agreement = "failed"
        state.finished = True
        final = quick_json(state, SCRIPT)["comments"][0]
        self.assertEqual(final["status"], "incomplete")
        self.assertIn("fact check did not finish", final["review"]["assessment"])
        self.assertIn("fact check did not finish", agentic.render_agentic(state, "r"))
        # A resolved claim shows the Critic's explanation with its verdict.
        f.verdict, f.agreement = "Insufficient evidence", "resolved"
        f.second["sources"] = [{"title": "S", "url": URL, "stance": "contradicts", "note": "n", "observed": True}]
        resolved = quick_json(state, SCRIPT)["comments"][0]
        self.assertEqual((resolved["verdict"], resolved["explanation"]), ("Contradicted", "x"))

    def test_rate_limits_are_waited_out_within_one_call(self):
        import openai

        class RateLimited(Agents):
            failures = 2

            async def __call__(self, agent, payload, max_turns):
                if agent is agentic.fact_checker and self.failures:
                    self.failures -= 1
                    raise openai.RateLimitError("slow down", response=_response(429), body=None)
                return await super().__call__(agent, payload, max_turns)

        runner = RateLimited()
        with patch.object(quick, "BACKOFF_SECONDS", (0, 0)), patch("sys.stderr", new=io.StringIO()) as err:
            out = run(runner)
        self.assertTrue(out.complete)
        self.assertEqual(out.calls_used, 3)  # the waits cost no extra calls
        self.assertIn("RateLimitError; retrying", err.getvalue())
        self.assertNotIn("slow down", err.getvalue())

    def test_a_persistent_failure_names_its_cause(self):
        from webapp.serialize import quick_json
        with patch.object(quick, "BACKOFF_SECONDS", (0, 0)), patch("sys.stderr", new=io.StringIO()):
            out = run(Agents(fail={"Fact Checker"}))
        self.assertFalse(out.complete)
        self.assertEqual(out.problems, ["Fact Checker failed (RuntimeError)"])
        self.assertEqual(quick_json(out, SCRIPT)["problems"], out.problems)
        self.assertIn("rate limit", quick.plain_reason("Critic failed (RateLimitError)."))
        self.assertEqual(quick.plain_reason("Call limit reached."), "the AI call limit ran out")

    def test_time_estimate(self):
        state = quick.QuickRun("A" * 9000, parts=quick.split_parts("A" * 9000, 10**9), started=0.0)
        state.stages = {"extracted": None}
        early, left = agentic.time_estimate(state, now=5)
        self.assertTrue(1 <= early < 10 and left > 100)
        self.assertTrue(90 < agentic.time_estimate(state, now=10_000)[0] < 100)
        state.finished = True
        self.assertEqual(agentic.time_estimate(state), (100, 0))


if __name__ == "__main__":
    unittest.main()
