import { createFileRoute, redirect } from "@tanstack/react-router";

// The Live feed page was replaced by the live tail on Traces; old links land there.
export const Route = createFileRoute("/live-feed")({
  beforeLoad: () => {
    // Keep the global filter params (range, env, …) that were on the old link.
    throw redirect({ to: "/traces", search: (prev) => ({ ...prev, tail: true }) });
  },
});
