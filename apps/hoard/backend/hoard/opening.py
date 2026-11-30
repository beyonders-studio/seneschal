"""Opening a lot: keeping what is opened of it apart from what is still sealed.

Hoard counts lots, not bottles, so **opening** (:func:`open_lot`) moves some
of a lot (one bottle of six, say) into a lot of its own at the same location.
The opened lot has the same number, dates, notes, allergens, properties and
documents, the day it was opened (:attr:`Lot.opened_on`) and the lot it was
opened from (:attr:`Lot.opened_from_id`). The move is a pair of ``opening``
adjustments, paired as a transfer's are, at the item's average cost, which it
leaves as it was (``hoard.costing``); a trace follows it from the lot to the
opened one and back (``hoard.trace``).

An item keeps for so many **days after opening** (``open_days``: a
material's, a base's, or a variation's product's). An opened lot expires on
the earlier of its lot's expiry and the day it was opened plus those days,
fixed when it is opened, as the date written on an opened jar is; with no
days, on its lot's. Warnings, picking and what is usable read that expiry as
they read any lot's, and what is used is drawn from an opened lot before a
sealed one (``hoard.stock.draw_lots``).

An opening is **undone** (:func:`undo`) while nothing but the opening names
the opened lot: its stock goes back into the lot it was opened from, and the
opened lot goes.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import delete, union_all
from sqlalchemy import select as sa_select
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import costing
from hoard.holds import HoldError, held_lots
from hoard.records import (
    Adjustment,
    AdjustmentKind,
    Base,
    Hold,
    Item,
    Lot,
    Material,
    Product,
    ProductionRunLine,
    ShipmentLine,
    StocktakeRow,
    Transfer,
    Variation,
)
from hoard.stock import copy_lot
from seneschal_core.db import WriteSession


class OpeningError(StrEnum):
    """Why opening a lot, or undoing it, was refused: codes pages translate."""

    #: The lot is an opened lot already.
    LOT_OPENED = "LOT_OPENED"
    #: More is opened than the lot holds.
    OPEN_OVER_BALANCE = "OPEN_OVER_BALANCE"
    #: The lot was not opened from another.
    LOT_NOT_OPENED = "LOT_NOT_OPENED"
    #: Something besides its opening names the opened lot: a draw, a move, a
    #: hold or a count.
    OPENED_LOT_USED = "OPENED_LOT_USED"


class OpeningRefused(Exception):
    def __init__(self, code: OpeningError | HoldError) -> None:
        super().__init__(code.value)
        self.code = code


async def open_days(db: AsyncSession, item_ids: Iterable[int]) -> dict[int, int | None]:
    """How many days each item keeps once opened; None for no limit."""
    ids = list(set(item_ids))
    if not ids:
        return {}
    days = union_all(
        sa_select(col(Material.id).label("item_id"), col(Material.open_days).label("days")),
        sa_select(col(Base.id).label("item_id"), col(Base.open_days).label("days")),
        sa_select(col(Variation.id).label("item_id"), col(Product.open_days).label("days")).join(
            Product, col(Product.id) == Variation.product_id
        ),
    ).subquery("open_days")
    found = await db.execute(sa_select(days.c.item_id, days.c.days).where(days.c.item_id.in_(ids)))
    return {item_id: held for item_id, held in found.all()}


def expires_once_opened(expires_on: date | None, opened_on: date, days: int | None) -> date | None:
    """When a lot expiring on ``expires_on`` expires once opened on
    ``opened_on``, its item keeping ``days`` after opening."""
    if days is None:
        return expires_on
    after = opened_on + timedelta(days=days)
    return after if expires_on is None else min(expires_on, after)


async def _lock(db: WriteSession, lot: Lot) -> None:
    """Lock ``lot``'s item, which keeps two changes to its stock from both
    counting what is there, and read ``lot`` afresh."""
    await db.exec(select(Item.id).where(Item.id == lot.item_id).with_for_update())
    await db.refresh(lot)


async def open_lot(db: WriteSession, lot: Lot, quantity: Decimal, opened_on: date) -> Lot:
    """Open ``quantity`` of ``lot`` on ``opened_on``, into a lot of its own,
    which this returns. Refused for an opened lot, a lot on hold, or more
    than the lot holds."""
    await _lock(db, lot)
    if lot.opened_on is not None:
        raise OpeningRefused(OpeningError.LOT_OPENED)
    if (
        await db.exec(select(Lot.id).where(col(Lot.id).in_(held_lots()), Lot.id == lot.id))
    ).first():
        raise OpeningRefused(HoldError.LOT_ON_HOLD)
    if quantity > lot.balance:
        raise OpeningRefused(OpeningError.OPEN_OVER_BALANCE)
    days = (await open_days(db, [lot.item_id])).get(lot.item_id)
    opened = await copy_lot(
        db,
        lot,
        opened_on=opened_on,
        opened_from_id=lot.id,
        expires_on=expires_once_opened(lot.expires_on, opened_on, days),
        # Each is the expiry its event was recorded for, so the opened lot is
        # warned of again only when its own differs (``hoard.expiry``).
        expiring_sent_for=lot.expiring_sent_for,
        expired_sent_for=lot.expired_sent_for,
    )
    pair = Transfer(organization_id=db.organization_id)
    db.add(pair)
    await db.flush()
    for at, change in ((lot, -quantity), (opened, quantity)):
        db.add(
            Adjustment(
                organization_id=db.organization_id,
                item_id=lot.item_id,
                location_id=lot.location_id,
                lot_id=at.id,
                kind=AdjustmentKind.OPENING,
                dated_on=opened_on,
                change=change,
                transfer_id=pair.id,
            )
        )
    await db.flush()
    await costing.rederive(db, lot.item_id)
    await db.refresh(opened)
    return opened


async def undoable(db: AsyncSession, lot: Lot) -> bool:
    """Whether ``lot`` is an opened lot that nothing but its opening names."""
    if lot.opened_on is None:
        return False
    named = [
        select(Adjustment.id).where(
            Adjustment.lot_id == lot.id, Adjustment.kind != AdjustmentKind.OPENING
        ),
        select(ProductionRunLine.id).where(ProductionRunLine.lot_id == lot.id),
        select(ShipmentLine.id).where(ShipmentLine.lot_id == lot.id),
        select(Hold.id).where(Hold.lot_id == lot.id),
        select(StocktakeRow.id).where(StocktakeRow.lot_id == lot.id),
    ]
    for query in named:
        if (await db.exec(query.limit(1))).first() is not None:
            return False
    return True


async def undo(db: WriteSession, opened: Lot) -> None:
    """Undo opening ``opened``: its stock goes back into the lot it was
    opened from, and it goes. Refused for a lot not opened from another, or
    one that something besides its opening names."""
    await _lock(db, opened)
    if opened.opened_on is None:
        raise OpeningRefused(OpeningError.LOT_NOT_OPENED)
    if not await undoable(db, opened):
        raise OpeningRefused(OpeningError.OPENED_LOT_USED)
    pairs = select(Adjustment.transfer_id).where(
        Adjustment.lot_id == opened.id, Adjustment.kind == AdjustmentKind.OPENING
    )
    # A pair's adjustments go with it.
    await db.execute(delete(Transfer).where(col(Transfer.id).in_(pairs)))
    await db.execute(delete(Lot).where(col(Lot.id) == opened.id))
    await costing.rederive(db, opened.item_id)
