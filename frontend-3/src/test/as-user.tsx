import type { ReactNode } from "react";

import type { Permission, User } from "@/api/auth";
import { AuthProvider } from "@/context/auth-context";

const ALL: Permission[] = [
  "observability:read",
  "evaluations:run",
  "annotations:write",
  "autofix:run",
  "autofix:approve",
  "history:delete",
  "judges:manage",
  "datasets:write",
];

export function testUser(
  email = "ana@example.com",
  permissions: Permission[] = ALL,
  overrides: Partial<User> = {},
): User {
  return {
    id: `id-${email}`,
    email,
    name: "",
    role: {
      id: "role-engineer",
      name: "engineer",
      description: "",
      permissions,
      is_system: true,
      is_admin: false,
    },
    is_active: true,
    is_protected: false,
    created_at: null,
    last_login_at: null,
    ...overrides,
  };
}

export function AsUser({ user = testUser(), children }: { user?: User; children: ReactNode }) {
  return <AuthProvider user={user}>{children}</AuthProvider>;
}
