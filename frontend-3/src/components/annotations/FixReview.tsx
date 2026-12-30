import { useMemo, useState } from "react";
import { MessageSquare, Sparkles } from "lucide-react";

import type { Annotation, AnnotationRating, SaveAnnotationRequest } from "@/api/client";
import { useAnnotations, useDeleteAnnotation, useSaveAnnotation } from "@/api/queries";
import { NoteActions, OtherReviews, RatingButtons, ReviewMeta } from "@/components/annotations/ReviewControls";
import { useAuth } from "@/context/auth-context";
import { cardSubId, errorText, noteCls, reviewsOf, wantsNote } from "@/lib/annotations";

type CardContext = Omit<
  NonNullable<SaveAnnotationRequest["card"]>,
  "failing_component" | "anomaly_category"
>;

interface FixReviewProps {
  traceId: string;
  component: string;
  category?: string | null | undefined;
  /** What the reviewer sees on the card, saved with the review */
  context: CardContext;
  /** A fix has been proposed on this card */
  hasProposal: boolean;
  /**
   * Proposes again; the backend adds the saved note to what the fix agents read. Leave it out
   * once the fix has shipped.
   */
  onRepropose?: (() => void) | undefined;
  reproposing?: boolean | undefined;
}

/** The user's rating and note on a fix, and those of other reviewers. The note goes to the fix agents on the next proposal. */
export function FixReview({
  traceId,
  component,
  category,
  context,
  hasProposal,
  onRepropose,
  reproposing,
}: FixReviewProps) {
  const { user, can } = useAuth();
  const { data: annotations } = useAnnotations();
  const save = useSaveAnnotation();
  const remove = useDeleteAnnotation();
  const subId = cardSubId(component, category);

  const reviews = useMemo(
    () => reviewsOf(annotations, { type: "fix_card", id: traceId, subId }, user?.email),
    [annotations, traceId, subId, user?.email],
  );
  const annotation = reviews.mine;

  const [editing, setEditing] = useState(false);
  const [comment, setComment] = useState("");

  const openEditor = (a: Annotation | undefined) => {
    setComment(a?.comment ?? "");
    setEditing(true);
  };

  const persist = (
    rating: AnnotationRating,
    note: string | null,
    onSaved?: (saved: Annotation) => void,
  ) =>
    save.mutate(
      {
        target_type: "fix_card",
        target_id: traceId,
        rating,
        comment: note,
        card: { failing_component: component, anomaly_category: category ?? undefined, ...context },
      },
      onSaved ? { onSuccess: onSaved } : undefined,
    );

  const handleRate = (rating: AnnotationRating) => {
    if (rating === "agree") setEditing(false);
    persist(rating, annotation?.comment ?? null, (saved) => {
      if (wantsNote(rating) && !saved.comment) openEditor(saved);
    });
  };

  const hasNote = Boolean(annotation?.comment) || wantsNote(annotation?.rating);
  const error = errorText(save.error) || errorText(remove.error);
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
    <div className="space-y-2 rounded-lg border border-border/60 bg-card/50 p-3 text-xs text-foreground">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 font-semibold">
          <MessageSquare className="size-3.5 text-muted-foreground" /> Your review of this fix
        </span>
        <RatingButtons value={annotation?.rating} onRate={handleRate} disabled={save.isPending} />
        {annotation && (
          <ReviewMeta
            annotation={annotation}
            onRemove={() => remove.mutate(annotation.id)}
            removing={remove.isPending}
          />
        )}
      </div>

      {editing ? (
        <div className="space-y-2">
          <textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            rows={3}
            maxLength={4000}
            placeholder="What should the fix do differently? The fix agents read this on the next proposal."
            className={noteCls}
          />
          <NoteActions
            saving={save.isPending}
            onSave={() =>
              persist(annotation?.rating ?? "disagree", comment.trim() || null, () =>
                setEditing(false),
              )
            }
            onCancel={() => setEditing(false)}
          />
        </div>
      ) : annotation?.comment ? (
        <div className="space-y-1 rounded-md border border-border/60 bg-background/40 p-2">
          <p className="whitespace-pre-wrap leading-relaxed">{annotation.comment}</p>
          <button
            type="button"
            onClick={() => openEditor(annotation)}
            className="cursor-pointer text-muted-foreground hover:text-foreground hover:underline"
          >
            Edit note
          </button>
        </div>
      ) : annotation && wantsNote(annotation.rating) ? (
        <button
          type="button"
          onClick={() => openEditor(annotation)}
          className="cursor-pointer text-muted-foreground hover:text-foreground hover:underline"
        >
          Add a note
        </button>
      ) : null}

      {hasNote && !editing && !hasProposal && (
        <p className="text-muted-foreground">
          Your note goes to the fix agents when this fix is proposed.
        </p>
      )}
      {hasNote && !editing && hasProposal && onRepropose && (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onRepropose}
            disabled={reproposing}
            className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md bg-primary px-3 font-semibold text-primary-foreground disabled:opacity-50"
          >
            <Sparkles className="size-3" />{" "}
            {reproposing ? "Re-proposing…" : "Re-propose with my note"}
          </button>
          <span className="text-muted-foreground">Replaces the current proposal on this card.</span>
        </div>
      )}

      {others}

      {error && <p className="text-destructive">{error}</p>}
    </div>
  );
}
