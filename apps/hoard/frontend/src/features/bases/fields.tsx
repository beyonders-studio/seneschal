import { useQueryClient } from "@tanstack/react-query";

import { getReadBaseQueryKey } from "@/api/generated/bases/bases";
import type { BaseDetail, BaseRead } from "@/api/generated/hoard.schemas";
import { AutoManufactureField } from "@/features/automanufacture/AutoManufactureField";
import { DocumentsSection } from "@/features/documents/DocumentsSection";
import { builtin, type HoardKind, shapeSpecs, tabbed, typeField } from "@/features/fields/records";
import { CureDays } from "@/features/items/CureDaysField";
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
import { UsageTable, UsedInTable } from "@/features/items/usage";
import { WarnDays } from "@/features/items/WarnDaysField";
import { BaseRecipe } from "@/features/recipes/BaseRecipe";
import { useSettingsNames } from "@/features/settings/names";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { at } from "@/ui/layouts/detailLayout";

type Shown = { item: BaseRead };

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

const AverageCost = ({ item }: Shown) => {
  const money = useMoney();
  return (
    useSeesCosts() &&
    item.average_cost && (
      <span className="tabular-nums">{money(item.average_cost, { exact: true })}</span>
    )
  );
};

/** Reads a base again once something on its page changed it. */
const useRefetch = (item: BaseDetail) => {
  const queryClient = useQueryClient();
  return () => void queryClient.invalidateQueries({ queryKey: getReadBaseQueryKey(item.id) });
};

/** What its recipe could make from what is usable at every location together. */
const Potential = ({ item }: { item: BaseDetail }) => {
  const quantity = useQuantity();
  const unit = useSettingsNames().unit(item.tracking_unit_id);
  return (
    item.potential !== null && (
      <span className="tabular-nums">
        {quantity(item.potential)} {unit}
      </span>
    )
  );
};

const Made = ({ item }: { item: BaseDetail }) => {
  const quantity = useQuantity();
  const unit = useSettingsNames().unit(item.tracking_unit_id);
  return (
    <span className="tabular-nums">
      {quantity(item.made)} {unit}
    </span>
  );
};

const Stock = ({ item }: { item: BaseDetail }) => {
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

const Lots = ({ item }: { item: BaseDetail }) => (
  <LotsTable
    lots={item.lots}
    opening={{
      openDays: item.open_days,
      unit: useSettingsNames().unit(item.tracking_unit_id),
      onChanged: useRefetch(item),
    }}
  />
);

const Picture = ({ item }: { item: BaseDetail }) => (
  <ItemPicture item={item} onChanged={useRefetch(item)} />
);

const Usage = ({ item }: { item: BaseDetail }) => (
  <UsageTable usage={item.usage} unit={useSettingsNames().unit(item.tracking_unit_id)} />
);

const field = (id: string) => ({ type: "field", props: { field: id } });

/** What changed a base's stock, each a field of its page, and all of them
 *  as the tabs of its history. */
const HISTORY = [
  builtin<BaseDetail>(
    "runs",
    "catalog:history.runs",
    (base) => base.id,
    ({ item }) => <RunsHistory itemId={item.id} made />
  ),
  builtin<BaseDetail>(
    "adjustments",
    "catalog:history.adjustments",
    (base) => base.id,
    ({ item }) => <AdjustmentsHistory itemId={item.id} />
  ),
  builtin<BaseDetail>(
    "stocktakes",
    "catalog:history.stocktakes",
    (base) => base.id,
    ({ item }) => <StocktakesHistory itemId={item.id} />
  ),
];

/** A base's page, as the Base shape draws it: its figures and facts lead;
 *  the main column holds its recipe and the tables of its stock and what
 *  changed it, and the side what is short: its picture, notes, usage and
 *  documents. On one column the two interleave by `order`. */
const BASE = {
  header: [],
  main: [
    at(1, {
      type: "section",
      children: [
        "on_hand",
        "potential",
        "made",
        "average_cost",
        "last_stocktake",
        "low_stock_limit",
        "warn_days",
        "open_days",
        "sku",
        "gtin",
        "category",
        "type",
        "tracking_unit",
        "cure_days",
      ].map(field),
    }),
    at(3, field("recipe")),
    at(3, field("stock")),
    at(3, field("lots")),
    at(5, field("history")),
    at(7, { type: "byline" }),
  ],
  side: [
    at(2, field("picture")),
    at(2, field("notes")),
    at(2, field("auto_manufacture")),
    at(4, field("usage")),
    at(4, field("used_in")),
    at(6, { type: "section", children: [{ type: "properties" }] }),
    at(6, field("documents")),
  ],
};

/** Each part of a base's history may be placed on its own, too. */
const KNOWN = { ...BASE, main: [...BASE.main, ...HISTORY.map(({ id }) => at(5, field(id)))] };

const SHAPES = shapeSpecs("base", KNOWN, { base: BASE });

/** Bases, as their table lists them and a base's page shows one. */
export const BASES: HoardKind<BaseRead, BaseDetail> = {
  kind: "base",
  fields: [
    {
      id: "name",
      kind: "title",
      label: "hoard:common.name",
      source: "builtin",
      hideable: false,
      requireable: false,
      value: (base) => base.name,
    },
    // A picture says what it is: its column is named to a screen reader only.
    {
      ...builtin(
        "thumbnail",
        "catalog:items.thumbnail",
        (base) => base.picture_id,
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
      (base) => base.status,
      ({ item }) => <StatusBadge status={item.status} />
    ),
    builtin(
      "sku",
      "hoard:common.sku",
      (base) => base.sku,
      ({ item }) => item.sku
    ),
    builtin(
      "gtin",
      "catalog:items.gtin",
      (base) => base.gtin,
      ({ item }) => item.gtin
    ),
    builtin("category", "hoard:common.category", (base) => base.category_id, Category),
    typeField(),
    builtin("on_hand", "hoard:common.onHand", (base) => base.on_hand, OnHand),
    builtin(
      "low_stock_limit",
      "hoard:common.lowStockLimit",
      (base) => base.low_stock_limit,
      LowStockLimit
    ),
    builtin(
      "warn_days",
      "catalog:items.warnDays",
      (base) => base.warn_days,
      ({ item }) => <WarnDays days={item.warn_days} />
    ),
    builtin(
      "open_days",
      "catalog:items.openDays",
      (base) => base.open_days,
      ({ item }) => <OpenDays days={item.open_days} />
    ),
    builtin(
      "tracking_unit",
      "catalog:materials.trackingUnit",
      (base) => base.tracking_unit_id,
      TrackingUnit
    ),
    builtin("average_cost", "catalog:items.averageCost", (base) => base.average_cost, AverageCost),
    builtin(
      "cure_days",
      "catalog:items.cureDays",
      (base) => base.cure_days,
      ({ item }) => <CureDays days={item.cure_days} />
    ),
  ],
  pageFields: [
    builtin("potential", "catalog:items.potential", (base) => base.potential, Potential),
    builtin("made", "catalog:items.made", (base) => base.made, Made),
    builtin(
      "last_stocktake",
      "catalog:items.lastStocktake",
      (base) => base.last_stocktake,
      LastStocktake
    ),
    // Shown whether or not it has one yet: with none, it is where one is added.
    builtin("picture", "catalog:items.picture", (base) => base.id, Picture),
    builtin(
      "notes",
      "hoard:common.notes",
      (base) => base.notes,
      ({ item }) => item.notes && <p className="text-sm whitespace-pre-line">{item.notes}</p>
    ),
    builtin(
      "recipe",
      "recipes:section.title",
      (base) => base.id,
      ({ item }) => <BaseRecipe base={item} />
    ),
    builtin(
      "auto_manufacture",
      "sync:autoManufacture.title",
      (base) => base.id,
      ({ item }) => <AutoManufactureField base={item} />
    ),
    builtin("stock", "catalog:items.stock", (base) => base.id, Stock),
    builtin("lots", "catalog:items.lots", (base) => base.id, Lots),
    builtin("usage", "catalog:items.usage.title", (base) => base.id, Usage),
    builtin(
      "used_in",
      "catalog:items.usedIn.title",
      (base) => base.id,
      ({ item }) => <UsedInTable usedIn={item.used_in} />
    ),
    ...HISTORY,
    tabbed("history", "catalog:history.title", HISTORY),
    builtin(
      "documents",
      "documents:section.title",
      (base) => base.id,
      ({ item }) => <DocumentsSection of="base" id={item.id} />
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
  spec: SHAPES.base,
  shapes: SHAPES,
  parts: { byline: (_node, item) => <RecordStamps record={item} /> },
  href: (base) => `/stock/bases/${base.id}`,
};
