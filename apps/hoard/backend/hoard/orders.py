"""Orders: goods sold, by hand to a customer among the community's contacts or
copied in from a store, and shipped in one or more shipments
(``hoard.shipments``).

An open order **commits** what its lines have left to send, at its location,
and so does a store's order still pending payment, since the store sets its
stock aside from the moment it is placed: a shipped or cancelled one commits
nothing, and a bundle's own line commits nothing, since its parts are lines
of their own. What a line has left to send (:func:`to_send`) is what it
sells now less what has shipped of it. A store's line sells what the store
says it does now (``current_quantity``), so a unit refunded before it
shipped commits nothing more. A unit refunded after it shipped stays
shipped, so it is counted back (``refunded_sent``): no longer sold, but
sent, it leaves what is left to send as it was. What comes back of a
shipment, by hand or restocked by the store, changes nothing of it. Of a
store's line sent in deliveries over time, such as a prepaid subscription's,
each delivery the store scheduled for a later day commits nothing until that
day (:class:`~hoard.records.OrderLineDelivery`), worked out from the day it
is read so that nothing goes stale; and what an order of its own delivers of
such a line, as a subscription app's free order for one delivery does,
stands in for its earliest delivery after its first, which the line no
longer commits (``delivers_line_id``). Where the store will send part of a
store's line from another location than its order's, what the line commits
is held there (:class:`~hoard.records.OrderLineRoute`), the rest at the
order's location (:func:`commitments`), which every reader of what is
committed reads. What is **available** is what is on hand less what is
committed and what is on hold (``hoard.holds``), which is what Hoard tells
each store it may sell; both are read from ``hoard.summary``. Where less is
available than nothing, the orders committing it are **short**: each of
their lines, by as much as the item lacks where it is held, up to what the
line has left to ship that is due.

An order is made by hand, with its lines, or copied in from a store
(``hoard.sync``). Once that store is synced, the store manages its orders
(:func:`store_owned`): Hoard changes nothing of one but the lots its
shipments draw and what comes back of them. A bundle sold by hand is
split into its parts, as its recipe holds them, each a line of its own at no
price. A hand order's line starts at its variation's own price; a store's
order keeps the store's prices. An order is **shipped** once its shipments
have shipped every line, and open again once one is unshipped; cancelling it
cancels the shipments still pending, and it commits nothing until it is
reopened. Whatever changes what an order commits notes it for the items'
listings (``hoard.listings``).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, ScalarSelect, Subquery, case, func, or_, union_all, update
from sqlalchemy import select as sa_select
from sqlalchemy.orm import aliased
from sqlmodel import col, exists, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import recipes, units
from hoard.records import (
    Hold,
    Order,
    OrderLine,
    OrderLineDelivery,
    OrderLineRoute,
    OrderStatus,
    Product,
    Recipe,
    RecipeLine,
    Shipment,
    ShipmentLine,
    ShipmentStatus,
    Store,
    Variation,
)
from seneschal_core.db import WriteSession


class OrderError(StrEnum):
    """Why a change to an order was refused: codes pages translate."""

    #: What was sold is not a product's variation.
    ORDER_ITEM_NOT_SOLD = "ORDER_ITEM_NOT_SOLD"
    #: The order is cancelled: it changes once it is reopened.
    ORDER_CANCELLED = "ORDER_CANCELLED"
    #: The order is not cancelled, so there is nothing to reopen.
    ORDER_NOT_CANCELLED = "ORDER_NOT_CANCELLED"
    #: A synced store's order: it changes in the store.
    MANAGED_BY_STORE = "MANAGED_BY_STORE"
    #: A bundle's part: it changes with its bundle's line.
    ORDER_LINE_PART = "ORDER_LINE_PART"
    #: A shipment holds the line, or more of it than asked for.
    ORDER_LINE_SHIPPED = "ORDER_LINE_SHIPPED"
    #: Something of the order has shipped, so it is kept.
    ORDER_SHIPPED = "ORDER_SHIPPED"


class OrderRefused(Exception):
    def __init__(self, code: OrderError) -> None:
        super().__init__(code.value)
        self.code = code


#: How many a line sells now, in a query.
SELLING = func.coalesce(OrderLine.current_quantity, OrderLine.quantity)
#: How many of a line are sent in all, in a query (:func:`to_send`).
TO_SEND = SELLING + OrderLine.refunded_sent

#: The statuses of the orders that commit what they have left to ship: an
#: open order, and a store's order not yet paid, whose stock the store sets
#: aside from the moment it is placed.
COMMITTING = (OrderStatus.OPEN, OrderStatus.PENDING)


def commits(order: Order) -> bool:
    """Whether ``order`` commits what it has left to ship."""
    return order.status in COMMITTING


def _sends(line: Any) -> ColumnElement[Any]:
    """How many of ``line``, a line in a query, are sent in all (:data:`TO_SEND`)."""
    return func.coalesce(line.current_quantity, line.quantity) + line.refunded_sent


def _delivered_elsewhere() -> ScalarSelect[Any]:
    """How much of a line, in a query, other orders deliver: what each line
    naming it (``delivers_line_id``) sends in all, while its order is not
    cancelled."""
    delivery, placed = aliased(OrderLine), aliased(Order)
    return (
        select(func.coalesce(func.sum(_sends(delivery)), 0))
        .join(placed, col(placed.id) == delivery.order_id)
        .where(
            col(delivery.delivers_line_id) == OrderLine.id,
            col(placed.status) != OrderStatus.CANCELLED,
        )
        .correlate(OrderLine)
        .scalar_subquery()
    )


def _later(today: date) -> ScalarSelect[Any]:
    """How much of a line, in a query, the store scheduled for deliveries due
    after ``today``."""
    return (
        select(func.coalesce(func.sum(OrderLineDelivery.quantity), 0))
        .where(OrderLineDelivery.order_line_id == OrderLine.id, OrderLineDelivery.due_on > today)
        .correlate(OrderLine)
        .scalar_subquery()
    )


def scheduled_after(today: date) -> ColumnElement[Any]:
    """How much of a line, in a query, commits nothing yet as of ``today``:
    what the store scheduled for deliveries due after it, and, of a prepaid
    plan's line, what orders of their own deliver of it that is due
    (:attr:`~hoard.records.OrderLine.delivers_line_id`). Those stand in for
    its deliveries after its first (``first_delivery``) and what it sent
    itself, earliest first: one standing in for a delivery not yet due takes
    nothing more off, and the plan's first delivery and every due one nobody
    stands in for stay held on it."""
    later = _later(today)
    own = func.greatest(OrderLine.first_delivery, _shipped())
    standing_in = func.least(_delivered_elsewhere(), TO_SEND - later - own)
    return case(
        (col(OrderLine.first_delivery).is_(None), later),
        else_=later + func.greatest(standing_in, 0),
    )


async def scheduled(
    db: AsyncSession, line_ids: Iterable[int], today: date
) -> defaultdict[int, Decimal]:
    """How much of each line commits nothing yet as of ``today``, by line id,
    as :func:`scheduled_after` counts it."""
    found = await db.execute(
        sa_select(col(OrderLine.id), scheduled_after(today)).where(
            col(OrderLine.id).in_(list(line_ids))
        )
    )
    return defaultdict(Decimal, {line_id: Decimal(later) for line_id, later in found.all()})


async def scheduled_later(
    db: AsyncSession, line_ids: Iterable[int], today: date
) -> defaultdict[int, Decimal]:
    """How much of each line the store scheduled for deliveries due after
    ``today``, by line id: what its own order sends later, whichever orders
    stand in for any of it."""
    found = await db.exec(
        select(OrderLineDelivery.order_line_id, func.sum(OrderLineDelivery.quantity))
        .where(
            col(OrderLineDelivery.order_line_id).in_(list(line_ids)),
            OrderLineDelivery.due_on > today,
        )
        .group_by(col(OrderLineDelivery.order_line_id))
    )
    return defaultdict(Decimal, {line_id: Decimal(quantity) for line_id, quantity in found.all()})


def ships_itself() -> ColumnElement[bool]:
    """Whether a line ships itself, in a query: all but a bundle's own line,
    whose parts are lines of their own."""
    part = aliased(OrderLine)
    return ~exists().where(col(part.bundle_line_id) == OrderLine.id)


def _shipped() -> ScalarSelect[Any]:
    """How much of a line, in a query, its shipped shipments sent."""
    return (
        select(func.coalesce(func.sum(ShipmentLine.quantity), 0))
        .join(Shipment, col(Shipment.id) == ShipmentLine.shipment_id)
        .where(
            ShipmentLine.order_line_id == OrderLine.id,
            Shipment.status == ShipmentStatus.SHIPPED,
        )
        .correlate(OrderLine)
        .scalar_subquery()
    )


def commitments(today: date, *where: ColumnElement[bool]) -> Subquery:
    """What each line of an order committing stock, of those ``where``
    picks, commits as of ``today`` at each location it is held at, in a query
    of ``line_id``, ``item_id``, ``location_id`` and ``quantity``: what it has
    left to send and is due, held where its routes due by ``today`` send it
    from so far as that reaches, and the rest at its order's location."""
    due = func.greatest(TO_SEND - _shipped() - scheduled_after(today), 0)
    lines = (
        sa_select(
            col(OrderLine.id).label("line_id"),
            col(OrderLine.item_id).label("item_id"),
            col(Order.location_id).label("location_id"),
            due.label("due"),
        )
        .join(Order, col(Order.id) == OrderLine.order_id)
        .where(col(Order.status).in_(COMMITTING), ships_itself(), *where)
        .cte("committing")
    )
    routed = (
        sa_select(
            col(OrderLineRoute.order_line_id).label("line_id"),
            col(OrderLineRoute.location_id).label("location_id"),
            func.sum(OrderLineRoute.quantity).label("quantity"),
        )
        .where(
            col(OrderLineRoute.order_line_id).in_(sa_select(lines.c.line_id)),
            or_(col(OrderLineRoute.due_on).is_(None), col(OrderLineRoute.due_on) <= today),
        )
        .group_by(col(OrderLineRoute.order_line_id), col(OrderLineRoute.location_id))
        .cte("routed")
    )
    # What the line's routes before this one hold: together they hold no more
    # than the line commits, should what the store had then not add up now.
    before = func.coalesce(
        func.sum(routed.c.quantity).over(
            partition_by=routed.c.line_id, order_by=routed.c.location_id, rows=(None, -1)
        ),
        0,
    )
    elsewhere = sa_select(
        lines.c.line_id,
        lines.c.item_id,
        routed.c.location_id,
        func.greatest(func.least(routed.c.quantity, lines.c.due - before), 0).label("quantity"),
    ).select_from(lines.join(routed, routed.c.line_id == lines.c.line_id))
    totals = (
        sa_select(routed.c.line_id, func.sum(routed.c.quantity).label("quantity"))
        .group_by(routed.c.line_id)
        .subquery("routed_totals")
    )
    own = sa_select(
        lines.c.line_id,
        lines.c.item_id,
        lines.c.location_id,
        func.greatest(lines.c.due - func.coalesce(totals.c.quantity, 0), 0).label("quantity"),
    ).select_from(lines.outerjoin(totals, totals.c.line_id == lines.c.line_id))
    return union_all(own, elsewhere).subquery("commitments")


def selling(line: OrderLine) -> Decimal:
    """How many a line sells now: a store's after its edits and refunds."""
    return line.quantity if line.current_quantity is None else line.current_quantity


def to_send(line: OrderLine) -> Decimal:
    """How many of a line are sent in all, so far or still to come: what it
    sells now, and what the store refunded once it was sent, which stays
    shipped. Less what has shipped, it is what the line has left to send."""
    return selling(line) + line.refunded_sent


async def short(db: AsyncSession, order: Order, today: date | None = None) -> dict[int, Decimal]:
    """How short each line of an order committing stock is, by line id: as
    much of what it has left to ship, and is due by ``today``, as its item
    lacks at each location it is held at (:func:`commitments`) once every
    order's commitments and the lots on hold are counted. A line that is not
    short, and every line of an order that commits nothing, is none."""
    # Imported here: the summary reads what orders commit through this module.
    from hoard import summary

    today = today or date.today()
    lacking: dict[tuple[int, int], Decimal] = {}
    found: dict[int, Decimal] = defaultdict(Decimal)
    if not commits(order):
        return found
    held_at = commitments(today, col(OrderLine.order_id) == order.id)
    rows = await db.execute(
        sa_select(
            held_at.c.line_id, held_at.c.item_id, held_at.c.location_id, held_at.c.quantity
        ).where(held_at.c.quantity > 0)
    )
    for line_id, item_id, location_id, left in rows.all():
        where = (item_id, location_id)
        if where not in lacking:
            free = (await summary.stock_at(db, item_id, location_id, today)).available
            lacking[where] = max(-free, Decimal(0))
        if lacking[where] > 0:
            found[line_id] += min(Decimal(left), lacking[where])
    return found


async def store_owned(db: AsyncSession, order: Order) -> Store | None:
    """The store managing an order: the store it came from, once that store is
    synced. None for an order Hoard manages: one made by hand, or a store's
    while the store is pending or after its sync is removed."""
    if order.store_id is None:
        return None
    store = await db.get(Store, order.store_id)
    return store if store is not None and store.imported_at is not None else None


async def lines(db: AsyncSession, order_id: int) -> list[OrderLine]:
    """An order's lines, in the order they were added, each bundle's parts
    after it."""
    found = await db.exec(
        select(OrderLine)
        .where(OrderLine.order_id == order_id)
        .order_by(col(OrderLine.id))
        .execution_options(populate_existing=True)
    )
    return list(found.all())


def shippable(order_lines: list[OrderLine]) -> list[OrderLine]:
    """The lines that ship themselves: all but a bundle's own line, whose
    parts ship instead."""
    bundles = {line.bundle_line_id for line in order_lines if line.bundle_line_id}
    return [line for line in order_lines if line.id not in bundles]


async def held(
    db: AsyncSession, order_id: int, *, shipped_only: bool = False
) -> dict[int, Decimal]:
    """How much of each of an order's lines its shipments hold, pending or
    shipped, or only shipped, by line id."""
    statuses = [ShipmentStatus.SHIPPED]
    if not shipped_only:
        statuses.append(ShipmentStatus.PENDING)
    found = await db.exec(
        select(ShipmentLine.order_line_id, func.sum(ShipmentLine.quantity))
        .join(Shipment, col(Shipment.id) == ShipmentLine.shipment_id)
        .where(Shipment.order_id == order_id, col(Shipment.status).in_(statuses))
        .group_by(col(ShipmentLine.order_line_id))
    )
    return defaultdict(Decimal, {line_id: Decimal(quantity) for line_id, quantity in found.all()})


async def _note(db: WriteSession, item_ids: set[int]) -> None:
    # Imported here: listings read what is available through this module.
    from hoard import listings

    for item_id in sorted(item_ids):
        await listings.note_changed(db, item_id)


async def _items(db: WriteSession, order: Order) -> set[int]:
    return {line.item_id for line in await lines(db, order.id)}


async def note(db: WriteSession, order: Order) -> None:
    """Note that what ``order`` commits may have changed, such as after it
    moves to another location, for its items' listings."""
    await _note(db, await _items(db, order))


def default_price(product: Product, variation: Variation) -> Decimal:
    """What a variation sells for unless an order says otherwise."""
    return variation.price if variation.price is not None else product.default_price or Decimal(0)


async def _variation(db: WriteSession, item_id: int) -> tuple[Product, Variation]:
    variation = await db.get(Variation, item_id)
    if variation is None:
        raise OrderRefused(OrderError.ORDER_ITEM_NOT_SOLD)
    return await db.get_one(Product, variation.product_id), variation


def _not_cancelled(order: Order) -> None:
    if order.status is OrderStatus.CANCELLED:
        raise OrderRefused(OrderError.ORDER_CANCELLED)


async def _parts(db: WriteSession, product: Product) -> list[tuple[RecipeLine, Decimal]]:
    """A bundle's parts as its recipe holds them, each with what one bundle holds."""
    recipe = (await db.exec(select(Recipe).where(Recipe.product_id == product.id))).first()
    if recipe is None:
        return []
    held_lines = (await recipes.lines_of(db, [recipe.id])).get(recipe.id, [])
    return [(line, units.each(line.quantity, recipe.batch_quantity)) for line in held_lines]


async def _split(db: WriteSession, line: OrderLine, product: Product) -> None:
    """Make ``line``'s parts again, when it sells a bundle."""
    for part in await db.exec(select(OrderLine).where(OrderLine.bundle_line_id == line.id)):
        await db.delete(part)
    await db.flush()
    if not product.bundle:
        return
    for recipe_line, each in await _parts(db, product):
        db.add(
            OrderLine(
                organization_id=db.organization_id,
                order_id=line.order_id,
                item_id=recipe_line.item_id,
                quantity=units.scaled(line.quantity, each),
                price=Decimal(0),
                bundle_line_id=line.id,
            )
        )
    await db.flush()


async def add_line(
    db: WriteSession, order: Order, item_id: int, quantity: Decimal, price: Decimal | None = None
) -> OrderLine:
    """Sell ``quantity`` of a variation on an order, at ``price`` each or
    else its own; a bundle is split into its parts."""
    _not_cancelled(order)
    product, variation = await _variation(db, item_id)
    line = OrderLine(
        organization_id=db.organization_id,
        order_id=order.id,
        item_id=variation.id,
        quantity=quantity,
        price=default_price(product, variation) if price is None else price,
    )
    db.add(line)
    await db.flush()
    await _split(db, line, product)
    await settle(db, order)
    await _note(db, await _items(db, order))
    return line


async def change_line(
    db: WriteSession,
    order: Order,
    line: OrderLine,
    *,
    quantity: Decimal | None = None,
    price: Decimal | None = None,
) -> None:
    """Change an order's line: no less than its shipments hold of it, and
    a bundle's only while none of its parts is in a shipment."""
    _not_cancelled(order)
    if line.bundle_line_id is not None:
        raise OrderRefused(OrderError.ORDER_LINE_PART)
    if price is not None:
        line.price = price
    if quantity is not None and quantity != line.quantity:
        holding = await held(db, order.id)
        parts = [part for part in await lines(db, order.id) if part.bundle_line_id == line.id]
        if quantity < holding[line.id] or any(holding[part.id] for part in parts):
            raise OrderRefused(OrderError.ORDER_LINE_SHIPPED)
        before = await _items(db, order)
        line.quantity = quantity
        await db.flush()
        if parts:
            product, _ = await _variation(db, line.item_id)
            await _split(db, line, product)
        await settle(db, order)
        await _note(db, before | await _items(db, order))
    await db.flush()


async def remove_line(db: WriteSession, order: Order, line: OrderLine) -> None:
    """Remove an order's line, with a bundle's parts, while no shipment
    holds any of them."""
    _not_cancelled(order)
    if line.bundle_line_id is not None:
        raise OrderRefused(OrderError.ORDER_LINE_PART)
    holding = await held(db, order.id)
    removed = [one for one in await lines(db, order.id) if line.id in (one.id, one.bundle_line_id)]
    if any(holding[one.id] for one in removed):
        raise OrderRefused(OrderError.ORDER_LINE_SHIPPED)
    await db.delete(line)
    await db.flush()
    await settle(db, order)
    await _note(db, {one.item_id for one in removed})


async def settle(db: WriteSession, order: Order) -> None:
    """Mark an open order shipped once its shipments have shipped every line
    it ships, and a shipped one open again once they have not."""
    if order.status not in (OrderStatus.OPEN, OrderStatus.SHIPPED):
        return
    shipped = await held(db, order.id, shipped_only=True)
    to_ship = shippable(await lines(db, order.id))
    done = bool(to_ship) and all(shipped[line.id] >= selling(line) for line in to_ship)
    order.status = OrderStatus.SHIPPED if done else OrderStatus.OPEN
    await db.flush()


async def cancel(db: WriteSession, order: Order) -> None:
    """Cancel an order: its pending shipments are cancelled, what has shipped
    stays shipped, and it commits nothing more."""
    if order.status is OrderStatus.CANCELLED:
        raise OrderRefused(OrderError.ORDER_CANCELLED)
    await db.execute(
        update(Shipment)
        .where(col(Shipment.order_id) == order.id, col(Shipment.status) == ShipmentStatus.PENDING)
        .values(status=ShipmentStatus.CANCELLED)
    )
    order.status = OrderStatus.CANCELLED
    await db.flush()
    await _note(db, await _items(db, order))


async def reopen(db: WriteSession, order: Order) -> None:
    """Reopen a cancelled order: open, or pending while a store's order is
    unpaid, or shipped when nothing is left to ship. Its cancelled shipments
    stay cancelled."""
    if order.status is not OrderStatus.CANCELLED:
        raise OrderRefused(OrderError.ORDER_NOT_CANCELLED)
    unpaid = order.store_id is not None and not order.paid
    order.status = OrderStatus.PENDING if unpaid else OrderStatus.OPEN
    await settle(db, order)
    await _note(db, await _items(db, order))


async def delete(db: WriteSession, order: Order) -> None:
    """Delete an order with its shipments, while none of them has shipped.
    A hold placed from it stays, naming no order."""
    shipped = await db.exec(
        select(func.count())
        .select_from(Shipment)
        .where(Shipment.order_id == order.id, Shipment.status == ShipmentStatus.SHIPPED)
    )
    if shipped.one():
        raise OrderRefused(OrderError.ORDER_SHIPPED)
    items = await _items(db, order)
    await db.execute(update(Hold).where(col(Hold.order_id) == order.id).values(order_id=None))
    await db.delete(order)
    await db.flush()
    await _note(db, items)
