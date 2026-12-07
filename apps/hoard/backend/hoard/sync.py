"""Store orders in: the nudges a store's webhooks leave, worked by a worker
the app's lifespan runs, each refetching its record from the store; orders
copied in, bundles split into their parts, committing stock from the moment
they are placed and claiming it once paid; the
store's fulfillments recorded as shipments, their lots assumed; cancellations;
the import of the store's recent orders, which a store's sync runs
(``hoard.store_sync``); and the reconcile on Initiative's schedule, for
whatever a webhook missed, run as a job (:data:`RECONCILE_JOB`) so that the
schedule's call is answered at once: it copies in what changed, then puts
back and pushes the store's stock (``hoard.push``). A store that is not
synced is left alone.

A product's nudge, and the reconcile, keep each product's listings and copy
(``hoard.listings``), and take a product the store made since into Hoard; a
product the store no longer has loses its listings and copy.

A store's order is copied in whole each time (:func:`copy_order`): its lines
by the store's line ids, each sold item found through its listing, with how
many each sells now, how many were refunded and how many of those were sent
already; its refunded total, its currency and its customer's number; and its
status from the store's: cancelled, shipped once the store fulfilled every
line, pending until it is paid, and open once it is. Pending or open, it
commits what its lines have left to send, as the store does from the moment
the order is placed, paid or not. A copy
older than the one Hoard holds, by the store's ``updated_at``, is skipped. An
order that first claims its stock, once paid, makes what it sells where
auto-manufacture says so (``hoard.automanufacture``).

Where the store lets Hoard read the parts of an order still to send, each one
it scheduled for a later day, such as a month of a prepaid subscription, is
kept as a delivery of its lines (:class:`~hoard.records.OrderLineDelivery`),
as the store has them at each copy that read them: until its day, a delivery
commits nothing, as in the store. Each part still to send that the store
assigned to a location mapped to another Hoard location than the order's is
kept as a route of its lines (:class:`~hoard.records.OrderLineRoute`): what
they commit is held there, as the store holds it, and the rest at the
order's location. A nudge naming a part, moved to another location or
routed, refetches its order, and its items are pushed at every location.

Some subscription apps make a free order for each delivery of a prepaid
plan, beside the paid order whose line may still hold every delivery. A
line of such an order delivers part of the plan's line (:func:`_deliver`),
standing in for its earliest delivery after its first not stood in for
already, so that each delivery commits once, on the order that will ship
it. A free order the store doesn't mark a subscription's, such as a
replacement, or one of another customer, commits its own beside the plan.

What the store's draft orders reserve is kept from their nudges and the
reconcile (``hoard.reservations``). A draft completed into an order ends its
reservation as the order is copied in, whichever Hoard hears of first.

A store's order is **wholesale** once the store says a company bought it
(its B2B), and Hoard keeps nothing else about the buyer. One is **in
person** when the store says it was rung up at its point of sale, with the
store's id for the location it was rung up at.

A nudge refetches its order from the store. An order the store no longer
returns, one older than the window it keeps, is copied from the webhook's own
body instead, kept on the nudge, when Hoard holds it.

Each fulfillment the store has sent becomes a shipment from the location the
store sent it from, shipped on its date, each line drawing on the lot Hoard
assumes. A fulfillment sent before the store's sync read its orders, or from
a store location mapped nowhere, is history: it is copied as shipped, and
moves no stock. A fulfillment the store cancels is unshipped. What the store
takes back into stock of what it sent comes back as a return, into the Hoard
location its store location is mapped into; what came back through a return
that the store did not put back into stock is a return written off as
damaged; cancelling an order brings nothing back by itself, as in the store.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import event, func, or_, update
from sqlalchemy.orm import ORMExecuteState, Session
from sqlmodel import col, select

from hoard import (
    automanufacture,
    channels,
    listings,
    orders,
    push,
    recipes,
    reservations,
    shipments,
    store_fields,
    units,
)
from hoard.channels import (
    Connector,
    NudgeTopic,
    StoreDraft,
    StoreFulfillment,
    StoreLine,
    StoreOrder,
    StoreProduct,
)
from hoard.records import (
    Adjustment,
    AdjustmentKind,
    Channel,
    Listing,
    Order,
    OrderLine,
    OrderLineDelivery,
    OrderLineRoute,
    OrderStatus,
    Product,
    Recipe,
    ReturnLine,
    Shipment,
    ShipmentLine,
    ShipmentStatus,
    Store,
    StoreLocation,
    StoreNudge,
    Variation,
)
from hoard.shipments import ShipmentRefused
from hoard.stock import main_location
from seneschal_core import jobs, organizations
from seneschal_core.api import Plugin
from seneschal_core.db import WriteSession
from seneschal_core.runners import Runner

logger = logging.getLogger(__name__)

#: How often every organization's nudges are looked at, besides after a webhook.
SWEEP_SECONDS = 60.0
#: :func:`work_forever`, as the metrics report it. A pass waits up to
#: :data:`SWEEP_SECONDS` for work, and an organization's turn works every due
#: nudge, each refetching a record from its store at the pace the store's
#: budget allows, a call taking up to thirty seconds and retried when the store
#: is busy: many minutes, after a burst of webhooks.
RUNNER = Runner("store_nudges", stale_after=15 * SWEEP_SECONDS)
#: The wait before a nudge is tried again, doubling with each attempt, up to
#: :data:`LONGEST_WAIT`.
FIRST_WAIT = timedelta(seconds=30)
LONGEST_WAIT = timedelta(hours=1)
#: The attempts after which a nudge is let go: the reconcile copies its record in.
MOST_ATTEMPTS = 8
#: How long a nudge the worker took waits before another takes it, its worker lost.
TAKEN_FOR = timedelta(minutes=10)
#: How many of a store's products are matched to listings at a time.
PRODUCTS_AT_ONCE = 50
#: The job a store's reconcile runs as, one at a time per store.
RECONCILE_JOB = "store_reconcile"
#: What the codes of each channel's orders start with.
CODE_PREFIXES: dict[Channel, str] = {Channel.SHOPIFY: "SH", Channel.WOOCOMMERCE: "WC"}


def _now() -> datetime:
    return datetime.now(UTC)


async def _code(db: WriteSession, store: Store, found: StoreOrder) -> str:
    """The code of a store's order: its channel's prefix and the store's number
    for it, then its id where another order has that."""
    number = found.number.lstrip("#").strip() or found.id
    code = f"{CODE_PREFIXES[store.channel]}-{number}"
    taken = await db.exec(select(func.count()).select_from(Order).where(Order.code == code))
    return code if not taken.one() else f"{code}-{found.id}"


async def _nowhere(db: WriteSession, store: Store) -> set[str]:
    """The store's locations someone mapped nowhere, by the store's id: Hoard
    keeps none of their stock."""
    found = await db.exec(
        select(StoreLocation.external_id).where(
            StoreLocation.store_id == store.id, col(StoreLocation.location_id).is_(None)
        )
    )
    return set(found.all())


async def _mapped(db: WriteSession, store: Store) -> dict[str, int]:
    """The Hoard location each of the store's mapped locations sells from, by
    the store's id, in the order they were first seen."""
    found = await db.exec(
        select(StoreLocation.external_id, StoreLocation.location_id)
        .where(StoreLocation.store_id == store.id, col(StoreLocation.location_id).is_not(None))
        .order_by(col(StoreLocation.id))
    )
    return {external_id: location_id for external_id, location_id in found.all() if location_id}


async def _location(db: WriteSession, mapped: dict[str, int], found: StoreOrder) -> int:
    """Where a store's order ships from: its first fulfillment's location, the
    store's first mapped one, or the main location."""
    for fulfillment in found.fulfillments:
        if fulfillment.location_id in mapped:
            return mapped[fulfillment.location_id]
    if mapped:
        return next(iter(mapped.values()))
    return (await main_location(db)).id


class _Items:
    """The item each of a store's lines sells, through its listing: a product
    with no listing linked yet is read from the store and matched, once."""

    def __init__(self, db: WriteSession, store: Store, connector: Connector) -> None:
        self.db, self.store, self.connector = db, store, connector
        self.read: set[str] = set()

    async def _linked(self, line: StoreLine) -> int | None:
        found = await self.db.exec(
            select(Listing.item_id).where(
                Listing.store_id == self.store.id,
                Listing.product_id == line.product_id,
                col(Listing.variant_id).is_not_distinct_from(line.variant_id),
            )
        )
        return found.first()

    async def item(self, line: StoreLine) -> int | None:
        if line.product_id is None:
            return None
        item_id = await self._linked(line)
        if item_id is None and line.product_id not in self.read:
            self.read.add(line.product_id)
            product = await self.connector.product(line.product_id)
            if product is not None:
                await listings.adopt(self.db, self.store, [product])
                item_id = await self._linked(line)
        return item_id


def _status(found: StoreOrder) -> OrderStatus:
    if found.cancelled:
        return OrderStatus.CANCELLED
    if found.fulfilled:
        return OrderStatus.SHIPPED
    return OrderStatus.OPEN if found.paid else OrderStatus.PENDING


def _sent(fulfillment: StoreFulfillment) -> bool:
    return fulfillment.id is not None and fulfillment.shipped_at is not None


def _history(store: Store, nowhere: set[str], fulfillment: StoreFulfillment) -> bool:
    """Whether a fulfillment the store sent moved none of Hoard's stock: sent
    before the store's sync read its orders, as every one is while the sync
    runs, or from a store location mapped nowhere."""
    if fulfillment.shipped_at is None:
        return False
    before_sync = store.imported_at is None or fulfillment.shipped_at < store.imported_at
    return before_sync or fulfillment.location_id in nowhere


async def _order_lines(db: WriteSession, order: Order) -> list[OrderLine]:
    found = await db.exec(
        select(OrderLine)
        .where(OrderLine.order_id == order.id)
        .order_by(col(OrderLine.id))
        .execution_options(populate_existing=True)
    )
    return list(found.all())


def _follow(part: OrderLine, line: OrderLine) -> None:
    """Keep a part Hoard split from a bundle's line selling, and refunded, in
    step with the line."""
    part.current_quantity = units.scaled(part.quantity, orders.selling(line) / line.quantity)
    part.refunded_quantity = units.scaled(part.quantity, line.refunded_quantity / line.quantity)
    part.refunded_sent = units.scaled(part.quantity, line.refunded_sent / line.quantity)


def _refunded_sent(sold: StoreLine) -> Decimal:
    """How many of a store's line it refunded once sent: as it says, and no
    fewer than it took back into stock, as only what was sent goes back."""
    return max(sold.refunded_sent, sum(sold.restocked.values(), Decimal(0)))


async def _split(db: WriteSession, line: OrderLine) -> None:
    """Add the parts of ``line``, when it sells a bundle, as its recipe holds
    them, each a line at no price."""
    variation = await db.get(Variation, line.item_id)
    if variation is None or not (await db.get_one(Product, variation.product_id)).bundle:
        return
    recipe = (
        await db.exec(select(Recipe).where(Recipe.product_id == variation.product_id))
    ).first()
    if recipe is None:
        return
    for part in (await recipes.lines_of(db, [recipe.id]))[recipe.id]:
        made = OrderLine(
            organization_id=db.organization_id,
            order_id=line.order_id,
            item_id=part.item_id,
            quantity=units.scaled(line.quantity, units.each(part.quantity, recipe.batch_quantity)),
            price=Decimal(0),
            bundle_line_id=line.id,
        )
        _follow(made, line)
        db.add(made)
    await db.flush()


async def _copy_lines(db: WriteSession, items: _Items, order: Order, found: StoreOrder) -> bool:
    """Keep a line for each of the store's lines whose item is known, selling
    what the store says it sells now. A bundle whose parts the store sends has
    them as its parts; one whose parts it does not send is split as its recipe
    holds them. Answers whether what any line sells, or has left to send,
    changed."""
    held = await _order_lines(db, order)
    before = {line.id: (orders.selling(line), orders.to_send(line)) for line in held}
    by_store = {line.external_line_id: line for line in held if line.external_line_id}
    bundles = {line.bundle_id for line in found.lines if line.bundle_id}
    changed = False
    # A bundle's own line first, so that its parts can name it.
    for sold in sorted(found.lines, key=lambda sold: sold.id not in bundles):
        current = sold.quantity if sold.current_quantity is None else sold.current_quantity
        line = by_store.get(sold.id)
        if line is not None:
            line.price, line.selling_plan = sold.price, sold.selling_plan
            parts = [
                part
                for part in held
                if part.bundle_line_id == line.id and part.external_line_id is None
            ]
            if sold.quantity > 0 and sold.quantity != line.quantity:
                for part in parts:
                    part.quantity = units.scaled(part.quantity, sold.quantity / line.quantity)
                line.quantity = sold.quantity
            line.current_quantity, line.refunded_quantity = current, sold.refunded_quantity
            line.refunded_sent = _refunded_sent(sold)
            for part in parts:
                _follow(part, line)
            continue
        item_id = await items.item(sold)
        if item_id is None or sold.quantity <= 0:
            continue
        bundle = by_store.get(sold.bundle_id) if sold.bundle_id else None
        line = OrderLine(
            organization_id=db.organization_id,
            order_id=order.id,
            item_id=item_id,
            quantity=sold.quantity,
            current_quantity=current,
            refunded_quantity=sold.refunded_quantity,
            refunded_sent=_refunded_sent(sold),
            price=sold.price,
            external_line_id=sold.id,
            bundle_line_id=None if bundle is None else bundle.id,
            selling_plan=sold.selling_plan,
        )
        db.add(line)
        await db.flush()
        by_store[sold.id] = line
        changed = True
        if sold.id not in bundles:
            await _split(db, line)
    await db.flush()
    return changed or any(
        (orders.selling(line), orders.to_send(line)) != before[line.id] for line in held
    )


async def _schedule(db: WriteSession, order: Order, found: StoreOrder) -> bool:
    """Keep the deliveries the store scheduled of the order's lines as it has
    them now: each part of the order still to send that the store gave a
    day, with so many of each line, and a bundle's parts each their share,
    as a fulfillment sends them. One the store no longer has goes; one it
    still has keeps the run that made it. A copy that did not read them, such
    as the history import's or a webhook's body, leaves them as they are.
    Answers whether any changed."""
    if not found.schedule_read:
        return False
    held = await _order_lines(db, order)
    by_store = {line.external_line_id: line for line in held if line.external_line_id}
    wanted: dict[tuple[int, str], tuple[date, Decimal]] = {}
    for part in found.fulfillments:
        if part.id is None or part.due_on is None or part.shipped_at is not None:
            continue
        for line_id, quantity in part.lines.items():
            line = by_store.get(line_id)
            if line is None or quantity <= 0:
                continue
            parts = [each for each in held if each.bundle_line_id == line.id]
            shares = [
                (each, units.scaled(each.quantity, quantity / line.quantity)) for each in parts
            ]
            for each, how_many in [(line, quantity), *shares]:
                if how_many <= 0:
                    continue
                key = (each.id, part.id)
                before = wanted[key][1] if key in wanted else Decimal(0)
                wanted[key] = (part.due_on, before + how_many)
    kept = await db.exec(
        select(OrderLineDelivery).where(
            col(OrderLineDelivery.order_line_id).in_([line.id for line in held])
        )
    )
    changed = False
    for delivery in kept.all():
        now = wanted.pop((delivery.order_line_id, delivery.external_id), None)
        if now is None:
            await db.delete(delivery)
            changed = True
        elif (delivery.due_on, delivery.quantity) != now:
            delivery.due_on, delivery.quantity = now
            changed = True
    for (line_id, external_id), (due_on, quantity) in wanted.items():
        db.add(
            OrderLineDelivery(
                organization_id=db.organization_id,
                order_line_id=line_id,
                external_id=external_id,
                due_on=due_on,
                quantity=quantity,
            )
        )
        changed = True
    await db.flush()
    return changed


async def _deliver(db: WriteSession, store: Store, order: Order) -> bool:
    """Keep which lines of the store's orders for ``order``'s customer deliver
    part of a prepaid plan paid for on an earlier order, as the store has
    them now, so that each delivery commits once.

    A plan's line is a line on a selling plan, or a part of one, of a paid
    order that is not cancelled and not itself a delivery, whose deliveries
    the store scheduled for later days: when they are first read, it keeps
    how much its own order sends before them (``first_delivery``). A
    delivery's line is a line of an order that looks like one delivery of a
    plan (``prepaid_delivery``), not cancelled, that has no deliveries of its
    own scheduled. Each delivery's line, oldest first, delivers part of the
    oldest plan's line of the same customer selling the same item, ordered
    on or before it, that has room for all it sends: what the plan's line
    sends in all, less its first delivery or what it shipped itself,
    whichever is more, and what the lines delivering it before send. One no
    plan has room for delivers nothing, and commits its own, as does each
    line of an order naming no customer, or another one than its plan's.
    Worked out whole at each copy of any of the customer's orders, so that an
    order cancelled, refunded, copied out of turn or given to another
    customer changes it. Answers whether any line's changed."""
    own = await _order_lines(db, order)
    if not order.prepaid_delivery and not any(
        line.selling_plan or line.delivers_line_id for line in own
    ):
        return False
    customer = order.store_customer
    # Its own lines, and those delivering them, whoever their customer now.
    picked = [
        col(OrderLine.order_id) == order.id,
        col(OrderLine.delivers_line_id).in_([line.id for line in own]),
    ]
    if customer is not None:
        picked.append(
            (col(Order.store_customer) == customer)
            & (
                col(Order.prepaid_delivery)
                | col(OrderLine.selling_plan).is_not(None)
                | col(OrderLine.bundle_line_id).is_not(None)
                | col(OrderLine.delivers_line_id).is_not(None)
            )
        )
    found = await db.exec(
        select(OrderLine, Order)
        .join(Order, col(Order.id) == OrderLine.order_id)
        .where(Order.store_id == store.id, or_(*picked))
        .order_by(col(Order.ordered_on), col(Order.id), col(OrderLine.id))
    )
    rows = list(found.all())
    by_id = {line.id: line for line, _ in rows}
    bundles = {line.bundle_line_id for line, _ in rows if line.bundle_line_id is not None}
    scheduled: dict[int, Decimal] = dict(
        (
            await db.exec(
                select(OrderLineDelivery.order_line_id, func.sum(OrderLineDelivery.quantity))
                .where(col(OrderLineDelivery.order_line_id).in_(list(by_id)))
                .group_by(col(OrderLineDelivery.order_line_id))
            )
        ).all()
    )

    def ours(placed: Order) -> bool:
        return customer is not None and placed.store_customer == customer

    def on_plan(line: OrderLine) -> bool:
        bundle = by_id.get(line.bundle_line_id) if line.bundle_line_id is not None else None
        return bool(line.selling_plan or (bundle is not None and bundle.selling_plan))

    room: dict[int, Decimal] = {}
    plans: list[tuple[OrderLine, Order]] = []
    shipped: dict[int, dict[int, Decimal]] = {}
    for line, placed in rows:
        if line.id in bundles or placed.prepaid_delivery or not on_plan(line):
            continue
        if line.first_delivery is None:
            if line.id not in scheduled:
                continue
            line.first_delivery = max(orders.to_send(line) - scheduled[line.id], Decimal(0))
        if not ours(placed) or not placed.paid or placed.status is OrderStatus.CANCELLED:
            continue
        if placed.id not in shipped:
            shipped[placed.id] = await orders.held(db, placed.id, shipped_only=True)
        own_part = max(line.first_delivery, shipped[placed.id][line.id])
        room[line.id] = orders.to_send(line) - own_part
        plans.append((line, placed))
    changed = False
    for line, placed in rows:
        wanted: int | None = None
        sends = orders.to_send(line)
        if (
            ours(placed)
            and placed.prepaid_delivery
            and placed.status is not OrderStatus.CANCELLED
            and line.id not in bundles
            and line.id not in scheduled
            and line.claimed_quantity is None
            and sends > 0
        ):
            for plan, plan_order in plans:
                if (
                    plan.item_id == line.item_id
                    and plan_order.id != placed.id
                    and plan_order.ordered_on <= placed.ordered_on
                    and room[plan.id] >= sends
                ):
                    room[plan.id] -= sends
                    wanted = plan.id
                    break
        if line.delivers_line_id != wanted:
            line.delivers_line_id = wanted
            changed = True
    await db.flush()
    return changed


async def _route(db: WriteSession, order: Order, mapped: dict[str, int], found: StoreOrder) -> bool:
    """Keep where the store will send the order's lines from as it has it
    now: each part still to send that it assigned to a store location mapped
    to another Hoard location than the order's, with so many of each line,
    and a bundle's parts Hoard split each their share, as a fulfillment sends
    them. A part assigned to a location mapped nowhere stays at the order's
    location. A copy that did not read the parts, such as the history
    import's or a webhook's body, leaves them as they are. Answers whether
    any changed."""
    if not found.schedule_read:
        return False
    held = await _order_lines(db, order)
    by_store = {line.external_line_id: line for line in held if line.external_line_id}
    wanted: dict[tuple[int, str], tuple[int, date | None, Decimal]] = {}
    for part in found.fulfillments:
        if part.id is None or part.shipped_at is not None or part.cancelled:
            continue
        where = mapped.get(part.location_id or "")
        if where is None or where == order.location_id:
            continue
        for line_id, quantity in part.lines.items():
            line = by_store.get(line_id)
            if line is None or quantity <= 0:
                continue
            split = [
                each
                for each in held
                if each.bundle_line_id == line.id and each.external_line_id is None
            ]
            shares = [
                (each, units.scaled(each.quantity, quantity / line.quantity)) for each in split
            ]
            for each, how_many in shares or [(line, quantity)]:
                if how_many <= 0:
                    continue
                key = (each.id, part.id)
                before = wanted[key][2] if key in wanted else Decimal(0)
                wanted[key] = (where, part.due_on, before + how_many)
    kept = await db.exec(
        select(OrderLineRoute).where(
            col(OrderLineRoute.order_line_id).in_([line.id for line in held])
        )
    )
    changed = False
    for route in kept.all():
        now = wanted.pop((route.order_line_id, route.external_id), None)
        if now is None:
            await db.delete(route)
            changed = True
        elif (route.location_id, route.due_on, route.quantity) != now:
            route.location_id, route.due_on, route.quantity = now
            changed = True
    for (line_id, external_id), (location_id, due_on, quantity) in wanted.items():
        db.add(
            OrderLineRoute(
                organization_id=db.organization_id,
                order_line_id=line_id,
                external_id=external_id,
                location_id=location_id,
                due_on=due_on,
                quantity=quantity,
            )
        )
        changed = True
    await db.flush()
    return changed


async def _ship(
    db: WriteSession,
    store: Store,
    order: Order,
    mapped: dict[str, int],
    nowhere: set[str],
    fulfillment: StoreFulfillment,
) -> None:
    """Keep the shipment recording one of the store's fulfillments: made and
    shipped once the store sent it, its tracking kept, and unshipped once the
    store cancels it, unless something has come back of it. One from a store
    location mapped nowhere is copied, moving no stock."""
    shipment = (
        await db.exec(
            select(Shipment).where(
                Shipment.order_id == order.id, Shipment.external_id == fulfillment.id
            )
        )
    ).first()
    if shipment is not None:
        shipment.tracking = fulfillment.tracking_number or shipment.tracking
        if fulfillment.cancelled and shipment.status is not ShipmentStatus.CANCELLED:
            if shipment.status is ShipmentStatus.SHIPPED:
                try:
                    await shipments.unpost(db, shipment)
                except ShipmentRefused:
                    return
            shipment.status = ShipmentStatus.CANCELLED
        await db.flush()
        return
    if fulfillment.cancelled or fulfillment.id is None or fulfillment.shipped_at is None:
        return
    held = await _order_lines(db, order)
    by_store = {line.external_line_id: line for line in held if line.external_line_id}
    shipment = Shipment(
        organization_id=db.organization_id,
        order_id=order.id,
        location_id=mapped.get(fulfillment.location_id or "", order.location_id),
        external_id=fulfillment.id,
        tracking=fulfillment.tracking_number,
    )
    db.add(shipment)
    await db.flush()
    sent: list[ShipmentLine] = []
    for line_id, quantity in fulfillment.lines.items():
        line = by_store.get(line_id)
        if line is None or quantity <= 0:
            continue
        parts = [part for part in held if part.bundle_line_id == line.id]
        each = [(part, units.scaled(part.quantity, quantity / line.quantity)) for part in parts]
        for sold, how_many in each or [(line, quantity)]:
            sent.append(
                ShipmentLine(
                    organization_id=db.organization_id,
                    shipment_id=shipment.id,
                    order_line_id=sold.id,
                    item_id=sold.item_id,
                    quantity=how_many,
                )
            )
    if not sent:
        await db.delete(shipment)
        await db.flush()
        return
    db.add_all(sent)
    await db.flush()
    shipped_on = fulfillment.shipped_at.date()
    if _history(store, nowhere, fulfillment):
        shipment.status, shipment.shipped_on = ShipmentStatus.SHIPPED, shipped_on
        await db.flush()
    else:
        await shipments.post(db, shipment, shipped_on)


async def _bring_back(
    db: WriteSession,
    line: OrderLine,
    wanted: dict[int, Decimal],
    damaged: Decimal,
    dated_on: date,
) -> None:
    """Record as returned what the store took back of ``line``: ``wanted``
    into stock at each Hoard location, so far as Hoard has not recorded it
    there, and ``damaged`` written off where it was sent from, kept for lot
    tracing, so far as Hoard has not written that off. Any return of the
    line counts against the whole, one recorded by hand too. What shipments
    copied as history sent moved nothing, so nothing of it comes back."""
    moved = await db.exec(
        select(ShipmentLine)
        .join(Shipment, col(Shipment.id) == ShipmentLine.shipment_id)
        .join(Adjustment, col(Adjustment.shipment_line_id) == ShipmentLine.id)
        .where(
            ShipmentLine.order_line_id == line.id,
            Shipment.status == ShipmentStatus.SHIPPED,
            Adjustment.kind == AdjustmentKind.SHIPMENT,
        )
        .order_by(col(ShipmentLine.id))
    )
    sent = list(moved.all())
    if not sent:
        return
    back = await shipments.returned(db, [shipment_line.id for shipment_line in sent])
    at = await db.exec(
        select(Adjustment.location_id, ReturnLine.damaged, func.sum(Adjustment.change))
        .join(ReturnLine, col(ReturnLine.id) == Adjustment.return_line_id)
        .where(
            col(ReturnLine.shipment_line_id).in_([shipment_line.id for shipment_line in sent]),
            Adjustment.kind == AdjustmentKind.RETURN,
        )
        .group_by(col(Adjustment.location_id), col(ReturnLine.damaged))
    )
    there: defaultdict[int, Decimal] = defaultdict(Decimal)
    written_off = Decimal(0)
    for where, was_damaged, quantity in at.all():
        if was_damaged:
            written_off += Decimal(quantity)
        else:
            there[where] += Decimal(quantity)
    missing = sum(wanted.values(), Decimal(0)) + damaged - sum(back.values(), Decimal(0))
    takes: list[tuple[int | None, Decimal, bool]] = [
        (location_id, quantity - there[location_id], False)
        for location_id, quantity in sorted(wanted.items())
    ]
    takes.append((None, damaged - written_off, True))
    for location_id, quantity, off in takes:
        take = min(quantity, missing)
        if take <= 0:
            continue
        missing -= take
        for shipment_line in sent:
            room = min(take, shipment_line.quantity - back[shipment_line.id])
            if room <= 0:
                continue
            await shipments.record_return(
                db, shipment_line, room, dated_on, damaged=off, location_id=location_id
            )
            back[shipment_line.id] += room
            take -= room
            if take <= 0:
                break


async def _restock(
    db: WriteSession, order: Order, mapped: dict[str, int], found: StoreOrder
) -> None:
    """Bring back what the store took back of each line it sent: what it put
    back into stock, through a refund or a return, at the Hoard location each
    store location is mapped into, and what came back through a return
    unsellable, written off as damaged; a bundle's parts in step with it. A
    store location mapped nowhere takes nothing back into stock."""
    restocked = [
        sold
        for sold in found.lines
        if sold.restocked or sold.returned_restocked or sold.returned_not_restocked > 0
    ]
    if not restocked:
        return
    held = await _order_lines(db, order)
    by_store = {line.external_line_id: line for line in held if line.external_line_id}
    dated_on = (found.updated_at or _now()).date()
    for sold in restocked:
        line = by_store.get(sold.id)
        if line is None or line.quantity <= 0:
            continue
        wanted: dict[int, Decimal] = defaultdict(Decimal)
        # A unit a return put back is never also a refund's restock.
        for source in (sold.restocked, sold.returned_restocked):
            for store_location, quantity in source.items():
                if store_location in mapped:
                    wanted[mapped[store_location]] += quantity
        parts = [part for part in held if part.bundle_line_id == line.id]
        for each, share in [(part, part.quantity / line.quantity) for part in parts] or [
            (line, Decimal(1))
        ]:
            scaled = {where: units.scaled(quantity, share) for where, quantity in wanted.items()}
            damaged = units.scaled(sold.returned_not_restocked, share)
            await _bring_back(db, each, scaled, damaged, dated_on)


async def _end_drafts(db: WriteSession, items: _Items, found: StoreOrder) -> None:
    """End what the draft order the store made ``found`` from reserved, so
    that from now on the order alone holds its stock."""
    if not found.from_draft:
        return
    held = await reservations.drafts(db, items.store)
    if not held:
        return
    for draft_id, order_id in (await items.connector.completed_drafts(held)).items():
        if order_id == found.id:
            await reservations.end(db, items.store, draft_id)


async def _keep_draft(
    db: WriteSession, items: _Items, draft_id: str, found: StoreDraft | None
) -> None:
    """Keep what one of the store's draft orders reserves as the store has it
    now, ``found``. A draft completed into an order Hoard doesn't hold yet has
    the order copied in with it, so that its stock stays held, and once."""
    changed = await reservations.keep(db, items.store, draft_id, found, items.item)
    if (
        not changed
        or found is None
        or found.open
        or found.order_id is None
        or await _held(db, items.store, found.order_id)
    ):
        return
    made = await items.connector.order(found.order_id)
    if made is not None and made.id == found.order_id:
        await _copy(db, items, made)


async def copy_order(
    db: WriteSession, store: Store, connector: Connector, found: StoreOrder
) -> Order:
    """Copy in one of the store's orders as the store has it now, as its own
    order, from the location it ships from."""
    return await _copy(db, _Items(db, store, connector), found)


async def _copy(db: WriteSession, items: _Items, found: StoreOrder) -> Order:
    store = items.store
    order = (
        await db.exec(
            select(Order)
            .where(Order.store_id == store.id, Order.external_id == found.id)
            .with_for_update()
        )
    ).first()
    if (
        order is not None
        and order.store_updated_at is not None
        and found.updated_at is not None
        and found.updated_at < order.store_updated_at
    ):
        # An older copy than the one held: what it says has since changed.
        return order
    # One read before the copy that last kept the parts still to send would
    # put back a part the store has since moved or rescheduled.
    parts_fresh = (
        order is None
        or order.parts_read_at is None
        or found.parts_read_at is None
        or found.parts_read_at >= order.parts_read_at
    )
    mapped = await _mapped(db, store)
    before = None if order is None else order.status
    if order is None:
        order = Order(
            organization_id=db.organization_id,
            code=await _code(db, store, found),
            store_id=store.id,
            external_id=found.id,
            location_id=await _location(db, mapped, found),
            ordered_on=found.ordered_at.date(),
            status=OrderStatus.PENDING,
        )
        db.add(order)
    order.external_number = found.number
    order.paid = found.paid
    order.shipping, order.tax, order.discount = found.shipping, found.tax, found.discount
    order.refunded, order.store_customer = found.refunded, found.customer
    currency = (found.currency or "").upper()
    order.currency = (
        currency if len(currency) == 3 and currency.isascii() and currency.isalpha() else None
    )
    order.store_updated_at = found.updated_at or order.store_updated_at
    order.wholesale = order.wholesale or found.company
    order.in_person, order.retail_location = found.in_person, found.retail_location
    order.prepaid_delivery = found.prepaid_delivery
    await db.flush()
    lines_changed = await _copy_lines(db, items, order, found)
    if parts_fresh:
        lines_changed |= await _schedule(db, order, found)
        lines_changed |= await _route(db, order, mapped, found)
        if found.schedule_read:
            order.parts_read_at = found.parts_read_at or order.parts_read_at
    if before is None:
        await _end_drafts(db, items, found)

    status = _status(found)
    nowhere = await _nowhere(db, store)
    live = any(_sent(sent) and not _history(store, nowhere, sent) for sent in found.fulfillments)
    # It commits its stock from the moment it is placed, but claims it, and
    # so makes what it sells, only once it is paid.
    claims = before in (None, OrderStatus.PENDING) and (
        status is OrderStatus.OPEN or (status is OrderStatus.SHIPPED and live)
    )
    order.status = status
    await db.flush()
    # Before it claims its stock, so that a delivery's is made once.
    lines_changed |= await _deliver(db, store, order)
    if claims:
        await automanufacture.on_claimed(db, order)
    for fulfillment in found.fulfillments:
        if fulfillment.id is not None:
            await _ship(db, store, order, mapped, nowhere, fulfillment)
    await _restock(db, order, mapped, found)
    if status is OrderStatus.CANCELLED and before is not OrderStatus.CANCELLED:
        await db.execute(
            update(Shipment)
            .where(
                col(Shipment.order_id) == order.id,
                col(Shipment.status) == ShipmentStatus.PENDING,
            )
            .values(status=ShipmentStatus.CANCELLED)
        )
    if status is not before or lines_changed:
        # What the order commits changed, for its items' listings.
        for item_id in sorted({line.item_id for line in await _order_lines(db, order)}):
            await listings.note_changed(db, item_id)
    await db.flush()
    return order


async def _held(db: WriteSession, store: Store, external_id: str) -> bool:
    found = await db.exec(
        select(func.count())
        .select_from(Order)
        .where(Order.store_id == store.id, Order.external_id == external_id)
    )
    return bool(found.one())


async def _refetch(db: WriteSession, store: Store, connector: Connector, nudge: StoreNudge) -> None:
    """Read again from the store the record a nudge names, and keep what it
    says. An order the store no longer returns is kept as the webhook's body
    describes it, when Hoard holds it."""
    if nudge.topic == NudgeTopic.ORDER:
        found = await connector.order(nudge.external_id)
        if found is None and nudge.body is not None and await _held(db, store, nudge.external_id):
            found = connector.webhook_order(nudge.body)
        if found is not None and found.id == nudge.external_id:
            await copy_order(db, store, connector, found)
    elif nudge.topic == NudgeTopic.PRODUCT:
        product = await connector.product(nudge.external_id)
        if product is None:
            await listings.forget(db, store, nudge.external_id)
        else:
            await listings.adopt(db, store, [product])
            await store_fields.refresh(db, store, connector, [nudge.external_id])
    elif nudge.topic == NudgeTopic.INVENTORY:
        # The store changed its own count: each listing is pushed Hoard's again.
        linked = await db.exec(
            select(Listing.item_id)
            .where(
                Listing.store_id == store.id,
                Listing.inventory_item_id == nudge.external_id,
                col(Listing.item_id).is_not(None),
            )
            .distinct()
        )
        for item_id in linked.all():
            if item_id is not None:
                await listings.note_changed(db, item_id)
    elif nudge.topic == NudgeTopic.ORDER_PART:
        order_id = await connector.order_of(nudge.external_id)
        routed = None if order_id is None else await connector.order(order_id)
        if routed is not None and routed.id == order_id:
            await copy_order(db, store, connector, routed)
    elif nudge.topic == NudgeTopic.DRAFT:
        draft = await connector.draft_order(nudge.external_id)
        await _keep_draft(db, _Items(db, store, connector), nudge.external_id, draft)


def _wait(attempts: int) -> timedelta:
    return min(FIRST_WAIT * 2 ** min(attempts, 20), LONGEST_WAIT)


class _Connectors:
    """The connector of each of an organization's stores, built once per pass."""

    def __init__(self, plugin: Plugin, community_ref: str) -> None:
        self.plugin, self.community_ref = plugin, community_ref
        self.built: dict[Channel, Connector | None] = {}

    async def get(self, channel: Channel) -> Connector | None:
        if channel not in self.built:
            self.built[channel] = await channels.connect(self.plugin, self.community_ref, channel)
        return self.built[channel]


async def _take(plugin: Plugin, organization_id: int) -> int | None:
    """Take the organization's next due nudge, so that a webhook arriving
    while it is worked leaves a new one rather than waiting; answers its id."""
    async with plugin.database.write_session(organization_id, actor=None) as db:
        nudge = (
            await db.exec(
                select(StoreNudge)
                .where(col(StoreNudge.done_at).is_(None), StoreNudge.next_attempt_at <= _now())
                .order_by(col(StoreNudge.next_attempt_at), col(StoreNudge.id))
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).first()
        if nudge is None:
            return None
        nudge_id = nudge.id
        nudge.taken_at, nudge.next_attempt_at = _now(), _now() + TAKEN_FOR
        await db.commit()
        return nudge_id


async def _work_next(plugin: Plugin, organization_id: int, connectors: _Connectors) -> bool:
    """Work the organization's next due nudge; answers whether there was one.
    A store that is not synced has its nudges let go."""
    nudge_id = await _take(plugin, organization_id)
    if nudge_id is None:
        return False
    async with plugin.database.write_session(organization_id, actor=None) as db:
        nudge = await db.get_one(StoreNudge, nudge_id)
        try:
            store = await db.get(Store, nudge.store_id)
            connector = None
            if store is not None and store.connected and store.imported_at is not None:
                connector = await connectors.get(store.channel)
            if store is not None and connector is not None:
                await _refetch(db, store, connector, nudge)
            nudge.done_at = _now()
            await db.commit()
            return True
        except Exception:
            logger.warning("could not work store nudge %s", nudge_id, exc_info=True)
            await db.rollback()
        nudge = await db.get_one(StoreNudge, nudge_id, populate_existing=True)
        nudge.next_attempt_at = _now() + _wait(nudge.attempts)
        nudge.attempts += 1
        if nudge.attempts >= MOST_ATTEMPTS:
            nudge.done_at = _now()
        await db.commit()
        return True


async def work(plugin: Plugin, organization_id: int) -> None:
    """Work the organization's due nudges, oldest first. A community that may
    not change is left alone."""
    async with plugin.database.session() as db:
        organization = await organizations.get(db, organization_id)
    if organization is None or not organization.available or organization.read_only:
        return
    connectors = _Connectors(plugin, organization.community_ref)
    while await _work_next(plugin, organization_id, connectors):
        pass


class _Waker:
    """The organizations whose commits left nudges, and the signal that one did."""

    def __init__(self) -> None:
        self.due: set[int] = set()
        self.woken = asyncio.Event()


#: The running :func:`work_forever`'s waker, if one runs.
_waker: _Waker | None = None
#: Where a session notes the organization it left nudges for.
_NUDGED = "hoard.store_nudges"


@event.listens_for(WriteSession.sync_session_class, "do_orm_execute")
def _note_nudges(state: ORMExecuteState) -> None:
    table = getattr(state.statement, "table", None)
    if state.is_insert and getattr(table, "name", None) == StoreNudge.__tablename__:
        # The organization the write session was opened for.
        state.session.info[_NUDGED] = state.session.info.get("organization_id")


@event.listens_for(WriteSession.sync_session_class, "after_commit")
def _wake(session: Session) -> None:
    organization_id = session.info.pop(_NUDGED, None)
    if organization_id is not None and _waker is not None:
        _waker.due.add(organization_id)
        _waker.woken.set()


@event.listens_for(WriteSession.sync_session_class, "after_soft_rollback")
def _forget(session: Session, _transaction: Any) -> None:
    session.info.pop(_NUDGED, None)


async def _organizations(plugin: Plugin) -> set[int]:
    async with plugin.database.session() as db:
        found = await db.exec(select(organizations.Organization.id))
        return set(found.all())


async def work_forever(plugin: Plugin, *, sweep_seconds: float = SWEEP_SECONDS) -> None:
    """Work every organization's waiting nudges, again and again, until
    cancelled: an organization's as soon as a webhook leaves one there, and
    every organization's each ``sweep_seconds``."""
    global _waker
    waker = _waker = _Waker()
    swept: float | None = None
    try:
        while True:
            RUNNER.tick()
            waker.woken.clear()
            due, waker.due = waker.due, set()
            if swept is None or time.monotonic() - swept >= sweep_seconds:
                swept = time.monotonic()
                try:
                    due |= await _organizations(plugin)
                except Exception:
                    logger.exception("could not list the organizations to work nudges for")
            for organization_id in sorted(due):
                RUNNER.tick()
                try:
                    await work(plugin, organization_id)
                except Exception:
                    logger.exception("could not work organization %s's nudges", organization_id)
            with suppress(TimeoutError):
                async with asyncio.timeout(sweep_seconds):
                    await waker.woken.wait()
    finally:
        if _waker is waker:
            _waker = None


#: Told how many orders were copied in, out of how many.
Progress = Callable[[int, int], Awaitable[None]]


async def _copy_all(
    db: WriteSession,
    store: Store,
    connector: Connector,
    found: list[StoreOrder],
    progress: Progress | None = None,
) -> tuple[Store, bool]:
    """Copy in each order of ``found``, each committed on its own, telling
    ``progress`` every :data:`PRODUCTS_AT_ONCE`. One that fails is left for
    the next reconcile. Answers the store, as read again after a failure, and
    whether every order was copied."""
    items = _Items(db, store, connector)
    copied = True
    for done, order in enumerate(found, 1):
        try:
            await _copy(db, items, order)
            await db.commit()
        except Exception:
            logger.warning("could not copy in store order %s", order.id, exc_info=True)
            await db.rollback()
            copied = False
            items.store = await db.get_one(Store, store.id, populate_existing=True)
        if progress is not None and (done % PRODUCTS_AT_ONCE == 0 or done == len(found)):
            await progress(done, len(found))
    return items.store, copied


async def _adopt(
    db: WriteSession, store: Store, connector: Connector, products: list[StoreProduct]
) -> None:
    """Take the store's changed ``products`` in, with their mapped fields."""
    await listings.adopt(db, store, products)
    await store_fields.refresh(
        db, store, connector, [product.id for product in products if product.id is not None]
    )


async def _keep_drafts(
    db: WriteSession, store: Store, connector: Connector, since: datetime | None
) -> tuple[Store, bool]:
    """Keep what each of the store's draft orders changed since ``since``
    reserves, or each one still open for None, each committed on its own;
    then end the reservations whose moment has passed. One that fails is left
    for the next reconcile. Answers the store, as read again after a failure,
    and whether every draft was kept."""
    found = [draft async for draft in connector.draft_orders(since)]
    items = _Items(db, store, connector)
    kept = True
    for draft in found:
        try:
            await _keep_draft(db, items, draft.id, draft)
            await db.commit()
        except Exception:
            logger.warning("could not keep store draft order %s", draft.id, exc_info=True)
            await db.rollback()
            kept = False
            items.store = await db.get_one(Store, store.id, populate_existing=True)
    await reservations.end_lapsed(db, items.store)
    await db.commit()
    return items.store, kept


async def reconcile(
    plugin: Plugin, organization_id: int, store: Store, connector: Connector
) -> None:
    """Copy in the store's orders and products changed since the store's own
    stamps, less :data:`hoard.push.OVERLAP`, so that one changed while the
    last reconcile read is read again, and keep what its draft orders changed
    since then reserve. A store whose orders were never stamped as read has
    every order it lets Hoard read copied in again, and every open draft."""
    started = _now()
    async with plugin.database.write_session(organization_id, actor=None) as db:
        kept = await db.get_one(Store, store.id, populate_existing=True)
        products_since = None if kept.products_since is None else kept.products_since - push.OVERLAP
        orders_since = None if kept.orders_since is None else kept.orders_since - push.OVERLAP
        batch = []
        async for product in connector.products(products_since):
            batch.append(product)
            if len(batch) >= PRODUCTS_AT_ONCE:
                await _adopt(db, kept, connector, batch)
                await db.commit()
                batch = []
        if batch:
            await _adopt(db, kept, connector, batch)
        kept.products_since = started
        await db.commit()
        changed = [order async for order in connector.orders(orders_since)]
        kept, copied = await _copy_all(db, kept, connector, changed)
        kept, drafts_kept = await _keep_drafts(db, kept, connector, orders_since)
        if copied and drafts_kept:
            kept.orders_since = started
        await db.commit()


async def queue_reconcile(db: WriteSession, store: Store) -> None:
    """Queue the store's reconcile; one already waiting or running is enough."""
    await jobs.enqueue(
        db, RECONCILE_JOB, {"store_id": store.id}, started_by=None, unique_key=str(store.id)
    )


async def run_reconcile(context: jobs.JobContext) -> None:
    """The reconcile job: copy in what changed (:func:`reconcile`), then put
    back and push the store's stock (``hoard.push``). A store no longer
    synced, a connection holding no values, or a community that may not
    change is left alone."""
    plugin, organization_id = context.plugin, context.organization_id
    async with plugin.database.session() as db:
        organization = await organizations.get(db, organization_id)
    if organization is None or organization.read_only:
        return
    async with plugin.database.organization_session(organization_id) as db:
        store = await db.get(Store, int(context.args["store_id"]))
    if store is None or not store.connected or store.imported_at is None:
        return
    connector = await channels.connect(plugin, organization.community_ref, store.channel)
    if connector is None:
        return
    await reconcile(plugin, organization_id, store, connector)
    await push.reconcile(plugin, organization_id, store, connector)


async def import_history(
    plugin: Plugin,
    organization_id: int,
    store: Store,
    connector: Connector,
    progress: Progress | None = None,
) -> None:
    """Copy in the orders of the window the store keeps, moving no stock but
    for what was sent once the store was synced, telling ``progress`` how
    many are copied, then keep what each open draft order reserves, so that
    the sync's stock counts it. The reconcile reads on from when this
    began."""
    started = _now()
    found = [order async for order in connector.import_history()]
    async with plugin.database.write_session(organization_id, actor=None) as db:
        kept = await db.get_one(Store, store.id, populate_existing=True)
        kept, _ = await _copy_all(db, kept, connector, found, progress)
        kept, _ = await _keep_drafts(db, kept, connector, None)
        kept.orders_since = kept.orders_since or started
        await db.commit()
