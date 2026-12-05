import { Link } from "@tanstack/react-router";
import { type ReactNode, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useListAdjustments } from "@/api/generated/adjustments/adjustments";
import type { StocktakeListed } from "@/api/generated/hoard.schemas";
import { useListOrders } from "@/api/generated/orders/orders";
import { useListPurchases } from "@/api/generated/purchases/purchases";
import { useListRuns } from "@/api/generated/runs/runs";
import { useListStocktakes } from "@/api/generated/stocktakes/stocktakes";
import { DataTable } from "@/components/DataTable";
import { AdjustmentsTable } from "@/features/adjustments/AdjustmentsPage";
import { useMovementLabels } from "@/features/adjustments/labels";
import { type PagedTable, type Paging, pagedTable, usePaging } from "@/features/items/ItemList";
import { OrdersTable } from "@/features/orders/OrdersPage";
import { PurchasesTable } from "@/features/purchases/PurchasesPage";
import { RunsTable } from "@/features/runs/RunsPage";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** How many records a part of an item's history lists a page at first. */
const PAGE_SIZE = 10;

/** The page of a part of an item's history being read. */
const useHistoryPage = () => usePaging("history", PAGE_SIZE);

/** One page of a part of an item's history in the kit's table, which
 *  `children` draws with the table's paging, or a note when it holds
 *  nothing. */
function HistoryPage<T>({
  list,
  page,
  empty,
  children,
}: {
  list: {
    data?: { items: T[]; total: number };
    isError: boolean;
    refetch: () => unknown;
  };
  page: Paging;
  empty: string;
  children: (items: T[], paged: PagedTable) => ReactNode;
}) {
  if (list.isError) return <StatusMessage onRetry={() => void list.refetch()} />;
  if (!list.data) return null;
  const { items, total } = list.data;
  if (total === 0) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return children(items, pagedTable({ paging: page, total }));
}

/** When a stocktake last counted an item, at any location. */
export const LastStocktake = ({ item }: { item: { last_stocktake: string | null } }) => {
  const { date } = useMovementLabels();
  return item.last_stocktake && date(item.last_stocktake);
};

function RunsOf({
  filter,
  title,
  empty,
}: {
  filter: { item_id: number } | { used_item_id: number };
  title?: string;
  empty: string;
}) {
  const page = useHistoryPage();
  const runs = useListRuns({ ...page.params, ...filter });
  return (
    <div className="flex flex-col gap-2">
      {title && <h4 className="text-sm font-semibold">{title}</h4>}
      <HistoryPage list={runs} page={page} empty={empty}>
        {(items, paged) => <RunsTable runs={items} paged={paged} />}
      </HistoryPage>
    </div>
  );
}

/** The production runs that used an item, and, for one that is `made`, those
 *  that made it. */
export function RunsHistory({ itemId, made = false }: { itemId: number; made?: boolean }) {
  const { t } = useTranslation("catalog");
  if (!made) return <RunsOf filter={{ used_item_id: itemId }} empty={t("history.noRunsUsed")} />;
  return (
    <div className="flex flex-col gap-4">
      <RunsOf
        filter={{ item_id: itemId }}
        title={t("history.runsMade")}
        empty={t("history.noRunsMade")}
      />
      <RunsOf
        filter={{ used_item_id: itemId }}
        title={t("history.runsUsed")}
        empty={t("history.noRunsUsed")}
      />
    </div>
  );
}

/** An item's movements, the latest first. */
export function AdjustmentsHistory({ itemId }: { itemId: number }) {
  const { t } = useTranslation("catalog");
  const page = useHistoryPage();
  const adjustments = useListAdjustments({ ...page.params, item_id: itemId });
  return (
    <HistoryPage list={adjustments} page={page} empty={t("history.noAdjustments")}>
      {(items, paged) => <AdjustmentsTable adjustments={items} paged={paged} />}
    </HistoryPage>
  );
}

/** The orders selling an item, a bundle's part included, the latest first. */
export function OrdersHistory({ itemId }: { itemId: number }) {
  const { t } = useTranslation("catalog");
  const page = useHistoryPage();
  const orders = useListOrders({ ...page.params, item_id: itemId });
  return (
    <HistoryPage list={orders} page={page} empty={t("history.noOrders")}>
      {(items, paged) => <OrdersTable orders={items} paged={paged} />}
    </HistoryPage>
  );
}

/** The purchases buying an item, the latest first. */
export function PurchasesHistory({ itemId }: { itemId: number }) {
  const { t } = useTranslation("catalog");
  const page = useHistoryPage();
  const purchases = useListPurchases({ ...page.params, item_id: itemId });
  return (
    <HistoryPage list={purchases} page={page} empty={t("history.noPurchases")}>
      {(items, paged) => <PurchasesTable purchases={items} paged={paged} />}
    </HistoryPage>
  );
}

/** The stocktakes that counted an item, the latest first: what each expected
 *  of it and counted. */
export function StocktakesHistory({ itemId }: { itemId: number }) {
  const { t } = useTranslation("catalog");
  const { date, location, quantity } = useMovementLabels();
  const page = useHistoryPage();
  const stocktakes = useListStocktakes({ ...page.params, item_id: itemId });
  const columns = useMemo(
    (): AppColumnDef<StocktakeListed>[] => [
      {
        id: "date",
        header: () => t("hoard:common.date"),
        cell: ({ row }) => (
          <Link
            to="/stock/stocktakes/$stocktakeId"
            params={{ stocktakeId: String(row.original.id) }}
            className="font-medium underline-offset-4 hover:underline"
          >
            {date(row.original.dated_on)}
          </Link>
        ),
      },
      {
        id: "location",
        header: () => t("hoard:common.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      {
        id: "expected",
        header: () => <div className="text-right">{t("history.expected")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {row.original.count?.expected && quantity(row.original.count.expected)}
          </div>
        ),
      },
      {
        id: "counted",
        header: () => <div className="text-right">{t("history.counted")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {row.original.count?.counted
              ? quantity(row.original.count.counted)
              : t("history.notCounted")}
          </div>
        ),
      },
    ],
    [t, date, location, quantity]
  );
  return (
    <HistoryPage list={stocktakes} page={page} empty={t("history.noStocktakes")}>
      {(items, paged) => (
        <DataTable
          shownFrom={{ location: "sm" }}
          columns={columns}
          data={items}
          getRowId={(stocktake) => String(stocktake.id)}
          {...paged}
        />
      )}
    </HistoryPage>
  );
}
