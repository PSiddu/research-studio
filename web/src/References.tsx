import { useEffect, useRef, useState } from "react";
import * as api from "./api.ts";
import type { ReferenceDocument } from "./types.ts";

const MAX_FILE_MB = 20; // The server's limit; larger uploads would just be cut off.

interface Props {
  open: boolean;
  onToggle: () => void;
  locked: boolean;
  quick: boolean;
  onError: (message: string) => void;
}

/** The author's own files, which Fact Checkers can consult. They live in the
 * local server's memory, so the server's list is the only copy kept here. */
export function References({ open, onToggle, locked, quick, onError }: Props) {
  const [documents, setDocuments] = useState<ReferenceDocument[]>([]);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => { api.listDocuments().then(setDocuments).catch(() => undefined); }, [open]);

  async function attach(files: File[]) {
    setBusy(true);
    const problems: string[] = [];
    for (const file of files) {
      try {
        if (file.size > MAX_FILE_MB * 1_000_000) throw new Error(`The file is larger than ${MAX_FILE_MB} MB.`);
        setDocuments(await api.attachDocument(file));
      } catch (e) {
        problems.push(`${file.name}: ${(e as Error).message}`);
      }
    }
    if (problems.length) onError(problems.join(" "));
    setBusy(false);
  }

  async function remove(id: string) {
    try {
      setDocuments(await api.removeDocument(id));
    } catch (e) {
      onError((e as Error).message);
    }
  }

  return (
    <div className="settings-wrap" onClick={(e) => e.stopPropagation()}>
      <button className="btn" aria-expanded={open} onClick={onToggle}>
        References{documents.length ? ` (${documents.length})` : ""}
      </button>
      {open ? (
        <div className="popover references">
          <strong>Reference documents</strong>
          <p>Attach your own notes, articles or PDFs. Fact Checkers get the passages closest to each claim, alongside web search.</p>
          {documents.length ? (
            <ul>
              {documents.map((d) => (
                <li key={d.id}>
                  <span className="name" title={d.name}>{d.name}</span>
                  <span className="muted">{d.passages} passage{d.passages === 1 ? "" : "s"}</span>
                  <button className="icon" disabled={locked} aria-label={`Remove ${d.name}`} onClick={() => remove(d.id)}>×</button>
                  {d.note ? <span className="doc-warning">⚠ {d.note}.</span> : null}
                </li>
              ))}
            </ul>
          ) : null}
          <button className="btn small" disabled={locked || busy} onClick={() => input.current?.click()}>
            {busy ? "Reading…" : "Attach files"}
          </button>
          <input ref={input} type="file" hidden multiple accept=".pdf,.docx,.txt,.md,.markdown"
            onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; if (files.length) attach(files); }} />
          <p>{quick ? "Quick mode doesn't use these. Switch to Thorough in ⚙ to include them. " : ""}
            When you run a check, their text is sent to OpenAI. They're kept until the server restarts.</p>
        </div>
      ) : null}
    </div>
  );
}
