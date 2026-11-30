import { createFileRoute } from "@tanstack/react-router";

import { KitsPage } from "@/features/kits/KitsPage";

/** The kits a business does, a tab of Stock. */
export const Route = createFileRoute("/stock/kits/")({ component: KitsPage });
