import { useMemo, useState } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";

import type {
  Annotation,
  AnnotationRating,
  ApiJudge,
  ApiJudgeEvaluationVerdict,
  Verdict,
  VerdictSnapshot,
} from "@/api/client";
import {
  useAnnotations,
  useDeleteAnnotation,
  useRecheckAnnotation,
  useSaveAnnotation,
} from "@/api/queries";
import { NoteActions, OtherReviews, RatingButtons, ReviewMeta } from "@/components/annotations/ReviewControls";
import { RelTime, absTime } from "@/components/shared/primitives";
import { useAuth } from "@/context/auth-context";
import {
  RATING_LABEL,
  errorText,
  noteCls,
  parseCorrectedVerdict,
  reviewsOf,
  sameVerdict,
  verdictChoices,
  wantsNote,
  type VerdictChoices,
} from "@/lib/annotations";

interface VerdictReviewProps {
  /** Execution id of the scanned trace (the report's execution_id) */
  executionId: string;
  /** Raw trace id, so the backend can rebuild the judge's input if the scan's copy is gone */
  traceId?: string | null | undefined;
  entry: ApiJudgeEvaluationVerdict;
  /** The judge's definition, for its labels or score range */
  judge?: ApiJudge | undefined;
}

/**
 * The user's rating of one judge verdict, and those of other reviewers. Partial or Disagree opens a note and a picker for the
 * verdict the reviewer thinks is right. "Re-run judge" asks the same judge again with the note;
 * the answer is shown beside the original and the reviewer's, never in place of them.
 */
export function VerdictReview({ executionId, traceId, entry, judge }: VerdictReviewProps) {
  const { user, can } = useAuth();
  const { data: annotations } = useAnnotations();
  const save = useSaveAnnotation();
  const recheck = useRecheckAnnotation();
  const remove = useDeleteAnnotation();

  const reviews = useMemo(
    () =>
      reviewsOf(
        annotations,
        { type: "judge_verdict", id: executionId, subId: entry.judge_id },
        user?.email,
      ),
    [annotations, executionId, entry.judge_id, user?.email],
  );
  const annotation = reviews.mine as Annotation<VerdictSnapshot> | undefined;
  const choices = verdictChoices(judge);

  const [editing, setEditing] = useState(false);
  const [comment, setComment] = useState("");
  const [corrected, setCorrected] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);

  const openEditor = (a: Annotation | undefined) => {
    setComment(a?.comment ?? "");
    setCorrected(a?.corrected_verdict != null ? String(a.corrected_verdict) : "");
    setFieldError(null);
    setEditing(true);
  };

  const persist = (
    rating: AnnotationRating,
    note: string | null,
    correctedVerdict: Verdict | null,
    onSaved?: (saved: Annotation) => void,
  ) =>
    save.mutate(
      {
        target_type: "judge_verdict",
        target_id: executionId,
        sub_id: entry.judge_id,
        rating,
        comment: note,
        corrected_verdict: correctedVerdict,
        // What the reviewer is rating now. If it differs from the saved copy, the copy is replaced.
        verdict: {
          judge_name: entry.judge_name,
          verdict: entry.verdict,
          analysis: entry.analysis,
          trace_id: traceId ?? null,
          judge_version: entry.judge_version ?? null,
        },
      },
      onSaved ? { onSuccess: onSaved } : undefined,
    );

  const snap = annotation?.snapshot;
  // The saved review is of an older verdict (a newer scan changed it): rating again starts afresh.
  const stale = Boolean(snap && !sameVerdict(snap.verdict, entry.verdict));
  const current = stale ? undefined : annotation;

  const handleRate = (rating: AnnotationRating) => {
    if (rating === "agree") setEditing(false);
    const keepCorrected = rating === "agree" ? null : (current?.corrected_verdict ?? null);
    persist(rating, current?.comment ?? null, keepCorrected, (saved) => {
      if (wantsNote(rating) && !saved.comment) openEditor(saved);
    });
  };

  const handleSaveNote = () => {
    const parsed = parseCorrectedVerdict(corrected, choices);
    if (corrected.trim() && parsed === null && choices.kind === "score") {
      setFieldError(`Enter a score between ${choices.min} and ${choices.max}.`);
      return;
    }
    persist(current?.rating ?? "disagree", comment.trim() || null, parsed, () => setEditing(false));
  };

  const hasNote = Boolean(current?.comment) || wantsNote(current?.rating);
  const error = errorText(save.error) || errorText(recheck.error) || errorText(remove.error);
  const others = (
    <OtherReviews
      reviews={reviews.others}
      onRemove={user?.role.is_admin ? (id) => remove.mutate(id) : undefined}
      removing={remove.isPending}
    />
  );

  if (!can("annotations:write")) {
    const all = annotation ? [annotation, ...reviews.others] : reviews.others;
    return <OtherReviews reviews={all} removing={false} />;
  }

  return (
    <div className="mt-2 space-y-2 border-t border-border/50 pt-2 text-xs text-foreground">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-muted-foreground">Your review</span>
        <RatingButtons value={current?.rating} onRate={handleRate} disabled={save.isPending} />
        {annotation && (
          <ReviewMeta
            annotation={annotation}
            onRemove={() => remove.mutate(annotation.id)}
            removing={remove.isPending}
          />
        )}
      </div>

      {stale && snap && (
        <p className="flex items-center gap-1.5 text-warning">
          <AlertTriangle className="size-3 shrink-0" />
          Your review is of an earlier verdict ({String(snap.verdict)}, saved{" "}
          {absTime(snap.captured_at)}). Rate again to review this one.
        </p>
      )}

      {editing ? (
        <div className="space-y-2">
          <CorrectedVerdictField
            choices={choices}
            value={corrected}
            onChange={(v) => {
              setCorrected(v);
              setFieldError(null);
            }}
          />
          {fieldError && <p className="text-destructive">{fieldError}</p>}
          <textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            rows={3}
            maxLength={4000}
            placeholder="What did the judge get wrong? Point at the span or field if you can."
            className={noteCls}
          />
          <NoteActions
            saving={save.isPending}
            onSave={handleSaveNote}
            onCancel={() => setEditing(false)}
          />
        </div>
      ) : current && (current.comment || current.corrected_verdict != null) ? (
        <div className="space-y-1 rounded-md border border-border/60 bg-background/40 p-2">
          {current.corrected_verdict != null && (
            <div>
              <span className="text-muted-foreground">Your verdict: </span>
              <span className="font-bold">{String(current.corrected_verdict)}</span>
            </div>
          )}
          {current.comment && (
            <p className="whitespace-pre-wrap leading-relaxed">{current.comment}</p>
          )}
          <button
            type="button"
            onClick={() => openEditor(current)}
            className="cursor-pointer text-muted-foreground hover:text-foreground hover:underline"
          >
            Edit note
          </button>
        </div>
      ) : current && wantsNote(current.rating) ? (
        <button
          type="button"
          onClick={() => openEditor(current)}
          className="cursor-pointer text-muted-foreground hover:text-foreground hover:underline"
        >
          Add a note
        </button>
      ) : null}

      {current && (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => recheck.mutate(current.id)}
            disabled={recheck.isPending || editing}
            className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-border bg-card px-2.5 font-semibold hover:bg-elevated disabled:cursor-default disabled:opacity-50"
          >
            <RefreshCw className={recheck.isPending ? "size-3 animate-spin" : "size-3"} />
            {recheck.isPending
              ? "Re-running judge…"
              : hasNote
                ? "Re-run judge with my note"
                : "Re-run judge"}
          </button>
          <span className="text-muted-foreground">
            Same judge, same input{hasNote ? ", plus your note" : ""}. The original verdict and
            yours stay as they are.
          </span>
        </div>
      )}

      {current?.recheck && <RecheckComparison annotation={current} />}

      {others}

      {error && <p className="text-destructive">{error}</p>}
    </div>
  );
}

function CorrectedVerdictField({
  choices,
  value,
  onChange,
}: {
  choices: VerdictChoices;
  value: string;
  onChange: (value: string) => void;
}) {
  const label = <span className="text-muted-foreground">The right verdict (optional):</span>;
  if (choices.kind === "labels") {
    return (
      <label className="flex flex-wrap items-center gap-2">
        {label}
        <select
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="h-7 rounded-md border border-border bg-card px-2 text-xs"
        >
          <option value="">Not sure</option>
          {choices.options.map((o) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
      </label>
    );
  }
  if (choices.kind === "score") {
    return (
      <label className="flex flex-wrap items-center gap-2">
        {label}
        <input
          type="number"
          min={choices.min}
          max={choices.max}
          step={0.5}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="h-7 w-20 rounded-md border border-border bg-card px-2 text-xs"
        />
        <span className="text-muted-foreground">
          {choices.min} to {choices.max}
        </span>
      </label>
    );
  }
  return (
    <label className="flex flex-wrap items-center gap-2">
      {label}
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        maxLength={200}
        className="h-7 w-48 rounded-md border border-border bg-card px-2 text-xs"
      />
    </label>
  );
}

/** Original verdict | the reviewer's | the judge's after the note. */
function RecheckComparison({ annotation }: { annotation: Annotation<VerdictSnapshot> }) {
  const rerun = annotation.recheck;
  if (!rerun) return null;
  const mine = annotation.corrected_verdict;
  const agreesWithReviewer = mine != null && sameVerdict(rerun.verdict, mine);
  const outcome = !rerun.changed
    ? "The judge kept its verdict."
    : agreesWithReviewer
      ? "The judge now agrees with you."
      : "The judge changed its verdict.";

  return (
    <div className="space-y-2 rounded-md border border-border/60 bg-background/40 p-2">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <Cell
          title="Judge, when you reviewed"
          value={String(annotation.snapshot?.verdict ?? "—")}
        />
        <Cell
          title="You"
          value={
            mine != null ? String(mine) : annotation.rating ? RATING_LABEL[annotation.rating] : "—"
          }
        />
        <Cell
          title={rerun.with_note ? "Judge after your note" : "Judge, re-run"}
          value={String(rerun.verdict)}
          highlight
        />
      </div>
      <p className="font-semibold">{outcome}</p>
      {rerun.analysis && (
        <details>
          <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
            The judge's reasoning
          </summary>
          <p className="mt-1 whitespace-pre-wrap leading-relaxed">{rerun.analysis}</p>
        </details>
      )}
      <p className="text-muted-foreground">
        {rerun.judge_name ?? "Judge"}
        {rerun.model ? ` · ${rerun.model}` : ""} · <RelTime iso={rerun.ran_at} prefix="ran " />
        {rerun.input_source === "rebuilt" ? " · input rebuilt from the trace" : ""}
      </p>
    </div>
  );
}

function Cell({ title, value, highlight }: { title: string; value: string; highlight?: boolean }) {
  return (
    <div
      className={
        highlight
          ? "rounded border border-primary/40 bg-primary/10 p-1.5"
          : "rounded border border-border/60 p-1.5"
      }
    >
      <div className="text-muted-foreground">{title}</div>
      <div className="break-words font-bold">{value}</div>
    </div>
  );
}
