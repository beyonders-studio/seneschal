import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Plus, Receipt } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { PurchaseSummary } from "@/api/generated/hoard.schemas";
import { useListPurchases } from "@/api/generated/purchases/purchases";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useSupplierNames } from "@/features/contacts/SupplierPicker";
import { type PagedTable, pagedTable, usePaging } from "@/features/items/ItemList";
import { Emails } from "@/features/purchases/Emails";
import { PurchaseDialog } from "@/features/purchases/PurchaseDialog";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** Purchases, each opening its page: its code, whether it is paid, its date,
 *  supplier and location, when it is expected and how much of it arrived,
 *  and to a member who sees costs, its total. With `paged`, a list the
 *  server pages. */
export function PurchasesTable({
  purchases,
  paged,
}: {
  purchases: PurchaseSummary[];
  paged?: PagedTable;
}) {
  // The supplier's column is named in the words of contacts.
  const { t } = useTranslation(["movements", "connection"]);
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, location } = useMovementLabels();
  const supplier = useSupplierNames();
  const columns = useMemo<AppColumnDef<PurchaseSummary>[]>(
    () => [
      {
        id: "code",
        header: () => t("purchases.code"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            <Link
              to="/stock/purchases/$purchaseId"
              params={{ purchaseId: String(row.original.id) }}
              className="font-medium whitespace-nowrap underline-offset-4 hover:underline"
            >
              {row.original.code}
            </Link>
            {row.original.paid && <Badge variant="secondary">{t("purchases.paid")}</Badge>}
          </span>
        ),
      },
      {
        id: "date",
        header: () => t("hoard:common.date"),
        cell: ({ row }) => date(row.original.dated_on),
      },
      {
        id: "supplier",
        header: () => t("connection:suppliers.label"),
        cell: ({ row }) => supplier(row.original.supplier_contact_id),
      },
      {
        id: "location",
        header: () => t("hoard:common.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      {
        id: "expected",
        header: () => t("purchases.expected"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            {row.original.expected_on && date(row.original.expected_on)}
            {row.original.overdue && <Badge variant="warning">{t("purchases.overdue")}</Badge>}
          </span>
        ),
      },
      {
        id: "received",
        header: () => t("purchases.received"),
        cell: ({ row }) =>
          t("purchases.receivedOf", {
            received: row.original.received,
            lines: row.original.lines,
          }),
      },
      ...(seesCosts
        ? [
            {
              id: "total",
              header: () => <div className="text-right">{t("hoard:common.total")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">{money(row.original.total ?? "0")}</div>
              ),
            } satisfies AppColumnDef<PurchaseSummary>,
          ]
        : []),
    ],
    [t, seesCosts, money, date, location, supplier]
  );
  return (
    <DataTable
      shownFrom={{ date: "sm", location: "md", expected: "md" }}
      columns={columns}
      data={purchases}
      getRowId={(purchase) => String(purchase.id)}
      {...paged}
    />
  );
}

/** The purchases list, under Stock: the latest first, and adding one; above
 *  it, for a member who sees costs, the emails waiting for their purchase. */
export function PurchasesPage() {
  const { t } = useTranslation("movements");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const paging = usePaging();
  const [adding, setAdding] = useState(false);
  const purchases = useListPurchases(
    { ...paging.params },
    { query: { placeholderData: keepPreviousData } }
  );

  const add = (
    <Button onClick={() => setAdding(true)} disabled={read_only}>
      <Plus aria-hidden />
      {t("purchases.add")}
    </Button>
  );

  let body: ReactNode;
  if (purchases.isError) body = <StatusMessage onRetry={() => void purchases.refetch()} />;
  else if (!purchases.data)
    body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (purchases.data.total === 0)
    body = (
      <StatusMessage
        icon={<Receipt />}
        title={t("purchases.emptyTitle")}
        description={t("purchases.emptyBody")}
        action={add}
      />
    );
  else
    body = (
      <PurchasesTable
        purchases={purchases.data.items}
        paged={pagedTable({ paging, total: purchases.data.total })}
      />
    );

  return (
    <section className="flex flex-col gap-4">
      {seesCosts && <Emails purchaseId={null} />}
      {purchases.data?.total ? <div className="flex justify-end">{add}</div> : null}
      {body}
      <PurchaseDialog
        open={adding}
        onOpenChange={setAdding}
        onSaved={(saved) =>
          void navigate({
            to: "/stock/purchases/$purchaseId",
            params: { purchaseId: String(saved.id) },
          })
        }
      />
    </section>
  );
}
