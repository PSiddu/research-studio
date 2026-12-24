import { forwardRef, useEffect, useRef, useState } from "react";
import type { ChatMessage, DocComment } from "./types.ts";
import { STANCE, toneHint, toneLabel, verdictTone } from "./verdicts.ts";

interface Props {
  comment: DocComment;
  active: boolean;
  top: number | undefined;
  sending: boolean;
  rechecking: boolean;
  locked: boolean;
  costNote: string;
  onActivate: () => void;
  onResolve: () => void;
  onRecheck: () => void;
  onSend: (message: string) => void;
}

function Notes({ label, items }: { label: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div className="notes">
      <div className="notes-label">{label}</div>
      <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul>
    </div>
  );
}

function Message({ message, onRecheck, canRecheck }: { message: ChatMessage; onRecheck: () => void; canRecheck: boolean }) {
  if (message.role === "event") return <div className="event">{message.content}</div>;
  const mine = message.role === "user";
  return (
    <div className={`bubble ${mine ? "mine" : "theirs"}${message.error ? " error" : ""}`}>
      <div className="who">{mine ? (message.error ? "You · not sent" : "You") : message.error ? "Error" : "Research assistant"}</div>
      <div className="said">{message.content}</div>
      {message.searched ? <div className="meta">Searched the web</div> : null}
      {message.sources?.length ? (
        <>
          <ul className="sources">
            {message.sources.map((s) => (
              <li key={s.url}>
                <a href={s.url} target="_blank" rel="noopener noreferrer">{s.title}</a>
                <span className="meta"> · {s.observed ? "found in its search" : "from this comment's sources"}</span>
              </li>
            ))}
          </ul>
          <div className="meta">Page contents not verified. Open the source to confirm.</div>
        </>
      ) : null}
      {message.removed ? (
        <div className="meta">{message.removed} link{message.removed > 1 ? "s" : ""} removed: not found in its search.</div>
      ) : null}
      {message.recheck && canRecheck ? (
        <button className="btn small primary" onClick={onRecheck}>Re-check this claim</button>
      ) : null}
    </div>
  );
}

export const CommentCard = forwardRef<HTMLDivElement, Props>(function CommentCard(props, ref) {
  const { comment, active, top, sending, rechecking, locked, costNote } = props;
  const [draft, setDraft] = useState("");
  const [showEvidence, setShowEvidence] = useState(false);
  const thread = useRef<HTMLDivElement>(null);
  const tone = verdictTone(comment);
  const review = comment.review;

  useEffect(() => {
    if (active && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [active, comment.thread.length, sending]);

  function send() {
    const value = draft.trim();
    if (!value || sending) return;
    props.onSend(value);
    setDraft("");
  }

  const canRecheck = !locked && !rechecking;
  return (
    <div
      ref={ref}
      className={`card tone-${tone}${active ? " active" : ""}${comment.outdated ? " is-outdated" : ""}`}
      style={top === undefined ? { top: 0, visibility: "hidden" } : { top }}
      onClick={() => !active && props.onActivate()}
    >
      <div className="card-head">
        <span className={`badge tone-${tone}`} title={toneHint(tone)}>{toneLabel(tone)}</span>
        {comment.agreement === "disputed" ? (
          <span className="confirmed" title="First check's verdict">first check: {comment.verdict}</span>
        ) : comment.agreement === "confirmed" ? (
          <span className="confirmed" title="An independent second check reached the same verdict">✓✓</span>
        ) : null}
        {comment.thread.some((m) => m.role !== "event") ? (
          <span className="count" title="Messages in this thread">
            {comment.thread.filter((m) => m.role !== "event").length} 💬
          </span>
        ) : null}
        <span className="spacer" />
        {comment.preliminary ? null : <button
          className="icon"
          title={comment.resolved ? "Reopen this comment" : "Resolve (hide this comment)"}
          aria-label={comment.resolved ? "Reopen comment" : "Resolve comment"}
          onClick={(e) => { e.stopPropagation(); props.onResolve(); }}
        >{comment.resolved ? "↺" : "✓"}</button>}
      </div>
      {comment.preliminary && comment.status !== "pending" ? (
        <div className="prelim-note">Preliminary · may change before the check finishes</div>
      ) : null}
      {comment.outdated ? (
        <div className="outdated-note">
          {comment.end > comment.start ? "You edited this sentence since it was checked." : "This sentence was deleted."}
        </div>
      ) : null}
      <div className="claim">“{comment.assertion}”</div>
      <div className={active ? "explanation" : "explanation clamp"}>{comment.explanation}</div>

      {active ? (
        <div className="detail" onClick={(e) => e.stopPropagation()}>
          {comment.correction ? (
            <div className="correction">
              <div className="notes-label">Suggested fix</div>
              <div>{comment.correction}</div>
              <button className="btn small" onClick={() => navigator.clipboard?.writeText(comment.correction!)}>Copy</button>
            </div>
          ) : null}

          {comment.evidence.length ? (
            <div className="evidence">
              <button className="link" onClick={() => setShowEvidence(!showEvidence)}>
                {showEvidence ? "Hide" : "Show"} {comment.evidence.length} source{comment.evidence.length > 1 ? "s" : ""}
              </button>
              {showEvidence ? (
                <ul>
                  {comment.evidence.map((e, i) => (
                    <li key={i}>
                      <span className={`stance stance-${e.stance}`}>{STANCE[e.stance]}</span>{" "}
                      {e.document ? <strong>{e.title}</strong>
                        : <a href={e.url} target="_blank" rel="noopener noreferrer">{e.title}</a>}
                      {e.observed === false ? <span className="unverified" title="The model cited this page but its own search did not return it. It may not exist or may not say this.">unverified</span> : null}
                      <div className="passage">{e.passage}</div>
                      {e.excerpt ? <blockquote className="excerpt">{e.excerpt}</blockquote> : null}
                      <div className="relevance">{e.relevance}</div>
                    </li>
                  ))}
                  <li className="caveat">Notes are the AI's summaries, not verified quotes. Open web sources to confirm.{comment.evidence.some((e) => e.document) ? " Quoted blocks are word for word from your documents." : ""}</li>
                </ul>
              ) : null}
            </div>
          ) : null}

          {review ? (
            <details className="review">
              <summary>{comment.agreement ? "Second check" : "Independent reviewer's notes"}</summary>
              <p>{review.assessment}</p>
              <Notes label="Confirmed" items={review.confirmed} />
              <Notes label="Context" items={review.context} />
              <Notes label="Contradictions" items={review.contradictions} />
              <Notes label="Open concerns" items={review.concerns} />
            </details>
          ) : null}

          {comment.preliminary ? (
            <div className="hint">You can discuss or re-check this once the check finishes.</div>
          ) : <>
          <div className="card-actions">
            <button className="btn small" disabled={!canRecheck} onClick={props.onRecheck}
              title="Re-runs the full fact-check on this paragraph">
              {rechecking ? "Re-checking…" : "Re-check"}
            </button>
          </div>

          <div className="thread" ref={thread}>
            {comment.thread.map((m, i) => (
              <Message key={i} message={m} onRecheck={props.onRecheck} canRecheck={canRecheck} />
            ))}
            {sending ? <div className="bubble theirs typing"><span /><span /><span /></div> : null}
          </div>
          <div className="composer">
            <textarea
              value={draft}
              maxLength={4000}
              rows={2}
              placeholder={comment.thread.length ? "Reply…" : "Ask about this claim…"}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }}
            />
            <div className="composer-row">
              <span className="hint">{costNote}</span>
              <button className="btn small primary" disabled={!draft.trim() || sending} onClick={send}>Send</button>
            </div>
          </div>
          </>}
        </div>
      ) : null}
    </div>
  );
});
