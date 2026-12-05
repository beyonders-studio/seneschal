import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import type { MaterialDetail, MaterialRead } from "@/api/generated/hoard.schemas";
import { getReadMaterialQueryKey } from "@/api/generated/materials/materials";
import { useSupplierNames } from "@/features/contacts/SupplierPicker";
import {
  DeclarationsPanel,
  type Own,
  OwnDeclaration,
} from "@/features/declarations/DeclarationsPanel";
import { DocumentsSection } from "@/features/documents/DocumentsSection";
import {
  builtin,
  type HoardKind,
  shapeSpecs,
  tabbed,
  typeField,
  without,
} from "@/features/fields/records";
import { isLow, useQuantity } from "@/features/items/format";
import {
  AdjustmentsHistory,
  LastStocktake,
  RunsHistory,
  StocktakesHistory,
} from "@/features/items/History";
import { RecordStamps, StockTable } from "@/features/items/Holdings";
import { LowStockBadge, StatusBadge } from "@/features/items/ItemList";
import { ItemPicture, pictureUrl, Thumbnail } from "@/features/items/ItemPicture";
import { LotsTable } from "@/features/items/lots";
import { OpenDays } from "@/features/items/OpenDaysField";
import { OnOrder, UsageTable, UsedInTable } from "@/features/items/usage";
import { WarnDays } from "@/features/items/WarnDaysField";
import { SdsSection } from "@/features/sds/SdsSection";
import { useSettingsNames } from "@/features/settings/names";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { at } from "@/ui/layouts/detailLayout";

type Shown = { item: MaterialRead };

const OnHand = ({ item }: Shown) => {
  const quantity = useQuantity();
  const unit = useSettingsNames().unit(item.tracking_unit_id);
  return (
    <span className="inline-flex items-center gap-2 tabular-nums">
      {isLow(item.on_hand, item.low_stock_limit) && <LowStockBadge />}
      {quantity(item.on_hand)} {unit}
    </span>
  );
};

const LowStockLimit = ({ item }: Shown) => {
  const quantity = useQuantity();
  const unit = useSettingsNames().unit(item.tracking_unit_id);
  return (
    item.low_stock_limit && (
      <span className="tabular-nums">
        {quantity(item.low_stock_limit)} {unit}
      </span>
    )
  );
};

const Category = ({ item }: Shown) => useSettingsNames().category(item.category_id);
const TrackingUnit = ({ item }: Shown) => useSettingsNames().unit(item.tracking_unit_id);

const PurchaseUnit = ({ item }: Shown) => {
  const { t } = useTranslation("catalog");
  const names = useSettingsNames();
  const quantity = useQuantity();
  return (
    item.purchase_unit_id !== null &&
    t("materials.purchaseUnitIs", {
      unit: names.unit(item.purchase_unit_id),
      conversion: quantity(item.purchase_conversion),
      trackingUnit: names.unit(item.tracking_unit_id),
    })
  );
};

const UnitWeight = ({ item }: Shown) => {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const names = useSettingsNames();
  return (
    item.unit_weight !== null &&
    t("materials.unitWeightIs", {
      unit: names.unit(item.tracking_unit_id),
      weight: quantity(item.unit_weight),
    })
  );
};

const Supplier = ({ item }: Shown) => useSupplierNames()(item.supplier_contact_id);

const AverageCost = ({ item }: Shown) => {
  const money = useMoney();
  return (
    useSeesCosts() &&
    item.average_cost && (
      <span className="tabular-nums">{money(item.average_cost, { exact: true })}</span>
    )
  );
};

/** Reads a material again once something on its page changed it. */
const useRefetch = (item: MaterialDetail) => {
  const queryClient = useQueryClient();
  return () => void queryClient.invalidateQueries({ queryKey: getReadMaterialQueryKey(item.id) });
};

const Stock = ({ item }: { item: MaterialDetail }) => {
  const refetch = useRefetch(item);
  return (
    <StockTable
      stock={item.stock}
      unit={useSettingsNames().unit(item.tracking_unit_id)}
      bins={{ itemId: item.id, onChanged: refetch }}
      moves={{ items: [item], onChanged: refetch }}
    />
  );
};

const Lots = ({ item }: { item: MaterialDetail }) => (
  <LotsTable
    lots={item.lots}
    opening={{
      openDays: item.open_days,
      unit: useSettingsNames().unit(item.tracking_unit_id),
      onChanged: useRefetch(item),
    }}
  />
);

const Picture = ({ item }: { item: MaterialDetail }) => (
  <ItemPicture item={item} onChanged={useRefetch(item)} />
);

const OnOrderOf = ({ item }: { item: MaterialDetail }) => (
  <OnOrder item={item} unit={useSettingsNames().unit(item.tracking_unit_id)} />
);

const Usage = ({ item }: { item: MaterialDetail }) => (
  <UsageTable usage={item.usage} unit={useSettingsNames().unit(item.tracking_unit_id)} />
);

const field = (id: string) => ({ type: "field", props: { field: id } });

/** What a material records of its own and declares, each a field of its page. */
const own = (id: Own, label: string) =>
  builtin<MaterialDetail>(
    id,
    label,
    (material) => material.id,
    ({ item }) => <OwnDeclaration of="material" id={item.id} own={id} />
  );

/** What changed a material's stock, each a field of its page, and all of
 *  them as the tabs of its history. */
const HISTORY = [
  builtin<MaterialDetail>(
    "runs",
    "catalog:history.runs",
    (material) => material.id,
    ({ item }) => <RunsHistory itemId={item.id} />
  ),
  builtin<MaterialDetail>(
    "adjustments",
    "catalog:history.adjustments",
    (material) => material.id,
    ({ item }) => <AdjustmentsHistory itemId={item.id} />
  ),
  builtin<MaterialDetail>(
    "stocktakes",
    "catalog:history.stocktakes",
    (material) => material.id,
    ({ item }) => <StocktakesHistory itemId={item.id} />
  ),
];

/** A material's page as the Ingredient shape draws it: everything a material
 *  has, which every shape knows. Its figures and facts lead, in rows; the
 *  main column holds its tables of stock and what changed it, and the side
 *  what is short: its picture, what it declares, its usage and documents.
 *  On one column the two interleave by `order`. */
const INGREDIENT = {
  header: [],
  main: [
    at(1, {
      type: "section",
      children: [
        "on_hand",
        "on_order",
        "average_cost",
        "low_stock_limit",
        "last_stocktake",
        "category",
        "type",
        "sku",
        "gtin",
        "supplier",
        "supplier_code",
        "tracking_unit",
        "purchase_unit",
        "unit_weight",
        "warn_days",
        "open_days",
      ].map(field),
    }),
    at(3, field("stock")),
    at(3, field("lots")),
    at(5, field("history")),
    at(7, { type: "byline" }),
  ],
  side: [
    at(2, field("picture")),
    at(2, {
      type: "section",
      children: ["ingredient_name", "allergens", "fragrance_allergens"].map(field),
    }),
    at(2, field("notes")),
    at(4, field("usage")),
    at(4, field("used_in")),
    at(6, field("declarations")),
    at(6, { type: "section", children: [{ type: "properties" }] }),
    at(6, field("documents")),
  ],
};

/** What a material's page may show besides, which the layout editor offers
 *  every shape: each part of its history on its own, and its safety data
 *  sheets, which a Chemical shows first. */
const KNOWN = {
  ...INGREDIENT,
  main: [...INGREDIENT.main, ...HISTORY.map(({ id }) => at(5, field(id)))],
  side: [...INGREDIENT.side, at(6, field("sds"))],
};

/** What an ingredient declares, which a Packaging or a Chemical leaves out. */
const DECLARED = [
  "ingredient_name",
  "allergens",
  "fragrance_allergens",
  "unit_weight",
  "declarations",
];

/** A material's pages by the shape of its type: Packaging, such as tins,
 *  cards and labels, without what an ingredient declares; and Chemical, a
 *  hazardous chemical, its safety data sheets first. */
const SHAPES = shapeSpecs("material", KNOWN, {
  ingredient: INGREDIENT,
  packaging: without(INGREDIENT, DECLARED),
  chemical: (() => {
    const shown = without(INGREDIENT, DECLARED);
    return { ...shown, main: [at(0, field("sds")), ...shown.main] };
  })(),
});

/** Materials, as their table lists them and a material's page shows one. */
export const MATERIALS: HoardKind<MaterialRead, MaterialDetail> = {
  kind: "material",
  fields: [
    {
      id: "name",
      kind: "title",
      label: "hoard:common.name",
      source: "builtin",
      hideable: false,
      requireable: false,
      value: (material) => material.name,
    },
    // A picture says what it is: its column is named to a screen reader only.
    {
      ...builtin(
        "thumbnail",
        "catalog:items.thumbnail",
        (material) => material.picture_id,
        ({ item }) => (
          <Thumbnail
            path={item.picture_id === null ? null : pictureUrl(item.id, item.picture_id)}
          />
        )
      ),
      plain: true,
    },
    builtin(
      "status",
      "catalog:items.status",
      (material) => material.status,
      ({ item }) => <StatusBadge status={item.status} />
    ),
    builtin(
      "sku",
      "hoard:common.sku",
      (material) => material.sku,
      ({ item }) => item.sku
    ),
    builtin(
      "gtin",
      "catalog:items.gtin",
      (material) => material.gtin,
      ({ item }) => item.gtin
    ),
    builtin("category", "hoard:common.category", (material) => material.category_id, Category),
    typeField(),
    builtin("on_hand", "hoard:common.onHand", (material) => material.on_hand, OnHand),
    builtin(
      "low_stock_limit",
      "hoard:common.lowStockLimit",
      (material) => material.low_stock_limit,
      LowStockLimit
    ),
    builtin(
      "warn_days",
      "catalog:items.warnDays",
      (material) => material.warn_days,
      ({ item }) => <WarnDays days={item.warn_days} />
    ),
    builtin(
      "open_days",
      "catalog:items.openDays",
      (material) => material.open_days,
      ({ item }) => <OpenDays days={item.open_days} />
    ),
    builtin(
      "tracking_unit",
      "catalog:materials.trackingUnit",
      (material) => material.tracking_unit_id,
      TrackingUnit
    ),
    builtin(
      "purchase_unit",
      "catalog:materials.purchaseUnit",
      (material) => material.purchase_unit_id,
      PurchaseUnit
    ),
    builtin(
      "unit_weight",
      "catalog:materials.unitWeight",
      (material) => material.unit_weight,
      UnitWeight
    ),
    builtin(
      "supplier",
      "catalog:materials.supplier",
      (material) => material.supplier_contact_id,
      Supplier
    ),
    builtin(
      "supplier_code",
      "catalog:materials.supplierCode",
      (material) => material.supplier_code,
      ({ item }) => item.supplier_code
    ),
    builtin(
      "average_cost",
      "catalog:items.averageCost",
      (material) => material.average_cost,
      AverageCost
    ),
  ],
  pageFields: [
    builtin("on_order", "catalog:items.onOrder", (material) => material.on_order, OnOrderOf),
    builtin(
      "last_stocktake",
      "catalog:items.lastStocktake",
      (material) => material.last_stocktake,
      LastStocktake
    ),
    // Shown whether or not it has one yet: with none, it is where one is added.
    builtin("picture", "catalog:items.picture", (material) => material.id, Picture),
    builtin(
      "notes",
      "hoard:common.notes",
      (material) => material.notes,
      ({ item }) => item.notes && <p className="text-sm whitespace-pre-line">{item.notes}</p>
    ),
    own("ingredient_name", "declarations:own.ingredient_name"),
    own("allergens", "declarations:own.allergens"),
    own("fragrance_allergens", "declarations:own.fragrance_allergens"),
    builtin("stock", "catalog:items.stock", (material) => material.id, Stock),
    builtin("lots", "catalog:items.lots", (material) => material.id, Lots),
    builtin("usage", "catalog:items.usage.title", (material) => material.id, Usage),
    builtin(
      "used_in",
      "catalog:items.usedIn.title",
      (material) => material.id,
      ({ item }) => <UsedInTable usedIn={item.used_in} />
    ),
    ...HISTORY,
    tabbed("history", "catalog:history.title", HISTORY),
    builtin(
      "declarations",
      "declarations:panel.title",
      (material) => material.id,
      ({ item }) => <DeclarationsPanel of="material" id={item.id} />
    ),
    builtin(
      "documents",
      "documents:section.title",
      (material) => material.id,
      ({ item }) => <DocumentsSection of="material" id={item.id} />
    ),
    builtin(
      "sds",
      "sds:section.title",
      (material) => material.id,
      ({ item }) => <SdsSection material={item} />
    ),
  ],
  columns: [
    "thumbnail",
    "name",
    "status",
    "sku",
    "category",
    "type",
    "on_hand",
    "low_stock_limit",
    "average_cost",
  ],
  costs: new Set(["average_cost"]),
  spec: SHAPES.ingredient,
  shapes: SHAPES,
  parts: { byline: (_node, item) => <RecordStamps record={item} /> },
  href: (material) => `/stock/materials/${material.id}`,
};
