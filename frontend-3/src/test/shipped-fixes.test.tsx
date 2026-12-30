import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  ApiProposeFixResponse,
  CheckProdResponse,
  FixRecord,
  FixTarget,
  PrCiStatusResponse,
} from "@/api/client";
import { isProdCheckable, summariseProdCheck } from "@/lib/fix-history";
import { AsUser } from "@/test/as-user";

const checkProd = vi.fn();
const fetchPrCiStatus = vi.fn();

vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  checkProd: (payload: unknown) => checkProd(payload),
  fetchPrCiStatus: (n: number, repo?: string | null) => fetchPrCiStatus(n, repo),
}));
vi.mock("@tanstack/react-router", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-router")>()),
  Link: ({ children, search }: { children: ReactNode; search?: { trace?: string } }) => (
    <a href={`/traces?trace=${search?.trace ?? ""}`}>{children}</a>
  ),
}));

// Imported after the mocks so the components use the fake API.
const { CheckAllProdButton, ProdCheckPanel } = await import("@/components/autofix/ProdCheck");
const { PrCiStatus } = await import("@/components/autofix/PrCiStatus");
const { ExtraTargets } = await import("@/components/autofix/ExtraTargets");

const RECORD = {
  id: "r1",
  route: "code",
  status: "pr_open",
  pr: { url: "https://github.com/a/b/pull/7", number: 7, title: "fix", at: "2026-12-28T00:00:00Z" },
  prod_verification: null,
} as unknown as FixRecord;

function show(node: ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AsUser>{node}</AsUser>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  checkProd.mockReset();
  fetchPrCiStatus.mockReset();
});

describe("production check", () => {
  it("only covers code fixes that have a pull request", () => {
    expect(isProdCheckable(RECORD)).toBe(true);
    expect(isProdCheckable({ ...RECORD, route: "agent" })).toBe(false);
    expect(isProdCheckable({ ...RECORD, pr: null })).toBe(false);
    expect(isProdCheckable({ ...RECORD, status: "proposed" })).toBe(false);
  });

  it("checks one record and shows a failure that is not saved on it", async () => {
    checkProd.mockResolvedValue({
      checked: 1,
      verified_in_prod: 0,
      regressed: 0,
      results: [
        { record_id: "r1", outcome: "error", status: "pr_open", detail: "GitHub said 404" },
      ],
    } satisfies CheckProdResponse);
    show(<ProdCheckPanel record={RECORD} />);
    fireEvent.click(screen.getByRole("button", { name: "Check production" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("GitHub said 404");
    expect(checkProd).toHaveBeenCalledWith({ record_id: "r1" });
  });

  it("shows the saved verdict with its traces", () => {
    show(
      <ProdCheckPanel
        record={{
          ...RECORD,
          status: "regressed",
          prod_verification: {
            checked_at: "2026-12-28T00:00:00Z",
            pr_merged: true,
            merged_at: "2026-12-27T00:00:00Z",
            counted_from: "2026-12-27T01:00:00Z",
            traces_checked: 4,
            matching_failures: 1,
            sample_trace_ids: ["abcdef0123456789"],
            verdict: "regressed",
            detail: "KeyError appeared again",
          },
        }}
      />,
    );
    expect(screen.getByText("Regressed")).toBeInTheDocument();
    expect(screen.getByText("KeyError appeared again")).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/traces?trace=abcdef0123456789");
  });

  it("checks every shipped fix and sums up the outcomes", async () => {
    checkProd.mockResolvedValue({
      checked: 2,
      verified_in_prod: 1,
      regressed: 0,
      results: [
        { record_id: "r1", outcome: "verified_in_prod", status: "verified_in_prod" },
        { record_id: "r2", outcome: "pending_merge", status: "pr_open" },
      ],
    } satisfies CheckProdResponse);
    show(<CheckAllProdButton records={[RECORD, { ...RECORD, id: "r2" }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Check production (2)" }));
    expect(await screen.findByText("1 verified in prod, 1 waiting for merge")).toBeInTheDocument();
    expect(checkProd).toHaveBeenCalledWith({});
    expect(summariseProdCheck([])).toBe("Nothing to check.");
  });
});

describe("PR CI status", () => {
  const CI: PrCiStatusResponse = {
    repo: "a/b",
    pr_number: 7,
    sha: "abc",
    status: "failure",
    check_runs: [
      { name: "pytest", status: "completed", conclusion: "failure", html_url: "https://ci/1" },
      { name: "lint", status: "completed", conclusion: "success", html_url: "https://ci/2" },
    ],
    statuses: [],
  };

  it("names only the checks that failed", async () => {
    fetchPrCiStatus.mockResolvedValue(CI);
    show(<PrCiStatus prNumber={7} repo="a/b" />);
    expect(await screen.findByText("CI failed")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /pytest/ })).toHaveAttribute("href", "https://ci/1");
    expect(screen.queryByText("lint")).toBeNull();
    expect(fetchPrCiStatus).toHaveBeenCalledWith(7, "a/b");
  });

  it("asks nothing without a PR number", () => {
    show(<PrCiStatus prNumber={null} />);
    expect(fetchPrCiStatus).not.toHaveBeenCalled();
  });
});

describe("extra fix targets", () => {
  const PROPOSAL = {
    phase: "proposal",
    target_file: "src/a.py",
    callable_metadata: { function_name: "main_fn" },
    suggested_targets: [
      { file: "src/a.py", function: "main_fn" },
      { file: "src/a.py", function: "caller" },
    ],
    max_targets: 3,
  } as unknown as ApiProposeFixResponse;
  const onChange = vi.fn();

  function Harness() {
    const [value, setValue] = useState<FixTarget[]>([]);
    return (
      <ExtraTargets
        proposal={PROPOSAL}
        value={value}
        onChange={(next) => {
          onChange(next);
          setValue(next);
        }}
      />
    );
  }

  it("offers stack-trace functions, takes typed ones and stops at the limit", async () => {
    render(<Harness />);
    // The main target is always included, so it is not offered.
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    fireEvent.click(screen.getByRole("checkbox"));

    fireEvent.change(screen.getByLabelText("File of the extra function"), {
      target: { value: " src/b.py " },
    });
    fireEvent.change(screen.getByLabelText("Name of the extra function"), {
      target: { value: "helper" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() =>
      expect(onChange).toHaveBeenLastCalledWith([
        { file: "src/a.py", function: "caller" },
        { file: "src/b.py", function: "helper" },
      ]),
    );

    // max_targets 3 = the main target plus two.
    fireEvent.change(screen.getByLabelText("File of the extra function"), {
      target: { value: "src/c.py" },
    });
    fireEvent.change(screen.getByLabelText("Name of the extra function"), {
      target: { value: "third" },
    });
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
  });
});
