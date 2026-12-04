import { createFileRoute, notFound } from "@tanstack/react-router";

import { ImportPage, isImporter } from "@/features/imports/ImportPage";

/** Settings › Backup and import › an importer, for the community's admins. */
export const Route = createFileRoute("/settings/import/$importer")({
  beforeLoad: ({ params }) => {
    if (!isImporter(params.importer)) throw notFound();
  },
  component: Page,
});

function Page() {
  const { importer } = Route.useParams();
  return isImporter(importer) ? <ImportPage importer={importer} /> : null;
}
