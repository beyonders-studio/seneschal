import { createFileRoute, Outlet, useLocation } from "@tanstack/react-router";
import {
  Boxes,
  ClipboardCheck,
  CookingPot,
  type LucideIcon,
  Package,
  PackageOpen,
  ShoppingBag,
  ShoppingCart,
  Siren,
  SlidersHorizontal,
  TriangleAlert,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { HoardPage } from "@/components/HoardPage";
import { SectionNav } from "@/components/SectionNav";
import { type Feature, useFeatures } from "@/lib/features";

/** Each of Stock's sections, and the page it opens. */
const SECTIONS = {
  materials: "/stock/materials",
  bases: "/stock/bases",
  products: "/stock/products",
  kits: "/stock/kits",
  purchases: "/stock/purchases",
  uses: "/stock/uses",
  adjustments: "/stock/adjustments",
  stocktakes: "/stock/stocktakes",
  sds: "/stock/sds",
  recall: "/stock/recall",
} as const;

type Section = keyof typeof SECTIONS;

/** Each section's icon. */
const ICONS: Record<Section, LucideIcon> = {
  materials: Package,
  bases: CookingPot,
  products: ShoppingBag,
  kits: Boxes,
  purchases: ShoppingCart,
  uses: PackageOpen,
  adjustments: SlidersHorizontal,
  stocktakes: ClipboardCheck,
  sds: TriangleAlert,
  recall: Siren,
};

/** Stock's sections in groups: what is kept, what moves it, and what keeps
 *  it safe. */
const GROUPS: { label: string; sections: Section[] }[] = [
  { label: "items", sections: ["materials", "bases", "products", "kits"] },
  { label: "changes", sections: ["purchases", "uses", "adjustments", "stocktakes"] },
  { label: "safety", sections: ["sds", "recall"] },
];

/** Stock, opened inside an initiative: a section for each kind of record. */
export const Route = createFileRoute("/stock")({ component: StockPage });

/** The sections an organization has turned off: bases while it doesn't make
 *  things, products while it doesn't sell them, and kits and what was used
 *  while it doesn't record use by kit. */
const OFF: Partial<Record<Section, Feature>> = {
  bases: "making",
  products: "selling",
  kits: "kits",
  uses: "kits",
};

function StockPage() {
  const { t } = useTranslation();
  const features = useFeatures();
  const shown = (name: Section) => {
    const feature = OFF[name];
    return feature === undefined || features[feature];
  };
  const current = useLocation({ select: (location) => location.pathname.split("/")[2] ?? "" });
  return (
    <HoardPage
      title={t("stock.title")}
      nav={
        <SectionNav
          label={t("stock.tabs")}
          current={current}
          groups={GROUPS.map((group) => ({
            label: t(`stock.groups.${group.label}`),
            sections: group.sections.filter(shown).map((name) => ({
              id: name,
              to: SECTIONS[name],
              label: t(`stock.${name}`),
              icon: ICONS[name],
            })),
          }))}
        />
      }
    >
      <Outlet />
    </HoardPage>
  );
}
