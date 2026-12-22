import { QueryClient } from "@tanstack/react-query";
import { createRouter } from "@tanstack/react-router";
import { describe, expect, it } from "vitest";

import type { FixRecord } from "@/api/client";
import { latestFixFor } from "@/lib/fix-history";
import { routeTree } from "@/routeTree.gen";

function record(overrides: Partial<FixRecord>): FixRecord {
  return {
    id: "r",
    fix_key: "",
    trace_id: "t1",
    failing_component: "process_claim",
    anomaly_category: "RUNAWAY_RETRIES",
    route: "code",
    source: "scan",
    status: "proposed",
    attempts: 1,
    target: null,
    target_agent_id: null,
    patch_type: null,
    proposal: null,
    verification: null,
    commit: null,
    pr: null,
    agent_fix_id: null,
    agent_version: null,
    dismiss_reason: null,
    events: [],
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    ...overrides,
  };
}

describe("latestFixFor", () => {
  const records = [
    record({ id: "old", status: "pr_open", created_at: "2026-11-01T00:00:00Z" }),
    record({ id: "new", status: "proposed", created_at: "2026-11-03T00:00:00Z" }),
    record({
      id: "other-defect",
      anomaly_category: "REDUNDANT_CALLS",
      created_at: "2026-11-04T00:00:00Z",
    }),
  ];

  it("returns the newest record for the card's fix", () => {
    expect(latestFixFor(records, "t1", "process_claim", "RUNAWAY_RETRIES")?.id).toBe("new");
  });

  it("keeps two defects on the same component apart when the category is known", () => {
    expect(latestFixFor(records, "t1", "process_claim", "REDUNDANT_CALLS")?.id).toBe(
      "other-defect",
    );
    expect(latestFixFor(records, "t1", "process_claim")?.id).toBe("other-defect");
  });

  it("returns undefined when the card has no record", () => {
    expect(latestFixFor(records, "t2", "process_claim", "RUNAWAY_RETRIES")).toBeUndefined();
  });
});

describe("Auto-Fix history route", () => {
  it("is registered", () => {
    const router = createRouter({ routeTree, context: { queryClient: new QueryClient() } });
    expect(router.matchRoutes("/autofix-history").at(-1)?.routeId).toBe("/autofix-history");
  });
});
