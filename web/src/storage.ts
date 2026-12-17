import type { ActiveJob, Doc } from "./types.ts";

// The document, comments and chats live only in this browser's local storage.
const DOC_KEY = "research-studio:doc:v1";
const JOB_KEY = "research-studio:job:v1";

const EMPTY: Doc = { title: "Untitled script", text: "", comments: [], skipped: [], lastCheck: null };

export function loadDoc(): Doc {
  try {
    const raw = localStorage.getItem(DOC_KEY);
    if (!raw) return EMPTY;
    const doc = JSON.parse(raw) as Doc;
    if (typeof doc.text !== "string" || !Array.isArray(doc.comments)) return EMPTY;
    // Older saves could hold Windows line endings, which the textarea rewrites.
    return doc.text.includes("\r") ? { ...EMPTY, ...doc, text: doc.text.replace(/\r\n?/g, "\n"), comments: [], skipped: [] }
      : { ...EMPTY, ...doc };
  } catch {
    return EMPTY;
  }
}

export function saveDoc(doc: Doc) {
  try {
    localStorage.setItem(DOC_KEY, JSON.stringify(doc));
  } catch {
    // Storage full or disabled: the session still works, it just won't survive a reload.
  }
}

export function loadJob(): ActiveJob | null {
  try {
    const raw = localStorage.getItem(JOB_KEY);
    return raw ? (JSON.parse(raw) as ActiveJob) : null;
  } catch {
    return null;
  }
}

export function saveJob(job: ActiveJob | null) {
  try {
    if (job) localStorage.setItem(JOB_KEY, JSON.stringify(job));
    else localStorage.removeItem(JOB_KEY);
  } catch {
    // Ignore; see saveDoc.
  }
}
