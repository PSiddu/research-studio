export type Verdict =
  | "Supported"
  | "Contradicted"
  | "Misleading"
  | "Insufficient evidence"
  | "Non-verifiable";

export interface Evidence {
  title: string;
  url: string;
  stance: "supports" | "contradicts" | "context" | "qualifies";
  passage: string;
  relevance: string;
}

export interface Review {
  assessment: string;
  confirmed: string[];
  context: string[];
  contradictions: string[];
  concerns: string[];
}

export interface ServerComment {
  id: string;
  start: number;
  end: number;
  wording: string;
  assertion: string;
  unit_id: string;
  paragraph: number;
  status: "reviewed" | "incomplete" | "pending";
  preliminary?: boolean;
  verdict: Verdict | null;
  explanation: string;
  correction: string | null;
  evidence: Evidence[];
  review: Review | null;
}

export interface ServerSkipped {
  unit_id: string;
  start: number;
  end: number;
  text: string;
  kind: string;
  reason: string;
}

export interface CheckResult {
  complete: boolean;
  calls_used: number;
  call_limit: number;
  units: number;
  comments: ServerComment[];
  skipped: ServerSkipped[];
}

export interface Job {
  id: string;
  status: "running" | "done" | "failed" | "cancelled";
  error: string | null;
  result: CheckResult | null;
  partial: CheckResult | null;
  progress: { used: number; limit: number; stage: string };
}

export interface ChatSource {
  title: string;
  url: string;
  observed: boolean;
}

export interface ChatMessage {
  role: "user" | "assistant" | "event";
  content: string;
  sources?: ChatSource[];
  recheck?: boolean;
  removed?: number;
  searched?: boolean;
  error?: boolean;
}

export interface Anchored {
  start: number;
  end: number;
}

export interface DocComment extends ServerComment {
  key: string;
  outdated: boolean;
  resolved: boolean;
  thread: ChatMessage[];
}

export interface Skip extends ServerSkipped {
  key: string;
}

export interface Doc {
  title: string;
  text: string;
  comments: DocComment[];
  skipped: Skip[];
  lastCheck: { complete: boolean; calls_used: number; call_limit: number; jobId: string; at: string } | null;
}

export interface ActiveJob {
  id: string;
  kind: "full" | "recheck";
  base: number;
  sent: string;
  target?: string;
}

export interface Health {
  demo: boolean;
  api_key: boolean;
  model: string;
  max_calls: number;
  max_characters: number;
}
