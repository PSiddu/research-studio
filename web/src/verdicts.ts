import type { DocComment } from "./types.ts";

export type Tone = "pending" | "disputed" | "supported" | "contradicted" | "misleading" | "insufficient" | "nonverifiable" | "incomplete";

export const TONES: { tone: Tone; label: string; hint: string }[] = [
  { tone: "contradicted", label: "Contradicted", hint: "Evidence says this is false." },
  { tone: "disputed", label: "Checks disagree", hint: "Two independent checks reached opposite verdicts. Verify this one yourself." },
  { tone: "misleading", label: "Misleading", hint: "Partly true, but leaves a wrong impression." },
  { tone: "insufficient", label: "Not enough evidence", hint: "Couldn't confirm or refute it. Worth checking yourself." },
  { tone: "supported", label: "Supported", hint: "Evidence backs this up." },
  { tone: "nonverifiable", label: "Not checkable", hint: "Opinion or prediction; can't be fact-checked." },
  { tone: "incomplete", label: "Not finished", hint: "The check didn't finish for this claim." },
  { tone: "pending", label: "Checking…", hint: "Still being researched." },
];

export function verdictTone(comment: Pick<DocComment, "verdict" | "status" | "agreement">): Tone {
  if (comment.status === "pending") return "pending";
  if (comment.agreement === "disputed") return "disputed";
  if (comment.status !== "reviewed" || !comment.verdict) return "incomplete";
  switch (comment.verdict) {
    case "Supported": return "supported";
    case "Contradicted": return "contradicted";
    case "Misleading": return "misleading";
    case "Insufficient evidence": return "insufficient";
    default: return "nonverifiable";
  }
}

export function toneLabel(tone: Tone): string {
  return TONES.find((t) => t.tone === tone)!.label;
}

export function toneHint(tone: Tone): string {
  return TONES.find((t) => t.tone === tone)!.hint;
}

export const STANCE: Record<string, string> = {
  supports: "Supports",
  contradicts: "Contradicts",
  qualifies: "Qualifies",
  context: "Context",
};
