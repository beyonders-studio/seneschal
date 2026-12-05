import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Plus, ShoppingCart } from "lucide-react";
import { type ReactNode, useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { OrderStatus, type OrderSummary } from "@/api/generated/hoard.schemas";
import { useListOrders } from "@/api/generated/orders/orders";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useContactNames } from "@/features/contacts/ContactPicker";
import { type PagedTable, pagedTable, usePaging } from "@/features/items/ItemList";
import { OrderDialog } from "@/features/orders/OrderDialog";
import { useMoney } from "@/lib/money";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import type { AppColumnDef } from "@/ui/lib/table";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** The filter that shows every order. */
const ALL = "all";

const isStatus = (value: string): value is OrderStatus => value in OrderStatus;

/** An order's status, and whether it is paid. */
export function OrderBadges({ order }: { order: Pick<OrderSummary, "status" | "paid"> }) {
  const { t } = useTranslation("orders");
  return (
    <span className="inline-flex flex-wrap gap-2">
      <Badge variant={order.status === "open" ? "default" : "secondary"}>
        {t(`status.${order.status}`)}
      </Badge>
      {order.paid && <Badge variant="outline">{t("order.paid")}</Badge>}
    </span>
  );
}

/** Who an order is for: its customer, or the store's number for it. */
export function useOrderFor(): (
  order: Pick<OrderSummary, "customer_contact_id" | "external_number">
) => string {
  const { t } = useTranslation("orders");
  const contact = useContactNames();
  return useCallback(
    (order) =>
      order.customer_contact_id === null
        ? t("order.storeNumber", { number: order.external_number ?? "" })
        : contact(order.customer_contact_id),
    [t, contact]
  );
}

/** Orders, each opening its page: its code, date, customer, location,
 *  status and total. With `paged`, a list the server pages. */
export function OrdersTable({ orders, paged }: { orders: OrderSummary[]; paged?: PagedTable }) {
  const { t } = useTranslation("orders");
  const money = useMoney();
  const { date, location } = useMovementLabels();
  const orderFor = useOrderFor();
  const columns = useMemo<AppColumnDef<OrderSummary>[]>(
    () => [
      {
        id: "code",
        header: () => t("order.code"),
        cell: ({ row }) => (
          <Link
            to="/orders/$orderId"
            params={{ orderId: String(row.original.id) }}
            className="font-medium whitespace-nowrap underline-offset-4 hover:underline"
          >
            {row.original.code}
          </Link>
        ),
      },
      {
        id: "ordered_on",
        header: () => t("order.orderedOn"),
        cell: ({ row }) => date(row.original.ordered_on),
      },
      {
        id: "customer",
        header: () => t("customers.label"),
        cell: ({ row }) => orderFor(row.original),
      },
      {
        id: "location",
        header: () => t("hoard:common.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      {
        id: "status",
        header: () => t("list.status"),
        cell: ({ row }) => <OrderBadges order={row.original} />,
      },
      {
        id: "total",
        header: () => <div className="text-right">{t("hoard:common.total")}</div>,
        cell: ({ row }) => (
          <div className="text-right tabular-nums">{money(row.original.total)}</div>
        ),
      },
    ],
    [t, money, date, location, orderFor]
  );
  return (
    <DataTable
      shownFrom={{ ordered_on: "sm", location: "md" }}
      columns={columns}
      data={orders}
      getRowId={(order) => String(order.id)}
      {...paged}
    />
  );
}

/** The orders list, under Orders: the latest first, filtered by status or by
 *  a store's customer number, and adding one by hand. */
export function OrdersPage() {
  const { t } = useTranslation("orders");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const [status, setStatus] = useState<OrderStatus | null>(null);
  const [customer, setCustomer] = useState("");
  const paging = usePaging();
  const [adding, setAdding] = useState(false);
  const storeCustomer = useDebouncedValue(customer.trim());
  const orders = useListOrders(
    {
      ...paging.params,
      ...(status ? { status } : {}),
      ...(storeCustomer ? { store_customer: storeCustomer } : {}),
    },
    { query: { placeholderData: keepPreviousData } }
  );
  const filtered = status !== null || storeCustomer !== "";

  const add = (
    <Button onClick={() => setAdding(true)} disabled={read_only}>
      <Plus aria-hidden />
      {t("list.add")}
    </Button>
  );

  let body: ReactNode;
  if (orders.isError) body = <StatusMessage onRetry={() => void orders.refetch()} />;
  else if (!orders.data)
    body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (orders.data.total === 0 && !filtered && !orders.isPlaceholderData)
    body = (
      <StatusMessage
        icon={<ShoppingCart />}
        title={t("list.emptyTitle")}
        description={t("list.emptyBody")}
        action={add}
      />
    );
  else
    body = (
      <OrdersTable
        orders={orders.data.items}
        paged={pagedTable({
          paging,
          total: orders.data.total,
          search: {
            value: customer,
            onChange: (value) => {
              setCustomer(value);
              paging.setPage(1);
            },
            placeholder: t("list.customer"),
          },
        })}
      />
    );

  return (
    <section className="flex flex-col gap-4">
      {orders.data?.total || filtered ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Select
            value={status ?? ALL}
            onValueChange={(next) => {
              setStatus(isStatus(next) ? next : null);
              paging.setPage(1);
            }}
          >
            <SelectTrigger className="w-48" aria-label={t("list.filter")}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t("list.all")}</SelectItem>
              {Object.values(OrderStatus).map((one) => (
                <SelectItem key={one} value={one}>
                  {t(`status.${one}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {add}
        </div>
      ) : null}
      {body}
      <OrderDialog
        open={adding}
        onOpenChange={setAdding}
        onSaved={(saved) =>
          void navigate({ to: "/orders/$orderId", params: { orderId: String(saved.id) } })
        }
      />
    </section>
  );
}
