import { useLayoutEffect, useMemo, useRef } from "react";
import type { DocComment } from "./types.ts";
import { verdictTone } from "./verdicts.ts";

interface Props {
  text: string;
  comments: DocComment[];
  activeKey: string | null;
  readOnly: boolean;
  placeholder: string;
  onChange: (text: string) => void;
  onActivate: (key: string | null) => void;
  registerAnchor: (key: string, element: HTMLElement | null) => void;
}

interface Segment {
  start: number;
  end: number;
  keys: string[];
}

/** Split the text at every comment boundary so overlapping comments still render. */
function segments(text: string, comments: DocComment[]): Segment[] {
  const cuts = new Set<number>([0, text.length]);
  for (const c of comments) {
    if (c.end > c.start) {
      cuts.add(Math.min(c.start, text.length));
      cuts.add(Math.min(c.end, text.length));
    }
  }
  const points = [...cuts].sort((a, b) => a - b);
  const result: Segment[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const start = points[i];
    const end = points[i + 1];
    const keys = comments.filter((c) => c.start <= start && c.end >= end && c.end > c.start).map((c) => c.key);
    result.push({ start, end, keys });
  }
  return result;
}

export function Editor(props: Props) {
  const { text, comments, activeKey, readOnly, placeholder, onChange, onActivate, registerAnchor } = props;
  const area = useRef<HTMLTextAreaElement>(null);
  const byKey = useMemo(() => new Map(comments.map((c) => [c.key, c])), [comments]);
  const parts = useMemo(() => segments(text, comments), [text, comments]);

  useLayoutEffect(() => {
    const element = area.current;
    if (!element) return;
    element.style.height = "0px";
    element.style.height = `${element.scrollHeight}px`;
  }, [text]);

  // Zero-length (deleted) anchors still need a position for their card.
  const empty = comments.filter((c) => c.end <= c.start);

  function pick() {
    const element = area.current;
    if (!element || element.selectionStart !== element.selectionEnd) return;
    const position = element.selectionStart;
    const hits = comments.filter((c) => c.start <= position && position < c.end);
    if (!hits.length) return onActivate(null);
    const index = hits.findIndex((c) => c.key === activeKey);
    onActivate(hits[(index + 1) % hits.length].key);
  }

  const anchored = new Set<string>();
  return (
    <div className="editor">
      <div className="backdrop" aria-hidden="true">
        {parts.map((part) => {
          const value = text.slice(part.start, part.end);
          if (!part.keys.length) {
            const stubs = empty.filter((c) => c.start === part.start && !anchored.has(c.key));
            stubs.forEach((c) => anchored.add(c.key));
            return (
              <span key={part.start}>
                {stubs.map((c) => <span key={c.key} ref={(el) => registerAnchor(c.key, el)} className="stub" />)}
                {value}
              </span>
            );
          }
          const shown = part.keys.map((k) => byKey.get(k)!);
          const active = activeKey !== null && part.keys.includes(activeKey);
          const lead = shown.find((c) => c.key === activeKey) ?? shown[0];
          const starts = shown.filter((c) => c.start === part.start && !anchored.has(c.key));
          starts.forEach((c) => anchored.add(c.key));
          const tone = lead.outdated ? "outdated" : verdictTone(lead);
          return (
            <mark key={part.start} className={`hl tone-${tone}${active ? " active" : ""}`}>
              {starts.map((c) => <span key={c.key} ref={(el) => registerAnchor(c.key, el)} className="stub" />)}
              {value}
            </mark>
          );
        })}
        {"\n​"}
      </div>
      <textarea
        ref={area}
        className="surface"
        value={text}
        readOnly={readOnly}
        spellCheck
        placeholder={placeholder}
        aria-label="Script text"
        onChange={(event) => onChange(event.target.value)}
        onClick={pick}
        onKeyUp={(event) => {
          if (event.key.startsWith("Arrow")) pick();
        }}
      />
    </div>
  );
}
