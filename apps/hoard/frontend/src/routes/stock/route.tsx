import { createFileRoute, Outlet, useLocation, useNavigate } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import { HoardPage } from "@/components/HoardPage";
import { type Feature, useFeatures } from "@/lib/features";
import { Tabs, TabsBar, TabsTrigger } from "@/ui/tabs";

/** Each of Stock's tabs, and the page it opens. */
const TABS = {
  materials: "/stock/materials",
  bases: "/stock/bases",
  products: "/stock/products",
  kits: "/stock/kits",
  uses: "/stock/uses",
  purchases: "/stock/purchases",
  adjustments: "/stock/adjustments",
  stocktakes: "/stock/stocktakes",
  sds: "/stock/sds",
  recall: "/stock/recall",
} as const;

type Tab = keyof typeof TABS;

const isTab = (value: string): value is Tab => value in TABS;

/** Stock, opened inside an initiative: a tab for each kind of record. */
export const Route = createFileRoute("/stock")({ component: StockPage });

/** The tabs an organization has turned off: bases while it doesn't make
 *  things, products while it doesn't sell them, and kits and what was used
 *  while it doesn't record use by kit. */
const OFF: Partial<Record<Tab, Feature>> = {
  bases: "making",
  products: "selling",
  kits: "kits",
  uses: "kits",
};

function StockPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const features = useFeatures();
  const shown = (Object.keys(TABS) as Tab[]).filter((name) => {
    const feature = OFF[name];
    return feature === undefined || features[feature];
  });
  const tab = useLocation({ select: (location) => location.pathname.split("/")[2] ?? "" });
  return (
    <HoardPage title={t("stock.title")}>
      <Tabs
        value={tab}
        onValueChange={(value) => {
          if (isTab(value)) void navigate({ to: TABS[value] });
        }}
      >
        <TabsBar aria-label={t("stock.tabs")}>
          {shown.map((name) => (
            <TabsTrigger key={name} value={name}>
              {t(`stock.${name}`)}
            </TabsTrigger>
          ))}
        </TabsBar>
      </Tabs>
      <Outlet />
    </HoardPage>
  );
}
