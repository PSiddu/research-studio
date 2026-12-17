import assert from "node:assert/strict";
import { test } from "node:test";
import { diffRange, liveView, mergeResults, normalizeNewlines, paragraphAt, shiftComments } from "./anchors.ts";
import type { DocComment, ServerComment } from "./types.ts";

function server(id: string, start: number, wording: string, verdict: ServerComment["verdict"] = "Supported"): ServerComment {
  return {
    id, start, end: start + wording.length, wording, assertion: wording, unit_id: "U1", paragraph: 1,
    status: "reviewed", verdict, explanation: "x", correction: null, evidence: [], review: null,
  };
}

function comment(id: string, start: number, wording: string, verdict: ServerComment["verdict"] = "Supported"): DocComment {
  return { ...server(id, start, wording, verdict), key: id, outdated: false, resolved: false, thread: [] };
}

const TEXT = "Intro line.\nParis is in France. Rome is in Italy.\nEnd.";
const PARIS = comment("a", 12, "Paris is in France.");
const ROME = comment("b", 32, "Rome is in Italy.");

test("diffRange finds the single changed region", () => {
  assert.deepEqual(diffRange("abcdef", "abXYef"), { start: 2, oldEnd: 4, newEnd: 4 });
  assert.deepEqual(diffRange("abc", "abc!"), { start: 3, oldEnd: 3, newEnd: 4 });
});

test("typing before a comment shifts it; typing after leaves it", () => {
  const before = "New intro. " + TEXT;
  const [paris, rome] = shiftComments([PARIS, ROME], TEXT, before);
  assert.equal(before.slice(paris.start, paris.end), PARIS.wording);
  assert.equal(before.slice(rome.start, rome.end), ROME.wording);
  assert.equal(paris.outdated, false);
  const after = TEXT + " More.";
  assert.deepEqual(shiftComments([PARIS], TEXT, after)[0], PARIS);
});

test("editing inside a comment marks it outdated", () => {
  const edited = TEXT.replace("France", "Spain");
  const [paris, rome] = shiftComments([PARIS, ROME], TEXT, edited);
  assert.equal(paris.outdated, true);
  assert.equal(edited.slice(paris.start, paris.end), "Paris is in Spain.");
  assert.equal(rome.outdated, false);
  assert.equal(edited.slice(rome.start, rome.end), ROME.wording);
});

test("deleting a sentence leaves an outdated zero-length anchor", () => {
  const edited = TEXT.replace("Paris is in France. ", "");
  const [paris] = shiftComments([PARIS], TEXT, edited);
  assert.equal(paris.outdated, true);
  assert.ok(paris.end >= paris.start);
});

test("paragraphAt returns the enclosing line", () => {
  const range = paragraphAt(TEXT, 20);
  assert.equal(TEXT.slice(range.start, range.end), "Paris is in France. Rome is in Italy.");
  assert.equal(TEXT.slice(paragraphAt(TEXT, 0).start, paragraphAt(TEXT, 0).end), "Intro line.");
});

test("mergeResults replaces a paragraph and carries the discussion forward", () => {
  const discussed = { ...PARIS, verdict: "Contradicted" as const, thread: [{ role: "user" as const, content: "Really?" }] };
  const outside = comment("z", 0, "Intro line.");
  const range = paragraphAt(TEXT, 12);
  const sent = TEXT.slice(range.start, range.end);
  const fresh = [server("C1", 0, "Paris is in France."), server("C2", 20, "Rome is in Italy.")];
  assert.equal(sent.slice(20, 37), "Rome is in Italy.");
  const merged = mergeResults([outside, discussed, ROME], [], range, range.start, "job1", fresh, []);
  assert.deepEqual(merged.comments.map((c) => c.key), ["z", "job1-C1", "job1-C2"]);
  const paris = merged.comments[1];
  assert.equal(TEXT.slice(paris.start, paris.end), "Paris is in France.");
  assert.equal(paris.thread[0].content, "Really?");
  assert.equal(paris.thread.at(-1)?.content, "Re-checked: Contradicted → Supported.");
});

test("a re-check that drops a discussed claim keeps the discussion, resolved", () => {
  const discussed = { ...PARIS, thread: [{ role: "user" as const, content: "Source?" }] };
  const range = paragraphAt(TEXT, 12);
  const merged = mergeResults([discussed, ROME], [], range, range.start, "j", [], []);
  assert.equal(merged.comments.length, 1);
  assert.equal(merged.comments[0].key, "a");
  assert.equal(merged.comments[0].resolved, true);
  assert.equal(merged.comments[0].thread[0].content, "Source?");
});

test("normalizeNewlines converts Windows and old Mac line endings", () => {
  assert.equal(normalizeNewlines("a\r\nb\rc\n"), "a\nb\nc\n");
});

test("liveView swaps in preliminary comments without touching stored ones", () => {
  const discussed = { ...PARIS, thread: [{ role: "user" as const, content: "Hm" }] };
  const outside = comment("z", 0, "Intro line.");
  const range = paragraphAt(TEXT, 12);
  const pending = { ...server("C1", 0, "Paris is in France."), status: "pending" as const, verdict: null, preliminary: true };
  const view = liveView([outside, discussed], [], range, range.start, "job1", [pending], []);
  assert.deepEqual(view.comments.map((c) => c.key), ["z", "job1-C1"]);
  assert.equal(view.comments[1].start, 12);
  assert.equal(discussed.thread.length, 1);
});
