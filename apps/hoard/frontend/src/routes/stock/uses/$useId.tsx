import { createFileRoute } from "@tanstack/react-router";

import { UsePage } from "@/features/uses/UsePage";

export const Route = createFileRoute("/stock/uses/$useId")({ component: Page });

function Page() {
  const { useId } = Route.useParams();
  return <UsePage useId={Number(useId)} />;
}
