"""Auto-manufacture: a store order that claims stock makes what it sells, by
a production run that completes at once, when the variation, its product or
the organization says so: always, or only for what is out of stock. Such a
run records no events.

Each variation the order sells is made once for all its lines at each
location they are held at (``hoard.orders``): where the store will send them
from, else the order's location; the lines name the first run. Always makes
what the lines sell; out of stock makes only what is not available for them
there, what other orders commit counted, and never more than the order holds
there.
A bundle's own line is not made, its parts are; a variation with no recipe is
not made. Nothing is made while the organization has making turned off.

A store order commits its stock from the moment it is placed, but claims it,
and so makes anything, only once it is paid (``hoard.sync``). Of a line sent
in deliveries over time, such as a prepaid subscription's, only what is due
when the order claims its stock is made then. Each later delivery is made
once its day comes (:func:`upkeep`, daily), as the rules say that day, and
the deliveries name the run that made them. The line keeps how much of it
has been seen to (``claimed_quantity``), so that a delivery the store moves
or splits is not made twice, and what the store stops scheduling, its
deliveries all due at once, is made in one go. A line of an order of its
own that delivers part of such a line (``delivers_line_id``) makes nothing:
the plan's line makes each delivery on its own day, whichever order sends
it, so that one is made once however those orders come and go.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func
from sqlalchemy import select as sa_select
from sqlmodel import col, select

from hoard import orders, runs, summary
from hoard.records import (
    AutoManufacture,
    Order,
    OrderLine,
    OrderLineDelivery,
    OrderLineRoute,
    OrderStatus,
    OrganizationSettings,
    Product,
    ProductionRun,
    Store,
    Variation,
)
from seneschal_core.db import WriteSession


async def rule_for(db: WriteSession, variation: Variation) -> AutoManufacture:
    """Whether a store order makes ``variation``: its own say, else its
    product's, else the organization's."""
    if variation.auto_manufacture is not None:
        return variation.auto_manufacture
    product = await db.get_one(Product, variation.product_id)
    if product.auto_manufacture is not None:
        return product.auto_manufacture
    settings = (await db.exec(select(OrganizationSettings))).first()
    return AutoManufacture.OFF if settings is None else settings.auto_manufacture


async def _making(db: WriteSession) -> bool:
    """Whether the organization makes things."""
    settings = (await db.exec(select(OrganizationSettings))).first()
    return settings is None or settings.making


def _due(line: OrderLine, later: Mapping[int, Decimal]) -> Decimal:
    """How much of ``line`` is due: what it sells, but for its deliveries
    scheduled for later, ``later`` by line id."""
    return max(orders.selling(line) - later.get(line.id, Decimal(0)), Decimal(0))


async def _committed(
    db: WriteSession, order: Order, lines: list[OrderLine], today: date
) -> dict[int, Decimal]:
    """What ``lines`` of ``order`` commit as of ``today`` at each location
    they are held at, as the summary counts it: what each has left to ship
    and is due."""
    if not orders.commits(order) or not lines:
        return {}
    held = orders.commitments(today, col(OrderLine.id).in_([line.id for line in lines]))
    found = await db.execute(
        sa_select(held.c.location_id, func.sum(held.c.quantity)).group_by(held.c.location_id)
    )
    return {location_id: Decimal(quantity) for location_id, quantity in found.all()}


def _split(wanted: Decimal, held: Mapping[int, Decimal], home: int) -> dict[int, Decimal]:
    """``wanted`` of an order's lines by where it is held: as much as is held
    at each location but the order's own, ``home``, and the rest there."""
    shares: dict[int, Decimal] = {}
    for where in sorted(held):
        if where != home and held[where] > 0 and wanted > 0:
            shares[where] = min(held[where], wanted)
            wanted -= shares[where]
    shares[home] = max(wanted, Decimal(0))
    return shares


async def _coming_at(
    db: WriteSession, order: Order, line: OrderLine, quantity: Decimal, today: date
) -> dict[int, Decimal]:
    """Where ``quantity`` of ``line``, what came due of it since it was last
    seen to, is held: each delivery come due that no run made yet, the latest
    first as :func:`_name` names them, where the store will send it from,
    and the rest at the order's location."""
    found = await db.exec(
        select(col(OrderLineDelivery.quantity), col(OrderLineRoute.location_id))
        .outerjoin(
            OrderLineRoute,
            and_(
                col(OrderLineRoute.order_line_id) == OrderLineDelivery.order_line_id,
                col(OrderLineRoute.external_id) == OrderLineDelivery.external_id,
            ),
        )
        .where(
            OrderLineDelivery.order_line_id == line.id,
            OrderLineDelivery.due_on <= today,
            col(OrderLineDelivery.production_run_id).is_(None),
        )
        .order_by(col(OrderLineDelivery.due_on).desc(), col(OrderLineDelivery.id).desc())
    )
    at: dict[int, Decimal] = defaultdict(Decimal)
    for delivered, location_id in found.all():
        if delivered > quantity:
            break
        quantity -= delivered
        at[location_id or order.location_id] += delivered
    at[order.location_id] += quantity
    return at


async def _make(
    db: WriteSession,
    order: Order,
    item_id: int,
    shares: Mapping[int, Decimal],
    today: date,
) -> list[ProductionRun]:
    """Make of a variation for ``order`` what it wants at each location,
    ``shares``, as its rule says: all of it, or only as much as the stock
    there lacks, what the order and others commit counted, and never more
    than the order wants there, so that another order's shortfall is not
    made for this one elsewhere. An order that no longer commits, shipped as
    it is paid, lacks what it wants but what is available. Answers the runs,
    each location's but the order's first."""
    variation = await db.get(Variation, item_id)
    if variation is None:
        return []
    rule = await rule_for(db, variation)
    if rule is AutoManufacture.OFF:
        return []
    made: list[ProductionRun] = []
    for location_id in sorted(shares, key=lambda where: (where == order.location_id, where)):
        quantity = shares[location_id]
        if rule is AutoManufacture.OUT_OF_STOCK:
            available = (await summary.stock_at(db, item_id, location_id, today)).available
            lacking = -available if orders.commits(order) else quantity - available
            quantity = min(quantity, max(lacking, Decimal(0)))
        if quantity <= 0:
            continue
        run = await runs.make(
            db, item_id, location_id, quantity, today, initiative_id=order.initiative_id
        )
        if run is not None:
            made.append(run)
    return made


async def _name(
    db: WriteSession,
    line: OrderLine,
    run: ProductionRun,
    today: date,
    made: Decimal | None = None,
) -> None:
    """Name ``run`` on ``line``, unless it names one already, and on its
    deliveries due by ``today`` that name none: all of them, or, given
    ``made``, the latest first while they come to no more than it, as those
    are the ones that came due since the line was last seen to."""
    if line.production_run_id is None:
        line.production_run_id = run.id
    found = await db.exec(
        select(OrderLineDelivery)
        .where(
            OrderLineDelivery.order_line_id == line.id,
            OrderLineDelivery.due_on <= today,
            col(OrderLineDelivery.production_run_id).is_(None),
        )
        .order_by(col(OrderLineDelivery.due_on).desc(), col(OrderLineDelivery.id).desc())
    )
    for delivery in found.all():
        if made is not None:
            if delivery.quantity > made:
                break
            made -= delivery.quantity
        delivery.production_run_id = run.id


async def on_claimed(db: WriteSession, order: Order, today: date | None = None) -> None:
    """Make what ``order``, a store order that has just claimed its stock,
    sells and is due by ``today``, where auto-manufacture says so; nothing
    while the organization doesn't make things. A line with deliveries
    scheduled for later keeps how much of it was due, for :func:`upkeep`. A
    line delivering part of a prepaid plan's line makes nothing: the plan's
    line makes it."""
    today = today or date.today()
    held = orders.shippable(await orders.lines(db, order.id))
    later = await orders.scheduled_later(db, [line.id for line in held], today)
    unmade = [line for line in held if line.production_run_id is None]
    for line in unmade:
        if later[line.id] and line.claimed_quantity is None:
            line.claimed_quantity = _due(line, later)
    await db.flush()
    if not await _making(db):
        return
    selling: dict[int, list[OrderLine]] = defaultdict(list)
    for line in unmade:
        if line.delivers_line_id is None:
            selling[line.item_id].append(line)
    for item_id, lines in selling.items():
        wanted = sum((_due(line, later) for line in lines), Decimal(0))
        shares = _split(wanted, await _committed(db, order, lines, today), order.location_id)
        made = await _make(db, order, item_id, shares, today)
        if not made:
            continue
        for line in lines:
            await _name(db, line, made[0], today)
        # Written before anything reads the lines again.
        await db.flush()


async def upkeep(db: WriteSession, today: date | None = None) -> None:
    """Make what has come due by ``today`` of each line of a synced store's
    open order since the line was last seen to, where auto-manufacture says
    so now: each variation once per order, where the deliveries come due are
    held (:func:`_coming_at`), its run named on the deliveries it made. A
    line seen to whole when its order claimed its stock is left
    alone. The lines are locked until the work commits, so that another
    upkeep at the same time waits, then finds them seen to."""
    today = today or date.today()
    found = await db.exec(
        select(OrderLine, Order)
        .join(Order, col(Order.id) == OrderLine.order_id)
        .join(Store, col(Store.id) == Order.store_id)
        .where(
            Order.status == OrderStatus.OPEN,
            col(Store.imported_at).is_not(None),
            col(OrderLine.claimed_quantity).is_not(None),
        )
        .order_by(col(Order.id), col(OrderLine.id))
        .with_for_update(of=OrderLine)
    )
    rows = list(found.all())
    # Its own schedule's, so that a plan's line makes each delivery on its
    # day whichever order sends it.
    later = await orders.scheduled_later(db, [line.id for line, _ in rows], today)
    coming: dict[tuple[int, int], list[tuple[OrderLine, Decimal]]] = defaultdict(list)
    claimed: dict[int, Order] = {}
    for line, order in rows:
        seen, due = line.claimed_quantity or Decimal(0), _due(line, later)
        if due <= seen:
            continue
        line.claimed_quantity = due
        coming[(order.id, line.item_id)].append((line, due - seen))
        claimed[order.id] = order
    await db.flush()
    if not coming or not await _making(db):
        return
    for (order_id, item_id), lines in coming.items():
        order = claimed[order_id]
        shares: dict[int, Decimal] = defaultdict(Decimal)
        for line, quantity in lines:
            for where, share in (await _coming_at(db, order, line, quantity, today)).items():
                shares[where] += share
        made = await _make(db, order, item_id, shares, today)
        if not made:
            continue
        for line, quantity in lines:
            await _name(db, line, made[0], today, quantity)
        # Written before the next variation's reading of the lines reloads them.
        await db.flush()
