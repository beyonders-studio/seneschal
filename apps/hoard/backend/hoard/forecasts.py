"""What the coming selling events are expected to sell, and each product's
share of it.

An event's sales are what sold in person at its store location
(``SellingEvent.store_location_id``) on the days it ran, matched when read,
so a moved event takes the sales of its new days. Its days are the dates, in
UTC as the store's order dates are, from when it starts to just before it
ends. Two events at one location on the same days each count both's sales.

A coming event's units (:func:`forecast`) are worked out from the past events
that sold something:

* **Its series:** the past events with its title once the words that are only
  digits, such as its year, are left out (:func:`series`). Each edition's
  units are scaled by how this event's attendance, tables and days compare
  with that edition's, for each of them both have, and averaged.
* **Failing that, every past event:** their units per attendee, per table and
  per day, for each of the three this event has, times this event's.

A coming event is planned for the top of its attendance range, so a range
holds extra for it; a past event counts the middle of its range.

Each variation's **share** of an event's units (:func:`shares`) is what it
sold at past events over what every variation still sold there did, so a
retired product's share goes to the others and the events' totals don't
fall. In both, a past event counts half as much for each
:data:`HALF_LIFE_DAYS` since it ended.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, timedelta
from decimal import Decimal

from sqlalchemy import and_, func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import orders
from hoard.records import Order, OrderLine, OrderStatus, SellingEvent, StoreLocation

#: The days after which a past event counts half as much.
HALF_LIFE_DAYS = 364

#: Taken from an event's end, so one ending at midnight ends the day before.
_JUST = timedelta(microseconds=1)

_WORD = re.compile(r"[^\W_]+")


def series(title: str) -> str:
    """The name an event's editions share: its title's words in lower case,
    without those that are only digits, such as its year."""
    return " ".join(word for word in _WORD.findall(title.casefold()) if not word.isdigit())


def days(event: SellingEvent) -> tuple[date, date]:
    """The first and last day ``event`` runs, in UTC."""
    first = event.starts_at.astimezone(UTC).date()
    return first, max(first, (event.ends_at - _JUST).astimezone(UTC).date())


def weight(ended: date, today: date) -> Decimal:
    """How much a past event that ended on ``ended`` counts."""
    return Decimal("0.5") ** (Decimal((today - ended).days) / HALF_LIFE_DAYS)


@dataclass(frozen=True)
class Past:
    """A past event that sold something, and how much it counts."""

    event: SellingEvent
    units: Decimal
    weight: Decimal


@dataclass(frozen=True)
class Coming:
    """A coming event: its title, the day its stock must be ready, and the
    units it is expected to sell."""

    title: str
    ready_on: date
    units: Decimal


def _size(event: SellingEvent, *, top: bool) -> tuple[Decimal | None, ...]:
    """An event's attendance, tables and days, None for one it has none of:
    its attendance the top of its range when ``top``, else its middle."""
    low, high = event.attendance_low, event.attendance_high
    if low is None or high is None:
        attendance = high if low is None else low
    else:
        attendance = high if top else Decimal(low + high) / 2
    first, last = days(event)
    return (
        None if attendance is None else Decimal(attendance),
        None if event.tables is None else Decimal(event.tables),
        Decimal((last - first).days + 1),
    )


def forecast(event: SellingEvent, past: Iterable[Past]) -> Decimal:
    """The units ``event`` is expected to sell, from ``past``; 0 with nothing
    to go by."""
    size = _size(event, top=True)
    past = list(past)
    editions = [each for each in past if series(each.event.title) == series(event.title)]
    if editions:
        scaled = Decimal(0)
        for each in editions:
            ratio = math.prod(
                (now / then)
                for now, then in zip(size, _size(each.event, top=False), strict=True)
                if now is not None and then
            )
            scaled += each.weight * each.units * ratio
        return scaled / sum((each.weight for each in editions), Decimal(0))
    # Per attendee, table and day: each of them this event has.
    sold = measured = Decimal(0)
    for each in past:
        then = [b for a, b in zip(size, _size(each.event, top=False), strict=True) if a is not None]
        known = [factor for factor in then if factor]
        if len(known) == len(then):
            sold += each.weight * each.units
            measured += each.weight * math.prod(known)
    if not measured:
        return Decimal(0)
    return sold / measured * math.prod(now for now in size if now is not None)


def shares(
    sold: Mapping[int, Mapping[int, Decimal]],
    weights: Mapping[int, Decimal],
    selling: Collection[int],
) -> dict[int, Decimal]:
    """Each item of ``selling``'s share of what past events sold: what it sold
    at each, by event id in ``sold``, times the event's weight, over the same
    for every item of ``selling``."""
    weighted: dict[int, Decimal] = defaultdict(Decimal)
    for event_id, items in sold.items():
        for item_id, quantity in items.items():
            if item_id in selling:
                weighted[item_id] += weights[event_id] * quantity
    total = sum(weighted.values(), Decimal(0))
    return {item_id: each / total for item_id, each in weighted.items()} if total > 0 else {}


async def sold_at(db: AsyncSession, events: Collection[int]) -> dict[int, dict[int, Decimal]]:
    """What each item sold at each of ``events``, by event id: what each line
    sells now on the orders sold in person, not wholesale nor cancelled, at
    the event's store location on its days, a bundle counted as its parts."""
    if not events:
        return {}
    first = func.date(func.timezone("UTC", col(SellingEvent.starts_at)))
    last = func.greatest(first, func.date(func.timezone("UTC", col(SellingEvent.ends_at) - _JUST)))
    rows = await db.exec(
        select(col(SellingEvent.id), col(OrderLine.item_id), func.sum(orders.SELLING))
        .join(StoreLocation, col(StoreLocation.id) == SellingEvent.store_location_id)
        .join(
            Order,
            and_(
                col(Order.store_id) == StoreLocation.store_id,
                col(Order.retail_location) == StoreLocation.external_id,
                col(Order.in_person).is_(True),
                col(Order.wholesale).is_(False),
                col(Order.status) != OrderStatus.CANCELLED,
                col(Order.ordered_on).between(first, last),
            ),
        )
        .join(OrderLine, col(OrderLine.order_id) == Order.id)
        .where(col(SellingEvent.id).in_(events), orders.ships_itself())
        .group_by(col(SellingEvent.id), col(OrderLine.item_id))
    )
    found: dict[int, dict[int, Decimal]] = defaultdict(dict)
    for event_id, item_id, quantity in rows.all():
        found[event_id][item_id] = Decimal(quantity)
    return found


async def outlook(
    db: AsyncSession, today: date, selling: Collection[int]
) -> tuple[list[Coming], dict[int, Decimal]]:
    """The selling events starting after ``today``, not cancelled, each with
    the day its stock must be ready and what it is expected to sell; and each
    item of ``selling``'s share of it."""
    events = (
        await db.exec(select(SellingEvent).where(col(SellingEvent.cancelled_at).is_(None)))
    ).all()
    ended = {
        event.id: event
        for event in events
        if event.store_location_id is not None and days(event)[1] < today
    }
    sold = await sold_at(db, ended)
    weights = {event_id: weight(days(ended[event_id])[1], today) for event_id in sold}
    past = [
        Past(ended[event_id], units, weights[event_id])
        for event_id, items in sold.items()
        if (units := sum(items.values(), Decimal(0))) > 0
    ]
    coming = [
        Coming(event.title, first - timedelta(event.prep_days or 0), forecast(event, past))
        for event in events
        if (first := days(event)[0]) > today
    ]
    return coming, shares(sold, weights, selling)
