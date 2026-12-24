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
  observed?: boolean;
  /** A passage from the author's own reference documents; it has no url. */
  document?: boolean;
  excerpt?: string;
}

export interface ReferenceDocument {
  id: string;
  name: string;
  passages: number;
  /** Something the author should know, such as unreadable pages. */
  note?: string | null;
}

/** How a check used the reference documents. */
export interface DocumentUse {
  names: string[];
  method: string;
  used: number;
  warning?: string | null;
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
  agreement?: string;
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
  problems?: string[];
  cost_usd?: number;
  calls_used: number;
  call_limit: number;
  units: number;
  comments: ServerComment[];
  skipped: ServerSkipped[];
  mode?: Mode;
  parts?: number;
  parts_done?: number;
  unplaced?: Unplaced[];
  documents?: DocumentUse | null;
}

export type Mode = "agentic" | "quick";

export interface Unplaced {
  id: string;
  quote: string;
  assertion: string;
  verdict: Verdict;
  explanation: string;
  agreement?: string;
}

export interface Job {
  id: string;
  status: "running" | "done" | "failed" | "cancelled";
  error: string | null;
  result: CheckResult | null;
  partial: CheckResult | null;
  progress: { used: number; limit: number; stage: string };
  estimate?: Estimate | null;
}

export interface Estimate {
  percent: number;
  seconds_left: number | null;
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
  unplaced?: Unplaced[];
  lastCheck: { complete: boolean; calls_used: number; call_limit: number; cost_usd?: number; documents?: DocumentUse | null; jobId: string; at: string } | null;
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
  strong_model?: string;
  quick_default_calls?: number;
  agentic_default_calls?: number;
  mode_limits?: Record<string, number>;
}
