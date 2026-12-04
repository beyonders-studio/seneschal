import { createFileRoute } from "@tanstack/react-router";

import { AutoManufactureField } from "@/features/automanufacture/AutoManufactureField";
import { StoresSection } from "@/features/stores/StoresSection";
import { TrackingSection } from "@/features/tracking/TrackingSection";
import { useFeatures } from "@/lib/features";

/** Settings › Stores and tasks: the connected stores and what their orders
 *  make, and the runs and purchases tracked on Initiative's tasks. */
export const Route = createFileRoute("/settings/connections")({ component: ConnectionSettings });

function ConnectionSettings() {
  const { making, selling } = useFeatures();
  return (
    <div className="flex flex-col gap-10">
      {selling && <StoresSection />}
      <div className="grid grid-cols-pair gap-4">
        {making && selling && <AutoManufactureField />}
        <TrackingSection />
      </div>
    </div>
  );
}
