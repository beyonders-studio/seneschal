import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { PackageCheck, Pencil, Plus, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { getListAdjustmentsQueryKey } from "@/api/generated/adjustments/adjustments";
import type { PurchaseLineRead, PurchaseRead } from "@/api/generated/hoard.schemas";
import {
  getListPurchasesQueryKey,
  getReadPurchaseQueryKey,
  useDeletePurchase,
  useDeletePurchaseLine,
  useReadPurchase,
  useUnreceivePurchaseLine,
} from "@/api/generated/purchases/purchases";
import { DataTable } from "@/components/DataTable";
import { RecordColumns } from "@/components/RecordColumns";
import { toast } from "@/components/Toaster";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useSupplierNames } from "@/features/contacts/SupplierPicker";
import { ItemFacts } from "@/features/items/ItemHeader";
import { Emails } from "@/features/purchases/Emails";
import { type LineAction, LineDialog } from "@/features/purchases/LineDialogs";
import { PurchaseDialog } from "@/features/purchases/PurchaseDialog";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useMemberNames } from "@/lib/members";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { ReadField } from "@/ui/layouts/editing";
import type { AppColumnDef } from "@/ui/lib/table";
import { RowActionsMenu } from "@/ui/row-actions-menu";
import { StatusMessage } from "@/ui/status-message";

/** One purchase, under Stock: its supplier, when it is expected, its notes and
 *  lines, receiving them whole or in part, and its costs and the emails about
 *  it for a member who sees costs. */
export function PurchasePage({ purchaseId }: { purchaseId: number }) {
  const { t } = useTranslation("movements");
  const purchase = useReadPurchase(purchaseId);
  if (purchase.isError)
    return (
      <StatusMessage
        description={errorMessage(purchase.error, t, "purchases.loadFailed")}
        backTo="/stock/purchases"
        backLabel={t("purchases.back")}
      />
    );
  if (!purchase.data) return <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  return <Purchase purchase={purchase.data} />;
}

/** Keeps the purchase read as `next`, and refreshes what it changes elsewhere. */
function useSaved() {
  const queries = useQueryClient();
  return (next: PurchaseRead) => {
    queries.setQueryData(getReadPurchaseQueryKey(next.id), next);
    void queries.invalidateQueries({ queryKey: getListPurchasesQueryKey() });
    void queries.invalidateQueries({ queryKey: getListAdjustmentsQueryKey() });
  };
}

/** Sends a change to the purchase, and keeps what it answers. */
function useChange() {
  const { t } = useTranslation("movements");
  const saved = useSaved();
  return async (making: Promise<PurchaseRead>) => {
    try {
      saved(await making);
    } catch (error) {
      toast.error(errorMessage(error, t, "purchases.saveFailed"));
    }
  };
}

function Purchase({ purchase }: { purchase: PurchaseRead }) {
  const { t } = useTranslation("movements");
  const queries = useQueryClient();
  const navigate = useNavigate();
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, location } = useMovementLabels();
  const supplier = useSupplierNames();
  const memberName = useMemberNames([purchase.created_by]);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [lineAction, setLineAction] = useState<LineAction | null>(null);
  const remove = useDeletePurchase();
  const saved = useSaved();

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h2 className="text-xl font-semibold tracking-tight">
            {t("purchases.title", { code: purchase.code })}
            {purchase.paid && (
              <Badge variant="secondary" className="ml-2 align-middle">
                {t("purchases.paid")}
              </Badge>
            )}
            {purchase.overdue && (
              <Badge variant="warning" className="ml-2 align-middle">
                {t("purchases.overdue")}
              </Badge>
            )}
          </h2>
          <p className="text-sm text-muted-foreground">
            {[
              date(purchase.dated_on),
              supplier(purchase.supplier_contact_id),
              location(purchase.location_id),
              purchase.expected_on &&
                t("purchases.expectedOn", { date: date(purchase.expected_on) }),
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <p className="text-xs text-muted-foreground">
            {t("hoard:common.createdBy", { name: memberName(purchase.created_by) })}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => setEditing(true)} disabled={read_only}>
            <Pencil aria-hidden />
            {t("hoard:common.edit")}
          </Button>
          <Button variant="outline" onClick={() => setDeleting(true)} disabled={read_only}>
            <Trash2 aria-hidden />
            {t("hoard:common.delete")}
          </Button>
        </div>
      </div>

      <RecordColumns
        main={
          <div className="flex flex-col gap-2">
            {purchase.lines.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("purchases.lines.empty")}</p>
            ) : (
              <LinesTable purchase={purchase} onAction={setLineAction} />
            )}
            <div>
              <Button
                variant="outline"
                onClick={() => setLineAction({ kind: "add" })}
                disabled={read_only}
              >
                <Plus aria-hidden />
                {t("purchases.lines.add")}
              </Button>
            </div>
            {seesCosts && <Emails purchaseId={purchase.id} />}
          </div>
        }
        side={
          seesCosts || purchase.notes ? (
            <>
              {seesCosts && (
                <ItemFacts
                  facts={(["discount", "shipping", "tax", "total"] as const).map((name) => [
                    name === "total" ? t("hoard:common.total") : t(`purchases.${name}`),
                    money(purchase[name] ?? "0"),
                  ])}
                />
              )}
              {purchase.notes && (
                <ReadField label={t("hoard:common.notes")}>
                  <p className="text-sm whitespace-pre-wrap">{purchase.notes}</p>
                </ReadField>
              )}
            </>
          ) : undefined
        }
      />

      <PurchaseDialog open={editing} onOpenChange={setEditing} purchase={purchase} />
      <LineDialog
        purchase={purchase}
        action={lineAction}
        onClose={() => setLineAction(null)}
        onSaved={saved}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("purchases.deleteTitle", { code: purchase.code })}
        description={t("purchases.deleteBody")}
        confirmLabel={t("hoard:common.delete")}
        destructive
        isLoading={remove.isPending}
        onConfirm={async () => {
          try {
            await remove.mutateAsync({ purchaseId: purchase.id });
            void queries.invalidateQueries({ queryKey: getListPurchasesQueryKey() });
            void queries.invalidateQueries({ queryKey: getListAdjustmentsQueryKey() });
            void navigate({ to: "/stock/purchases" });
          } catch (error) {
            setDeleting(false);
            toast.error(errorMessage(error, t, "purchases.deleteFailed"));
          }
        }}
      />
    </section>
  );
}

/** A purchase's line as its table shows it: the line, and its words. */
type LineRow = {
  line: PurchaseLineRead;
  item: string;
  category: string;
  quantity: string;
  unitCost: string;
  totalCost: string;
  landedCost: string;
  receivedOn: string | null;
};

/** What a purchase buys: each line's item, SKU, category and quantity, to a
 *  member who sees costs what each cost, and when it was received into
 *  which lot, or receiving it; and editing, unreceiving or removing each. */
function LinesTable({
  purchase,
  onAction,
}: {
  purchase: PurchaseRead;
  onAction: (action: LineAction) => void;
}) {
  const { t } = useTranslation("movements");
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, item, category, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  /** `amount` and the unit it is in, when it names one. */
  const measured = (amount: string, unitId: number | null) =>
    [quantity(amount), unit(unitId)].filter(Boolean).join(" ");
  const purchaseId = purchase.id;
  const rows = purchase.lines.map(
    (line): LineRow => ({
      line,
      item: item(line.item),
      category: category(line.category_id),
      quantity:
        line.purchase_quantity === line.tracking_quantity &&
        line.purchase_unit_id === line.tracking_unit_id
          ? measured(line.purchase_quantity, line.purchase_unit_id)
          : t("purchases.lines.converted", {
              bought: measured(line.purchase_quantity, line.purchase_unit_id),
              tracked: measured(line.tracking_quantity, line.tracking_unit_id),
            }),
      unitCost: money(line.unit_cost ?? "0", { exact: true }),
      totalCost: money(line.total_cost ?? "0"),
      landedCost: money(line.landed_cost ?? "0", { exact: true }),
      receivedOn: line.received_on && date(line.received_on),
    })
  );
  const columns = useMemo<AppColumnDef<LineRow>[]>(
    () => [
      {
        id: "item",
        header: () => t("purchases.lines.item"),
        cell: ({ row }) => row.original.item,
      },
      {
        id: "sku",
        header: () => t("hoard:common.sku"),
        cell: ({ row }) => row.original.line.sku,
      },
      {
        id: "category",
        header: () => t("hoard:common.category"),
        cell: ({ row }) => row.original.category,
      },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("hoard:common.quantity")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.quantity}</div>,
      },
      ...(seesCosts
        ? [
            {
              id: "unitCost",
              header: () => <div className="text-right">{t("hoard:common.unitCost")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">{row.original.unitCost}</div>
              ),
            } satisfies AppColumnDef<LineRow>,
            {
              id: "totalCost",
              header: () => <div className="text-right">{t("hoard:common.total")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">{row.original.totalCost}</div>
              ),
            } satisfies AppColumnDef<LineRow>,
            {
              id: "landedCost",
              header: () => <div className="text-right">{t("purchases.lines.landedCost")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">{row.original.landedCost}</div>
              ),
            } satisfies AppColumnDef<LineRow>,
          ]
        : []),
      {
        id: "receivedOn",
        header: () => t("purchases.lines.receivedOn"),
        cell: ({ row }) =>
          row.original.receivedOn ?? (
            <Button
              size="sm"
              variant="outline"
              disabled={read_only}
              onClick={() => onAction({ kind: "receive", line: row.original.line })}
            >
              <PackageCheck aria-hidden />
              {t("purchases.lines.receive")}
            </Button>
          ),
      },
      {
        id: "lot",
        header: () => t("purchases.lines.lot"),
        cell: ({ row }) => row.original.line.lot?.number,
      },
      {
        id: "actions",
        header: () => <span className="sr-only">{t("purchases.lines.actions")}</span>,
        cell: ({ row }) =>
          !read_only && (
            <div className="text-right">
              <LineActions
                purchaseId={purchaseId}
                line={row.original.line}
                subject={row.original.item}
                onAction={onAction}
              />
            </div>
          ),
      },
    ],
    [t, seesCosts, read_only, purchaseId, onAction]
  );
  return (
    <DataTable
      shownFrom={{ sku: "md", category: "md", totalCost: "sm", landedCost: "md", lot: "sm" }}
      columns={columns}
      data={rows}
      getRowId={(row) => String(row.line.id)}
    />
  );
}

/** Editing, unreceiving or removing a purchase's line. */
function LineActions({
  purchaseId,
  line,
  subject,
  onAction,
}: {
  purchaseId: number;
  line: PurchaseLineRead;
  /** The line's item, as its menu is named. */
  subject: string;
  onAction: (action: LineAction) => void;
}) {
  const { t } = useTranslation("movements");
  const change = useChange();
  const removeLine = useDeletePurchaseLine();
  const unreceive = useUnreceivePurchaseLine();
  return (
    <RowActionsMenu subject={subject}>
      <DropdownMenuItem onSelect={() => onAction({ kind: "edit", line })}>
        {t("hoard:common.edit")}
      </DropdownMenuItem>
      {line.received_on && (
        <DropdownMenuItem
          onSelect={() => void change(unreceive.mutateAsync({ purchaseId, lineId: line.id }))}
        >
          {t("purchases.lines.unreceive")}
        </DropdownMenuItem>
      )}
      <DropdownMenuItem
        onSelect={() => void change(removeLine.mutateAsync({ purchaseId, lineId: line.id }))}
      >
        {t("hoard:common.remove")}
      </DropdownMenuItem>
    </RowActionsMenu>
  );
}
