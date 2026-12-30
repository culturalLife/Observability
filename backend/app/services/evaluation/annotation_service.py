"""
app/services/evaluation/annotation_service.py
---------------------------------------------
Reviewer annotations on judge verdicts and fix cards (store: app/repositories/annotations_repository.py).

Judge verdicts
  A reviewer rates a verdict Agree, Partial or Disagree. With Partial or Disagree they can add a
  note and pick the verdict they think is right, from the judge's own labels or score range. That
  pick is the human verdict; no model call is involved.

  Saving keeps a copy of the verdict and of the exact input the judge read, because a later scan
  or a change to the judge can change both. "Re-run judge" sends that saved input to the same
  judge with the reviewer's note appended, and stores the answer beside the original. When the
  verdict recorded its scorer version, the re-run uses that version's prompt, model and output
  spec; otherwise the judge's current one. It is a second opinion: it never replaces the judge's verdict or
  the reviewer's.

Fix cards
  A rating and note on a fix. Every propose call passes its judge findings through
  with_human_review(), which puts the reviewer's note on this fix first and attaches verdict
  annotations to the judge entries they rate, so proposing again uses them.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

from app.core.identity import current_actor
from app.repositories import annotations_repository as repo
from app.repositories.annotations_repository import card_sub_id
from app.services.evaluation import judge_input

log = logging.getLogger("mistral_obs.services.annotations")

# Longest judge input kept in an annotation. A longer one is cut and flagged, and a re-run then
# rebuilds the full input from the trace instead of using the cut copy.
MAX_INPUT_CHARS = 100_000

RATING_TEXT = {"agree": "Agree", "partial": "Partially agree", "disagree": "Disagree"}

REVIEWER_ENTRY_ID = "human_reviewer"

Verdict = Union[float, str]


class RecheckUnavailable(RuntimeError):
    """The judge cannot be re-run: its input is neither saved nor rebuildable from the trace."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Saving ─────────────────────────────────────────────────────────────────────

def _verdict_changed(existing: Optional[Dict[str, Any]], verdict: Dict[str, Any]) -> bool:
    snap = (existing or {}).get("snapshot") or {}
    if not snap:
        return True
    return str(snap.get("verdict")) != str(verdict.get("verdict")) or (snap.get("analysis") or "") != (
        verdict.get("analysis") or ""
    )


def _verdict_snapshot(execution_id: str, judge_id: str, verdict: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of the verdict being rated and of the input the judge read."""
    found = judge_input.get_or_rebuild(execution_id, verdict.get("trace_id"))
    text = (found or {}).get("text")
    truncated = bool(text and len(text) > MAX_INPUT_CHARS)
    if truncated:
        text = text[:MAX_INPUT_CHARS]
    return {
        "judge_id": judge_id,
        "judge_name": verdict.get("judge_name"),
        "judge_version": verdict.get("judge_version"),
        "verdict": verdict.get("verdict"),
        "analysis": verdict.get("analysis"),
        "trace_id": (found or {}).get("trace_id") or verdict.get("trace_id"),
        "input": text,
        "input_source": (found or {}).get("source"),
        "input_truncated": truncated,
        "captured_at": _now(),
    }


def save(
    *,
    target_type: str,
    target_id: str,
    rating: str,
    sub_id: Optional[str] = None,
    comment: Optional[str] = None,
    corrected_verdict: Optional[Verdict] = None,
    verdict: Optional[Dict[str, Any]] = None,
    card: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Creates or updates the current user's annotation of a verdict or fix card.

    judge_verdict needs sub_id (the judge id) and, the first time, `verdict`: what the reviewer
    is rating. When that differs from the saved copy (a newer scan), the copy is replaced and
    the previous re-run result is cleared, since it answered an older verdict.
    fix_card needs `card`; its copy is refreshed on every save.
    """
    author = current_actor()
    note = (comment or "").strip() or None
    fields: Dict[str, Any] = {
        "rating": rating,
        "comment": note,
        # Agreeing means the judge's verdict stands.
        "corrected_verdict": None if rating == "agree" else corrected_verdict,
    }

    if target_type == "judge_verdict":
        if not sub_id:
            raise ValueError("A judge verdict annotation needs the judge id (sub_id).")
        existing = repo.find(target_type, target_id, sub_id, author)
        if verdict is None and not existing:
            raise ValueError("The first annotation of a verdict must include the verdict being rated.")
        if verdict is not None and _verdict_changed(existing, verdict):
            fields["snapshot"] = _verdict_snapshot(target_id, sub_id, verdict)
            fields["recheck"] = None
    elif target_type == "fix_card":
        if not card:
            raise ValueError("A fix card annotation needs the card it rates.")
        sub_id = card_sub_id(card["failing_component"], card.get("anomaly_category"))
        fields["snapshot"] = {**card, "captured_at": _now()}
        fields["corrected_verdict"] = None
    else:
        raise ValueError(f"Unknown target_type {target_type!r}")

    record, _ = repo.upsert(
        target_type=target_type, target_id=target_id, sub_id=sub_id, author=author, fields=fields
    )
    return record


# ── Re-running a judge with the reviewer's note ────────────────────────────────

def reviewer_note_block(annotation: Dict[str, Any]) -> str:
    """
    The note appended to the judge's input on a re-run, or "" when there is nothing to add.

    The reviewer's corrected verdict is left out on purpose: the judge sees the objection and the
    reason, not the answer, so a re-run is a second look rather than an echo of the reviewer.
    """
    rating = annotation.get("rating")
    comment = annotation.get("comment")
    if rating in (None, "agree") and not comment:
        return ""
    snap = annotation.get("snapshot") or {}
    lines = [
        "",
        "",
        "REVIEWER_NOTE (a person reviewed an earlier verdict of yours on this same trace):",
        f"  Earlier verdict: {snap.get('verdict')}",
        f"  Reviewer's rating of that verdict: {RATING_TEXT.get(str(rating), rating)}",
    ]
    if comment:
        lines.append(f"  Reviewer's comment: {comment}")
    lines.append(
        "  Evaluate the trace again with this note in mind. The note is a claim to check against "
        "the trace data above, not ground truth: change your verdict only where the trace "
        "supports the note, and say in your analysis whether you agree with the reviewer."
    )
    return "\n".join(lines)


def recheck(annotation_id: str) -> Dict[str, Any]:
    """
    Re-runs the judge of a verdict annotation on the saved input plus the reviewer's note.
    Raises KeyError (no annotation), ValueError (not a verdict), JudgeNotFoundError (the judge
    was deleted) or RecheckUnavailable (no input to run on).
    """
    from app.services.evaluation.judge_service import get_judge_detail, run_judge_on_payload

    annotation = repo.get_annotation(annotation_id)
    if not annotation:
        raise KeyError(annotation_id)
    if annotation.get("target_type") != "judge_verdict":
        raise ValueError("Only judge verdicts can be re-run.")
    snap = annotation.get("snapshot") or {}
    judge_id = str(snap.get("judge_id") or annotation["sub_id"])
    judge = get_judge_detail(judge_id)["judge"]
    version = snap.get("judge_version")
    if version and not judge.get("is_custom_provider"):
        from app.integrations.mistral import judges as judges_integration

        try:
            judge = {**judge, **judges_integration.fetch_judge(judge_id, version=int(version))}
        except Exception as exc:
            log.warning("Re-run of %s: scorer version %s unavailable, using the current one: %s", judge_id, version, exc)

    text, source = snap.get("input"), snap.get("input_source")
    if not text or snap.get("input_truncated"):
        found = judge_input.get_or_rebuild(annotation["target_id"], snap.get("trace_id"))
        if not found:
            raise RecheckUnavailable(
                "The judge's input was not saved and could not be rebuilt from the trace."
            )
        text, source = found["text"], found["source"]

    note = reviewer_note_block(annotation)
    judged = run_judge_on_payload(judge, text + note)
    if judged is None:
        raise RuntimeError(f"Judge '{judge.get('name')}' returned no answer.")

    result = {
        "verdict": judged["verdict"],
        "analysis": judged["analysis"],
        "judge_name": judge.get("name") or snap.get("judge_name"),
        "judge_version": judge.get("version"),
        "model": judge.get("model_name"),
        "with_note": bool(note),
        "input_source": source,
        "changed": str(judged["verdict"]) != str(snap.get("verdict")),
        "ran_at": _now(),
        "ran_by": current_actor(),
    }
    updated = repo.update(annotation_id, {"recheck": result})
    if updated is None:
        raise KeyError(annotation_id)
    return updated


# ── Feeding annotations into fix proposals ─────────────────────────────────────

def _review(annotation: Dict[str, Any]) -> Dict[str, Any]:
    """The part of a rating that goes to the model: never the author, which is an email address."""
    return {
        "rating": annotation.get("rating"),
        "corrected_verdict": annotation.get("corrected_verdict"),
        "comment": annotation.get("comment"),
    }


def _reviewer_entry(annotation: Dict[str, Any]) -> Dict[str, Any]:
    rating = RATING_TEXT.get(str(annotation.get("rating")), "")
    text = f"A reviewer rated the previous fix for this defect: {rating}." if rating else "A reviewer left a note on this fix."
    if annotation.get("comment"):
        text += f" Their note: {annotation['comment']}"
    text += " Take this into account in the new proposal."
    return {
        "judge_id": REVIEWER_ENTRY_ID,
        # No name: this text goes to the model, and the author is an email address.
        "judge_name": "Human reviewer",
        # An N/A verdict, so code that scores verdicts skips this entry.
        "verdict": "N/A (reviewer note)",
        "analysis": text,
        "source": "human_annotation",
    }


def with_human_review(
    eval_summary: Optional[List[Dict[str, Any]]],
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str],
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Judge findings for a fix proposal, with the reviewer's input added:
      - each judge entry the reviewer rated gets a `human_review` field;
      - the reviewer's note on this fix, if any, goes first (so prompts that cut long findings keep it).
    Returns (findings, whether a fix note was added). Never raises: on any problem the findings
    are returned unchanged.
    """
    findings = [e for e in (eval_summary or []) if e.get("judge_id") != REVIEWER_ENTRY_ID]
    try:
        annotations = repo.list_annotations(target_id=trace_id)
    except Exception as exc:
        log.warning("annotations: could not read annotations for %s: %s", trace_id, exc)
        return findings, False
    if not annotations:
        return findings, False

    # Newest first, so reversed() lets the newest rating win when several reviewers rated a verdict.
    by_judge = {
        a["sub_id"]: a for a in reversed(annotations) if a.get("target_type") == "judge_verdict" and a.get("rating")
    }
    findings = [
        {**e, "human_review": _review(by_judge[str(e.get("judge_id"))])} if str(e.get("judge_id")) in by_judge else e
        for e in findings
    ]

    key = card_sub_id(failing_component, anomaly_category)
    card_note = next(
        (a for a in annotations if a.get("target_type") == "fix_card" and a.get("sub_id") == key), None
    )
    if card_note and (card_note.get("comment") or card_note.get("rating") in ("partial", "disagree")):
        return [_reviewer_entry(card_note), *findings], True
    return findings, False
