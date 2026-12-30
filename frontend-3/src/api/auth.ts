/**
 * Sign-in, users and roles: types and calls of /api/auth and /api/admin.
 */
import { ApiError, apiFetch } from "@/api/client";

/** Same names as Permission in backend/app/auth/permissions.py. */
export type Permission =
  | "observability:read"
  | "evaluations:run"
  | "annotations:write"
  | "autofix:run"
  | "autofix:approve"
  | "history:delete"
  | "judges:manage"
  | "datasets:write";

export interface Role {
  id: string;
  name: string;
  description: string;
  permissions: Permission[];
  /** One of the roles the app starts with. It cannot be deleted. */
  is_system: boolean;
  is_admin: boolean;
}

export interface RoleWithCount extends Role {
  user_count: number;
}

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  is_active: boolean;
  /** The main administrator account. It always keeps its access. */
  is_protected: boolean;
  created_at: string | null;
  last_login_at: string | null;
}

export interface PermissionInfo {
  name: Permission;
  description: string;
}

const send = (method: string, body?: unknown): RequestInit =>
  body === undefined ? { method } : { method, body: JSON.stringify(body) };

// ── The user's own account ───────────────────────────────────────────────────

/** The signed-in user, or null when nobody is signed in. */
export async function fetchMe(): Promise<User | null> {
  try {
    return await apiFetch<User>("/api/auth/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null;
    throw err;
  }
}

export const signIn = (email: string, password: string) =>
  apiFetch<User>("/api/auth/login", send("POST", { email, password }));

export const signOut = () => apiFetch<{ signed_out: boolean }>("/api/auth/logout", send("POST"));

export const changeOwnPassword = (currentPassword: string, newPassword: string) =>
  apiFetch<{ changed: boolean }>(
    "/api/auth/me/password",
    send("POST", { current_password: currentPassword, new_password: newPassword }),
  );

// ── Users and roles (administrator only) ─────────────────────────────────────

export interface NewUser {
  email: string;
  name: string;
  password: string;
  role_id: string;
}
export type UserChange = Partial<{ name: string; role_id: string; is_active: boolean }>;

export interface NewRole {
  name: string;
  description: string;
  permissions: Permission[];
}
export type RoleChange = Partial<Omit<NewRole, "name">>;

const id = encodeURIComponent;

export const fetchUsers = () => apiFetch<User[]>("/api/admin/users");
export const createUser = (user: NewUser) => apiFetch<User>("/api/admin/users", send("POST", user));
export const updateUser = (userId: string, change: UserChange) =>
  apiFetch<User>(`/api/admin/users/${id(userId)}`, send("PATCH", change));
export const setUserPassword = (userId: string, newPassword: string) =>
  apiFetch<{ changed: boolean }>(
    `/api/admin/users/${id(userId)}/password`,
    send("POST", { new_password: newPassword }),
  );

export const fetchPermissions = () => apiFetch<PermissionInfo[]>("/api/admin/permissions");
export const fetchRoles = () => apiFetch<RoleWithCount[]>("/api/admin/roles");
export const createRole = (role: NewRole) => apiFetch<Role>("/api/admin/roles", send("POST", role));
export const updateRole = (roleId: string, change: RoleChange) =>
  apiFetch<Role>(`/api/admin/roles/${id(roleId)}`, send("PATCH", change));
export const deleteRole = (roleId: string) =>
  apiFetch<{ deleted: string }>(`/api/admin/roles/${id(roleId)}`, send("DELETE"));
