import { KeyRound, LogOut, UserRound } from "lucide-react";
import { useState } from "react";

import { ChangePasswordDialog } from "@/components/auth/ChangePasswordDialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useAuth, useSignOut } from "@/context/auth-context";

/** Shows who is signed in, with "Change password" and "Sign out". */
export function UserMenu() {
  const { user } = useAuth();
  const signOut = useSignOut();
  const [changingPassword, setChangingPassword] = useState(false);
  if (!user) return null;

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger
          aria-label={`Account: ${user.email}`}
          title={user.email}
          className="grid size-8 place-items-center rounded-md border text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <UserRound className="size-4" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-60">
          <DropdownMenuLabel className="space-y-0.5 font-normal">
            <div className="truncate text-[13px] font-medium">{user.name || user.email}</div>
            {user.name && <div className="truncate text-xs text-muted-foreground">{user.email}</div>}
            <div className="text-xs text-subtle">Role: {user.role.name}</div>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => setChangingPassword(true)}>
            <KeyRound className="size-4" /> Change password
          </DropdownMenuItem>
          <DropdownMenuItem
            onSelect={(e) => {
              e.preventDefault(); // keep the menu open, so an error stays visible
              signOut.mutate();
            }}
            disabled={signOut.isPending}
          >
            <LogOut className="size-4" /> {signOut.isPending ? "Signing out…" : "Sign out"}
          </DropdownMenuItem>
          {signOut.isError && (
            <p role="alert" className="px-2 py-1 text-xs text-destructive">
              You are still signed in. {(signOut.error as Error).message}
            </p>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {changingPassword && <ChangePasswordDialog onClose={() => setChangingPassword(false)} />}
    </>
  );
}
