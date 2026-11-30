import { createFileRoute } from "@tanstack/react-router";

import { BinderPage } from "@/features/sds/BinderPage";

/** The safety data sheet binder, a tab of Stock. */
export const Route = createFileRoute("/stock/sds")({ component: BinderPage });
