import { createFileRoute } from "@tanstack/react-router";

import { KitPage } from "@/features/kits/KitPage";

export const Route = createFileRoute("/stock/kits/$kitId")({ component: Page });

function Page() {
  const { kitId } = Route.useParams();
  return <KitPage kitId={Number(kitId)} />;
}
