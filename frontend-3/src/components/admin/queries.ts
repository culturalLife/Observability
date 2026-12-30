import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { fetchPermissions, fetchRoles, fetchUsers } from "@/api/auth";
import { ME_KEY } from "@/context/auth-context";

const ADMIN_KEY = ["admin"] as const;

export const useUsers = () => useQuery({ queryKey: [...ADMIN_KEY, "users"], queryFn: fetchUsers });
export const useRoles = () => useQuery({ queryKey: [...ADMIN_KEY, "roles"], queryFn: fetchRoles });
export const usePermissions = () =>
  useQuery({ queryKey: [...ADMIN_KEY, "permissions"], queryFn: fetchPermissions, staleTime: Infinity });

/** A change to users or roles. Loads the lists again, and the own account in case it changed. */
export function useAdminChange<Vars, Result>(change: (vars: Vars) => Promise<Result>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: change,
    onSettled: () =>
      Promise.all([
        qc.invalidateQueries({ queryKey: ADMIN_KEY }),
        qc.invalidateQueries({ queryKey: ME_KEY }),
      ]),
  });
}
