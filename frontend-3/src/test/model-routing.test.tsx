import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { VerificationPanel } from "@/components/autofix/VerificationPanel";

describe("VerificationPanel model routing", () => {
  it("shows class, mode, reason, and per-try model stats", () => {
    render(
      <VerificationPanel
        card={{
          trace_id: "t1",
          failing_component: "parse_doc",
          anomaly_category: "OTHER",
          severity: "high",
          eval_summary: [],
        }}
        cardKey="k1"
        cardState={{
          verification: {
            overall_passed: true,
            verification_level: "reproduced_and_fixed",
            verification_label: "Reproduced and fixed",
            duration_ms: 4200,
            target_file: "doc.py",
            checks: [],
            routing: {
              mode: "on",
              defect_class: "simple",
              reason: "Single missing key guard.",
              used_judge: true,
              used_fallback: false,
              attempts: [
                {
                  role: "test_author",
                  attempt: 1,
                  model: "mistral-5-nano",
                  thinking: "low",
                  duration_s: 1.8,
                  tokens: { total_tokens: 1450 },
                },
                {
                  role: "fixer",
                  attempt: 1,
                  model: "mistral-5-nano",
                  thinking: "low",
                  duration_s: 2.1,
                  tokens: { total_tokens: 2100 },
                },
              ],
            },
          },
        }}
        openTerminalLogs={false}
        onToggleTerminalLogs={vi.fn()}
        onVerify={vi.fn()}
      />,
    );

    expect(screen.getByText("Model routing")).toBeInTheDocument();
    expect(screen.getByText("mode: on")).toBeInTheDocument();
    expect(screen.getByText("simple")).toBeInTheDocument();
    expect(screen.getByText("Single missing key guard.")).toBeInTheDocument();
    expect(screen.getAllByText("mistral-5-nano")).toHaveLength(2);
    expect(screen.getByText("1,450")).toBeInTheDocument();
    expect(screen.getByText("2,100")).toBeInTheDocument();
  });
});
