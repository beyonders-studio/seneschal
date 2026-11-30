"""Opening a lot: what is opened moves into a lot of its own, which expires
by its item's days after opening, is drawn first, and is traced."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlmodel import col, select

from hoard import opening, trace
from hoard.holds import HoldError
from hoard.opening import OpeningError, OpeningRefused
from hoard.records import (
    Adjustment,
    AdjustmentKind,
    DocumentLink,
    Item,
    Location,
    Lot,
    Product,
    PropertyDefinition,
    PropertyType,
    PropertyValue,
    RecordKind,
    Transfer,
)
from hoard.stock import add_product, adjust, draw_lots, on_hand, transfer
from hoard.trace import StepKind
from seneschal_core.db import WriteSession

DAY = date(2026, 11, 30)


async def _refused(db: WriteSession, lot: Lot, quantity: str = "1") -> OpeningError | HoldError:
    with pytest.raises(OpeningRefused) as refusal:
        await opening.open_lot(db, lot, Decimal(quantity), DAY)
    return refusal.value.code


def test_an_opened_lot_expires_on_the_earlier_of_its_lots_expiry_and_its_days_after_opening():
    later = DAY + timedelta(days=90)
    assert opening.expires_once_opened(later, DAY, 42) == DAY + timedelta(days=42)
    assert opening.expires_once_opened(DAY + timedelta(days=10), DAY, 42) == DAY + timedelta(
        days=10
    )
    assert opening.expires_once_opened(None, DAY, 42) == DAY + timedelta(days=42)
    assert opening.expires_once_opened(later, DAY, None) == later
    assert opening.expires_once_opened(None, DAY, None) is None
    # Nought: good only on the day it is opened.
    assert opening.expires_once_opened(later, DAY, 0) == DAY


async def test_an_items_days_after_opening_are_a_materials_a_bases_or_its_products(
    db: WriteSession, material, base
):
    adhesive = await material("Adhesive", open_days=42)
    gloves = await material("Gloves")
    blend = await base("Blend", open_days=7)
    _, serum = await add_product(db, Product(name="Serum", open_days=365))

    assert await opening.open_days(db, [adhesive.id, gloves.id, blend.id, serum.id]) == {
        adhesive.id: 42,
        gloves.id: None,
        blend.id: 7,
        serum.id: 365,
    }


async def test_opening_moves_some_of_a_lot_into_a_lot_of_its_own_at_its_cost(
    db: WriteSession, main: Location, material, lot
):
    adhesive = await material("Adhesive", open_days=42)
    sealed = await lot(adhesive.id, "A-1", "6", expires_on=DAY + timedelta(days=200), unit_cost="2")
    sealed.expiring_sent_for = sealed.expires_on
    db.add(sealed)
    batch = PropertyDefinition(
        organization_id=db.organization_id,
        kind=RecordKind.LOT,
        name="Batch",
        type=PropertyType.TEXT,
    )
    db.add(batch)
    await db.flush()
    db.add_all(
        [
            PropertyValue(
                organization_id=db.organization_id,
                definition_id=batch.id,
                lot_id=sealed.id,
                value="x",
            ),
            DocumentLink(organization_id=db.organization_id, file_id=41, lot_id=sealed.id),
        ]
    )
    await db.flush()

    opened = await opening.open_lot(db, sealed, Decimal(1), DAY)

    await db.refresh(sealed)
    assert (opened.number, opened.location_id, opened.dated_on) == (
        "A-1",
        main.id,
        sealed.dated_on,
    )
    assert (opened.opened_on, opened.opened_from_id) == (DAY, sealed.id)
    assert opened.expires_on == DAY + timedelta(days=42)
    # Warned of for the lot's expiry, not its own.
    assert opened.expiring_sent_for == sealed.expires_on
    assert (sealed.balance, opened.balance) == (5, 1)
    assert await on_hand(db, adhesive.id, main.id) == 6
    halves = (
        await db.exec(
            select(Adjustment)
            .where(Adjustment.kind == AdjustmentKind.OPENING)
            .order_by(col(Adjustment.change))
        )
    ).all()
    assert [(half.lot_id, half.change, half.unit_cost, half.dated_on) for half in halves] == [
        (sealed.id, -1, 2, DAY),
        (opened.id, 1, 2, DAY),
    ]
    assert len({half.transfer_id for half in halves}) == 1
    assert (await db.get_one(Item, adhesive.id, populate_existing=True)).average_cost == 2
    assert (
        await db.exec(select(PropertyValue.value).where(PropertyValue.lot_id == opened.id))
    ).all() == ["x"]
    assert (
        await db.exec(select(DocumentLink.file_id).where(DocumentLink.lot_id == opened.id))
    ).all() == [41]

    # Opening the rest of it leaves the lot empty, kept for its record.
    rest = await opening.open_lot(db, sealed, Decimal(5), DAY + timedelta(days=1))
    await db.refresh(sealed)
    assert (sealed.balance, rest.balance, rest.expires_on) == (0, 5, DAY + timedelta(days=43))


async def test_opening_is_refused_for_an_opened_lot_a_lot_on_hold_or_more_than_it_holds(
    db: WriteSession, material, lot, hold
):
    peel = await material("Peel")
    sealed = await lot(peel.id, "P-1", "3")
    held = await lot(peel.id, "P-2", "3")
    await hold(held)

    assert await _refused(db, sealed, "4") == OpeningError.OPEN_OVER_BALANCE
    assert await _refused(db, held) == HoldError.LOT_ON_HOLD
    opened = await opening.open_lot(db, sealed, Decimal(1), DAY)
    assert opened.expires_on is None
    assert await _refused(db, opened) == OpeningError.LOT_OPENED


async def test_what_is_used_comes_out_of_an_opened_lot_first_and_what_is_sent_out_last(
    db: WriteSession, main: Location, material, lot
):
    peel = await material("Peel")
    soon = await lot(peel.id, "P-1", "2", expires_on=DAY + timedelta(days=30))
    later = await lot(peel.id, "P-2", "2", expires_on=DAY + timedelta(days=90))
    opened = await opening.open_lot(db, later, Decimal(1), DAY)

    assert await draw_lots(db, peel.id, main.id, Decimal(2), {}) == [
        (opened.id, 1),
        (soon.id, 1),
    ]
    assert await draw_lots(db, peel.id, main.id, Decimal(4), {}, opened_first=False) == [
        (soon.id, 2),
        (later.id, 1),
        (opened.id, 1),
    ]


async def test_an_opening_is_undone_while_nothing_else_names_its_lot(
    db: WriteSession, main: Location, material, lot
):
    peel = await material("Peel", open_days=30)
    sealed = await lot(peel.id, "P-1", "3")
    opened = await opening.open_lot(db, sealed, Decimal(1), DAY)
    assert await opening.undoable(db, opened)
    assert not await opening.undoable(db, sealed)

    with pytest.raises(OpeningRefused) as refusal:
        await opening.undo(db, sealed)
    assert refusal.value.code == OpeningError.LOT_NOT_OPENED

    await opening.undo(db, opened)

    await db.refresh(sealed)
    assert sealed.balance == 3
    assert (await db.exec(select(Lot.id).where(Lot.item_id == peel.id))).all() == [sealed.id]
    assert (
        await db.exec(select(Adjustment.id).where(Adjustment.kind == AdjustmentKind.OPENING))
    ).all() == []
    assert (await db.exec(select(Transfer.id))).all() == []

    # Once it is drawn on, it stays.
    again = await opening.open_lot(db, sealed, Decimal(1), DAY)
    await adjust(
        db,
        Adjustment(
            item_id=peel.id,
            location_id=main.id,
            lot_id=again.id,
            kind=AdjustmentKind.MANUAL,
            dated_on=DAY,
            change=Decimal("-0.5"),
            unit_cost=Decimal(0),
        ),
    )
    await db.flush()
    assert not await opening.undoable(db, again)
    with pytest.raises(OpeningRefused) as refusal:
        await opening.undo(db, again)
    assert refusal.value.code == OpeningError.OPENED_LOT_USED


async def test_a_trace_follows_an_opening_and_an_opened_lot_stays_opened_where_it_moves(
    db: WriteSession, main: Location, material, lot
):
    peel = await material("Peel")
    sealed = await lot(peel.id, "P-1", "3")
    opened = await opening.open_lot(db, sealed, Decimal(2), DAY)
    room = Location(organization_id=db.organization_id, name="Room 1")
    db.add(room)
    await db.flush()
    await transfer(db, peel.id, main.id, room.id, Decimal(2), lot_id=opened.id, dated_on=DAY)
    moved = (await db.exec(select(Lot).where(Lot.location_id == room.id))).one()

    forward = await trace.forward(db, sealed.id)
    back = await trace.back(db, moved.id)

    assert [(s.level, s.kind, s.lot_id, s.made_lot_id, s.contact_id) for s in forward.steps] == [
        (1, StepKind.OPENING, sealed.id, opened.id, None),
        (2, StepKind.TRANSFER, opened.id, moved.id, None),
    ]
    assert [(s.level, s.kind, s.lot_id, s.made_lot_id) for s in back.steps] == [
        (1, StepKind.TRANSFER, opened.id, moved.id),
        (2, StepKind.OPENING, sealed.id, opened.id),
    ]
    assert (moved.opened_on, moved.opened_from_id) == (DAY, sealed.id)
