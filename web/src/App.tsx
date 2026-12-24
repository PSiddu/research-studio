import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as api from "./api.ts";
import { liveView, mergeResults, normalizeNewlines, paragraphAt, shiftComments, shiftSkipped } from "./anchors.ts";
import { CommentCard } from "./CommentCard.tsx";
import { Editor } from "./Editor.tsx";
import { References } from "./References.tsx";
import { loadDoc, loadJob, saveDoc, saveJob } from "./storage.ts";
import { Summary } from "./Summary.tsx";
import type { ActiveJob, ChatMessage, CheckResult, Doc, DocComment, Estimate, Health, Job, Mode } from "./types.ts";
import { verdictTone, type Tone } from "./verdicts.ts";

const GAP = 10;

function words(text: string) {
  return text.trim() ? text.trim().split(/\s+/).length : 0;
}

export default function App() {
  const [doc, setDoc] = useState<Doc>(loadDoc);
  const [job, setJob] = useState<ActiveJob | null>(loadJob);
  const [progress, setProgress] = useState<Job["progress"] | null>(null);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [partial, setPartial] = useState<CheckResult | null>(null);
  const [server, setServer] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [hidden, setHidden] = useState<Set<Tone>>(new Set());
  const [showResolved, setShowResolved] = useState(false);
  const [sending, setSending] = useState<Set<string>>(new Set());
  // Agentic is the default; a mode saved by an older version ("thorough") maps to it.
  const [mode, setMode] = useState<Mode>(() => localStorage.getItem("research-studio:mode") === "quick" ? "quick" : "agentic");
  const [limits, setLimits] = useState<Record<Mode, number>>({ agentic: 60, quick: 12 });
  const maxLimit = server?.mode_limits?.[mode] ?? (mode === "quick" ? 60 : 120);
  const callLimit = limits[mode];
  const setCallLimit = (value: number) => setLimits((l) => ({ ...l, [mode]: value }));
  const [settings, setSettings] = useState(false);
  const [references, setReferences] = useState(false);
  const [tops, setTops] = useState<Record<string, number>>({});
  const [flash, setFlash] = useState<{ start: number; end: number } | null>(null);

  const anchors = useRef(new Map<string, HTMLElement>());
  const cards = useRef(new Map<string, HTMLDivElement>());
  const fileInput = useRef<HTMLInputElement>(null);
  const [layoutTick, setLayoutTick] = useState(0);

  useEffect(() => { saveDoc(doc); }, [doc]);
  useEffect(() => { saveJob(job); }, [job]);
  useEffect(() => { localStorage.setItem("research-studio:mode", mode); }, [mode]);
  const [careful, setCareful] = useState(() => localStorage.getItem("research-studio:careful") === "1");
  useEffect(() => { localStorage.setItem("research-studio:careful", careful ? "1" : "0"); }, [careful]);
  useEffect(() => {
    api.health().then((h) => { setServer(h); setLimits((l) => ({ quick: h.quick_default_calls ?? l.quick, agentic: h.agentic_default_calls ?? l.agentic })); })
      .catch((e: Error) => setError(e.message));
  }, []);

  const locked = job !== null;
  // While a check runs, its preliminary results replace the comments in its range.
  const shown = useMemo(() => {
    if (!job || !partial || (!partial.comments.length && !partial.skipped.length)) return doc;
    const range = { start: job.base, end: job.base + job.sent.length };
    return { ...doc, ...liveView(doc.comments, doc.skipped, range, job.base, job.id.slice(0, 6), partial.comments, partial.skipped) };
  }, [doc, job, partial]);
  const visible = useMemo(
    () => shown.comments.filter((c) => (showResolved || !c.resolved) && !hidden.has(verdictTone(c))),
    [shown.comments, hidden, showResolved],
  );
  const liveCounts = partial ? {
    done: partial.comments.filter((c) => c.status !== "pending").length,
    total: partial.comments.length,
  } : null;

  // ---- Running checks -------------------------------------------------
  const docRef = useRef(doc);
  docRef.current = doc;
  const activeRef = useRef(activeKey);
  activeRef.current = activeKey;

  const finish = useCallback((active: ActiveJob, result: Job) => {
    setJob(null);
    setProgress(null);
    setPartial(null);
    if (result.status !== "done" || !result.result) {
      setError(result.error ?? "The check did not finish.");
      return;
    }
    const data = result.result;
    const current = docRef.current;
    if (current.text.slice(active.base, active.base + active.sent.length) !== active.sent) {
      setError("The text changed while it was being checked, so the results were discarded. Try again.");
      return;
    }
    const unaccounted = data.skipped.filter((s) => s.kind === "unaccounted").length;
    if (active.kind === "recheck" && !data.complete) {
      setError("The re-check couldn't finish, so the previous comments were kept. Try again, or raise the AI call limit in settings.");
      return;
    }
    const range = { start: active.base, end: active.base + active.sent.length };
    const merged = mergeResults(current.comments, current.skipped, range, active.base,
      active.id.slice(0, 6), data.comments, data.skipped);
    setDoc({
      ...current,
      comments: merged.comments,
      skipped: merged.skipped,
      unplaced: [
        ...(active.kind === "full" ? [] : (current.unplaced ?? []).filter((u) => !active.sent.includes(u.quote))),
        ...(data.unplaced ?? []).map((u) => ({ ...u, id: `${active.id.slice(0, 6)}-${u.id}` })),
      ],
      lastCheck: active.kind === "full"
        ? { complete: data.complete, calls_used: data.calls_used, call_limit: data.call_limit,
            cost_usd: data.cost_usd, documents: data.documents,
            jobId: active.id, at: new Date().toISOString() }
        : current.lastCheck,
    });
    const open = activeRef.current;
    if (open && merged.renamed[open]) setActiveKey(merged.renamed[open]);
    if (!data.complete) {
      const parts = [];
      if (data.comments.some((c) => c.status !== "reviewed")) parts.push("some claims are marked “Not finished”");
      if (unaccounted) parts.push(`${unaccounted} sentence${unaccounted > 1 ? "s" : ""} couldn't be processed (see the list under the summary)`);
      const why = data.problems?.length
        ? ` Cause: ${data.problems.join("; ")}. Re-check the affected paragraphs, or run the check again in a minute.`
        : " Re-check the affected paragraphs, or run the check again.";
      setError(parts.length
        ? `The check didn't fully finish: ${parts.join(" and ")}.${why}`
        : "No checkable factual claims were found.");
    }
  }, []);

  useEffect(() => {
    if (!job) return;
    let stopped = false;
    const tick = async () => {
      try {
        const state = await api.getJob(job.id);
        if (stopped) return;
        setProgress(state.progress);
        // The bar never moves backwards, even if an estimate is revised.
        setEstimate((prev) => state.estimate
          ? { ...state.estimate, percent: Math.max(prev?.percent ?? 0, state.estimate.percent) }
          : prev);
        setPartial(state.partial);
        if (state.status !== "running") finish(job, state);
      } catch (e) {
        if (stopped) return;
        setJob(null);
        setProgress(null);
        setPartial(null);
        setError((e as Error).message);
      }
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => { stopped = true; clearInterval(timer); };
  }, [job, finish]);

  async function begin(kind: ActiveJob["kind"], base: number, sent: string, target?: string) {
    setError(null);
    if (!sent.trim()) return;
    try {
      const started = await api.startCheck(sent, callLimit, mode, careful);
      setProgress(started.progress);
      setEstimate(null);
      setJob({ id: started.id, kind, base, sent, target });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function checkAll() {
    const open = doc.comments.filter((c) => c.thread.length && !c.resolved).length;
    if (doc.comments.length && !confirm(
      `Check the whole document again? Current comments will be replaced${open ? " (discussions are kept on matching claims)" : ""}.`,
    )) return;
    begin("full", 0, doc.text);
  }

  function recheck(comment: DocComment) {
    const range = paragraphAt(doc.text, Math.min(comment.start, doc.text.length));
    begin("recheck", range.start, doc.text.slice(range.start, range.end), comment.key);
  }

  // ---- Editing --------------------------------------------------------
  function edit(value: string) {
    const text = normalizeNewlines(value);
    setDoc((current) => ({
      ...current,
      text,
      comments: shiftComments(current.comments, current.text, text),
      skipped: shiftSkipped(current.skipped, current.text, text),
    }));
  }

  async function open(file: File) {
    setError(null);
    try {
      const raw = file.name.toLowerCase().endsWith(".docx") ? await api.importFile(file) : await file.text();
      const text = normalizeNewlines(raw);
      if (doc.text.trim() && !confirm("Replace the current document and its comments?")) return;
      setDoc({ title: file.name.replace(/\.[^.]+$/, ""), text, comments: [], skipped: [], lastCheck: null });
      setActiveKey(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function startNew() {
    if (doc.text.trim() && !confirm("Start a new document? The current text and comments will be cleared.")) return;
    setDoc({ title: "Untitled script", text: "", comments: [], skipped: [], lastCheck: null });
    setActiveKey(null);
  }

  // ---- Comments and chat ----------------------------------------------
  function update(key: string, change: (c: DocComment) => DocComment) {
    setDoc((current) => ({ ...current, comments: current.comments.map((c) => (c.key === key ? change(c) : c)) }));
  }

  async function send(comment: DocComment, content: string) {
    const question: ChatMessage = { role: "user", content };
    const thread = [...comment.thread, question];
    update(comment.key, (c) => ({ ...c, thread: [...c.thread, question] }));
    setSending((s) => new Set(s).add(comment.key));
    let answer: ChatMessage;
    try {
      const reply = await api.chat(comment, thread);
      answer = { role: "assistant", content: reply.reply, sources: reply.sources,
        recheck: reply.recheck_suggested, removed: reply.removed_sources, searched: reply.searched };
    } catch (e) {
      answer = { role: "assistant", content: `${(e as Error).message} Your message was not sent; edit it and try again.`, error: true };
    }
    update(comment.key, (c) => ({
      ...c,
      thread: [...c.thread.map((m) => (m === question && answer.error ? { ...m, error: true } : m)), answer],
    }));
    setSending((s) => { const next = new Set(s); next.delete(comment.key); return next; });
  }

  function focus(key: string) {
    setActiveKey(key);
    requestAnimationFrame(() => anchors.current.get(key)?.scrollIntoView({ behavior: "smooth", block: "center" }));
  }

  function showSkipped(start: number, end: number) {
    setFlash({ start, end });
    setTimeout(() => setFlash(null), 1800);
    const textarea = document.querySelector<HTMLTextAreaElement>(".surface");
    if (textarea) {
      textarea.focus({ preventScroll: true });
      textarea.setSelectionRange(start, end);
    }
  }

  // ---- Google Docs-style card layout ----------------------------------
  const registerAnchor = useCallback((key: string, element: HTMLElement | null) => {
    if (element) anchors.current.set(key, element); else anchors.current.delete(key);
  }, []);

  useLayoutEffect(() => {
    const desired = visible.map((c) => {
      const el = anchors.current.get(c.key);
      return { key: c.key, want: el ? el.offsetTop : 0, height: cards.current.get(c.key)?.offsetHeight ?? 90 };
    }).sort((a, b) => a.want - b.want);
    const next: Record<string, number> = {};
    let pivot = desired.findIndex((d) => d.key === activeKey);
    if (pivot === -1) pivot = 0;
    if (desired.length) {
      next[desired[pivot].key] = desired[pivot].want;
      for (let i = pivot + 1; i < desired.length; i++) {
        const prev = desired[i - 1];
        next[desired[i].key] = Math.max(desired[i].want, next[prev.key] + prev.height + GAP);
      }
      for (let i = pivot - 1; i >= 0; i--) {
        const below = desired[i + 1];
        next[desired[i].key] = Math.min(desired[i].want, next[below.key] - desired[i].height - GAP);
      }
      const lowest = Math.min(...Object.values(next));
      if (lowest < 0) for (const k of Object.keys(next)) next[k] -= lowest;
    }
    setTops((old) => (JSON.stringify(old) === JSON.stringify(next) ? old : next));
  }, [visible, activeKey, doc.text, layoutTick, sending]);

  useEffect(() => {
    const observer = new ResizeObserver(() => setLayoutTick((t) => t + 1));
    cards.current.forEach((el) => observer.observe(el));
    const editor = document.querySelector(".editor");
    if (editor) observer.observe(editor);
    return () => observer.disconnect();
  }, [visible, activeKey]);

  useEffect(() => {
    if (activeKey && !shown.comments.some((c) => c.key === activeKey)) setActiveKey(null);
  }, [shown.comments, activeKey]);

  const marginHeight = Math.max(0, ...visible.map((c) => (tops[c.key] ?? 0) + (cards.current.get(c.key)?.offsetHeight ?? 0)));
  const flashed = flash ? [{
    key: "__flash", start: flash.start, end: flash.end, outdated: false, resolved: false, thread: [],
    id: "", wording: "", assertion: "", unit_id: "", paragraph: 0, status: "reviewed" as const,
    verdict: "Non-verifiable" as const, explanation: "", correction: null, evidence: [], review: null,
  }] : [];

  const stage = progress?.stage ?? "Starting";
  const demo = server?.demo;
  const costNote = demo ? "Demo mode: no API calls" : "Each message uses your OpenAI API";

  return (
    <div className="app" onClick={() => { setSettings(false); setReferences(false); }}>
      <header className="topbar">
        <div className="brand">
          <span className="logo">✓</span>
          <div>
            <input className="title" value={doc.title} aria-label="Document title"
              onChange={(e) => setDoc({ ...doc, title: e.target.value })} />
            <div className="subtitle">Research Studio · fact-checker</div>
          </div>
        </div>
        <div className="actions">
          <span className="wordcount">{words(doc.text).toLocaleString()} words</span>
          <button className="btn" onClick={startNew} disabled={locked}>New</button>
          <button className="btn" onClick={() => fileInput.current?.click()} disabled={locked}>Open file</button>
          <input ref={fileInput} type="file" hidden accept=".docx,.txt,.md,.markdown"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) open(f); e.target.value = ""; }} />
          <References open={references} locked={locked} quick={mode === "quick"} onError={setError}
            onToggle={() => { setReferences(!references); setSettings(false); }} />
          {doc.lastCheck ? (
            <a className="btn" href={api.reportUrl(doc.lastCheck.jobId)} download>Download report</a>
          ) : null}
          <div className="settings-wrap" onClick={(e) => e.stopPropagation()}>
            <button className="btn icon-btn" aria-label="Settings" onClick={() => { setSettings(!settings); setReferences(false); }}>⚙</button>
            {settings ? (
              <div className="popover">
                <fieldset className="modes">
                  <legend>Check mode</legend>
                  <label className="check">
                    <input type="radio" name="mode" checked={mode === "agentic"} onChange={() => setMode("agentic")} />
                    <span><strong>Thorough · 3 agents</strong> · a Claim Extractor lists every claim, Fact Checkers research them in parallel, and an independent Critic re-checks every verdict without seeing it. About 2–3 minutes, roughly $0.25 per 1,500 words.</span>
                  </label>
                  {mode === "agentic" ? (
                    <label className="check careful">
                      <input type="checkbox" checked={careful} onChange={(e) => setCareful(e.target.checked)} />
                      <span><strong>Careful checking</strong> · Fact Checkers reason more carefully (medium reasoning). Slower and slightly more costly; in testing it was not measurably more accurate.</span>
                    </label>
                  ) : null}
                  <label className="check">
                    <input type="radio" name="mode" checked={mode === "quick"} onChange={() => setMode("quick")} />
                    <span><strong>Quick</strong> · cheaper: {server?.strong_model ?? "strong model"} checks the whole script in one pass, then a blind second check re-examines every claim it marked false or misleading. A few minutes.</span>
                  </label>
                </fieldset>
                <label>
                  Max AI calls per check
                  <input type="number" min={1} max={maxLimit} value={callLimit}
                    onChange={(e) => setCallLimit(Math.max(1, Math.min(maxLimit, Number(e.target.value) || 1)))} />
                </label>
                <p>{mode === "quick"
                  ? "A safety ceiling on cost. Quick mode normally uses 2 calls (one check, one second check); very long scripts use a few more."
                  : "A safety ceiling on cost. Thorough mode uses about one call per 10 claims for research plus one per 15 for the Critic: roughly 10 calls for a 1,500-word script."}</p>
              </div>
            ) : null}
          </div>
          <button className="btn primary" disabled={locked || !doc.text.trim() || (server !== null && !server.api_key)}
            onClick={checkAll}>
            {doc.comments.length ? "Check again" : "Check facts"}{mode === "quick" ? " (quick)" : ""}
          </button>
        </div>
      </header>

      {demo ? <div className="banner demo">Demo mode — results are fabricated and no AI is called. Restart the server without <code>--demo</code> for real fact-checks.</div> : null}
      {server && !server.api_key ? <div className="banner warn">No OpenAI API key found. Add <code>OPENAI_API_KEY</code> to <code>.env</code> and restart the server.</div> : null}
      {doc.lastCheck?.documents?.warning ? (
        <div className="banner warn" role="status">
          <span>Your documents: {doc.lastCheck.documents.warning}</span>
          <span className="spacer" />
          <button className="icon" aria-label="Dismiss" onClick={() => setDoc({
            ...doc, lastCheck: { ...doc.lastCheck!, documents: { ...doc.lastCheck!.documents!, warning: null } },
          })}>×</button>
        </div>
      ) : null}
      {job ? (
        <div className="banner progress">
          <div className="progressbar" role="progressbar" aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={estimate?.percent ?? 0} aria-label="Check progress">
            <div className="progressbar-fill" style={{ width: `${estimate?.percent ?? 1}%` }} />
          </div>
          <span className="percent">{estimate ? `${estimate.percent}%` : "…"}</span>
          <span className="timeleft">{timeLeft(estimate)}</span>
          <span>
            {job.kind === "full" ? "Fact-checking your script" : "Re-checking a paragraph"} · {stage}
            {partial?.mode === "quick"
              ? (partial.comments.length ? ` · ${partial.comments.length} claims found · double-checking flagged ones` : "")
              : partial?.mode === "agentic"
              ? (partial.comments.length ? ` · ${partial.comments.filter((c) => c.status !== "pending").length} of ${partial.comments.length} claims researched` : "")
              : liveCounts && liveCounts.total ? ` · ${liveCounts.done} of ${liveCounts.total} claims checked` : ""}
            {progress ? ` · ${progress.used} AI calls (limit ${progress.limit})` : ""}
            {partial?.cost_usd ? ` · about $${partial.cost_usd.toFixed(2)} so far` : ""}
          </span>
          <span className="spacer" />
          <span className="hint" title="Time left is estimated from the script's length and how long similar checks took.">Editing is paused until the check finishes.</span>
          <button className="btn small" onClick={() => api.cancelJob(job.id).catch(() => undefined)}>Cancel</button>
        </div>
      ) : null}
      {error ? (
        <div className="banner error" role="alert">
          <span>{error}</span><span className="spacer" />
          <button className="icon" aria-label="Dismiss" onClick={() => setError(null)}>×</button>
        </div>
      ) : null}

      <main className="workspace">
        <Summary
          doc={shown}
          hidden={hidden}
          showResolved={showResolved}
          onToggle={(tone) => setHidden((h) => { const n = new Set(h); if (n.has(tone)) n.delete(tone); else n.add(tone); return n; })}
          onShowResolved={setShowResolved}
          onFocus={focus}
          onSkipped={showSkipped}
        />
        <div className="sheet">
          <div className="page" onClick={(e) => { if (e.target === e.currentTarget) setActiveKey(null); }}>
            <Editor
              text={doc.text}
              comments={[...visible, ...flashed]}
              activeKey={flash ? "__flash" : activeKey}
              readOnly={locked}
              placeholder={"Paste or type your script here.\n\nThen press “Check facts”. Each factual claim gets a comment in the margin, and you can reply to any comment to discuss it."}
              onChange={edit}
              onActivate={setActiveKey}
              registerAnchor={registerAnchor}
            />
          </div>
          <aside className="margin" style={{ minHeight: marginHeight }}>
            {!doc.comments.length && !job ? (
              <div className="howto">
                <strong>How it works</strong>
                <ol>
                  <li>Paste or type your script, or open a .docx.</li>
                  <li>Press <em>Check facts</em>. Three AI agents work on it: one finds every claim, others research them on the web, and an independent critic double-checks every verdict. (⚙ switches to the cheaper quick mode.)</li>
                  <li>Comments appear here next to each claim. Click one to see sources and chat about it.</li>
                </ol>
              </div>
            ) : null}
            {visible.map((c) => (
              <CommentCard
                key={c.key}
                ref={(el) => { if (el) cards.current.set(c.key, el); else cards.current.delete(c.key); }}
                comment={c}
                active={c.key === activeKey}
                top={tops[c.key]}
                sending={sending.has(c.key)}
                rechecking={job?.target === c.key}
                locked={locked}
                costNote={costNote}
                onActivate={() => setActiveKey(c.key)}
                onResolve={() => { update(c.key, (x) => ({ ...x, resolved: !x.resolved })); if (activeKey === c.key) setActiveKey(null); }}
                onRecheck={() => recheck(c)}
                onSend={(message) => send(c, message)}
              />
            ))}
          </aside>
        </div>
      </main>
    </div>
  );
}

function timeLeft(estimate: Estimate | null): string {
  if (!estimate || estimate.seconds_left === null) return "estimating time…";
  const left = estimate.seconds_left;
  if (left <= 10) return "almost done";
  if (left < 60) return "under a minute left";
  const minutes = Math.round(left / 60);
  return `about ${minutes} min left`;
}
