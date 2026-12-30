import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Permission, RoleWithCount, User } from "@/api/auth";
import { ApiError, apiFetch, matchPageHost } from "@/api/client";
import { createQueryClient, shouldRetry } from "@/api/query-client";
import { RolesPanel } from "@/components/admin/RolesPanel";
import { UsersPanel } from "@/components/admin/UsersPanel";
import { AuthGate } from "@/components/auth/AuthGate";
import { UserMenu } from "@/components/auth/UserMenu";
import { AuthProvider, Can } from "@/context/auth-context";
import { testUser } from "@/test/as-user";

/** A small stand-in for the server: one answer for each "METHOD /path". */
type Answer = { status?: number; body: unknown };
let answers: Record<string, Answer | (() => Answer)> = {};
const requests: { key: string; body: unknown; init: RequestInit }[] = [];

beforeEach(() => {
  answers = {};
  requests.length = 0;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${new URL(url).pathname}`;
    requests.push({ key, body: init.body ? JSON.parse(String(init.body)) : undefined, init });
    const entry = answers[key];
    if (!entry) throw new TypeError(`no answer for ${key}`);
    const { status = 200, body } = typeof entry === "function" ? entry() : entry;
    return new Response(JSON.stringify(body), { status });
  });
});

const SIGNED_OUT: Answer = { status: 401, body: { detail: "Sign in to continue." } };
const ANA = testUser("ana@example.com");
const BEN = testUser("ben@example.com", ["observability:read"]);
const ADMIN = testUser("admin@example.com", [], { is_protected: true });
ADMIN.role = { ...ADMIN.role, id: "role-admin", name: "admin", is_admin: true };

const withClient = (node: React.ReactNode, qc = createQueryClient()) =>
  render(<QueryClientProvider client={qc}>{node}</QueryClientProvider>);

function Traces() {
  const { data } = useQuery({ queryKey: ["traces"], queryFn: () => apiFetch<string>("/api/traces") });
  return <p>Traces: {data ?? "loading"}</p>;
}

function fillSignIn(password: string) {
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ana@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("sign-in", () => {
  it("shows no page and loads no data before sign-in, then opens the app", async () => {
    answers = { "GET /api/auth/me": SIGNED_OUT, "GET /api/traces": { body: "12" } };
    withClient(
      <AuthGate>
        <Traces />
      </AuthGate>,
    );
    await screen.findByRole("heading", { name: "Sign in" });
    expect(requests.map((r) => r.key)).toEqual(["GET /api/auth/me"]);

    answers["POST /api/auth/login"] = {
      status: 401,
      body: { detail: "The email address or the password is not correct." },
    };
    fillSignIn("wrong");
    expect(await screen.findByRole("alert")).toHaveTextContent("password is not correct");

    answers["POST /api/auth/login"] = { body: ANA };
    fillSignIn("Right-Pass1");
    expect(await screen.findByText("Traces: 12")).toBeInTheDocument();
    // Without this the browser does not send the sign-in cookie to the API.
    expect(requests.every((r) => r.init.credentials === "include")).toBe(true);
  });

  it("returns to the sign-in page when the session ends", async () => {
    const qc = createQueryClient();
    answers = { "GET /api/auth/me": { body: ANA }, "GET /api/traces": { body: "12" } };
    withClient(
      <AuthGate>
        <Traces />
      </AuthGate>,
      qc,
    );
    await screen.findByText("Traces: 12");

    answers = { "GET /api/auth/me": SIGNED_OUT, "GET /api/traces": SIGNED_OUT };
    await act(() => qc.invalidateQueries({ queryKey: ["traces"] }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("removes the data of the previous user at sign-out", async () => {
    const qc = createQueryClient();
    answers = {
      "GET /api/auth/me": { body: ANA },
      "GET /api/traces": { body: "12" },
      "POST /api/auth/logout": { body: { signed_out: true } },
    };
    withClient(
      <AuthGate>
        <UserMenu />
        <Traces />
      </AuthGate>,
      qc,
    );
    await screen.findByText("Traces: 12");
    fireEvent.keyDown(screen.getByRole("button", { name: /Account/ }), { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    await screen.findByRole("heading", { name: "Sign in" });
    expect(qc.getQueryData(["traces"])).toBeUndefined();
  });

  it("tells the user when the server does not answer", async () => {
    const qc = createQueryClient();
    qc.setDefaultOptions({ queries: { retry: false } });
    withClient(<AuthGate>secret</AuthGate>, qc);
    expect(await screen.findByText("The server does not answer")).toBeInTheDocument();
    expect(screen.queryByText("secret")).toBeNull();
  });
});

describe("requests", () => {
  it("uses the host name of the page for a local API only", () => {
    expect(matchPageHost("http://localhost:8001", "127.0.0.1")).toBe("http://127.0.0.1:8001");
    expect(matchPageHost("http://127.0.0.1:8001", "localhost")).toBe("http://localhost:8001");
    expect(matchPageHost("https://api.example.com", "localhost")).toBe("https://api.example.com");
    expect(matchPageHost("http://localhost:8001", "app.example.com")).toBe("http://localhost:8001");
    expect(matchPageHost("http://localhost:8001", undefined)).toBe("http://localhost:8001");
  });

  it("does not repeat a request that the server refused", () => {
    expect(shouldRetry(0, new ApiError("no", 403))).toBe(false);
    expect(shouldRetry(0, new ApiError("broken", 502))).toBe(true);
    expect(shouldRetry(0, new TypeError("network"))).toBe(true);
    expect(shouldRetry(3, new TypeError("network"))).toBe(false);
  });

  it("makes a readable message from a field error", async () => {
    answers["GET /api/x"] = { status: 422, body: { detail: [{ msg: "Field required" }] } };
    await expect(apiFetch("/api/x")).rejects.toMatchObject({ message: "Field required", status: 422 });
  });
});

describe("permissions", () => {
  const button = (
    <Can permission="autofix:approve">
      <button>Commit</button>
    </Can>
  );

  it("shows a button only with the permission", () => {
    const { rerender } = render(<AuthProvider user={ANA}>{button}</AuthProvider>);
    expect(screen.getByRole("button", { name: "Commit" })).toBeInTheDocument();
    rerender(<AuthProvider user={BEN}>{button}</AuthProvider>);
    expect(screen.queryByRole("button")).toBeNull();
    rerender(button);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("users and roles", () => {
  const role = (name: string, permissions: Permission[], extra: Partial<RoleWithCount> = {}) => ({
    id: `role-${name}`,
    name,
    description: "",
    permissions,
    is_system: true,
    is_admin: false,
    user_count: 0,
    ...extra,
  });
  const ROLES = [
    role("admin", [], { is_admin: true, user_count: 1 }),
    role("engineer", ["observability:read", "autofix:run"], { user_count: 1 }),
    role("viewer", ["observability:read"]),
  ];
  const CATALOG = [
    { name: "observability:read" as const, description: "Read" },
    { name: "autofix:run" as const, description: "Propose" },
    { name: "autofix:approve" as const, description: "Commit" },
  ];
  const asAdmin = (node: React.ReactNode) => withClient(<AuthProvider user={ADMIN}>{node}</AuthProvider>);
  const sent = (key: string) => requests.filter((r) => r.key === key).map((r) => r.body);

  it("protects the main administrator and changes other users", async () => {
    answers["PATCH /api/admin/users/id-ana%40example.com"] = { body: ANA };
    asAdmin(<UsersPanel users={[ADMIN, ANA] satisfies User[]} roles={ROLES} />);

    const adminRow = screen.getByText("admin@example.com").closest("tr")!;
    expect(within(adminRow).queryByRole("button")).toBeNull();
    expect(within(adminRow).queryByRole("combobox")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    await waitFor(() =>
      expect(sent("PATCH /api/admin/users/id-ana%40example.com")).toEqual([{ is_active: false }]),
    );
  });

  it("creates a user as a viewer unless a different role is selected", async () => {
    answers["POST /api/admin/users"] = { status: 201, body: BEN };
    asAdmin(<UsersPanel users={[ADMIN]} roles={ROLES} />);
    fireEvent.click(screen.getByRole("button", { name: "New user" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ben@example.com" } });
    fireEvent.change(screen.getByLabelText("First password"), { target: { value: "First-Pass1" } });
    fireEvent.click(screen.getByRole("button", { name: "Create user" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent("POST /api/admin/users")).toEqual([
      { email: "ben@example.com", name: "", password: "First-Pass1", role_id: "role-viewer" },
    ]);
  });

  it("gives the read permission together with any other, and locks the admin role", async () => {
    answers["PATCH /api/admin/roles/role-engineer"] = { body: ROLES[1] };
    asAdmin(<RolesPanel roles={ROLES} permissions={CATALOG} />);

    const admin = screen.getByRole("region", { name: "Role admin" });
    for (const box of within(admin).getAllByRole("checkbox")) expect(box).toBeDisabled();

    const engineer = within(screen.getByRole("region", { name: "Role engineer" }));
    fireEvent.click(engineer.getByLabelText("Read"));
    fireEvent.click(engineer.getByLabelText("Commit"));
    fireEvent.click(engineer.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent("PATCH /api/admin/roles/role-engineer")).toEqual([
        { permissions: ["observability:read", "autofix:approve"] },
      ]),
    );
  });
});
