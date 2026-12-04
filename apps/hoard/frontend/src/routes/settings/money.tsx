import { createFileRoute } from "@tanstack/react-router";

import { CostSettingSection, PurchaseTaxSection } from "@/features/settings/CostSettingSection";
import { CurrencySection } from "@/features/settings/CurrencySection";
import { useFeatures } from "@/lib/features";

/** Settings › Money: the currency, and what goes into what goods cost. */
export const Route = createFileRoute("/settings/money")({ component: MoneySettings });

function MoneySettings() {
  const { making } = useFeatures();
  return (
    <div className="grid grid-cols-pair gap-4">
      <CurrencySection />
      {making && <CostSettingSection setting="labour_rate" />}
      <CostSettingSection setting="overhead" />
      <PurchaseTaxSection />
    </div>
  );
}
