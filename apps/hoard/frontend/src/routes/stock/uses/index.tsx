import { createFileRoute } from "@tanstack/react-router";

import { UsesPage } from "@/features/uses/UsesPage";

/** The kits done, a tab of Stock. */
export const Route = createFileRoute("/stock/uses/")({ component: UsesPage });
