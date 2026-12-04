import { ScanButton, useScanTarget } from "@seneschal/app/scan";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Ban, ExternalLink, Pencil, Plus, RotateCcw, Trash2, Truck } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { getListAdjustmentsQueryKey } from "@/api/generated/adjustments/adjustments";
import type {
  OrderLineRead,
  OrderLot,
  OrderRead,
  OrderShipmentLineRead,
  OrderShipmentRead,
} from "@/api/generated/hoard.schemas";
import {
  getListOrdersQueryKey,
  getReadOrderQueryKey,
  useCancelOrder,
  useDeleteOrder,
  useDeleteOrderLine,
  useReadOrder,
  useReopenOrder,
} from "@/api/generated/orders/orders";
import {
  useDeleteShipment,
  useDeleteShipmentLine,
  useDeleteShipmentReturn,
  useScanOntoShipment,
  useUnshipShipment,
  useUpdateShipmentLine,
} from "@/api/generated/shipments/shipments";
import { RecordColumns } from "@/components/RecordColumns";
import { toast } from "@/components/Toaster";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useContactNames } from "@/features/contacts/ContactPicker";
import { HoldFromOrder } from "@/features/holds/HoldFromOrder";
import { ItemFacts } from "@/features/items/ItemHeader";
import { OnHoldBadge } from "@/features/items/lots";
import { type LineAction, LineDialog } from "@/features/orders/LineDialog";
import { OrderDialog } from "@/features/orders/OrderDialog";
import { OrderBadges, useOrderFor } from "@/features/orders/OrdersPage";
import { leftToShip, type ShipmentAction, ShipmentDialog } from "@/features/orders/ShipmentDialogs";
import { errorMessage } from "@/lib/errors";
import { useMemberNames } from "@/lib/members";
import { useMoney } from "@/lib/money";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { DataTable } from "@/ui/data-table";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import type { AppColumnDef } from "@/ui/lib/table";
import { RowActionsMenu } from "@/ui/row-actions-menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** The lot choice that leaves Hoard to assume one when the shipment ships. */
const ASSUMED = "assumed";

/** One order, under Orders: its customer and lines, its shipments with the
 *  lots they draw and what came back, cancelling and reopening it. An order
 *  its synced store manages is shown as it stands, with a link to it in the
 *  store: only the lots its shipments draw and what comes back change here. */
export function OrderPage({ orderId }: { orderId: number }) {
  const { t } = useTranslation("orders");
  const order = useReadOrder(orderId);
  if (order.isError)
    return (
      <StatusMessage
        description={errorMessage(order.error, t, "order.loadFailed")}
        backTo="/orders"
        backLabel={t("order.back")}
      />
    );
  if (!order.data) return <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  return <Order order={order.data} />;
}

/** Keeps the order read as `next`, and refreshes what it changes elsewhere. */
function useSaved() {
  const queries = useQueryClient();
  return (next: OrderRead) => {
    queries.setQueryData(getReadOrderQueryKey(next.id), next);
    void queries.invalidateQueries({ queryKey: getListOrdersQueryKey() });
    void queries.invalidateQueries({ queryKey: getListAdjustmentsQueryKey() });
  };
}

/** Sends a change to the order, and keeps what it answers. */
function useChange() {
  const { t } = useTranslation("orders");
  const saved = useSaved();
  return async (making: Promise<OrderRead>) => {
    try {
      saved(await making);
    } catch (error) {
      toast.error(errorMessage(error, t, "order.saveFailed"));
    }
  };
}

function Order({ order }: { order: OrderRead }) {
  const { t } = useTranslation(["orders", "stores"]);
  const queries = useQueryClient();
  const navigate = useNavigate();
  const { read_only } = useSession();
  const money = useMoney();
  const { date, location } = useMovementLabels();
  const orderFor = useOrderFor();
  const memberName = useMemberNames([order.created_by]);
  const saved = useSaved();
  const change = useChange();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [lineAction, setLineAction] = useState<LineAction | null>(null);
  const [shipmentAction, setShipmentAction] = useState<ShipmentAction | null>(null);
  const remove = useDeleteOrder();
  const cancel = useCancelOrder();
  const reopen = useReopenOrder();
  const cancelled = order.status === "cancelled";
  const managed = order.managed_by_store !== null;
  const editsLines = !managed && !read_only && !cancelled;

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h2 className="flex flex-wrap items-center gap-2 text-xl font-semibold tracking-tight">
            {t("order.title", { code: order.code })}
            <OrderBadges order={order} />
            {order.lines.some((line) => Number(line.short) > 0) && (
              <Badge variant="warning">{t("order.short")}</Badge>
            )}
          </h2>
          <p className="text-sm text-muted-foreground">
            {[
              date(order.ordered_on),
              orderFor(order),
              location(order.location_id),
              order.due_on ? t("order.due", { date: date(order.due_on) }) : "",
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          {order.store_customer !== null && <CustomerOrders order={order} />}
          {order.delivery_address && (
            <p className="text-sm whitespace-pre-line">{order.delivery_address}</p>
          )}
          <p className="text-xs text-muted-foreground">
            {t("hoard:common.createdBy", { name: memberName(order.created_by) })}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <HoldFromOrder order={order} />
          {order.store_url && order.managed_by_store && (
            <Button variant="outline" asChild>
              <a href={order.store_url} target="_blank" rel="noreferrer">
                <ExternalLink aria-hidden />
                {t("order.openInStore", { store: t(`stores:channels.${order.managed_by_store}`) })}
              </a>
            </Button>
          )}
          {!managed && (
            <>
              <Button variant="outline" onClick={() => setEditing(true)} disabled={read_only}>
                <Pencil aria-hidden />
                {t("hoard:common.edit")}
              </Button>
              {cancelled ? (
                <Button
                  variant="outline"
                  disabled={read_only || reopen.isPending}
                  onClick={() => void change(reopen.mutateAsync({ orderId: order.id }))}
                >
                  <RotateCcw aria-hidden />
                  {t("order.reopen")}
                </Button>
              ) : (
                <Button
                  variant="outline"
                  disabled={read_only || cancel.isPending}
                  onClick={() => void change(cancel.mutateAsync({ orderId: order.id }))}
                >
                  <Ban aria-hidden />
                  {t("order.cancel")}
                </Button>
              )}
              <Button variant="outline" onClick={() => setDeleting(true)} disabled={read_only}>
                <Trash2 aria-hidden />
                {t("hoard:common.delete")}
              </Button>
            </>
          )}
        </div>
      </div>
      {order.managed_by_store && (
        <p className="text-sm text-muted-foreground">
          {t("order.managed", { store: t(`stores:channels.${order.managed_by_store}`) })}
        </p>
      )}

      <RecordColumns
        main={
          <>
            <div className="flex flex-col gap-2">
              {order.lines.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("lines.empty")}</p>
              ) : (
                <LinesTable order={order} editsLines={editsLines} onAction={setLineAction} />
              )}
              {editsLines && (
                <div>
                  <Button variant="outline" onClick={() => setLineAction({ kind: "add" })}>
                    <Plus aria-hidden />
                    {t("lines.add")}
                  </Button>
                </div>
              )}
            </div>

            <section className="flex flex-col gap-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-lg font-semibold tracking-tight">{t("shipments.title")}</h3>
                {!managed && !cancelled && leftToShip(order).length > 0 && (
                  <Button
                    variant="outline"
                    disabled={read_only}
                    onClick={() => setShipmentAction({ kind: "add" })}
                  >
                    <Truck aria-hidden />
                    {t("shipments.add")}
                  </Button>
                )}
              </div>
              {order.shipments.length === 0 && (
                <p className="text-sm text-muted-foreground">{t("shipments.empty")}</p>
              )}
              {order.shipments.map((shipment, index) => (
                <Shipment
                  key={shipment.id}
                  shipment={shipment}
                  number={index + 1}
                  cancelled={cancelled}
                  managed={managed}
                  // A handheld scanner's scans go to the first shipment still to ship.
                  takesScans={
                    shipment.id === order.shipments.find((each) => each.status === "pending")?.id
                  }
                  onAction={setShipmentAction}
                />
              ))}
            </section>
          </>
        }
        side={
          <ItemFacts
            facts={(["discount", "shipping", "tax", "total", "refunded"] as const)
              .filter((name) => name !== "refunded" || Number(order.refunded) > 0)
              .map((name) => [
                name === "total" ? t("hoard:common.total") : t(`order.${name}`),
                money(order[name]),
              ])}
          />
        }
      />

      <OrderDialog open={editing} onOpenChange={setEditing} order={order} />
      <LineDialog
        order={order}
        action={lineAction}
        onClose={() => setLineAction(null)}
        onSaved={saved}
      />
      <ShipmentDialog
        order={order}
        action={shipmentAction}
        onClose={() => setShipmentAction(null)}
        onSaved={saved}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("order.deleteTitle", { code: order.code })}
        description={t("order.deleteBody")}
        confirmLabel={t("hoard:common.delete")}
        destructive
        isLoading={remove.isPending}
        onConfirm={async () => {
          try {
            await remove.mutateAsync({ orderId: order.id });
            void queries.invalidateQueries({ queryKey: getListOrdersQueryKey() });
            void navigate({ to: "/orders" });
          } catch (error) {
            setDeleting(false);
            toast.error(errorMessage(error, t, "order.deleteFailed"));
          }
        }}
      />
    </section>
  );
}

/** A line of an order as its table shows it: the line, its words, and
 *  whether it is a bundle, whose parts ship in its place. */
type LineRow = { line: OrderLineRead; item: string; price: string; bundle: boolean };

/** What an order sells: each line's item, how many, at what price and how
 *  much of it has shipped, a bundle's parts under it; and, while its lines
 *  change here, editing or removing each. */
function LinesTable({
  order,
  editsLines,
  onAction,
}: {
  order: OrderRead;
  editsLines: boolean;
  onAction: (action: LineAction) => void;
}) {
  const { t } = useTranslation("orders");
  const money = useMoney();
  const { item } = useMovementLabels();
  const orderId = order.id;
  const rows = order.lines.map(
    (line): LineRow => ({
      line,
      item: line.bundle_line_id ? t("lines.part", { item: item(line.item) }) : item(line.item),
      price: line.bundle_line_id ? "" : money(line.price, { exact: true }),
      bundle: order.lines.some((one) => one.bundle_line_id === line.id),
    })
  );
  const columns = useMemo<AppColumnDef<LineRow>[]>(
    () => [
      {
        id: "item",
        header: () => t("lines.item"),
        cell: ({ row }) => (
          <div className={row.original.line.bundle_line_id ? "pl-6" : undefined}>
            {row.original.item}
          </div>
        ),
      },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("hoard:common.quantity")}</div>,
        cell: ({ row }) => (
          <div className="text-right">
            <Sold line={row.original.line} />
          </div>
        ),
      },
      {
        id: "price",
        header: () => <div className="text-right">{t("lines.price")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.price}</div>,
      },
      {
        id: "shipped",
        header: () => <div className="text-right">{t("lines.shipped")}</div>,
        cell: ({ row }) => (
          <div className="text-right">
            <Shipped line={row.original.line} bundle={row.original.bundle} />
          </div>
        ),
      },
      {
        id: "actions",
        header: () => <span className="sr-only">{t("lines.actions")}</span>,
        cell: ({ row }) =>
          editsLines &&
          !row.original.line.bundle_line_id && (
            <div className="text-right">
              <LineActions
                orderId={orderId}
                line={row.original.line}
                subject={row.original.item}
                onAction={onAction}
              />
            </div>
          ),
      },
    ],
    [t, editsLines, orderId, onAction]
  );
  return <DataTable columns={columns} data={rows} getRowId={(row) => String(row.line.id)} />;
}

/** Editing or removing an order's line. */
function LineActions({
  orderId,
  line,
  subject,
  onAction,
}: {
  orderId: number;
  line: OrderLineRead;
  /** The line's item, as its menu is named. */
  subject: string;
  onAction: (action: LineAction) => void;
}) {
  const { t } = useTranslation("orders");
  const change = useChange();
  const removeLine = useDeleteOrderLine();
  return (
    <RowActionsMenu subject={subject}>
      <DropdownMenuItem onSelect={() => onAction({ kind: "edit", line })}>
        {t("hoard:common.edit")}
      </DropdownMenuItem>
      <DropdownMenuItem
        onSelect={() => void change(removeLine.mutateAsync({ orderId, lineId: line.id }))}
      >
        {t("hoard:common.remove")}
      </DropdownMenuItem>
    </RowActionsMenu>
  );
}

/** The store's number for an order's customer, and their other orders. */
function CustomerOrders({ order }: { order: OrderRead }) {
  const { t } = useTranslation("orders");
  return (
    <p className="flex flex-wrap items-center gap-x-2 text-sm">
      <span>{t("order.storeCustomer", { number: order.store_customer })}</span>
      {order.customer_orders.length > 0 ? (
        <>
          <span className="text-muted-foreground">{t("order.otherOrders")}</span>
          {order.customer_orders.map((other) => (
            <Link
              key={other.id}
              to="/orders/$orderId"
              params={{ orderId: String(other.id) }}
              className="underline-offset-4 hover:underline"
            >
              {other.code}
            </Link>
          ))}
        </>
      ) : (
        <span className="text-muted-foreground">{t("order.noOtherOrders")}</span>
      )}
    </p>
  );
}

/** How many a line sells now, and, where the store refunded or removed some,
 *  how many were ordered and refunded. */
function Sold({ line }: { line: OrderLineRead }) {
  const { t } = useTranslation("orders");
  const { quantity } = useMovementLabels();
  const changed = Number(line.current_quantity) !== Number(line.quantity);
  return (
    <span className="inline-flex flex-wrap items-center justify-end gap-2">
      {Number(line.refunded_quantity) > 0 && (
        <Badge variant="secondary">
          {t("lines.refunded", { quantity: quantity(line.refunded_quantity) })}
        </Badge>
      )}
      {changed
        ? t("lines.ofOrdered", {
            current: quantity(line.current_quantity),
            quantity: quantity(line.quantity),
          })
        : quantity(line.current_quantity)}
    </span>
  );
}

/** How much of a line has shipped, and how short it is; nothing for a
 *  bundle, whose parts ship. */
function Shipped({ line, bundle }: { line: OrderLineRead; bundle: boolean }) {
  const { t } = useTranslation("orders");
  const { quantity } = useMovementLabels();
  if (bundle) return null;
  return (
    <span className="inline-flex flex-wrap items-center justify-end gap-2">
      {Number(line.short) > 0 && (
        <Badge variant="warning" title={t("lines.shortHint")}>
          {t("lines.short", { quantity: quantity(line.short) })}
        </Badge>
      )}
      {t("lines.shippedOf", {
        shipped: quantity(line.shipped),
        quantity: quantity(line.current_quantity),
      })}
    </span>
  );
}

/** One of an order's shipments: its number, state, day, place, carrier and
 *  tracking, what can be done with it, and what it sends. */
function Shipment({
  shipment,
  number,
  cancelled,
  managed,
  takesScans = false,
  onAction,
}: {
  shipment: OrderShipmentRead;
  number: number;
  cancelled: boolean;
  /** Whether its order's store manages it: only lots and returns change here. */
  managed: boolean;
  /** Whether a handheld scanner's scans place their lots on it. */
  takesScans?: boolean;
  onAction: (action: ShipmentAction) => void;
}) {
  const { t } = useTranslation("orders");
  const { read_only } = useSession();
  const { date, location, item } = useMovementLabels();
  const contactName = useContactNames();
  const scanOnto = useScanOntoShipment();
  /** Place the lot a scanned label names on its item's line, and say how it went. */
  const scanLot = (text: string) =>
    change(
      scanOnto.mutateAsync({ shipmentId: shipment.id, data: { text } }).then((scanned) => {
        const line = scanned.order.shipments
          .flatMap((each) => each.lines)
          .find((each) => each.id === scanned.line_id);
        const words = { lot: line?.lot?.number ?? "", item: line ? item(line.item) : "" };
        toast.success(
          t(scanned.not_first ? "shipments.scannedNotFirst" : "shipments.scanned", words)
        );
        if (scanned.split) toast.success(t("shipments.scanSplit", words));
        return scanned.order;
      })
    );
  const carrier = contactName(shipment.carrier_contact_id);
  const change = useChange();
  const unship = useUnshipShipment();
  const remove = useDeleteShipment();
  const pending = shipment.status === "pending";
  const shipped = shipment.status === "shipped";

  useScanTarget(
    takesScans && pending && !cancelled && !read_only ? (text) => void scanLot(text) : null
  );

  return (
    <section className="flex flex-col gap-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h4 className="flex flex-wrap items-center gap-2 font-semibold">
            {t("shipments.cardTitle", { number })}
            <Badge variant={shipped ? "outline" : "secondary"}>
              {t(`shipments.status.${shipment.status}`)}
            </Badge>
          </h4>
          <p className="text-sm text-muted-foreground">
            {[
              shipment.shipped_on ? date(shipment.shipped_on) : "",
              location(shipment.location_id),
              carrier ? t("shipments.carrierIs", { carrier }) : "",
              shipment.tracking ? t("shipments.trackingIs", { tracking: shipment.tracking }) : "",
              shipment.reference ?? "",
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        {!read_only && pending && !cancelled && managed && (
          <ScanButton
            size="sm"
            label={t("shipments.scanLot")}
            onScan={(text) => void scanLot(text)}
          />
        )}
        {!read_only && !managed && (
          <div className="flex flex-wrap gap-2">
            {pending && !cancelled && (
              <ScanButton
                size="sm"
                label={t("shipments.scanLot")}
                onScan={(text) => void scanLot(text)}
              />
            )}
            {pending && !cancelled && (
              <Button size="sm" onClick={() => onAction({ kind: "ship", shipment })}>
                <Truck aria-hidden />
                {t("shipments.ship")}
              </Button>
            )}
            <RowActionsMenu subject={t("shipments.cardTitle", { number })}>
              <DropdownMenuItem onSelect={() => onAction({ kind: "edit", shipment })}>
                {t("hoard:common.edit")}
              </DropdownMenuItem>
              {shipped && (
                <DropdownMenuItem
                  onSelect={() => void change(unship.mutateAsync({ shipmentId: shipment.id }))}
                >
                  {t("shipments.unship")}
                </DropdownMenuItem>
              )}
              {!shipped && (
                <DropdownMenuItem
                  onSelect={() => void change(remove.mutateAsync({ shipmentId: shipment.id }))}
                >
                  {t("hoard:common.delete")}
                </DropdownMenuItem>
              )}
            </RowActionsMenu>
          </div>
        )}
      </div>
      <ShipmentLinesTable shipment={shipment} managed={managed} onAction={onAction} />
    </section>
  );
}

/** A shipment's line as its table shows it: the line, and its words. */
type ShipmentRow = { line: OrderShipmentLineRead; item: string; quantity: string };

/** What a shipment sends: each line's item and how much, the lot it draws,
 *  which is chosen until it ships, and what came back of it. */
function ShipmentLinesTable({
  shipment,
  managed,
  onAction,
}: {
  shipment: OrderShipmentRead;
  managed: boolean;
  onAction: (action: ShipmentAction) => void;
}) {
  const { t } = useTranslation("orders");
  const { read_only } = useSession();
  const { item, quantity } = useMovementLabels();
  const rows = shipment.lines.map(
    (line): ShipmentRow => ({ line, item: item(line.item), quantity: quantity(line.quantity) })
  );
  const columns = useMemo<AppColumnDef<ShipmentRow>[]>(() => {
    const pending = shipment.status === "pending";
    const shipped = shipment.status === "shipped";
    return [
      { id: "item", header: () => t("lines.item"), cell: ({ row }) => row.original.item },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("hoard:common.quantity")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.quantity}</div>,
      },
      {
        id: "lot",
        header: () => t("shipments.lot"),
        cell: ({ row }) =>
          pending && !read_only ? (
            <LotChoice shipmentId={shipment.id} line={row.original.line} />
          ) : (
            <LotShown line={row.original.line} />
          ),
      },
      {
        id: "returned",
        header: () => t("shipments.returned"),
        cell: ({ row }) => <Returns shipmentId={shipment.id} line={row.original.line} />,
      },
      {
        id: "actions",
        header: () => <span className="sr-only">{t("lines.actions")}</span>,
        cell: ({ row }) => {
          const { line } = row.original;
          return (
            <ShipmentLineActions
              shipment={shipment}
              line={line}
              returns={!read_only && shipped}
              removes={!read_only && !managed && pending}
              onAction={onAction}
            />
          );
        },
      },
    ];
  }, [t, shipment, managed, read_only, onAction]);
  return <DataTable columns={columns} data={rows} getRowId={(row) => String(row.line.id)} />;
}

/** The lot a shipment's line draws, chosen among those that hold its item
 *  or left to the one that expires first; where a scan is required, only an
 *  admin chooses by hand. */
function LotChoice({ shipmentId, line }: { shipmentId: number; line: OrderShipmentLineRead }) {
  const { t } = useTranslation("orders");
  const { admin } = useSession();
  const { date, quantity } = useMovementLabels();
  const change = useChange();
  const updateLine = useUpdateShipmentLine();
  const lotName = (lot: OrderLot) =>
    lot.on_hold
      ? t("shipments.lotOnHold", { lot: lot.number })
      : lot.expires_on
        ? t("shipments.lotExpires", {
            number: lot.number,
            date: date(lot.expires_on),
            balance: quantity(lot.balance),
          })
        : t("shipments.lotOption", { number: lot.number, balance: quantity(lot.balance) });
  return (
    <div className="flex flex-col gap-1">
      <span className="inline-flex flex-wrap items-center gap-2">
        <Select
          // Where a scan is required, only an admin chooses by hand.
          disabled={line.lot_scan === "required" && !admin}
          value={line.lot ? String(line.lot.id) : ASSUMED}
          onValueChange={(next) =>
            void change(
              updateLine.mutateAsync({
                shipmentId,
                lineId: line.id,
                data: { lot_id: next === ASSUMED ? null : Number(next) },
              })
            )
          }
        >
          <SelectTrigger aria-label={t("shipments.lot")} className="min-w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ASSUMED}>{t("shipments.assumeLot")}</SelectItem>
            {[
              ...line.lots,
              ...(line.lot && !line.lots.some((lot) => lot.id === line.lot?.id) ? [line.lot] : []),
            ].map((lot) => (
              <SelectItem key={lot.id} value={String(lot.id)}>
                {lotName(lot)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {line.lot_source === "scanned" && (
          <Badge variant="secondary">{t("shipments.scannedBadge")}</Badge>
        )}
      </span>
      {line.lot_scan === "required" &&
        line.lot_source !== "scanned" &&
        line.lot_source !== "admin" && (
          <p className="text-xs text-muted-foreground">{t("shipments.scanToChoose")}</p>
        )}
      {line.lot_scan === "warn" && line.lot_source === "chosen" && (
        <p className="text-xs text-warning-foreground">{t("shipments.chosenByHand")}</p>
      )}
    </div>
  );
}

/** The lot a shipped line drew, and whether it was assumed or is on hold. */
function LotShown({ line }: { line: OrderShipmentLineRead }) {
  const { t } = useTranslation("orders");
  if (!line.lot) return <span className="text-muted-foreground">{t("shipments.noLot")}</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {line.lot.number}
      {line.assumed && <Badge variant="secondary">{t("shipments.assumed")}</Badge>}
      {line.lot.on_hold && <OnHoldBadge />}
    </span>
  );
}

/** What came back of a shipment's line, each undone while Hoard may change. */
function Returns({ shipmentId, line }: { shipmentId: number; line: OrderShipmentLineRead }) {
  const { t } = useTranslation("orders");
  const { read_only } = useSession();
  const { date, quantity } = useMovementLabels();
  const change = useChange();
  const removeReturn = useDeleteShipmentReturn();
  return (
    <ul className="space-y-1">
      {line.returns.map((back) => (
        <li key={back.id} className="flex flex-wrap items-center gap-2 text-sm">
          {t("shipments.returnedOn", {
            quantity: quantity(back.quantity),
            date: date(back.dated_on),
          })}
          {back.damaged && <Badge variant="warning">{t("shipments.damagedBadge")}</Badge>}
          {!read_only && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                void change(removeReturn.mutateAsync({ shipmentId, returnId: back.id }))
              }
            >
              {t("shipments.undoReturn")}
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}

/** Recording what came back of a shipped line, or taking a line off a
 *  shipment still to ship. */
function ShipmentLineActions({
  shipment,
  line,
  returns,
  removes,
  onAction,
}: {
  shipment: OrderShipmentRead;
  line: OrderShipmentLineRead;
  /** Whether what came back of it can be recorded. */
  returns: boolean;
  /** Whether it can be taken off the shipment. */
  removes: boolean;
  onAction: (action: ShipmentAction) => void;
}) {
  const { t } = useTranslation("orders");
  const change = useChange();
  const removeLine = useDeleteShipmentLine();
  return (
    <div className="text-right">
      {returns && (
        <Button
          size="sm"
          variant="outline"
          onClick={() => onAction({ kind: "return", shipment, line })}
        >
          {t("shipments.return")}
        </Button>
      )}
      {removes && (
        <Button
          size="sm"
          variant="ghost"
          onClick={() =>
            void change(removeLine.mutateAsync({ shipmentId: shipment.id, lineId: line.id }))
          }
        >
          {t("hoard:common.remove")}
        </Button>
      )}
    </div>
  );
}
