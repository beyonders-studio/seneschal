import { createFileRoute, Outlet, useLocation } from "@tanstack/react-router";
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
