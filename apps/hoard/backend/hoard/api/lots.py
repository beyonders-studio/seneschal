"""Lots, each on a page of its own: what it is a lot of, what is left of it,
and its open hold. Its trace (``hoard.api.trace``), holds
(``hoard.api.holds``) and documents (``hoard.api.documents``) are read from
their own areas. Some of a lot is opened into a lot of its own here, and that
undone (``hoard.opening``)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import opening
from hoard.api import items
from hoard.api.adjustments import AdjustmentItem, describe_items
from hoard.api.properties import values_of
from hoard.api.settings import found
from hoard.expiry import lot_expiry, warn_days
from hoard.opening import OpeningRefused
from hoard.records import Hold, Lot, RecordKind, Variation
from seneschal_core.api import OrganizationSessionDep, WriteSessionDep, refuse

router = APIRouter(prefix="/lots", tags=["lots"])

_READ: dict[int | str, dict[str, Any]] = {
    401: {"description": "NOT_AUTHENTICATED"},
    404: {"description": "NOT_FOUND"},
}


class LotHoldRead(BaseModel):
    """A lot's open hold."""

    id: int
    reason_id: int
    #: The day before which it is not released.
    ready_on: date | None
    notes: str | None
    #: The production run that put it on hold, curing.
    run_id: int | None
    #: The order it was placed from.
    order_id: int | None
    #: The hold whose lot this one's was made from.
    from_hold_id: int | None
    created_at: datetime
    created_by: str | None


class LotRead(items.ItemLotRead, items.ItemStamps):
    """A lot, with what it is a lot of and its open hold."""

    item: AdjustmentItem
    #: The product a variation's lot is of, whose page lists it.
    product_id: int | None
    #: The purchase line that received it.
    purchase_line_id: int | None
    hold: LotHoldRead | None
    #: How many days its item keeps once opened; null for no limit beyond
    #: its expiry.
    open_days: int | None
    #: Whether it is an opened lot whose opening may be undone: nothing but
    #: the opening names it.
    opening_undoable: bool


@router.get("/{lot_id}", responses=_READ)
async def read_lot(lot_id: int, db: OrganizationSessionDep) -> LotRead:
    """A lot, with what it is a lot of and its open hold."""
    return await _read(db, await found(db, Lot, lot_id))


async def _read(db: AsyncSession, lot: Lot) -> LotRead:
    lot_id = lot.id
    hold = (
        await db.exec(select(Hold).where(Hold.lot_id == lot_id, col(Hold.ended).is_(None)))
    ).first()
    variation = await db.get(Variation, lot.item_id)
    [item] = (await describe_items(db, [lot.item_id])).values()
    properties = (await values_of(db, RecordKind.LOT, [lot_id]))[lot_id]
    days = (await warn_days(db, [lot.item_id]))[lot.item_id]
    expires = lot_expiry(lot, days, date.today())
    return LotRead.model_validate(
        {
            **items.lot_read(lot, hold is not None, properties, expires).model_dump(),
            **lot.model_dump(include={"created_at", "created_by", "updated_at", "updated_by"}),
            "item": item,
            "product_id": variation.product_id if variation is not None else None,
            "purchase_line_id": lot.purchase_line_id,
            "hold": None if hold is None else hold.model_dump(),
            "open_days": (await opening.open_days(db, [lot.item_id])).get(lot.item_id),
            "opening_undoable": await opening.undoable(db, lot),
        }
    )


class LotOpen(BaseModel):
    """Some of a lot opened, into a lot of its own."""

    quantity: items.Positive
    #: Today when not given.
    opened_on: date | None = None


@router.post(
    "/{lot_id}/open",
    status_code=status.HTTP_201_CREATED,
    responses={**_READ, 409: {"description": "LOT_OPENED, LOT_ON_HOLD, OPEN_OVER_BALANCE"}},
)
async def open_lot(lot_id: int, body: LotOpen, db: WriteSessionDep) -> LotRead:
    """Open some of a lot (a bottle of several, say) into a lot of its own at
    the same location, which expires by its item's days after opening, and
    answer that lot."""
    lot = await found(db, Lot, lot_id)
    try:
        opened = await opening.open_lot(db, lot, body.quantity, body.opened_on or date.today())
    except OpeningRefused as refused:
        raise refuse(status.HTTP_409_CONFLICT, refused.code) from None
    await db.commit()
    return await _read(db, opened)


@router.delete(
    "/{lot_id}/opening",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_READ, 409: {"description": "LOT_NOT_OPENED, OPENED_LOT_USED"}},
)
async def undo_lot_opening(lot_id: int, db: WriteSessionDep) -> None:
    """Undo opening a lot, while nothing but its opening names it: its stock
    goes back into the lot it was opened from, and it goes."""
    lot = await found(db, Lot, lot_id)
    try:
        await opening.undo(db, lot)
    except OpeningRefused as refused:
        raise refuse(status.HTTP_409_CONFLICT, refused.code) from None
    await db.commit()
