import { Lock } from "lucide-react";
import type { ReactNode } from "react";

import type { Permission } from "@/api/auth";
import { useAuth } from "@/context/auth-context";

/** Tells users why a button is not there. Shows nothing when they have the permission. */
export function ReadOnlyNote({ permission, children }: { permission: Permission; children: ReactNode }) {
  const { user, can } = useAuth();
  if (!user || can(permission)) return null;
  return (
    <p className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
      <Lock className="size-3.5 shrink-0" /> {children}
    </p>
  );
}
