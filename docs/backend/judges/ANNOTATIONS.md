# Reviewer annotations

A reviewer can rate two things in Auto-Fix Studio and leave a note on them:

- a **judge verdict**, in the expanded past trace reports and in the judge breakdown dialog;
- a **fix card**, under the card's actions (code fixes and Route A agent fixes).

There is no sign-in yet. Every annotation is saved as `user 1` ([identity.py](../../../backend/app/core/identity.py)).

## Rating a judge verdict

| Click | What is saved |
|---|---|
| Agree (green) | The rating. Agreeing means the judge's verdict stands, so any corrected verdict is cleared. |
| Partial (yellow) or Disagree (red) | The rating, then a note box opens with an optional "right verdict" picker. The picker offers the judge's own labels, or a number in its score range. |

The reviewer's pick is the human verdict. No model call is involved.

Only real LLM judge verdicts can be rated. Skipped judges (`N/A …`), failed judge calls and token detectors cannot.

### The saved copy

The first save of a verdict keeps a copy of it in `snapshot`:

- the judge's name, verdict and analysis;
- the exact text the judge read (`input`).

The batch scan keeps each trace's judge input in memory ([judge_input.py](../../../backend/app/services/evaluation/judge_input.py)), and the copy comes from there. If the backend restarted since the scan, the input is rebuilt from the trace and marked `rebuilt`. A rebuilt input can differ slightly from the original, because the fleet latency baseline in it moves over time.

When a newer scan shows a different verdict for the same judge and trace, the card says the review is of an earlier verdict. Rating again replaces the copy and clears the old re-run result.

### Re-run judge

`POST /api/annotations/{id}/recheck` runs the same judge again, with its current instructions and model, on the saved input. The reviewer's note is appended as a `REVIEWER_NOTE` block. The block holds:

- the earlier verdict;
- the reviewer's rating;
- the reviewer's comment;
- an instruction to check the note against the trace instead of taking it as fact.

The reviewer's corrected verdict is **not** sent. The judge sees the objection and the reason, not the answer, so a re-run is a second look rather than an echo.

The result is saved in `recheck`, next to the original verdict and the reviewer's. It never replaces either of them. The page shows all three side by side: "Judge, when you reviewed", "You", and "Judge after your note".

If the saved input was cut (over 100,000 characters) or is missing, the re-run rebuilds it from the trace. If that also fails, the route answers 409.

## Rating a fix card

The ratings are the same. The note is meant for the fix agents. Every propose call adds the reviewer's input to the judge findings the agents read (`annotation_service.with_human_review`):

- judge entries the reviewer rated get a `human_review` field;
- the reviewer's note on this fix (matched by trace + component + category) goes first, as a `human_reviewer` entry with the verdict `N/A (reviewer note)`. It goes first so prompts that cut long findings at 3,000 characters keep it. The N/A verdict means code that scores verdicts, such as Route A's inciting-judge lookup, skips it.

This applies to `POST /api/gitops/propose-fix`, `POST /api/gitops/batch-propose` and `POST /api/agent-fix/propose`.

Once a proposal exists, the card shows **Re-propose with my note**, which proposes again. In Auto-Fix history, the proposal event says "Proposed with the reviewer's note on this fix."

A verdict the reviewer overrules does not remove its fix card or dismiss the fix. That is still the reviewer's call.

## Storage and endpoints

Annotations are stored in `backend/data/annotations.json` as `{"version": 1, "annotations": [...]}`:

- one annotation per target per author;
- `target_type` is `judge_verdict` (`target_id` = execution id, `sub_id` = judge id) or `fix_card` (`target_id` = trace id, `sub_id` = `component|category`);
- an unreadable file is moved to `data/archive/` and the store starts empty.

| Method | Path | Does |
|---|---|---|
| GET | `/api/annotations?target_type=&target_id=&limit=` | List, most recently updated first |
| PUT | `/api/annotations` | Create or update the current user's annotation of a target |
| POST | `/api/annotations/{id}/recheck` | Re-run the judge with the note (404 when the annotation or judge is gone, 409 when there is no input) |
| DELETE | `/api/annotations/{id}` | Delete |

Code:

- [annotations.py (routes)](../../../backend/app/api/v1/routes/annotations.py)
- [annotation_service.py](../../../backend/app/services/evaluation/annotation_service.py)
- [annotations_repository.py](../../../backend/app/repositories/annotations_repository.py)
- UI: [VerdictReview.tsx](../../../frontend-3/src/components/annotations/VerdictReview.tsx) and [FixReview.tsx](../../../frontend-3/src/components/annotations/FixReview.tsx)
- Tests: [test_annotations.py](../../../backend/tests/test_annotations.py) and [annotations.test.tsx](../../../frontend-3/src/test/annotations.test.tsx)
