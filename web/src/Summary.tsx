import { useState } from "react";
import type { Doc } from "./types.ts";
import { TONES, verdictTone, type Tone } from "./verdicts.ts";

interface Props {
  doc: Doc;
  hidden: Set<Tone>;
  showResolved: boolean;
  onToggle: (tone: Tone) => void;
  onShowResolved: (value: boolean) => void;
  onFocus: (key: string) => void;
  onSkipped: (start: number, end: number) => void;
}

const KIND: Record<string, string> = {
  "non-factual": "Opinion or framing",
  heading: "Heading",
  citation: "Citation",
  unaccounted: "Couldn't process",
  "no-claim": "No claim found",
  repeat: "Repeated claim",
  unplaced: "Claim not matched",
};

export function Summary({ doc, hidden, showResolved, onToggle, onShowResolved, onFocus, onSkipped }: Props) {
  const [showSkipped, setShowSkipped] = useState(false);
  if (!doc.comments.length && !doc.skipped.length) return <nav className="summary empty" />;
  const open = doc.comments.filter((c) => !c.resolved);
  const resolved = doc.comments.length - open.length;
  const outdated = open.filter((c) => c.outdated).length;
  return (
    <nav className="summary">
      <h2>Fact-check summary</h2>
      <p className="muted">{open.length} open comment{open.length === 1 ? "" : "s"}{resolved ? ` · ${resolved} resolved` : ""}</p>
      <ul className="tones">
        {TONES.map(({ tone, label, hint }) => {
          const items = open.filter((c) => verdictTone(c) === tone);
          if (!items.length) return null;
          const off = hidden.has(tone);
          return (
            <li key={tone}>
              <button className={`tone-row${off ? " off" : ""}`} title={`${hint} Click to ${off ? "show" : "hide"}.`}
                onClick={() => onToggle(tone)}>
                <span className={`dot tone-${tone}`} />
                <span className="tone-label">{label}</span>
                <span className="tone-count">{items.length}</span>
              </button>
              {!off ? (
                <ul className="claims">
                  {items.map((c) => (
                    <li key={c.key}>
                      <button className="claim-link" onClick={() => onFocus(c.key)} title={c.assertion}>
                        {c.outdated ? "✎ " : ""}{c.assertion}
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ul>
      {outdated ? <p className="muted small">✎ {outdated} edited since checked. Re-check them from their comment.</p> : null}
      {resolved ? (
        <label className="check">
          <input type="checkbox" checked={showResolved} onChange={(e) => onShowResolved(e.target.checked)} />
          Show resolved
        </label>
      ) : null}
      {doc.skipped.length ? (
        <div className="skipped">
          <button className="link" onClick={() => setShowSkipped(!showSkipped)}>
            {showSkipped ? "Hide" : "Show"} {skippedLabel(doc.skipped)}
          </button>
          {showSkipped ? (
            <ul>
              {doc.skipped.map((s) => (
                <li key={s.key}>
                  <button className="claim-link" onClick={() => onSkipped(s.start, s.end)} title={s.reason}>
                    <span className="kind">{KIND[s.kind] ?? s.kind}</span> {s.text}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {doc.unplaced?.length ? (
        <div className="skipped">
          <p className="muted small">{doc.unplaced.length} claim{doc.unplaced.length === 1 ? "" : "s"} couldn't be matched to the script's wording:</p>
          <ul>
            {doc.unplaced.map((u) => (
              <li key={u.id} title={u.explanation}><span className="kind">{u.agreement === "disputed" ? "Checks disagree" : u.verdict}</span> {u.assertion}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {doc.lastCheck ? (
        <p className="muted small">
          Last full check {new Date(doc.lastCheck.at).toLocaleString()} · {doc.lastCheck.calls_used} AI calls{doc.lastCheck.cost_usd ? ` · about $${doc.lastCheck.cost_usd.toFixed(2)}` : ""}
          {doc.lastCheck.complete ? "" : " · some claims unfinished"}
        </p>
      ) : null}
      {doc.lastCheck?.documents ? (
        <p className="muted small">
          Your documents: {doc.lastCheck.documents.used} passage{doc.lastCheck.documents.used === 1 ? "" : "s"} used
        </p>
      ) : null}
    </nav>
  );
}

/** Sentences with nothing to check (notes, links, opinions) are not failures;
 * only unprocessed or unmatched ones are. Say which is which. */
function skippedLabel(skipped: { kind: string }[]): string {
  const failed = skipped.filter((s) => s.kind === "unaccounted" || s.kind === "unplaced").length;
  const repeats = skipped.filter((s) => s.kind === "repeat").length;
  const nothing = skipped.length - failed - repeats;
  const plural = (n: number) => (n === 1 ? "" : "s");
  const parts = [];
  if (nothing) parts.push(`${nothing} sentence${plural(nothing)} with nothing to fact-check (notes, links, opinions, questions)`);
  if (repeats) parts.push(`${repeats} repeat${plural(repeats)} of claims checked elsewhere`);
  if (failed) parts.push(`${failed} that couldn't be checked`);
  return parts.join(" and ");
}

