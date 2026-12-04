import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { ItemUsage, ItemUsedIn } from "@/api/generated/hoard.schemas";
import { useQuantity } from "@/features/items/format";
import { StatusBadge } from "@/features/items/ItemList";
import { OutputLink } from "@/features/recipes/RecipesPage";
import { useSettingsNames } from "@/features/settings/names";
import { Badge } from "@/ui/badge";
import { DataTable } from "@/ui/data-table";
import type { AppColumnDef } from "@/ui/lib/table";

/** What an item's purchase lines not yet received will bring, in `unit`,
 *  marked while a purchase bringing some of it is overdue. */
export function OnOrder({
  item,
  unit,
}: {
  item: { on_order: string; overdue: boolean };
  unit: string;
}) {
  const { t } = useTranslation("movements");
  const quantity = useQuantity();
  return (
    <span className="inline-flex items-center gap-2 tabular-nums">
      {quantity(item.on_order)} {unit}
      {item.overdue && <Badge variant="warning">{t("purchases.overdue")}</Badge>}
    </span>
  );
}

/** What an item received by purchases and what production runs used of it,
 *  in `unit`, over the last week, 1, 3, 6 and 12 months, and all time. */
export function UsageTable({ usage, unit }: { usage: ItemUsage[]; unit: string }) {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const columns = useMemo((): AppColumnDef<ItemUsage>[] => {
    const withUnit = (amount: string) => [quantity(amount), unit].filter(Boolean).join(" ");
    return [
      {
        id: "window",
        header: () => t("items.usage.window"),
        cell: ({ row }) => t(`items.usage.windows.${row.original.window}`),
      },
      {
        id: "received",
        header: () => <div className="text-right">{t("items.usage.received")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {withUnit(row.original.received)}
          </div>
        ),
      },
      {
        id: "used",
        header: () => <div className="text-right">{t("items.usage.used")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {withUnit(row.original.used)}
          </div>
        ),
      },
    ];
  }, [t, quantity, unit]);
  return <DataTable columns={columns} data={usage} getRowId={(row) => row.window} />;
}

/** The recipes holding an item: what each makes, marked when that is
 *  archived, how much one batch takes of the item in the unit it was written
 *  in, and what a batch makes. */
export function UsedInTable({ usedIn }: { usedIn: ItemUsedIn[] }) {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const { unit } = useSettingsNames();
  const columns = useMemo((): AppColumnDef<ItemUsedIn>[] => {
    const withUnit = (amount: string, unitId: number | null) =>
      [quantity(amount), unitId === null ? "" : unit(unitId)].filter(Boolean).join(" ");
    return [
      {
        id: "recipe",
        header: () => t("items.usedIn.recipe"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            <OutputLink recipe={row.original} />
            {row.original.archived && <StatusBadge status="archived" />}
          </span>
        ),
      },
      {
        id: "takes",
        header: () => <div className="text-right">{t("items.usedIn.takes")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {withUnit(row.original.amount, row.original.unit_id)}
          </div>
        ),
      },
      {
        id: "makes",
        header: () => <div className="text-right">{t("items.usedIn.makes")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {withUnit(row.original.batch_quantity, row.original.batch_unit_id)}
          </div>
        ),
      },
    ];
  }, [t, quantity, unit]);
  if (usedIn.length === 0)
    return <p className="text-sm text-muted-foreground">{t("items.usedIn.none")}</p>;
  return <DataTable columns={columns} data={usedIn} getRowId={(used) => String(used.recipe_id)} />;
}
