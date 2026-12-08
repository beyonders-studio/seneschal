"""Production planning: what to make next, the materials it takes, the hours
it takes, what making costs, what is about to expire, and what sold by week.

Everything here reads Hoard's own records: recipes, runs, lots, purchases and
costs. Orders are read only for demand: what a line sells now
(``hoard.orders.SELLING``), so a refund is not counted, on every order but a
cancelled one, with a bundle counted as the parts it sells. Expected sales
count only what sold online: what sold in person, as at an event, and
wholesale come in bursts, not at a rate.

:func:`plan` is the computation the first three reads share. It plans week
by week, each week starting today:

* **What is needed, and when.** Each variation's online sales, from its
  daily sales online over the :data:`RATE_DAYS` days before today; once
  Hoard holds a year of orders, and the :data:`RATE_DAYS` days before it,
  scaled by how those weeks last year compared with the :data:`RATE_DAYS`
  days before them. What it sells over its lead time is one need, and each
  week after that, on to the last coming event the variation sells at,
  another, each needed by the last of the days it covers. And its share of
  what each coming selling event is expected to sell (``hoard.forecasts``),
  needed by the day the event's stock must be ready, its prep days before it
  starts.
* **Suggested runs.** A run is started its variation's lead time before what
  it makes is needed: :data:`HORIZON_DAYS` plus its product's cure days.
  What is needed is met in order from what is available (``hoard.summary``),
  what is curing (its lots on a curing hold) and what its planned and
  started runs will make, and what that leaves short is made in whole
  batches of its recipe, one run for each week runs must start in; what a
  run makes beyond its week's need meets the next. A run that should have
  started already starts today. A variation a store lists only on products
  it holds as other than active, such as draft or unlisted, is no longer sold
  there and is not planned. A base is needed by what the planned, started
  and suggested runs take of it, each on the day the run starts, and is
  planned the same way, with no lead time; bases are worked out from the
  outermost in, so a base inside a base counts the runs of the one holding
  it.
* **Runs.** The planned and started runs, by their own lines, needed by
  their deadline, or today when they have none; and the suggested ones, by
  their recipe's lines times their batches, needed on the day they start.

The reads answer an endpoint call (``hoard.endpoints``):

* :func:`make_next`: the suggested runs that start this week, and the
  events each is for.
* :func:`materials_to_order`: each material the runs take more of than is
  available and on order, with its supplier, the whole purchase units that
  cover it when it is bought in one, the day it is needed (the first run
  that would find it short starts) and the day to order it by: that day less
  the supplier's median days from ordering to receiving over its purchases
  received in full. A supplier with none has no order-by day.
* :func:`hours_ahead`: the hours of work each of the next
  :data:`HOURS_WEEKS` weeks holds: planned and started runs in the week of
  their deadline (the first, for one overdue or with none), suggested runs in
  the week they start.
* :func:`cost_to_make`: each variation's cost per unit over its last two
  completed runs, beside the price its store sells it for.
* :func:`expiring_soon`: the lots holding stock that expire soon, within
  their item's warning days, or have expired (``hoard.expiry``).
* :func:`sales_by_week`: what each variation sold in each of the last
  :data:`SALES_WEEKS` weeks, Monday to Sunday.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import expiry, forecasts, orders, recipes, summary, units
from hoard import recall as recalls
from hoard.events import item_name
from hoard.records import (
    PLACES,
    Adjustment,
    DefaultHoldReason,
    Hold,
    HoldReason,
    ItemStatus,
    Listing,
    Lot,
    Material,
    Order,
    OrderLine,
    OrderStatus,
    Product,
    ProductionRun,
    ProductionRunLine,
    Purchase,
    PurchaseLine,
    Recipe,
    RunStatus,
    StoreProductCopy,
    Unit,
    Variation,
)
from hoard.reports import currency, unit_name
from seneschal_core.initiative_api import InitiativeUnavailable
from seneschal_core.platform import EndpointCall, organization_session

#: The days a run takes to be ready to sell, before its cure days.
HORIZON_DAYS = 14
#: The days the sales rate is taken over.
RATE_DAYS = 28
#: A year, in whole weeks, so last year's days fall on the same weekdays.
YEAR_DAYS = 364
#: The weeks the hours ahead cover.
HOURS_WEEKS = 4
#: The days the plan counts in.
WEEK = 7
#: The weeks sales by week cover, this one included.
SALES_WEEKS = 12

#: The store's word for a product it sells; any other, such as draft or
#: unlisted, and it is made no more.
STORE_SELLING = "active"

#: The runs that will make something: planned, and started.
OPEN_RUNS = (RunStatus.NOT_STARTED, RunStatus.IN_PROGRESS)

#: Hours, to two places.
HOUR_PLACES = Decimal("0.01")


@dataclass
class Run:
    """A run that will take what its lines hold: a planned or started run, or
    a suggested one."""

    item_id: int
    #: All its batches' minutes together.
    minutes: Decimal
    #: The day it is needed by: its deadline, or today when it has none; a
    #: suggested run's, the day it starts.
    needed_on: date
    #: Its deadline; a suggested run has none.
    deadline: date | None
    suggested: bool
    #: What it takes of each item, by item id.
    lines: dict[int, Decimal] = field(default_factory=dict)
    #: The week a suggested run starts in (:class:`Demand`); 0 for a planned
    #: or started one, which may start any day.
    week: int = 0


@dataclass(frozen=True)
class Demand:
    """What must be in stock by a day: a week's online sales, an event's
    share, or what a run takes of a base."""

    on: date
    quantity: Decimal
    #: The selling event it is for, by title; None for online sales or a run.
    event: str | None = None
    #: The week its run starts in, 0 for the seven days from today (and for
    #: a start day already passed), 1 for the seven after, and so on; None
    #: to count it from ``on``. A base is needed in the week of the run that
    #: takes it.
    week: int | None = None


@dataclass(frozen=True)
class Suggestion:
    """A variation or a base to make, in a run that starts this week: what
    is needed of it, what there is, and the whole batches of its recipe that
    make up the rest."""

    item_id: int
    #: Expected sales of a variation; what the runs take of a base.
    needed: Decimal
    #: What of ``needed`` the coming selling events are expected to sell.
    events: Decimal
    available: Decimal
    curing: Decimal
    #: What its planned and started runs will make.
    planned: Decimal
    short: Decimal
    batches: int
    minutes: Decimal
    base: bool
    #: The selling events it is made for, by title, and the first day one of
    #: them needs its stock.
    for_events: tuple[str, ...] = ()
    ready_on: date | None = None


@dataclass
class Plan:
    """What to make, and every run that will take something."""

    suggestions: list[Suggestion]
    runs: list[Run]


async def _sales(
    db: AsyncSession, since: date, *, online: bool = False
) -> dict[int, dict[date, Decimal]]:
    """What each item sold on each day since ``since``: what each line sells
    now, on every order but a cancelled one, a bundle counted as its parts;
    when ``online``, only on orders sold neither in person nor wholesale."""
    rows = await db.exec(
        select(col(OrderLine.item_id), col(Order.ordered_on), func.sum(orders.SELLING))
        .join(Order, col(Order.id) == OrderLine.order_id)
        .where(
            Order.status != OrderStatus.CANCELLED,
            col(Order.ordered_on) >= since,
            orders.ships_itself(),
            *([col(Order.in_person).is_(False), col(Order.wholesale).is_(False)] if online else []),
        )
        .group_by(col(OrderLine.item_id), col(Order.ordered_on))
    )
    found: dict[int, dict[date, Decimal]] = defaultdict(dict)
    for item_id, day, quantity in rows.all():
        found[item_id][day] = Decimal(quantity)
    return found


def _sold(days: dict[date, Decimal], start: date, end: date) -> Decimal:
    """What sold from ``start`` up to ``end``."""
    return sum((quantity for day, quantity in days.items() if start <= day < end), Decimal(0))


def expected(days: dict[date, Decimal], today: date, horizon: int, seasonal: bool) -> Decimal:
    """What a variation is expected to sell over the ``horizon`` days from
    ``today``, from what it sold each day: the rate of the :data:`RATE_DAYS`
    days before today, and, when ``seasonal``, scaled by how the same days
    last year compared with the :data:`RATE_DAYS` days before them. Each
    product is taken before its quotient, so whole sales stay whole."""
    recent = _sold(days, today - timedelta(RATE_DAYS), today)
    then = today - timedelta(YEAR_DAYS)
    before = _sold(days, then - timedelta(RATE_DAYS), then)
    if seasonal and before > 0:
        # The rate, times the horizon, times last year's rate ahead over its rate before.
        found = recent * _sold(days, then, then + timedelta(horizon)) / before
    else:
        found = recent * horizon / RATE_DAYS
    return found.quantize(PLACES)


async def _seasonal(db: AsyncSession, today: date) -> bool:
    """Whether Hoard holds orders from a year and :data:`RATE_DAYS` days ago."""
    first = (
        await db.exec(
            select(func.min(Order.ordered_on)).where(Order.status != OrderStatus.CANCELLED)
        )
    ).one()
    return first is not None and first <= today - timedelta(YEAR_DAYS + RATE_DAYS)


async def _curing(db: AsyncSession) -> dict[int, Decimal]:
    """What each item's lots on a curing hold hold."""
    rows = await db.exec(
        select(Lot.item_id, func.sum(func.greatest(Lot.balance, 0)))
        .join(Hold, col(Hold.lot_id) == Lot.id)
        .join(HoldReason, col(HoldReason.id) == Hold.reason_id)
        .where(col(Hold.ended).is_(None), HoldReason.key == DefaultHoldReason.CURING.value)
        .group_by(col(Lot.item_id))
    )
    return defaultdict(Decimal, {item_id: Decimal(held) for item_id, held in rows.all()})


async def _resting(db: AsyncSession) -> set[int]:
    """The variations stores list only on products they hold as other than
    :data:`STORE_SELLING`. One no store lists, or listed on a product Hoard
    has not read yet, is not among them."""
    rows = await db.exec(
        select(Listing.item_id, StoreProductCopy.status)
        .join(
            StoreProductCopy,
            and_(
                col(StoreProductCopy.store_id) == Listing.store_id,
                col(StoreProductCopy.product_id) == Listing.product_id,
            ),
            isouter=True,
        )
        .where(col(Listing.item_id).is_not(None))
    )
    listed: set[int] = set()
    selling: set[int] = set()
    for item_id, store_status in rows.all():
        if item_id is not None:
            listed.add(item_id)
            if store_status in (None, STORE_SELLING):
                selling.add(item_id)
    return listed - selling


async def plan(db: AsyncSession, today: date) -> Plan:
    """What to make next, and the runs that will take something: see the
    module's docstring."""
    found = (
        await db.exec(
            select(Recipe).where(
                (col(Recipe.variation_id).is_not(None)) | (col(Recipe.base_id).is_not(None))
            )
        )
    ).all()
    by_id = {recipe.id: recipe for recipe in found}
    made_by = {made: recipe for recipe in found if (made := recipe.variation_id or recipe.base_id)}
    recipe_lines = await recipes.lines_of(db, by_id)
    curing = await _curing(db)

    open_runs = (
        await db.exec(select(ProductionRun).where(col(ProductionRun.status).in_(OPEN_RUNS)))
    ).all()
    run_lines: dict[int, dict[int, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for line in await db.exec(
        select(ProductionRunLine).where(
            col(ProductionRunLine.run_id).in_([run.id for run in open_runs])
        )
    ):
        run_lines[line.run_id][line.item_id] += line.quantity
    runs: list[Run] = []
    planned: dict[int, Decimal] = defaultdict(Decimal)
    for run in open_runs:
        recipe = by_id.get(run.recipe_id or 0) or made_by.get(run.item_id)
        if recipe is not None:
            planned[run.item_id] += units.scaled(
                recipe.batch_quantity, run.planned_batches, exact=True
            )
        runs.append(
            Run(
                item_id=run.item_id,
                minutes=units.scaled(
                    Decimal((recipe.minutes or 0) if recipe else 0), run.planned_batches, exact=True
                ),
                needed_on=run.deadline_on or today,
                deadline=run.deadline_on,
                suggested=False,
                lines=dict(run_lines[run.id]),
            )
        )

    suggestions: list[Suggestion] = []

    async def schedule(item_id: int, demands: Iterable[Demand], lead: int, base: bool) -> None:
        """Plan the runs of ``item_id`` that meet ``demands``, each started
        ``lead`` days before what it makes is needed: see the module's
        docstring."""
        recipe = made_by[item_id]
        available = (await summary.stock_at(db, item_id)).available
        stock = available + curing[item_id] + planned[item_id]
        weeks: dict[int, list[Demand]] = defaultdict(list)
        for demand in demands:
            starts = (demand.on - timedelta(lead) - today).days
            weeks[max(0, starts // WEEK) if demand.week is None else demand.week].append(demand)
        for week in sorted(weeks):
            group = weeks[week]
            needed = sum((each.quantity for each in group), Decimal(0))
            short = needed - stock
            if short <= 0:
                stock -= needed
                continue
            batches = math.ceil(units.scale(recipe.batch_quantity, short))
            stock += units.scaled(recipe.batch_quantity, Decimal(batches), exact=True) - needed
            minutes = units.scaled(Decimal(recipe.minutes or 0), Decimal(batches), exact=True)
            if week == 0:
                events = [each for each in group if each.event]
                suggestions.append(
                    Suggestion(
                        item_id,
                        needed,
                        sum((each.quantity for each in events), Decimal(0)),
                        available,
                        curing[item_id],
                        planned[item_id],
                        short,
                        batches,
                        minutes,
                        base,
                        tuple(dict.fromkeys(each.event for each in events if each.event)),
                        min((each.on for each in events), default=None),
                    )
                )
            runs.append(
                Run(
                    item_id=item_id,
                    minutes=minutes,
                    needed_on=max(today, min(each.on for each in group) - timedelta(lead)),
                    deadline=None,
                    suggested=True,
                    lines={
                        line.item_id: units.scaled(line.quantity, Decimal(batches), exact=True)
                        for line in recipe_lines[recipe.id]
                    },
                    week=week,
                )
            )

    variations = (
        await db.exec(
            select(Variation.id, Product.cure_days)
            .join(Product, col(Product.id) == Variation.product_id)
            .where(Product.status == ItemStatus.ACTIVE, col(Product.bundle).is_(False))
        )
    ).all()
    resting = await _resting(db)
    sales = await _sales(db, today - timedelta(YEAR_DAYS + RATE_DAYS), online=True)
    seasonal = await _seasonal(db, today)
    coming, shares = await forecasts.outlook(
        db, today, {variation_id for variation_id, _ in variations if variation_id not in resting}
    )
    for variation_id, cure_days in variations:
        if variation_id in made_by and variation_id not in resting:
            lead = HORIZON_DAYS + (cure_days or 0)
            share = shares.get(variation_id, Decimal(0))
            events = [
                Demand(max(each.ready_on, today), (each.units * share).quantize(PLACES), each.title)
                for each in coming
                if share and each.units
            ]
            # Online: what sells over its lead time, then each week's on to
            # the last event it sells at, each needed by the end of its days.
            days = sales.get(variation_id, {})
            sold = expected(days, today, lead, seasonal)
            online = [Demand(today + timedelta(lead), sold)]
            last = max((each.on for each in events), default=today)
            for ahead in range(lead + WEEK, (last - today).days + WEEK, WEEK):
                through = expected(days, today, ahead, seasonal)
                online.append(Demand(today + timedelta(ahead), through - sold))
                sold = through
            await schedule(variation_id, [*events, *online], lead, base=False)

    # The bases, each once every base holding it has been worked out.
    bases = {recipe.base_id for recipe in found if recipe.base_id is not None}
    inside = {
        base_id: [
            line.item_id for line in recipe_lines[made_by[base_id].id] if line.item_id in bases
        ]
        for base_id in bases
    }
    holders = Counter(inner for base_id in bases for inner in inside[base_id])
    ready = sorted((base_id for base_id in bases if not holders[base_id]), reverse=True)
    while ready:
        base_id = ready.pop()
        taking = [
            Demand(run.needed_on, run.lines[base_id], week=run.week)
            for run in runs
            if run.lines.get(base_id)
        ]
        if taking:
            await schedule(base_id, taking, 0, base=True)
        for inner in inside[base_id]:
            holders[inner] -= 1
            if not holders[inner]:
                ready.append(inner)
    return Plan(suggestions, runs)


@dataclass(frozen=True)
class MaterialShort:
    """A material the runs take more of than is available and on order."""

    material_id: int
    supplier_contact_id: int | None
    short: Decimal
    needed_on: date
    #: The day to order it by; none when its supplier has received nothing yet.
    order_by: date | None
    #: The whole purchase units that cover what is short, and that unit; none
    #: for a material bought in the unit it is counted in.
    packs: int | None = None
    pack_unit_id: int | None = None


async def lead_days(db: AsyncSession) -> dict[int, int]:
    """Each supplier's median days from ordering to receiving, over its
    purchases received in full, rounded up. A purchase is received on the day
    its last line arrived, as its receipt says."""
    received = func.max(PurchaseLine.received_on)
    rows = await db.exec(
        select(col(Purchase.supplier_contact_id), col(Purchase.dated_on), received)
        .join(PurchaseLine, col(PurchaseLine.purchase_id) == Purchase.id)
        .where(col(Purchase.supplier_contact_id).is_not(None))
        .group_by(col(Purchase.id), col(Purchase.supplier_contact_id), col(Purchase.dated_on))
        .having(func.bool_and(col(PurchaseLine.received_on).is_not(None)))
    )
    days: dict[int | None, list[int]] = defaultdict(list)
    for supplier_id, ordered_on, received_on in rows.all():
        if received_on is not None:
            days[supplier_id].append(max((received_on - ordered_on).days, 0))
    return {
        supplier_id: math.ceil(statistics.median(each))
        for supplier_id, each in days.items()
        if supplier_id is not None
    }


async def materials_short(db: AsyncSession, runs: Iterable[Run]) -> list[MaterialShort]:
    """Each material ``runs`` take more of than is available and on order,
    needed on the day the first run that would find it short starts, the
    soonest to order first."""
    uses: dict[int, list[tuple[date, Decimal]]] = defaultdict(list)
    for run in runs:
        for item_id, quantity in run.lines.items():
            uses[item_id].append((run.needed_on, quantity))
    materials = (
        await db.exec(
            select(Material).where(col(Material.id).in_(uses), col(Material.inventoriable))
        )
    ).all()
    on_order = await summary.on_order(db, [material.id for material in materials])
    lead = await lead_days(db)
    found: list[tuple[str, MaterialShort]] = []
    for material in materials:
        there = (await summary.stock_at(db, material.id)).available + on_order.get(
            material.id, summary.OnOrder()
        ).quantity
        taken = Decimal(0)
        on = None
        for day, quantity in sorted(uses[material.id]):
            taken += quantity
            if on is None and taken > there:
                on = day
        if on is None:
            continue
        short = taken - there
        days = lead.get(material.supplier_contact_id or 0)
        order_by = None if days is None else on - timedelta(days)
        bought_in = material.purchase_unit_id
        packs = None if bought_in is None else math.ceil(short / material.purchase_conversion)
        found.append(
            (
                material.name,
                MaterialShort(
                    material.id,
                    material.supplier_contact_id,
                    short,
                    on,
                    order_by,
                    packs,
                    bought_in,
                ),
            )
        )
    found.sort(key=lambda each: (each[1].order_by or each[1].needed_on, each[0].casefold()))
    return [shortfall for _, shortfall in found]


def _amount(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(PLACES))


def _hours(minutes: Decimal) -> str:
    return str((minutes / 60).quantize(HOUR_PLACES))


async def make_next(call: EndpointCall) -> dict[str, Any]:
    """Answer ``make-next``: each variation, then each base, to make in a run
    that starts this week, by name, with what of what is needed the coming
    events are expected to sell, those events and the first day one needs its
    stock, the whole batches that make what it is short and the hours they
    take."""
    keys = (
        "kind",
        "item",
        "unit",
        "needed",
        "events",
        "for",
        "ready_on",
        "available",
        "curing",
        "planned",
        "short",
        "batches",
        "hours",
    )
    columns: dict[str, list[Any]] = {key: [] for key in keys}
    async with organization_session(call) as db:
        named = [
            (suggestion, await item_name(db, suggestion.item_id))
            for suggestion in (await plan(db, date.today())).suggestions
        ]
        named.sort(key=lambda each: (each[0].base, each[1].casefold()))
        for suggestion, name in named:
            columns["kind"].append("base" if suggestion.base else "product")
            columns["item"].append(name)
            columns["unit"].append(await unit_name(db, suggestion.item_id))
            for key in ("needed", "events", "available", "curing", "planned", "short"):
                columns[key].append(_amount(getattr(suggestion, key)))
            columns["for"].append(", ".join(suggestion.for_events) or None)
            columns["ready_on"].append(suggestion.ready_on and suggestion.ready_on.isoformat())
            columns["batches"].append(suggestion.batches)
            columns["hours"].append(_hours(suggestion.minutes))
    return columns


async def materials_to_order(call: EndpointCall) -> dict[str, Any]:
    """Answer ``materials-to-order``: each material the planned, started and
    suggested runs take more of than is available and on order, the soonest
    to order first. A supplier is named as the community's contacts name it,
    when Initiative answers."""
    keys = ("material", "unit", "supplier", "short", "packs", "pack_unit", "needed_on", "order_by")
    columns: dict[str, list[Any]] = {key: [] for key in keys}
    async with organization_session(call) as db:
        shortfalls = await materials_short(db, (await plan(db, date.today())).runs)
        suppliers = {s.supplier_contact_id for s in shortfalls if s.supplier_contact_id}
        try:
            parties = await recalls.parties(call.plugin.api, call.claims.community_ref, suppliers)
        except InitiativeUnavailable:
            parties = {}
        for shortfall in shortfalls:
            party = parties.get(shortfall.supplier_contact_id or 0)
            columns["material"].append(await item_name(db, shortfall.material_id))
            columns["unit"].append(await unit_name(db, shortfall.material_id))
            columns["supplier"].append(party.name if party else None)
            columns["short"].append(_amount(shortfall.short))
            pack = (
                None
                if shortfall.pack_unit_id is None
                else await db.get(Unit, shortfall.pack_unit_id)
            )
            columns["packs"].append(shortfall.packs)
            columns["pack_unit"].append(pack.name if pack else None)
            columns["needed_on"].append(shortfall.needed_on.isoformat())
            columns["order_by"].append(shortfall.order_by and shortfall.order_by.isoformat())
    return columns


def weekly_minutes(runs: Iterable[Run], today: date) -> list[tuple[Decimal, Decimal]]:
    """The minutes of planned and started runs, in the week of their
    deadline, and of suggested ones, in the week they start, in each of the
    :data:`HOURS_WEEKS` weeks from today."""
    weeks = [(Decimal(0), Decimal(0)) for _ in range(HOURS_WEEKS)]
    for run in runs:
        week = (max(run.needed_on, today) - today).days // WEEK
        if week < HOURS_WEEKS:
            planned, suggested = weeks[week]
            weeks[week] = (
                (planned, suggested + run.minutes)
                if run.suggested
                else (planned + run.minutes, suggested)
            )
    return weeks


async def hours_ahead(call: EndpointCall) -> dict[str, Any]:
    """Answer ``hours-ahead``: the hours of planned and started runs, and of
    suggested ones, in each of the next :data:`HOURS_WEEKS` weeks, each named
    by its first day."""
    today = date.today()
    async with organization_session(call) as db:
        weeks = weekly_minutes((await plan(db, today)).runs, today)
    return {
        "week": [(today + timedelta(weeks=week)).isoformat() for week in range(HOURS_WEEKS)],
        "planned": [_hours(planned) for planned, _ in weeks],
        "suggested": [_hours(suggested) for _, suggested in weeks],
    }


async def cost_to_make(call: EndpointCall) -> dict[str, Any]:
    """Answer ``cost-to-make``: each active product's variation with a
    completed run that made something, by name, with what one unit of its
    last such run cost and of the run before, the change between them, the
    price its store sells it for and the margin that leaves, in the
    organization's currency. Only a member who sees costs reads it."""
    keys = ("product", "last", "previous", "change", "price", "margin")
    columns: dict[str, list[Any]] = {key: [] for key in keys}
    async with organization_session(call) as db:
        made = await db.exec(
            select(col(ProductionRun.item_id), col(Adjustment.unit_cost))
            .join(Variation, col(Variation.id) == ProductionRun.item_id)
            .join(Product, col(Product.id) == Variation.product_id)
            .join(
                Adjustment,
                and_(
                    col(Adjustment.production_run_id) == ProductionRun.id,
                    col(Adjustment.production_run_line_id).is_(None),
                ),
            )
            .where(
                ProductionRun.status == RunStatus.COMPLETED,
                Product.status == ItemStatus.ACTIVE,
            )
            .order_by(col(ProductionRun.completed_on).desc(), col(ProductionRun.id).desc())
        )
        costs: dict[int, list[Decimal]] = defaultdict(list)
        for item_id, unit_cost in made.all():
            costs[item_id].append(unit_cost)
        prices = await db.exec(
            select(col(Listing.item_id), col(Listing.price))
            .where(col(Listing.item_id).in_(costs), col(Listing.price).is_not(None))
            .order_by(col(Listing.id).desc())
        )
        # The earliest listing's price, where several sell the variation.
        price_of = dict(prices.all())
        named = sorted(
            [(await item_name(db, item_id), item_id) for item_id in costs],
            key=lambda each: (each[0].casefold(), each[1]),
        )
        for name, item_id in named:
            last, *rest = costs[item_id]
            previous = rest[0] if rest else None
            price = price_of.get(item_id)
            columns["product"].append(name)
            columns["last"].append(_amount(last))
            columns["previous"].append(_amount(previous))
            columns["change"].append(None if previous is None else _amount(last - previous))
            columns["price"].append(_amount(price))
            columns["margin"].append(_amount((price - last) / price) if price else None)
        return {**columns, "currency": await currency(db)}


async def expiring_soon(call: EndpointCall) -> dict[str, Any]:
    """Answer ``expiring-soon``: the lots of materials, bases and products
    holding stock that expire soon, within their item's warning days, or have
    expired (``hoard.expiry``), the soonest first, with what is left of each
    and whether it is on hold."""
    today = date.today()
    keys = ("lot", "item", "unit", "expires_on", "days_left", "left", "on_hold")
    columns: dict[str, list[Any]] = {key: [] for key in keys}
    async with organization_session(call) as db:
        for each in await expiry.expiring(db, today):
            lot, on_hold = each.lot, each.on_hold
            expires_on = lot.expires_on or today
            columns["lot"].append(lot.number)
            columns["item"].append(await item_name(db, lot.item_id))
            columns["unit"].append(await unit_name(db, lot.item_id))
            columns["expires_on"].append(expires_on.isoformat())
            columns["days_left"].append((expires_on - today).days)
            columns["left"].append(_amount(lot.balance))
            columns["on_hold"].append(bool(on_hold))
    return columns


async def sales_by_week(call: EndpointCall) -> dict[str, Any]:
    """Answer ``sales-by-week``: what each variation that sold any sold in
    each of the last :data:`SALES_WEEKS` weeks, Monday to Sunday, this one
    included: by name, then week."""
    today = date.today()
    first = today - timedelta(days=today.weekday(), weeks=SALES_WEEKS - 1)
    weeks = [first + timedelta(weeks=week) for week in range(SALES_WEEKS)]
    columns: dict[str, list[Any]] = {"product": [], "week": [], "units": []}
    async with organization_session(call) as db:
        sales = await _sales(db, first)
        named = sorted(
            [(await item_name(db, item_id), item_id) for item_id in sales],
            key=lambda each: (each[0].casefold(), each[1]),
        )
    for name, item_id in named:
        for week in weeks:
            columns["product"].append(name)
            columns["week"].append(week.isoformat())
            columns["units"].append(_amount(_sold(sales[item_id], week, week + timedelta(weeks=1))))
    return columns
