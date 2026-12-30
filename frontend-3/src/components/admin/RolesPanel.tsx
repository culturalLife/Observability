import { Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { createRole, deleteRole, updateRole, type Permission, type PermissionInfo, type RoleWithCount } from "@/api/auth";
import { useAdminChange } from "@/components/admin/queries";
import { Field, FormError } from "@/components/shared/form";
import { PanelCard, btnGhost, btnPrimary } from "@/components/shared/primitives";
import { cn } from "@/lib/utils";

const READ: Permission = "observability:read";

const sameSet = (a: Permission[], b: Permission[]) => a.length === b.length && a.every((p) => b.includes(p));

export function RolesPanel({ roles, permissions }: { roles: RoleWithCount[]; permissions: PermissionInfo[] }) {
  const [creating, setCreating] = useState(false);
  return (
    <PanelCard
      title="Roles"
      subtitle="A role is a list of permissions. A change applies at once to all users with the role."
      right={
        !creating && (
          <button onClick={() => setCreating(true)} className={btnPrimary}>
            <Plus className="size-3.5" /> New role
          </button>
        )
      }
    >
      <div className="grid items-start gap-3 lg:grid-cols-2">
        {creating && <NewRoleCard permissions={permissions} onClose={() => setCreating(false)} />}
        {roles.map((r) => (
          // The key includes the permissions, so the form starts again from what the server saved.
          <RoleCard key={`${r.id}:${r.permissions.join()}`} role={r} permissions={permissions} />
        ))}
      </div>
    </PanelCard>
  );
}

function PermissionList({
  permissions,
  value,
  onChange,
  disabled,
}: {
  permissions: PermissionInfo[];
  value: Permission[];
  onChange?: (next: Permission[]) => void;
  disabled?: boolean;
}) {
  const toggle = (name: Permission, on: boolean) => {
    // Every page needs the read permission, so the others include it.
    if (name === READ && !on) onChange?.([]);
    else onChange?.(on ? [...new Set([...value, READ, name])] : value.filter((p) => p !== name));
  };
  return (
    <div className="space-y-1.5">
      {permissions.map((p) => (
        <label key={p.name} className="flex items-start gap-2 text-[13px]">
          <input
            type="checkbox"
            className="mt-0.5 accent-[var(--primary)]"
            checked={value.includes(p.name)}
            disabled={disabled}
            onChange={(e) => toggle(p.name, e.target.checked)}
          />
          {p.description}
        </label>
      ))}
    </div>
  );
}

function RoleCard({ role, permissions }: { role: RoleWithCount; permissions: PermissionInfo[] }) {
  const [granted, setGranted] = useState(role.permissions);
  const save = useAdminChange(() => updateRole(role.id, { permissions: granted }));
  const remove = useAdminChange(() => deleteRole(role.id));
  const changed = !sameSet(granted, role.permissions);

  return (
    <section aria-label={`Role ${role.name}`} className="space-y-3 rounded-md border p-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h3 className="text-[13px] font-medium">{role.name}</h3>
          <p className="text-xs text-muted-foreground">{role.description}</p>
        </div>
        <span className="shrink-0 text-xs text-subtle">
          {role.user_count} {role.user_count === 1 ? "user" : "users"}
        </span>
      </div>
      <PermissionList permissions={permissions} value={granted} onChange={setGranted} disabled={role.is_admin || save.isPending} />
      {role.is_admin && <p className="text-xs text-subtle">This role always has all permissions.</p>}
      <FormError error={save.error ?? remove.error} />
      {changed && (
        <div className="flex gap-2">
          <button onClick={() => save.mutate(undefined)} disabled={save.isPending} className={btnPrimary}>
            {save.isPending ? "Saving…" : "Save"}
          </button>
          <button onClick={() => setGranted(role.permissions)} className={btnGhost}>
            Cancel
          </button>
        </div>
      )}
      {!role.is_system && !changed && (
        <button
          onClick={() => confirm(`Delete the role "${role.name}"?`) && remove.mutate(undefined)}
          disabled={remove.isPending || role.user_count > 0}
          title={role.user_count > 0 ? "Give the users a different role first" : undefined}
          className={cn(btnGhost, "text-destructive")}
        >
          <Trash2 className="size-3.5" /> Delete role
        </button>
      )}
    </section>
  );
}

function NewRoleCard({ permissions, onClose }: { permissions: PermissionInfo[]; onClose: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [granted, setGranted] = useState<Permission[]>([READ]);
  const create = useAdminChange(createRole);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({ name, description, permissions: granted }, { onSuccess: onClose });
  };

  return (
    <form onSubmit={submit} aria-label="New role" className="space-y-3 rounded-md border border-primary/40 p-3">
      <Field label="Name" required maxLength={50} value={name} onChange={setName} />
      <Field label="Description (optional)" maxLength={300} value={description} onChange={setDescription} />
      <PermissionList permissions={permissions} value={granted} onChange={setGranted} disabled={create.isPending} />
      <FormError error={create.error} />
      <div className="flex gap-2">
        <button type="submit" disabled={create.isPending} className={btnPrimary}>
          {create.isPending ? "Saving…" : "Create role"}
        </button>
        <button type="button" onClick={onClose} className={btnGhost}>
          Cancel
        </button>
      </div>
    </form>
  );
}
