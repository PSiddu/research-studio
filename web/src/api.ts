import type { ChatMessage, ChatSource, Health, Job, DocComment, Mode, ReferenceDocument } from "./types.ts";

async function request<T>(path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, body === undefined ? undefined : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Can't reach the Research Studio server. Is it still running?");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.error ?? `Request failed (${response.status}).`);
  return data as T;
}

export const health = () => request<Health>("/api/health");
export const startCheck = (text: string, callLimit: number, mode: Mode, careful = false) =>
  request<Job>("/api/checks", { text, call_limit: callLimit, mode, careful: mode === "agentic" && careful });
export const getJob = (id: string) => request<Job>(`/api/checks/${id}`);
export const cancelJob = (id: string) => request<Job>(`/api/checks/${id}/cancel`, {});
export const reportUrl = (id: string) => `/api/checks/${id}/report.md`;

async function encoded(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return { name: file.name, data: btoa(binary) };
}

export async function importFile(file: File): Promise<string> {
  return (await request<{ text: string }>("/api/import", await encoded(file))).text;
}

type Documents = { documents: ReferenceDocument[] };
export const listDocuments = async () => (await request<Documents>("/api/documents")).documents;
export const attachDocument = async (file: File) =>
  (await request<Documents>("/api/documents", await encoded(file))).documents;
export const removeDocument = async (id: string) =>
  (await request<Documents>(`/api/documents/${id}/remove`, {})).documents;

export interface ChatReply {
  reply: string;
  recheck_suggested: boolean;
  sources: ChatSource[];
  removed_sources: number;
  searched: boolean;
}

export function chat(comment: DocComment, thread: ChatMessage[]) {
  const messages = thread
    .filter((m) => (m.role === "user" || m.role === "assistant") && !m.error)
    .slice(-40)
    .map((m) => ({ role: m.role, content: m.content }));
  const context = {
    wording: comment.wording,
    assertion: comment.assertion,
    verdict: comment.agreement === "disputed" ? `Disputed (first check: ${comment.verdict})` : comment.verdict,
    status: comment.status,
    explanation: comment.explanation,
    correction: comment.correction,
    evidence: comment.evidence,
    review: comment.review,
  };
  return request<ChatReply>("/api/chat", { comment: context, messages });
}
