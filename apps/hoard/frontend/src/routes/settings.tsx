import { createFileRoute } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import { HoardPage } from "@/components/HoardPage";
import { AutoManufactureField } from "@/features/automanufacture/AutoManufactureField";
import { BackupSection } from "@/features/settings/BackupSection";
import { CategoriesSection } from "@/features/settings/CategoriesSection";
import { CostSettingSection, PurchaseTaxSection } from "@/features/settings/CostSettingSection";
import { CurrencySection } from "@/features/settings/CurrencySection";
import { FeaturesSection } from "@/features/settings/FeaturesSection";
import { HoldReasonsSection } from "@/features/settings/HoldReasonsSection";
import { ImportSection } from "@/features/settings/ImportSection";
import { LocationsSection } from "@/features/settings/LocationsSection";
import { PropertiesSection } from "@/features/settings/PropertiesSection";
import { ReasonsSection } from "@/features/settings/ReasonsSection";
import { SdsReviewSection } from "@/features/settings/SdsReviewSection";
import { TypesSection } from "@/features/settings/TypesSection";
import { UnitsSection } from "@/features/settings/UnitsSection";
import { WarnDaysSection } from "@/features/settings/WarnDaysSection";
import { WordsSection } from "@/features/settings/WordsSection";
import { StoresSection } from "@/features/stores/StoresSection";
import { TrackingSection } from "@/features/tracking/TrackingSection";
import { useFeatures } from "@/lib/features";

/** Settings, opened at community level, which Initiative opens only to the
 *  community's admins. */
export const Route = createFileRoute("/settings")({ component: SettingsPage });

function SettingsPage() {
  const { t } = useTranslation();
  const { making, selling, kits } = useFeatures();
  return (
    <HoardPage title={t("settings.title")}>
      <div className="flex flex-col gap-8">
        <FeaturesSection />
        <CurrencySection />
        {(making || kits) && <WordsSection />}
        {making && <CostSettingSection setting="labour_rate" />}
        <CostSettingSection setting="overhead" />
        <PurchaseTaxSection />
        <WarnDaysSection />
        <SdsReviewSection />
        <UnitsSection />
        <CategoriesSection />
        <TypesSection />
        <LocationsSection />
        <ReasonsSection />
        <HoldReasonsSection />
        <PropertiesSection />
        <TrackingSection />
        {selling && <StoresSection />}
        {making && selling && <AutoManufactureField />}
        <BackupSection />
        <ImportSection />
      </div>
    </HoardPage>
  );
}
