import { createFileRoute } from "@tanstack/react-router";

import { BackupSection } from "@/features/settings/BackupSection";
import { ImportSection } from "@/features/settings/ImportSection";

/** Settings › Backup and import: the rules records are kept for, and where
 *  records are brought in from. */
export const Route = createFileRoute("/settings/data")({ component: DataSettings });

function DataSettings() {
  return (
    <div className="grid grid-cols-pair gap-4">
      <BackupSection />
      <ImportSection />
    </div>
  );
}
