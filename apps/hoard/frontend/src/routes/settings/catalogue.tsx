import { createFileRoute } from "@tanstack/react-router";

import { CategoriesSection } from "@/features/settings/CategoriesSection";
import { PropertiesSection } from "@/features/settings/PropertiesSection";
import { TypesSection } from "@/features/settings/TypesSection";
import { UnitsSection } from "@/features/settings/UnitsSection";

/** Settings › Catalogue: what records are counted in, sorted into, drawn as
 *  and hold. */
export const Route = createFileRoute("/settings/catalogue")({ component: CatalogueSettings });

function CatalogueSettings() {
  return (
    <div className="flex flex-col gap-10">
      <div className="grid items-start gap-x-8 gap-y-10 canvas-lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <UnitsSection />
        <TypesSection />
      </div>
      <CategoriesSection />
      <PropertiesSection />
    </div>
  );
}
