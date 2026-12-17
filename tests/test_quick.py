import asyncio
import json
import unittest

import quick
from tests.test_workflow import Obj, URL, result, search
from validation import WorkflowError

OTHER = "https://example.org/other"
SCRIPT = ("The canal opened in 1829. It is 22 miles long.\n\n"
          "I love boats.\n\n"
          "The river is 2,000 miles long. Florida has “many” lakes.\n")


def claim(quote, verdict="Supported", url=URL, text=None):
    sources = [] if url is None else [dict(title="T", url=url, stance="supports", note="n")]
    return dict(quote=quote, claim=text or quote, verdict=verdict, explanation="e",
                correction=None if verdict == "Supported" else "fix", sources=sources)


class Scripted:
    """Fake runner. `check` maps a part's first words to claims. The batched second
    check answers each claim by quote from `opinions` (default Supported)."""
    def __init__(self, check, opinions=None, fail=(), seen=(URL,), drop=()):
        self.check, self.opinions, self.fail, self.seen = check, opinions or {}, set(fail), seen
        self.drop = set(drop)
        self.calls, self.active, self.peak = [], 0, 0

    async def __call__(self, agent, payload, max_turns):
        data = json.loads(payload)
        self.calls.append((agent.name, data))
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.01)
            if agent.name == "Quick Checker":
                key = next(k for k in self.check if data["script"].startswith(k))
                if key in self.fail:
                    raise RuntimeError("boom")
                return result(dict(claims=self.check[key]), search(urls=self.seen))
            opinions, urls = [], []
            for item in data["claims"]:
                if item["quote"] in self.drop:
                    continue
                verdict, url = self.opinions.get(item["quote"], ("Supported", URL))
                urls.append(url)
                opinions.append(dict(id=item["id"], verdict=verdict, explanation="second",
                                     sources=[dict(title="S", url=url, stance="supports", note="n")]))
            return result(dict(opinions=opinions), search(urls=tuple(urls) or (URL,)))
        finally:
            self.active -= 1


def run(runner, text=SCRIPT, **kw):
    return asyncio.run(quick.run_quick(text, runner, **kw))


class QuickTests(unittest.TestCase):
    def setUp(self):
        self.saved = quick.PART_UNITS, quick.SINGLE_CALL_CHARS, quick.OPINION_BATCH
        # Force three parts (one per paragraph) so splitting paths are exercised.
        quick.PART_UNITS, quick.SINGLE_CALL_CHARS = 1, 10

    def tearDown(self):
        quick.PART_UNITS, quick.SINGLE_CALL_CHARS, quick.OPINION_BATCH = self.saved

    def test_short_script_is_one_call(self):
        quick.SINGLE_CALL_CHARS = 30_000
        runner = Scripted({"The canal": [claim("The canal opened in 1829."),
                                         claim('Florida has "many" lakes.')]})
        out = run(runner)
        self.assertEqual(len(out.parts), 1)
        self.assertEqual([n for n, _ in runner.calls], ["Quick Checker"])
        self.assertEqual(runner.calls[0][1], {"script": SCRIPT.rstrip("\n"), "context_before": ""})
        self.assertTrue(out.complete)

    def test_anchoring_folds_typography_and_keeps_unplaced_quotes(self):
        runner = Scripted({
            "The canal": [claim("The canal opened in 1829."), claim("It is 22 miles long.")],
            "I love": [],
            "The river": [claim('Florida has "many" lakes.'), claim("Invented quote.")]})
        out = run(runner)
        spans = {f.quote: (f.start, f.end) for f in out.findings}
        start = SCRIPT.index("Florida")
        self.assertEqual(spans['Florida has "many" lakes.'], (start, start + len("Florida has “many” lakes.")))
        self.assertEqual(spans["It is 22 miles long."][0], SCRIPT.index("It is"))
        self.assertEqual(spans["Invented quote."], (None, None))
        self.assertTrue(out.complete)
        kinds = {u.text: kind for u, kind, _ in quick.uncovered_units(out)}
        self.assertEqual(kinds["I love boats."], "no-claim")
        self.assertEqual(kinds["The river is 2,000 miles long."], "unplaced")

    def test_long_script_parts_get_context(self):
        runner = Scripted({"The canal": [], "I love": [], "The river": []})
        out = run(runner)
        self.assertEqual(len(out.parts), 3)
        third = next(d for n, d in runner.calls if d["script"].startswith("The river"))
        self.assertIn("The canal opened", third["context_before"])

    def test_sources_marked_by_own_search_and_unsafe_urls_dropped(self):
        runner = Scripted({"The canal": [claim("The canal opened in 1829.", url=OTHER),
                                         claim("It is 22 miles long.", url="javascript:alert(1)")],
                           "I love": [], "The river": []})
        out = run(runner)
        first, second = out.findings
        self.assertEqual([s["observed"] for s in first.sources], [False])
        self.assertEqual(second.sources, [])
        # Supported claims are not re-checked; unverified sources are only labeled.
        self.assertFalse(first.needs_second or second.needs_second)
        self.assertEqual([n for n, _ in runner.calls].count("Second Opinion"), 0)

    def test_one_blind_batched_second_check(self):
        runner = Scripted(
            {"The canal": [claim("The canal opened in 1829.", "Contradicted"),
                           claim("It is 22 miles long.", "Misleading")],
             "I love": [],
             "The river": [claim("The river is 2,000 miles long.", "Insufficient evidence", url=None),
                           claim('Florida has "many" lakes.', "Contradicted")]},
            opinions={"The canal opened in 1829.": ("Supported", URL),
                      "It is 22 miles long.": ("Insufficient evidence", URL),
                      'Florida has "many" lakes.': ("Contradicted", OTHER)})
        out = run(runner)
        seconds = [d for n, d in runner.calls if n == "Second Opinion"]
        self.assertEqual(len(seconds), 1)
        self.assertEqual(len(seconds[0]["claims"]), 3)
        for item in seconds[0]["claims"]:
            self.assertEqual(set(item), {"id", "claim", "quote", "context"})
        self.assertNotIn("Contradicted", json.dumps(seconds))
        by = {f.quote: f for f in out.findings}
        self.assertEqual(by["The canal opened in 1829."].agreement, "disputed")
        self.assertEqual(by["It is 22 miles long."].agreement, "unconfirmed")
        self.assertEqual(by['Florida has "many" lakes.'].agreement, "confirmed")
        self.assertEqual(by["The river is 2,000 miles long."].agreement, "not_needed")
        self.assertTrue(out.complete)
        report = quick.render_quick(out, "receipt")
        self.assertIn("· Disputed", report)
        self.assertIn("Independent checks disagree", report)

    def test_missing_second_answer_is_failed_and_incomplete(self):
        runner = Scripted({"The canal": [claim("The canal opened in 1829.", "Contradicted")],
                           "I love": [], "The river": []}, drop={"The canal opened in 1829."})
        out = run(runner)
        self.assertEqual(out.findings[0].agreement, "failed")
        self.assertFalse(out.complete)

    def test_failed_part_is_retried_then_reported_incomplete(self):
        runner = Scripted({"The canal": [], "I love": [], "The river": []}, fail={"The river"})
        out = run(runner)
        self.assertFalse(out.complete)
        self.assertEqual(list(out.failed_parts), [2])
        self.assertEqual(sum(1 for n, d in runner.calls if d.get("script", "").startswith("The river")), 2)
        kinds = {u.text: kind for u, kind, _ in quick.uncovered_units(out)}
        self.assertEqual(kinds["The river is 2,000 miles long."], "unaccounted")
        self.assertIn("INCOMPLETE", quick.render_quick(out, "r"))

    def test_concurrency_and_call_limit(self):
        check = {"The canal": [claim("The canal opened in 1829.", "Contradicted"),
                               claim("It is 22 miles long.", "Misleading")],
                 "I love": [], "The river": []}
        runner = Scripted(check)
        run(runner, concurrency=1)
        self.assertEqual(runner.peak, 1)
        runner = Scripted(check)
        run(runner, concurrency=3)
        self.assertGreater(runner.peak, 1)
        # Batches of one: four calls allow one second check; the other is skipped.
        quick.OPINION_BATCH = 1
        runner = Scripted(check)
        out = run(runner, call_limit=4)
        self.assertEqual([f.agreement for f in out.findings], ["disputed", "skipped"])
        self.assertFalse(out.complete)
        self.assertLessEqual(out.calls_used, 4)
        with self.assertRaises(WorkflowError):
            run(runner, call_limit=2)
        with self.assertRaises(WorkflowError):
            run(runner, concurrency=0)

    def test_regressions_from_review(self):
        # Case folding that expands a character keeps offsets aligned.
        text = "Die Straße ist lang. The ‘Erie’ Canal opened."
        start, end = quick.anchor(text, "the 'erie' canal opened.")
        self.assertEqual(text[start:end], "The ‘Erie’ Canal opened.")
        # Repeated quotes anchor to successive occurrences.
        script = "It was big. It was big.\n"
        quick.SINGLE_CALL_CHARS = 30_000
        runner = Scripted({"It was": [claim("It was big."), claim("It was big.")]})
        out = run(runner, script)
        self.assertEqual([f.start for f in out.findings], [0, 12])
        # Opened pages and failed searches never count as observed.
        opened = Obj(type="web_search_call", id="w", status="completed",
                     action=Obj(type="open_page", url="https://invented.example/x", sources=None))
        failed = search(status="failed", urls=("https://invented.example/y",))
        self.assertEqual(quick.observed_urls(result({}, opened, failed)), set())
        # Agreement without an observed second-check source is not confirmation.
        unseen = {"verdict": "Supported", "sources": [{"observed": False}]}
        self.assertEqual(quick.reconcile("Supported", unseen), "unconfirmed")

    def test_cancel_stops_second_opinions(self):
        started = []

        class Slow(Scripted):
            async def __call__(self, agent, payload, max_turns):
                if agent.name == "Second Opinion":
                    started.append(1)
                    await asyncio.sleep(5)
                return await super().__call__(agent, payload, max_turns)

        runner = Slow({"The canal": [claim("The canal opened in 1829.", "Contradicted")],
                       "I love": [], "The river": []})

        async def go():
            task = asyncio.create_task(quick.run_quick(SCRIPT, runner))
            while not started:
                await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        self.assertEqual(asyncio.run(go()), [])


    def test_time_estimate_progresses_and_never_reaches_100_early(self):
        text = "A" * 9000
        state = quick.QuickRun(text, parts=quick.split_parts(text, 10**9), started=0.0)
        early, left = quick.time_estimate(state, now=10)
        self.assertTrue(1 <= early < 10 and 150 < left < 250)
        later, _ = quick.time_estimate(state, now=150)
        self.assertGreater(later, early)
        late, left = quick.time_estimate(state, now=10_000)  # Running far over the estimate.
        self.assertEqual(late, 99)
        self.assertGreater(left, 0)
        # Once the check call ends, the estimate uses the real time and flagged count.
        state.checked_at = 160.0
        state.findings = [quick.Finding("Q1", 0, 0, 1, "q", "c", "Contradicted", "e", None, [], True)]
        percent, left = quick.time_estimate(state, now=165)
        self.assertTrue(80 < percent < 99 and 0 < left < 30)
        state.finished = True
        self.assertEqual(quick.time_estimate(state), (100, 0))


if __name__ == "__main__":
    unittest.main()
