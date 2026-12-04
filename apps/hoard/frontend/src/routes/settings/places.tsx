import { createFileRoute } from "@tanstack/react-router";

import { HoldReasonsSection } from "@/features/settings/HoldReasonsSection";
import { LocationsSection } from "@/features/settings/LocationsSection";
import { ReasonsSection } from "@/features/settings/ReasonsSection";

/** Settings › Places and reasons: where stock is kept, and why it is adjusted
 *  or held. */
export const Route = createFileRoute("/settings/places")({ component: PlacesSettings });

function PlacesSettings() {
  return (
    <div className="flex flex-col gap-10">
      <LocationsSection />
      <div className="grid grid-cols-pair items-start gap-x-8 gap-y-10">
        <ReasonsSection />
        <HoldReasonsSection />
      </div>
    </div>
  );
}
