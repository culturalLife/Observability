/**
 * Who is signed in, and what this user can do.
 *
 * The buttons a role cannot use are hidden for convenience only. The server checks the permission
 * on each request (backend/app/auth/policy.py).
 */
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, type ReactNode } from "react";

import { fetchMe, signIn, signOut, type Permission, type User } from "@/api/auth";
import { onSignedOut } from "@/api/client";

export const ME_KEY = ["auth", "me"] as const;

interface AuthState {
  user: User | null;
  can: (permission: Permission) => boolean;
}

/** Without a provider nothing is permitted. */
const AuthContext = createContext<AuthState>({ user: null, can: () => false });

export const useAuth = () => useContext(AuthContext);
export const useCan = (permission: Permission) => useAuth().can(permission);

/** Gives `user` to the components below. */
export function AuthProvider({ user, children }: { user: User | null; children: ReactNode }) {
  const value = useMemo<AuthState>(
    () => ({ user, can: (permission) => user?.role.permissions.includes(permission) ?? false }),
    [user],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** Shows its children only to users with the permission. */
export function Can({
  permission,
  children,
  fallback = null,
}: {
  permission: Permission;
  children: ReactNode;
  fallback?: ReactNode;
}) {
  return <>{useCan(permission) ? children : fallback}</>;
}

/** Puts the new user in place, and drops the data the previous user loaded. */
function switchUser(qc: QueryClient, user: User | null) {
  qc.setQueryData<User | null>(ME_KEY, user);
  qc.removeQueries({ predicate: (q) => q.queryKey[0] !== ME_KEY[0] });
}

/** The signed-in user from the server: undefined while loading, null when signed out. */
export function useSession() {
  const qc = useQueryClient();
  useEffect(() => onSignedOut(() => qc.setQueryData<User | null>(ME_KEY, null)), [qc]);
  // Read again when the user returns to the page, so a changed role shows without a reload.
  return useQuery({ queryKey: ME_KEY, queryFn: fetchMe, staleTime: 60_000 });
}

export function useSignIn() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) => signIn(email, password),
    onSuccess: (user) => switchUser(qc, user),
  });
}

export function useSignOut() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: signOut, onSuccess: () => switchUser(qc, null) });
}
