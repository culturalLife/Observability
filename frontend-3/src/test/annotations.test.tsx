import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  Annotation,
  ApiJudge,
  ApiJudgeEvaluationVerdict,
  SaveAnnotationRequest,
  VerdictSnapshot,
} from "@/api/client";
import {
  cardSubId,
  isAnnotatableVerdict,
  parseCorrectedVerdict,
  upsertAnnotation,
  verdictChoices,
} from "@/lib/annotations";
import type { User } from "@/api/auth";
import { AsUser, testUser } from "@/test/as-user";

const store: { annotations: Annotation[] } = { annotations: [] };
const saveAnnotation = vi.fn();
const recheckAnnotation = vi.fn();

vi.mock("@/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/client")>();
  return {
    ...actual,
    fetchAnnotations: vi.fn(async () => store.annotations),
    saveAnnotation: (payload: SaveAnnotationRequest) => saveAnnotation(payload),
    recheckAnnotation: (id: string) => recheckAnnotation(id),
    deleteAnnotation: vi.fn(async (id: string) => ({ deleted: id })),
  };
});

// Imported after the mock so the component uses the fake API.
const { VerdictReview } = await import("@/components/annotations/VerdictReview");

const JUDGE: ApiJudge = {
  id: "judge-goal",
  name: "Workflow Goal Attainment",
  description: "",
  model_name: "mistral-medium-latest",
  instructions: "",
  output: {
    type: "CLASSIFICATION",
    options: [
      { value: "GOAL_ACHIEVED", description: "" },
      { value: "GOAL_FAILED", description: "" },
    ],
  },
};

const ENTRY: ApiJudgeEvaluationVerdict = {
  judge_id: "judge-goal",
  judge_name: "Workflow Goal Attainment",
  verdict: "GOAL_FAILED",
  analysis: "Final result is rejected.",
};

function annotation(
  overrides: Partial<Annotation<VerdictSnapshot>> = {},
): Annotation<VerdictSnapshot> {
  return {
    id: "a1",
    target_type: "judge_verdict",
    target_id: "claim-42",
    sub_id: "judge-goal",
    rating: "disagree",
    comment: null,
    corrected_verdict: null,
    snapshot: {
      judge_id: "judge-goal",
      judge_name: "Workflow Goal Attainment",
      verdict: "GOAL_FAILED",
      analysis: "Final result is rejected.",
      trace_id: "raw-trace",
      input: "WORKFLOW_OBJECTIVE: …",
      input_source: "scan",
      input_truncated: false,
      captured_at: "2026-11-05T09:00:00Z",
    },
    recheck: null,
    author: "ana@example.com",
    created_at: "2026-11-05T09:00:00Z",
    updated_at: "2026-11-05T09:00:00Z",
    ...overrides,
  };
}

function wrap(node: ReactNode, user: User = testUser("ana@example.com")) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AsUser user={user}>{node}</AsUser>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  store.annotations = [];
  saveAnnotation.mockReset();
  recheckAnnotation.mockReset();
});

describe("annotation helpers", () => {
  it("reviews only real judge verdicts", () => {
    expect(isAnnotatableVerdict(ENTRY)).toBe(true);
    expect(isAnnotatableVerdict({ ...ENTRY, verdict: "N/A (No Tools Used)" })).toBe(false);
    expect(isAnnotatableVerdict({ ...ENTRY, status: "judge_unavailable" })).toBe(false);
    expect(isAnnotatableVerdict({ ...ENTRY, category: "token_efficiency" })).toBe(false);
  });

  it("offers the judge's own labels or score range", () => {
    expect(verdictChoices(JUDGE)).toEqual({
      kind: "labels",
      options: ["GOAL_ACHIEVED", "GOAL_FAILED"],
    });
    expect(verdictChoices({ ...JUDGE, output: { type: "REGRESSION", min: 1, max: 5 } })).toEqual({
      kind: "score",
      min: 1,
      max: 5,
    });
    expect(verdictChoices(undefined)).toEqual({ kind: "free" });
  });

  it("parses a score only inside the judge's range", () => {
    const score = { kind: "score", min: 1, max: 5 } as const;
    expect(parseCorrectedVerdict("4.5", score)).toBe(4.5);
    expect(parseCorrectedVerdict("9", score)).toBeNull();
    expect(parseCorrectedVerdict("  ", score)).toBeNull();
    expect(parseCorrectedVerdict("GOAL_ACHIEVED", { kind: "labels", options: [] })).toBe(
      "GOAL_ACHIEVED",
    );
  });

  it("keys fix cards the way the backend does", () => {
    expect(cardSubId(" process_claim ", undefined)).toBe("process_claim|OTHER");
    expect(cardSubId("process_claim", "GOAL_FAILED")).toBe("process_claim|GOAL_FAILED");
  });

  it("replaces a saved annotation in the cached list", () => {
    const list = [annotation({ id: "a1", comment: "old" }), annotation({ id: "a2" })];
    const next = upsertAnnotation(list, annotation({ id: "a1", comment: "new" }));
    expect(next.map((a) => [a.id, a.comment])).toEqual([
      ["a1", "new"],
      ["a2", null],
    ]);
  });
});

describe("VerdictReview", () => {
  it("Disagree saves the rating with the verdict being rated, then opens the note", async () => {
    saveAnnotation.mockImplementation(async (p: SaveAnnotationRequest) =>
      annotation({ rating: p.rating }),
    );
    wrap(<VerdictReview executionId="claim-42" traceId="raw-trace" entry={ENTRY} judge={JUDGE} />);

    fireEvent.click(screen.getByRole("radio", { name: /disagree/i }));

    await waitFor(() => expect(saveAnnotation).toHaveBeenCalledTimes(1));
    expect(saveAnnotation.mock.calls[0]![0]).toMatchObject({
      target_type: "judge_verdict",
      target_id: "claim-42",
      sub_id: "judge-goal",
      rating: "disagree",
      verdict: { verdict: "GOAL_FAILED", trace_id: "raw-trace" },
    });
    expect(await screen.findByPlaceholderText(/what did the judge get wrong/i)).toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "GOAL_ACHIEVED" } });
    fireEvent.change(screen.getByPlaceholderText(/what did the judge get wrong/i), {
      target: { value: "Approved on retry." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save note" }));

    await waitFor(() => expect(saveAnnotation).toHaveBeenCalledTimes(2));
    expect(saveAnnotation.mock.calls[1]![0]).toMatchObject({
      rating: "disagree",
      comment: "Approved on retry.",
      corrected_verdict: "GOAL_ACHIEVED",
    });
  });

  it("shows the re-run beside the original and the reviewer's verdict", async () => {
    store.annotations = [
      annotation({
        comment: "Approved on retry.",
        corrected_verdict: "GOAL_ACHIEVED",
        recheck: {
          verdict: "GOAL_ACHIEVED",
          analysis: "Span 3 shows approval.",
          judge_name: "Workflow Goal Attainment",
          model: "mistral-medium-latest",
          with_note: true,
          input_source: "scan",
          changed: true,
          ran_at: "2026-11-05T09:05:00Z",
          ran_by: "user 1",
        },
      }),
    ];
    wrap(<VerdictReview executionId="claim-42" entry={ENTRY} judge={JUDGE} />);

    expect(await screen.findByText("The judge now agrees with you.")).toBeInTheDocument();
    expect(screen.getByText("Judge after your note")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /re-run judge with my note/i })).toBeInTheDocument();
  });

  it("flags a review of an older verdict and starts afresh when rated again", async () => {
    store.annotations = [annotation({ comment: "Old note", corrected_verdict: "GOAL_ACHIEVED" })];
    saveAnnotation.mockImplementation(async () => annotation({ rating: "agree" }));
    wrap(
      <VerdictReview
        executionId="claim-42"
        entry={{ ...ENTRY, verdict: "LOOP_THRASH_DETECTED" }}
        judge={JUDGE}
      />,
    );

    expect(await screen.findByText(/your review is of an earlier verdict/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /re-run judge/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: "Agree" }));
    await waitFor(() => expect(saveAnnotation).toHaveBeenCalledTimes(1));
    expect(saveAnnotation.mock.calls[0]![0]).toMatchObject({
      rating: "agree",
      comment: null,
      corrected_verdict: null,
      verdict: { verdict: "LOOP_THRASH_DETECTED" },
    });
  });
});

describe("reviews of more than one person", () => {
  const theirs = () =>
    annotation({ id: "b1", author: "ben@example.com", rating: "agree", comment: "Looks right." });

  it("shows another person's review without a way to change it", async () => {
    store.annotations = [theirs()];
    wrap(<VerdictReview executionId="claim-42" entry={ENTRY} judge={JUDGE} />);

    expect(await screen.findByText("Looks right.")).toBeInTheDocument();
    expect(screen.getByText("ben@example.com")).toBeInTheDocument();
    // The user has not rated yet, so no button is selected and there is nothing to remove.
    for (const radio of screen.getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  });

  it("lets a read-only user read the reviews but not rate", async () => {
    store.annotations = [theirs(), annotation()];
    wrap(
      <VerdictReview executionId="claim-42" entry={ENTRY} judge={JUDGE} />,
      testUser("vic@example.com", ["observability:read"]),
    );

    expect(await screen.findByText("ben@example.com")).toBeInTheDocument();
    expect(screen.getByText("ana@example.com")).toBeInTheDocument();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
