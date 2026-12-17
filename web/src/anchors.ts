// Keep comment anchors attached to the right text while the author edits.
import type { Anchored, DocComment, ServerComment, ServerSkipped, Skip } from "./types.ts";

export function normalizeNewlines(text: string): string {
  return text.replace(/\r\n?/g, "\n");
}

export interface Change {
  start: number;
  oldEnd: number;
  newEnd: number;
}

/** The single changed region between two strings (common prefix and suffix). */
export function diffRange(before: string, after: string): Change {
  const min = Math.min(before.length, after.length);
  let start = 0;
  while (start < min && before[start] === after[start]) start++;
  let tail = 0;
  while (
    tail < min - start &&
    before[before.length - 1 - tail] === after[after.length - 1 - tail]
  ) tail++;
  return { start, oldEnd: before.length - tail, newEnd: after.length - tail };
}

/** Move an anchor through an edit. Overlapping edits stretch or shrink it. */
export function moveAnchor<T extends Anchored>(item: T, change: Change): T {
  const delta = change.newEnd - change.oldEnd;
  if (item.end <= change.start) return item;
  if (item.start >= change.oldEnd) {
    return { ...item, start: item.start + delta, end: item.end + delta };
  }
  const start = Math.min(item.start, change.start);
  const end = Math.max(start, item.end > change.oldEnd ? item.end + delta : change.newEnd);
  return { ...item, start, end };
}

export function shiftComments(comments: DocComment[], before: string, after: string): DocComment[] {
  if (before === after) return comments;
  const change = diffRange(before, after);
  return comments.map((comment) => {
    const moved = moveAnchor(comment, change);
    const outdated = moved.outdated || after.slice(moved.start, moved.end) !== moved.wording;
    return moved === comment && outdated === comment.outdated ? comment : { ...moved, outdated };
  });
}

export function shiftSkipped(skipped: Skip[], before: string, after: string): Skip[] {
  if (before === after) return skipped;
  const change = diffRange(before, after);
  return skipped
    .map((item) => moveAnchor(item, change))
    .filter((item) => after.slice(item.start, item.end) === item.text);
}

/** The line (paragraph) around a position. Units never cross line breaks. */
export function paragraphAt(text: string, position: number): Anchored {
  const start = text.lastIndexOf("\n", Math.max(0, position - 1)) + 1;
  const next = text.indexOf("\n", position);
  return { start, end: next === -1 ? text.length : next };
}

function overlap(a: Anchored, b: Anchored): number {
  return Math.max(0, Math.min(a.end, b.end) - Math.max(a.start, b.start));
}

function inside(item: Anchored, range: Anchored): boolean {
  return (item.start >= range.start && item.end <= range.end) || overlap(item, range) > 0;
}

/**
 * What to show while a check of `range` is still running: comments outside the
 * range, plus the live (preliminary) results inside it. Nothing is stored.
 */
export function liveView(
  comments: DocComment[],
  skipped: Skip[],
  range: Anchored,
  base: number,
  prefix: string,
  fresh: ServerComment[],
  freshSkipped: ServerSkipped[],
): { comments: DocComment[]; skipped: Skip[] } {
  const order = (a: Anchored, b: Anchored) => a.start - b.start || a.end - b.end;
  const added = fresh.map((item): DocComment => ({
    ...item, start: item.start + base, end: item.end + base, key: `${prefix}-${item.id}`,
    outdated: false, resolved: false, thread: [],
  }));
  const addedSkips = freshSkipped.map((s) => ({ ...s, start: s.start + base, end: s.end + base, key: `${prefix}-${s.unit_id}` }));
  return {
    comments: [...comments.filter((c) => !inside(c, range)), ...added].sort(order),
    skipped: [...skipped.filter((s) => !inside(s, range)), ...addedSkips].sort(order),
  };
}

/**
 * Replace the comments inside `range` with the results of a check of that range.
 * A new comment inherits the discussion of the old comment it overlaps most.
 */
export function mergeResults(
  comments: DocComment[],
  skipped: Skip[],
  range: Anchored,
  base: number,
  prefix: string,
  fresh: ServerComment[],
  freshSkipped: ServerSkipped[],
): { comments: DocComment[]; skipped: Skip[]; renamed: Record<string, string> } {
  const replaced = comments.filter((c) => inside(c, range));
  const kept = comments.filter((c) => !inside(c, range));
  const used = new Set<string>();
  const renamed: Record<string, string> = {};
  const added = fresh.map((item): DocComment => {
    const placed = { ...item, start: item.start + base, end: item.end + base };
    let previous: DocComment | undefined;
    let best = 0;
    for (const old of replaced) {
      const amount = overlap(old, placed);
      if (amount > best && !used.has(old.key)) {
        best = amount;
        previous = old;
      }
    }
    const thread = previous ? [...previous.thread] : [];
    if (previous) {
      used.add(previous.key);
      renamed[previous.key] = `${prefix}-${item.id}`;
      if (previous.thread.length || previous.verdict !== placed.verdict) {
        const before = previous.verdict ?? "Incomplete";
        const after = placed.verdict ?? "Incomplete";
        thread.push({
          role: "event",
          content: before === after ? `Re-checked: still ${after}.` : `Re-checked: ${before} → ${after}.`,
        });
      }
    }
    return { ...placed, key: `${prefix}-${item.id}`, outdated: false, resolved: false, thread };
  });
  // A discussion whose claim did not come back is kept, resolved, never dropped.
  for (const old of replaced) {
    if (used.has(old.key) || !old.thread.some((m) => m.role !== "event")) continue;
    kept.push({
      ...old,
      resolved: true,
      outdated: true,
      thread: [...old.thread, { role: "event", content: "Re-check found no matching claim here. Discussion kept as resolved." }],
    });
  }
  const keptSkips = skipped.filter((s) => !inside(s, range));
  const addedSkips = freshSkipped.map((s) => ({
    ...s,
    start: s.start + base,
    end: s.end + base,
    key: `${prefix}-${s.unit_id}`,
  }));
  const order = (a: Anchored, b: Anchored) => a.start - b.start || a.end - b.end;
  return {
    comments: [...kept, ...added].sort(order),
    skipped: [...keptSkips, ...addedSkips].sort(order),
    renamed,
  };
}
