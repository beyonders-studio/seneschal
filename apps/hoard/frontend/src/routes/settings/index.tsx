import { createFileRoute, redirect } from "@tanstack/react-router";

/** Settings opens on its general settings. */
export const Route = createFileRoute("/settings/")({
  beforeLoad: () => {
    throw redirect({ to: "/settings/general", replace: true });
  },
});
