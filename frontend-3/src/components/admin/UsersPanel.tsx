import { KeyRound, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";

import { createUser, setUserPassword, updateUser, type RoleWithCount, type User, type UserChange } from "@/api/auth";
import { useAdminChange } from "@/components/admin/queries";
import { Field, FormError, PASSWORD_HINT } from "@/components/shared/form";
import { PanelCard, RelTime, btnGhost, btnPrimary, inputCls } from "@/components/shared/primitives";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useAuth } from "@/context/auth-context";
import { cn } from "@/lib/utils";

export function UsersPanel({ users, roles }: { users: User[]; roles: RoleWithCount[] }) {
  const [creating, setCreating] = useState(false);
  const [passwordFor, setPasswordFor] = useState<User | null>(null);
  const update = useAdminChange(({ id, ...change }: UserChange & { id: string }) => updateUser(id, change));

  return (
    <PanelCard
      title="Users"
      subtitle="Only an administrator can add users. Deactivate a user to stop the access."
      right={
        <button onClick={() => setCreating(true)} className={btnPrimary}>
          <Plus className="size-3.5" /> New user
        </button>
      }
    >
      <FormError error={update.error} />
      <div className="overflow-x-auto">
        <table className="w-full text-left text-[13px]">
          <thead className="text-xs text-subtle">
            <tr className="border-b">
              <th className="py-2 pr-4 font-medium">User</th>
              <th className="py-2 pr-4 font-medium">Role</th>
              <th className="py-2 pr-4 font-medium">Status</th>
              <th className="py-2 pr-4 font-medium">Last sign-in</th>
              <th className="py-2 font-medium">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <UserRow
                key={u.id}
                user={u}
                roles={roles}
                saving={update.isPending}
                onChange={(change) => update.mutate({ id: u.id, ...change })}
                onSetPassword={() => setPasswordFor(u)}
              />
            ))}
          </tbody>
        </table>
      </div>
      {creating && <NewUserDialog roles={roles} onClose={() => setCreating(false)} />}
      {passwordFor && <SetPasswordDialog user={passwordFor} onClose={() => setPasswordFor(null)} />}
    </PanelCard>
  );
}

function UserRow({
  user: u,
  roles,
  saving,
  onChange,
  onSetPassword,
}: {
  user: User;
  roles: RoleWithCount[];
  saving: boolean;
  onChange: (change: UserChange) => void;
  onSetPassword: () => void;
}) {
  const isSelf = useAuth().user?.id === u.id;
  // The server refuses these changes too.
  const locked = u.is_protected || isSelf;
  return (
    <tr className={cn("border-b last:border-0", !u.is_active && "text-muted-foreground")}>
      <td className="py-2.5 pr-4">
        <div className="font-medium">
          {u.name || u.email} {isSelf && <span className="text-xs font-normal text-subtle">(you)</span>}
        </div>
        {u.name && <div className="text-xs text-muted-foreground">{u.email}</div>}
      </td>
      <td className="py-2.5 pr-4">
        {locked ? (
          <>
            {u.role.name}
            {u.is_protected && <div className="text-xs text-subtle">Main administrator, always has access</div>}
          </>
        ) : (
          <select
            aria-label={`Role of ${u.email}`}
            value={u.role.id}
            disabled={saving}
            onChange={(e) => onChange({ role_id: e.target.value })}
            className={inputCls}
          >
            {roles.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        )}
      </td>
      <td className="py-2.5 pr-4">{u.is_active ? "Active" : "Deactivated"}</td>
      <td className="py-2.5 pr-4 text-muted-foreground">
        {u.last_login_at ? <RelTime iso={u.last_login_at} /> : "Never"}
      </td>
      <td className="py-2.5">
        {!locked && (
          <div className="flex justify-end gap-2">
            <button onClick={onSetPassword} className={btnGhost}>
              <KeyRound className="size-3.5" /> Set password
            </button>
            <button
              onClick={() => onChange({ is_active: !u.is_active })}
              disabled={saving}
              className={cn(btnGhost, u.is_active && "text-destructive")}
            >
              {u.is_active ? "Deactivate" : "Activate"}
            </button>
          </div>
        )}
      </td>
    </tr>
  );
}

function NewUserDialog({ roles, onClose }: { roles: RoleWithCount[]; onClose: () => void }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  // The role with the least access is the safe first selection.
  const [roleId, setRoleId] = useState(() => (roles.find((r) => r.name === "viewer") ?? roles[0])?.id ?? "");
  const create = useAdminChange(createUser);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({ email, name, password, role_id: roleId }, { onSuccess: onClose });
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>New user</DialogTitle>
          <DialogDescription>Give the password to the user. The app does not send email.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <Field label="Email" type="email" autoComplete="off" required value={email} onChange={setEmail} />
          <Field label="Name (optional)" autoComplete="off" maxLength={100} value={name} onChange={setName} />
          <Field label="First password" type="password" autoComplete="new-password" required value={password} onChange={setPassword} hint={PASSWORD_HINT} />
          <div className="space-y-1">
            <label htmlFor="new-user-role" className="block text-xs text-muted-foreground">
              Role
            </label>
            <select id="new-user-role" value={roleId} onChange={(e) => setRoleId(e.target.value)} className={cn(inputCls, "h-9 w-full")}>
              {roles.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}: {r.description}
                </option>
              ))}
            </select>
          </div>
          <FormError error={create.error} />
          <button type="submit" disabled={create.isPending} className={btnPrimary}>
            {create.isPending ? "Saving…" : "Create user"}
          </button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SetPasswordDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const save = useAdminChange((value: string) => setUserPassword(user.id, value));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(password, { onSuccess: onClose });
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>Set a new password</DialogTitle>
          <DialogDescription>This signs out {user.email}. Give the new password to the user.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <Field label="New password" type="password" autoComplete="new-password" required value={password} onChange={setPassword} hint={PASSWORD_HINT} />
          <FormError error={save.error} />
          <button type="submit" disabled={save.isPending} className={btnPrimary}>
            {save.isPending ? "Saving…" : "Set password"}
          </button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
