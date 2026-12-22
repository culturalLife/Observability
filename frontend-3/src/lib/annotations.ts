import type {
  Annotation,
  AnnotationRating,
  AnnotationTargetType,
  ApiJudge,
  ApiJudgeEvaluationVerdict,
  Verdict,
} from "@/api/client";

/** Rating buttons, in order. Colours follow the page's success / warning / destructive tokens. */
export const RATINGS: Array<{
  value: AnnotationRating;
  label: string;
  tone: "success" | "warning" | "destructive";
}> = [
  { value: "agree", label: "Agree", tone: "success" },
  { value: "partial", label: "Partial", tone: "warning" },
  { value: "disagree", label: "Disagree", tone: "destructive" },
];

export const RATING_LABEL: Record<AnnotationRating, string> = {
  agree: "Agree",
  partial: "Partially agree",
  disagree: "Disagree",
};

/** Partial and Disagree open the note editor; Agree only records consent. */
export function wantsNote(rating: AnnotationRating | null | undefined): boolean {
  return rating === "partial" || rating === "disagree";
}

export function annotationKey(type: AnnotationTargetType, targetId: string, subId: string): string {
  return `${type}|${targetId}|${subId}`;
}

/** sub_id of a fix card: the component + category pair Auto-Fix history keys fixes by. */
export function cardSubId(component: string, category: string | null | undefined): string {
  return `${component.trim()}|${(category || "OTHER").trim()}`;
}

export function indexAnnotations(list: Annotation[] | undefined): Map<string, Annotation> {
  const map = new Map<string, Annotation>();
  for (const a of list ?? []) map.set(annotationKey(a.target_type, a.target_id, a.sub_id), a);
  return map;
}

/** Puts a saved annotation into a cached list, replacing the previous version. */
export function upsertAnnotation(list: Annotation[] | undefined, saved: Annotation): Annotation[] {
  return [saved, ...(list ?? []).filter((a) => a.id !== saved.id)];
}

/**
 * Only real LLM judge verdicts can be reviewed: not skipped judges (N/A), failed judge calls,
 * or deterministic token detectors.
 */
export function isAnnotatableVerdict(ev: ApiJudgeEvaluationVerdict): boolean {
  if (!ev.judge_id || ev.verdict === undefined || ev.verdict === null) return false;
  if (ev.status || ev.error || ev.category === "token_efficiency") return false;
  return !String(ev.verdict).startsWith("N/A");
}

export function sameVerdict(a: Verdict | null | undefined, b: Verdict | null | undefined): boolean {
  return String(a ?? "") === String(b ?? "");
}

export type VerdictChoices =
  | { kind: "labels"; options: string[] }
  | { kind: "score"; min: number; max: number }
  | { kind: "free" };

/** What the reviewer can pick as the right verdict: the judge's own labels or score range. */
export function verdictChoices(judge: ApiJudge | undefined): VerdictChoices {
  const out = judge?.output;
  if (out?.type === "CLASSIFICATION" && out.options?.length) {
    return { kind: "labels", options: out.options.map((o) => o.value) };
  }
  if (out?.type === "REGRESSION") return { kind: "score", min: out.min ?? 1, max: out.max ?? 5 };
  return { kind: "free" };
}

/** Parses the picker's text into a verdict, or null when empty or out of range. */
export function parseCorrectedVerdict(text: string, choices: VerdictChoices): Verdict | null {
  const value = text.trim();
  if (!value) return null;
  if (choices.kind !== "score") return value;
  const n = Number(value);
  return Number.isFinite(n) && n >= choices.min && n <= choices.max ? n : null;
}

/** Note textarea style shared by the verdict and fix reviews. */
export const noteCls =
  "w-full rounded-md border border-border bg-background/60 p-2 text-xs text-foreground outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-ring/40";

export function errorText(error: unknown): string | null {
  if (!error) return null;
  return error instanceof Error ? error.message : String(error);
}
