import { createFileRoute, Outlet, useLocation } from "@tanstack/react-router";
import { type LucideIcon, ShoppingCart, Store } from "lucide-react";
import { useTranslation } from "react-i18next";

import { HoardPage } from "@/components/HoardPage";
import { SectionNav } from "@/components/SectionNav";
import { FeatureOff, useFeatures } from "@/lib/features";

/** Each of Orders' sections, and the page it opens. */
const SECTIONS = {
  orders: "/orders",
  listings: "/orders/listings",
} as const;

type Section = keyof typeof SECTIONS;

/** Each section's icon. */
const ICONS: Record<Section, LucideIcon> = {
  orders: ShoppingCart,
  listings: Store,
};

/** Orders, opened inside an initiative: the orders, and the stores' listings. */
export const Route = createFileRoute("/orders")({ component: OrdersRoute });

function OrdersRoute() {
  const { t } = useTranslation();
  const { selling } = useFeatures();
  // An order's own page sits under the orders section.
  const current = useLocation({
    select: (location) => (location.pathname.split("/")[2] === "listings" ? "listings" : "orders"),
  });
  return (
    <HoardPage
      title={t("orders.title")}
      nav={
        selling && (
          <SectionNav
            label={t("orders.tabs")}
            current={current}
            groups={[
              {
                sections: (Object.keys(SECTIONS) as Section[]).map((name) => ({
                  id: name,
                  to: SECTIONS[name],
                  label: t(`orders.${name}`),
                  icon: ICONS[name],
                })),
              },
            ]}
          />
        )
      }
    >
      {selling ? <Outlet /> : <FeatureOff feature="selling" />}
    </HoardPage>
  );
}
