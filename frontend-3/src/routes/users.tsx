import { createFileRoute } from "@tanstack/react-router";
import { Users } from "lucide-react";

import { RolesPanel } from "@/components/admin/RolesPanel";
import { UsersPanel } from "@/components/admin/UsersPanel";
import { usePermissions, useRoles, useUsers } from "@/components/admin/queries";
import { PageHeader } from "@/components/layout/AppShell";
import { FormError } from "@/components/shared/form";
import { PageLoader } from "@/components/shared/primitives";
import { useAuth } from "@/context/auth-context";

export const Route = createFileRoute("/users")({
  head: () => ({ meta: [{ title: "Users and roles — Mistral Observability" }] }),
  component: UsersPage,
});

function UsersPage() {
  const isAdmin = useAuth().user?.role.is_admin;
  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader title="Users and roles" description="Who can use this app, and what each person can do." />
      {isAdmin ? (
        <UsersAndRoles />
      ) : (
        <p className="text-[13px] text-muted-foreground">Only an administrator can open this page.</p>
      )}
    </div>
  );
}

function UsersAndRoles() {
  const users = useUsers();
  const roles = useRoles();
  const permissions = usePermissions();

  if (users.data && roles.data && permissions.data) {
    return (
      <div className="space-y-4">
        <UsersPanel users={users.data} roles={roles.data} />
        <RolesPanel roles={roles.data} permissions={permissions.data} />
      </div>
    );
  }
  const error = users.error ?? roles.error ?? permissions.error;
  return error ? <FormError error={error} /> : <PageLoader title="Loading users" icon={Users} />;
}
