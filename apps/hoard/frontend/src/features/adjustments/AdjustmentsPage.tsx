import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowUpDown, Plus } from "lucide-react";
import { type ReactNode, useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getListAdjustmentsQueryKey,
  useDeleteAdjustment,
  useListAdjustments,
} from "@/api/generated/adjustments/adjustments";
import { AdjustmentKind, type AdjustmentRead } from "@/api/generated/hoard.schemas";
import { DataTable } from "@/components/DataTable";
import { toast } from "@/components/Toaster";
import { AdjustmentDialog } from "@/features/adjustments/AdjustmentDialog";
import { ItemField } from "@/features/adjustments/fields";
import { useMovementLabels } from "@/features/adjustments/labels";
import { type PagedTable, pagedTable, usePaging } from "@/features/items/ItemList";
import { errorMessage } from "@/lib/errors";
import { useMemberNames } from "@/lib/members";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import type { AppColumnDef } from "@/ui/lib/table";
import { RowActionsMenu } from "@/ui/row-actions-menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** The kind filter's value for every kind. */
const ALL_KINDS = "all";

/** Every change to stock, under Stock: of one item or one kind, and changes
 *  made by hand. */
export function AdjustmentsPage() {
  const { t } = useTranslation("movements");
  const { read_only } = useSession();
  const paging = usePaging();
  const [kind, setKind] = useState<AdjustmentKind | null>(null);
  const [itemId, setItemId] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<AdjustmentRead | null>(null);
  const adjustments = useListAdjustments(
    {
      ...paging.params,
      ...(kind ? { kind } : {}),
      ...(itemId === null ? {} : { item_id: itemId }),
    },
    { query: { placeholderData: keepPreviousData } }
  );
  const filtered = kind !== null || itemId !== null;

  let body: ReactNode;
  if (adjustments.isError) body = <StatusMessage onRetry={() => void adjustments.refetch()} />;
  else if (!adjustments.data)
    body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (adjustments.data.total === 0 && !filtered && !adjustments.isPlaceholderData)
    body = (
      <StatusMessage
        icon={<ArrowUpDown />}
        title={t("adjustments.emptyTitle")}
        description={t("adjustments.emptyBody")}
      />
    );
  else
    body = (
      <AdjustmentsTable
        adjustments={adjustments.data.items}
        onEdit={setEditing}
        paged={pagedTable({ paging, total: adjustments.data.total })}
      />
    );

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-end gap-4">
        <Field label={t("adjustments.kind")} className="min-w-40">
          <Select
            value={kind ?? ALL_KINDS}
            onValueChange={(next) => {
              setKind(next === ALL_KINDS ? null : (next as AdjustmentKind));
              paging.setPage(1);
            }}
          >
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_KINDS}>{t("adjustments.allKinds")}</SelectItem>
              {Object.values(AdjustmentKind).map((each) => (
                <SelectItem key={each} value={each}>
                  {t(`adjustments.kinds.${each}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <ItemField
          label={t("adjustments.item")}
          value={itemId}
          onChange={(picked) => {
            setItemId(picked);
            paging.setPage(1);
          }}
          clearLabel={t("adjustments.allItems")}
        />
        <Button onClick={() => setAdding(true)} disabled={read_only}>
          <Plus aria-hidden />
          {t("adjustments.add")}
        </Button>
      </div>
      {body}
      <AdjustmentDialog open={adding} onOpenChange={setAdding} />
      <AdjustmentDialog
        open={editing !== null}
        onOpenChange={(open) => !open && setEditing(null)}
        adjustment={editing ?? undefined}
      />
    </section>
  );
}

/** Adjustments, the latest first; with `onEdit`, those made by hand are
 *  changed and deleted here while Hoard may change. With `paged`, a list the
 *  server pages. */
export function AdjustmentsTable({
  adjustments,
  onEdit,
  paged,
}: {
  adjustments: AdjustmentRead[];
  onEdit?: (adjustment: AdjustmentRead) => void;
  paged?: PagedTable;
}) {
  const { t } = useTranslation("movements");
  const queries = useQueryClient();
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, item, location, reason, quantity } = useMovementLabels();
  const memberName = useMemberNames(adjustments.map((adjustment) => adjustment.created_by));
  const remove = useDeleteAdjustment();

  const cause = useCallback(
    (adjustment: AdjustmentRead) => {
      if (adjustment.purchase_id !== null)
        return (
          <Link
            to="/stock/purchases/$purchaseId"
            params={{ purchaseId: String(adjustment.purchase_id) }}
            className="underline-offset-4 hover:underline"
          >
            {t("adjustments.kinds.purchase")}
          </Link>
        );
      if (adjustment.stocktake_id !== null)
        return (
          <Link
            to="/stock/stocktakes/$stocktakeId"
            params={{ stocktakeId: String(adjustment.stocktake_id) }}
            className="underline-offset-4 hover:underline"
          >
            {t("adjustments.kinds.stocktake")}
          </Link>
        );
      const why = reason(adjustment.reason_id) || t(`adjustments.kinds.${adjustment.kind}`);
      if (adjustment.order_id !== null)
        return (
          <Link
            to="/orders/$orderId"
            params={{ orderId: String(adjustment.order_id) }}
            className="underline-offset-4 hover:underline"
          >
            {why}
          </Link>
        );
      return why;
    },
    [t, reason]
  );

  const deleteAdjustment = useCallback(
    async (adjustment: AdjustmentRead) => {
      try {
        await remove.mutateAsync({ adjustmentId: adjustment.id });
        void queries.invalidateQueries({ queryKey: getListAdjustmentsQueryKey() });
      } catch (error) {
        toast.error(errorMessage(error, t, "adjustments.saveFailed"));
      }
    },
    [remove, queries, t]
  );

  const columns = useMemo<AppColumnDef<AdjustmentRead>[]>(
    () => [
      {
        id: "date",
        header: () => t("hoard:common.date"),
        cell: ({ row }) => date(row.original.dated_on),
      },
      {
        id: "item",
        header: () => t("adjustments.item"),
        cell: ({ row }) => (
          <>
            {item(row.original.item)}
            {row.original.notes && (
              <p className="text-xs text-muted-foreground">{row.original.notes}</p>
            )}
          </>
        ),
      },
      {
        id: "change",
        header: () => <div className="text-right">{t("adjustments.change")}</div>,
        cell: ({ row }) => (
          <div className="text-right tabular-nums">
            {row.original.change.startsWith("-")
              ? quantity(row.original.change)
              : t("adjustments.added", { quantity: quantity(row.original.change) })}
          </div>
        ),
      },
      ...(seesCosts
        ? [
            {
              id: "unit_cost",
              header: () => <div className="text-right">{t("hoard:common.unitCost")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">
                  {money(row.original.unit_cost ?? "0", { exact: true })}
                </div>
              ),
            } satisfies AppColumnDef<AdjustmentRead>,
          ]
        : []),
      { id: "why", header: () => t("adjustments.why"), cell: ({ row }) => cause(row.original) },
      {
        id: "location",
        header: () => t("hoard:common.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      {
        id: "by",
        header: () => t("adjustments.by"),
        cell: ({ row }) => memberName(row.original.created_by),
      },
      {
        id: "actions",
        header: () => <span className="sr-only">{t("adjustments.actions")}</span>,
        cell: ({ row }) => {
          const adjustment = row.original;
          // A damaged return's write-off is manual, but changes through its order.
          const editable =
            (adjustment.kind === "manual" || adjustment.kind === "starting") &&
            adjustment.order_id === null;
          return (
            <div className="text-right">
              {editable && onEdit && !read_only && (
                <RowActionsMenu subject={item(adjustment.item)}>
                  <DropdownMenuItem onSelect={() => onEdit(adjustment)}>
                    {t("hoard:common.edit")}
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => void deleteAdjustment(adjustment)}>
                    {t("hoard:common.delete")}
                  </DropdownMenuItem>
                </RowActionsMenu>
              )}
            </div>
          );
        },
      },
    ],
    [
      t,
      seesCosts,
      money,
      date,
      item,
      location,
      quantity,
      memberName,
      cause,
      deleteAdjustment,
      onEdit,
      read_only,
    ]
  );
  return (
    <DataTable
      shownFrom={{ unit_cost: "md", why: "sm", location: "md", by: "md" }}
      columns={columns}
      data={adjustments}
      getRowId={(adjustment) => String(adjustment.id)}
      {...paged}
    />
  );
}
