import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError, MISTRAL_BUSY_MESSAGE, isRateLimitError } from "@/api/client";
import { VerificationPanel } from "@/components/autofix/VerificationPanel";
import { FormError } from "@/components/shared/form";

describe("rate limit UI", () => {
  it("shows the busy message and a Try again button for HTTP 429 errors", () => {
    const onRetry = vi.fn();
    const err = new ApiError(MISTRAL_BUSY_MESSAGE, 429);
    expect(isRateLimitError(err)).toBe(true);

    render(<FormError error={err} onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent(MISTRAL_BUSY_MESSAGE);

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("shows Try again in VerificationPanel when Vibe hits a rate limit", () => {
    const onVerify = vi.fn();
    render(
      <VerificationPanel
        card={{
          trace_id: "trace-1",
          failing_component: "broken",
          anomaly_category: "OTHER",
        } as never}
        cardKey="card-1"
        cardState={{ verifyError: MISTRAL_BUSY_MESSAGE }}
        openTerminalLogs={false}
        onToggleTerminalLogs={vi.fn()}
        onVerify={onVerify}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(MISTRAL_BUSY_MESSAGE);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onVerify).toHaveBeenCalledTimes(1);
  });
});
