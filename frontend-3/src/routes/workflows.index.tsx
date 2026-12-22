import { createFileRoute, redirect } from "@tanstack/react-router";

// Workflows are browsed as projects now; keep old /workflows links working.
export const Route = createFileRoute("/workflows/")({
  beforeLoad: () => {
    throw redirect({ to: "/projects" });
  },
});
