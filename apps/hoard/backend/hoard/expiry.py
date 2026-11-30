"""Expiry: which lots expire soon, and the events that say so.

A lot **expires soon** while its expiry falls within its item's **warning
days** of today, and has **expired** once that day is past; a lot that
expires today is still usable (``hoard.summary``). An item's warning days are
its own (a material's, a base's or a variation's product's), else its
category's, else the organization's (:attr:`OrganizationSettings.warn_days`,
:data:`~hoard.records.DEFAULT_WARN_DAYS` until it is set). Nought warns only
once a lot has expired.

On ``upkeep`` (:func:`upkeep`), each lot holding stock records
``lot-expiring`` once it expires soon and ``lot-expired`` once it has expired,
each once for each expiry the lot is given (:attr:`Lot.expiring_sent_for`,
:attr:`Lot.expired_sent_for`), so a lot given a new expiry is warned of
again. A lot on hold records neither, since it is kept from use already.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Date, Subquery, func, literal, union_all, update
from sqlalchemy import select as sa_select
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import events
from hoard.events import Event, EventName, item_name
from hoard.holds import held_lots
from hoard.records import (
    DEFAULT_WARN_DAYS,
    PLACES,
    Base,
    Category,
    Lot,
    Material,
    OrganizationSettings,
    Product,
    Variation,
)
from hoard.reports import unit_name
from seneschal_core.db import WriteSession


class Expiry(StrEnum):
    """Where a lot stands against its expiry, when it is near or past."""

    #: Its expiry is within its item's warning days.
    EXPIRING = "expiring"
    #: Its expiry has passed.
    EXPIRED = "expired"


def expiry(expires_on: date | None, days: int, today: date) -> Expiry | None:
    """Where a lot expiring on ``expires_on`` stands ``today``, its item
    warning ``days`` ahead: nothing for a lot that doesn't expire, or isn't
    near."""
    if expires_on is None:
        return None
    if expires_on < today:
        return Expiry.EXPIRED
    if expires_on <= today + timedelta(days=days):
        return Expiry.EXPIRING
    return None


def lot_expiry(lot: Lot, days: int, today: date) -> Expiry | None:
    """Where ``lot`` stands ``today``, as pages flag it, its item warning
    ``days`` ahead: nothing for a lot that holds no stock."""
    return expiry(lot.expires_on, days, today) if lot.balance > 0 else None


def warning_days() -> Subquery:
    """Every item's warning days, as ``item_id`` and ``days``."""
    default = func.coalesce(
        sa_select(col(OrganizationSettings.warn_days)).limit(1).scalar_subquery(),
        DEFAULT_WARN_DAYS,
    )
    materials = sa_select(
        col(Material.id).label("item_id"),
        func.coalesce(Material.warn_days, Category.warn_days, default).label("days"),
    ).outerjoin(Category, col(Category.id) == Material.category_id)
    bases = sa_select(
        col(Base.id).label("item_id"),
        func.coalesce(Base.warn_days, Category.warn_days, default).label("days"),
    ).outerjoin(Category, col(Category.id) == Base.category_id)
    variations = (
        sa_select(
            col(Variation.id).label("item_id"),
            func.coalesce(Product.warn_days, Category.warn_days, default).label("days"),
        )
        .join(Product, col(Product.id) == Variation.product_id)
        .outerjoin(Category, col(Category.id) == Product.category_id)
    )
    return union_all(materials, bases, variations).subquery("warning_days")


async def warn_days(db: AsyncSession, item_ids: Iterable[int]) -> dict[int, int]:
    """Each item's warning days."""
    ids = list(set(item_ids))
    if not ids:
        return {}
    days = warning_days()
    found = await db.execute(sa_select(days.c.item_id, days.c.days).where(days.c.item_id.in_(ids)))
    return {item_id: held for item_id, held in found.all()}


@dataclass(frozen=True)
class Expiring:
    """A lot holding stock that expires soon or has expired."""

    lot: Lot
    #: Its item's warning days.
    days: int
    on_hold: bool


async def expiring(db: AsyncSession, today: date) -> list[Expiring]:
    """The lots holding stock that expire soon or have expired, by
    ``today``, the soonest first."""
    days = warning_days()
    found = await db.execute(
        sa_select(Lot, days.c.days, col(Lot.id).in_(held_lots()))
        .join(days, days.c.item_id == Lot.item_id)
        .where(
            col(Lot.balance) > 0,
            col(Lot.expires_on) <= literal(today, Date) + days.c.days,
        )
        .order_by(col(Lot.expires_on), col(Lot.id))
    )
    return [Expiring(lot, held, bool(on_hold)) for lot, held, on_hold in found.all()]


async def lot_event(db: AsyncSession, name: EventName, lot: Lot, today: date) -> Event:
    """``name``, ``lot-expiring`` or ``lot-expired``, about ``lot`` as it
    stands ``today``."""
    expires_on = lot.expires_on or today
    payload: dict[str, Any] = {
        "lot_id": lot.id,
        "lot": lot.number,
        "item_id": lot.item_id,
        "item": await item_name(db, lot.item_id),
        "location_id": lot.location_id,
        "expires_on": expires_on.isoformat(),
        "days_left": (expires_on - today).days,
        "left": str(Decimal(lot.balance).quantize(PLACES)),
        "unit": await unit_name(db, lot.item_id),
    }
    return Event(name, payload)


async def upkeep(db: WriteSession, today: date | None = None) -> None:
    """Record ``lot-expiring`` and ``lot-expired`` once for each lot holding
    stock whose expiry has come near or passed since they were last recorded
    for it, the soonest first; a lot on hold records neither."""
    today = today or date.today()
    days = warning_days()
    due = (
        sa_select(Lot)
        .join(days, days.c.item_id == Lot.item_id)
        .where(col(Lot.balance) > 0, col(Lot.id).not_in(held_lots()))
        .order_by(col(Lot.expires_on), col(Lot.id))
        .execution_options(populate_existing=True)
    )
    for name, sent, near in (
        (
            EventName.LOT_EXPIRED,
            Lot.expired_sent_for,
            col(Lot.expires_on) < today,
        ),
        (
            EventName.LOT_EXPIRING,
            Lot.expiring_sent_for,
            (col(Lot.expires_on) >= today)
            & (col(Lot.expires_on) <= literal(today, Date) + days.c.days),
        ),
    ):
        found = await db.execute(due.where(near, col(sent).is_distinct_from(col(Lot.expires_on))))
        for lot in found.scalars().all():
            # A statement, not a change to the lot, so nobody is recorded as changing it.
            await db.execute(
                update(Lot).where(col(Lot.id) == lot.id).values({col(sent): lot.expires_on})
            )
            await events.record(db, await lot_event(db, name, lot, today))
    await db.flush()
