import { Check, Minus, Trash2, X } from "lucide-react";

import type { Annotation, AnnotationRating } from "@/api/client";
import { RelTime } from "@/components/shared/primitives";
import { RATINGS, RATING_LABEL } from "@/lib/annotations";
import { cn } from "@/lib/utils";

const ICON = { agree: Check, partial: Minus, disagree: X } as const;

// Full class names so Tailwind keeps them.
const TONE = {
  success: {
    on: "border-success/50 bg-success/20 text-success",
    off: "hover:border-success/50 hover:text-success",
  },
  warning: {
    on: "border-warning/50 bg-warning/20 text-warning",
    off: "hover:border-warning/50 hover:text-warning",
  },
  destructive: {
    on: "border-destructive/50 bg-destructive/20 text-destructive",
    off: "hover:border-destructive/50 hover:text-destructive",
  },
} as const;

/** Agree / Partial / Disagree, green / yellow / red. */
export function RatingButtons({
  value,
  onRate,
  disabled,
}: {
  value: AnnotationRating | null | undefined;
  onRate: (rating: AnnotationRating) => void;
  disabled?: boolean;
}) {
  return (
    <div role="radiogroup" aria-label="Your rating" className="inline-flex items-center gap-1">
      {RATINGS.map((r) => {
        const Icon = ICON[r.value];
        const on = value === r.value;
        return (
          <button
            key={r.value}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={disabled}
            onClick={() => onRate(r.value)}
            className={cn(
              "inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border px-2 text-xs font-semibold transition-colors disabled:cursor-default disabled:opacity-50",
              on
                ? TONE[r.tone].on
                : cn("border-border bg-card text-muted-foreground", TONE[r.tone].off),
            )}
          >
            <Icon className="size-3" />
            {r.label}
          </button>
        );
      })}
    </div>
  );
}

/** Reviews of other people. Only an administrator can remove them. */
export function OtherReviews({
  reviews,
  onRemove,
  removing,
}: {
  reviews: Annotation[];
  onRemove?: ((id: string) => void) | undefined;
  removing: boolean;
}) {
  if (reviews.length === 0) return null;
  return (
    <ul aria-label="Other reviews" className="space-y-1.5">
      {reviews.map((r) => (
        <li key={r.id} className="space-y-1 rounded-md border border-border/60 bg-background/40 p-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {r.rating && <span className="font-semibold">{RATING_LABEL[r.rating]}</span>}
            {r.corrected_verdict != null && (
              <span>
                <span className="text-muted-foreground">Verdict: </span>
                {String(r.corrected_verdict)}
              </span>
            )}
            <ReviewMeta
              annotation={r}
              onRemove={onRemove && (() => onRemove(r.id))}
              removing={removing}
            />
          </div>
          {r.comment && <p className="whitespace-pre-wrap leading-relaxed">{r.comment}</p>}
        </li>
      ))}
    </ul>
  );
}

/** "ana@example.com · 3m ago · Remove" */
export function ReviewMeta({
  annotation,
  onRemove,
  removing,
}: {
  annotation: Annotation;
  onRemove?: (() => void) | undefined;
  removing: boolean;
}) {
  return (
    <span className="inline-flex items-center gap-1.5 text-muted-foreground">
      <span>{annotation.author}</span>·<RelTime iso={annotation.updated_at} />
      {onRemove && (
        <>
          ·
          <button
            type="button"
            onClick={onRemove}
            disabled={removing}
            className="inline-flex cursor-pointer items-center gap-0.5 hover:text-destructive disabled:opacity-50"
          >
            <Trash2 className="size-3" /> Remove
          </button>
        </>
      )}
    </span>
  );
}

export function NoteActions({
  saving,
  onSave,
  onCancel,
  saveLabel = "Save note",
}: {
  saving: boolean;
  onSave: () => void;
  onCancel: () => void;
  saveLabel?: string;
}) {
  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        onClick={onSave}
        disabled={saving}
        className="inline-flex h-7 cursor-pointer items-center rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground disabled:opacity-50"
      >
        {saving ? "Saving…" : saveLabel}
      </button>
      <button
        type="button"
        onClick={onCancel}
        className="cursor-pointer text-xs text-muted-foreground hover:text-foreground"
      >
        Cancel
      </button>
    </div>
  );
}
