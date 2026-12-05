import { createFileRoute, Outlet, useLocation } from "@tanstack/react-router";
import { Factory, type LucideIcon, ScrollText } from "lucide-react";
import { useTranslation } from "react-i18next";

import { HoardPage } from "@/components/HoardPage";
import { SectionNav } from "@/components/SectionNav";
import { FeatureOff, useFeatures } from "@/lib/features";

/** Each of Production's sections, and the page it opens. */
const SECTIONS = {
  runs: "/production/runs",
  recipes: "/production/recipes",
} as const;

type Section = keyof typeof SECTIONS;

/** Each section's icon. */
const ICONS: Record<Section, LucideIcon> = {
  runs: Factory,
  recipes: ScrollText,
};

/** Production, opened inside an initiative: its runs, and the recipes they make. */
export const Route = createFileRoute("/production")({ component: ProductionPage });

function ProductionPage() {
  const { t } = useTranslation();
  const { making } = useFeatures();
  const current = useLocation({ select: (location) => location.pathname.split("/")[2] ?? "" });
  return (
    <HoardPage
      title={t("production.title")}
      nav={
        making && (
          <SectionNav
            label={t("production.tabs")}
            current={current}
            groups={[
              {
                sections: (Object.keys(SECTIONS) as Section[]).map((name) => ({
                  id: name,
                  to: SECTIONS[name],
                  label: t(`production.${name}`),
                  icon: ICONS[name],
                })),
              },
            ]}
          />
        )
      }
    >
      {making ? <Outlet /> : <FeatureOff feature="making" />}
    </HoardPage>
  );
}
