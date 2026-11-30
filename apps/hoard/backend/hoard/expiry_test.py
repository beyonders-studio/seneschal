"""Expiry: warning days, where a lot stands, and the events upkeep records."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import update
from sqlmodel import col, select

from hoard import expiry
from hoard.expiry import Expiry
from hoard.records import (
    Category,
    CategoryKind,
    Lot,
    OrganizationSettings,
    OutboxEvent,
    Product,
)
from hoard.stock import add_product
from seneschal_core.db import WriteSession

TODAY = date(2026, 11, 29)


async def _category(db: WriteSession, kind: CategoryKind, warn_days: int | None) -> Category:
    category = Category(
        organization_id=db.organization_id,
        kind=kind,
        name=f"{kind} {warn_days}",
        warn_days=warn_days,
    )
    db.add(category)
    await db.flush()
    return category


async def _events(db: WriteSession, name: str) -> list[dict]:
    found = await db.exec(
        select(OutboxEvent).where(OutboxEvent.name == name).order_by(col(OutboxEvent.id))
    )
    return [event.payload for event in found]


def test_a_lot_expires_soon_within_its_days_and_has_expired_once_its_day_is_past():
    assert expiry.expiry(None, 30, TODAY) is None
    assert expiry.expiry(TODAY - timedelta(days=1), 30, TODAY) is Expiry.EXPIRED
    assert expiry.expiry(TODAY, 0, TODAY) is Expiry.EXPIRING
    assert expiry.expiry(TODAY + timedelta(days=30), 30, TODAY) is Expiry.EXPIRING
    assert expiry.expiry(TODAY + timedelta(days=31), 30, TODAY) is None
    assert expiry.expiry(TODAY + timedelta(days=1), 0, TODAY) is None


async def test_an_items_warning_days_are_its_own_else_its_categorys_else_the_organizations(
    db: WriteSession, material, base
):
    materials = await _category(db, CategoryKind.MATERIAL, 60)
    unset = await _category(db, CategoryKind.MATERIAL, None)
    products = await _category(db, CategoryKind.PRODUCT, 90)
    own = await material("Peel", category_id=materials.id, warn_days=14)
    by_category = await material("Cleanser", category_id=materials.id)
    by_default = await material("Gloves", category_id=unset.id)
    blend = await base("Blend", warn_days=0)
    _, serum = await add_product(db, Product(name="Serum", category_id=products.id))

    assert await expiry.warn_days(
        db, [own.id, by_category.id, by_default.id, blend.id, serum.id]
    ) == {own.id: 14, by_category.id: 60, by_default.id: 30, blend.id: 0, serum.id: 90}

    db.add(OrganizationSettings(organization_id=db.organization_id, warn_days=7))
    await db.flush()
    assert (await expiry.warn_days(db, [by_default.id])) == {by_default.id: 7}


async def test_only_a_lot_holding_stock_is_flagged(db: WriteSession, material, lot):
    peel = await material("Peel")
    soon = await lot(peel.id, "P-1", "2", expires_on=TODAY + timedelta(days=3))
    empty = await lot(peel.id, "P-2", "1", expires_on=TODAY - timedelta(days=3))
    empty.balance = 0

    assert expiry.lot_expiry(soon, 30, TODAY) is Expiry.EXPIRING
    assert expiry.lot_expiry(empty, 30, TODAY) is None


async def test_expiring_lists_the_lots_holding_stock_near_or_past_their_items_days(
    db: WriteSession, material, lot, hold
):
    peel = await material("Peel", warn_days=10)
    wax = await material("Wax", warn_days=90)
    past = await lot(peel.id, "P-1", "1", expires_on=TODAY - timedelta(days=2))
    near = await lot(peel.id, "P-2", "1", expires_on=TODAY + timedelta(days=10))
    await lot(peel.id, "P-3", "1", expires_on=TODAY + timedelta(days=11))
    await lot(peel.id, "P-4", "1")
    held = await lot(wax.id, "W-1", "1", expires_on=TODAY + timedelta(days=60))
    await hold(held)

    found = await expiry.expiring(db, TODAY)

    assert [(each.lot.id, each.days, each.on_hold) for each in found] == [
        (past.id, 10, False),
        (near.id, 10, False),
        (held.id, 90, True),
    ]


async def test_upkeep_records_each_lots_expiry_once_for_each_date_it_is_given(
    db: WriteSession, material, lot, hold
):
    peel = await material("Peel", warn_days=10)
    near = await lot(peel.id, "P-1", "2", expires_on=TODAY + timedelta(days=5))
    past = await lot(peel.id, "P-2", "1", expires_on=TODAY - timedelta(days=1))
    await lot(peel.id, "P-3", "1", expires_on=TODAY + timedelta(days=15))
    held = await lot(peel.id, "P-4", "1", expires_on=TODAY + timedelta(days=1))
    await hold(held)

    await expiry.upkeep(db, TODAY)
    await expiry.upkeep(db, TODAY)

    expiring, expired = await _events(db, "lot-expiring"), await _events(db, "lot-expired")
    assert [event["lot"] for event in expiring] == ["P-1"]
    assert expiring[0] == {
        "lot_id": near.id,
        "lot": "P-1",
        "item_id": peel.id,
        "item": "Peel",
        "location_id": near.location_id,
        "expires_on": str(TODAY + timedelta(days=5)),
        "days_left": 5,
        "left": "2.000000",
        "unit": "g",
    }
    assert [(event["lot"], event["days_left"]) for event in expired] == [("P-2", -1)]

    later = TODAY + timedelta(days=6)
    await expiry.upkeep(db, later)
    assert [event["lot"] for event in await _events(db, "lot-expiring")] == ["P-1", "P-3"]
    assert [event["lot"] for event in await _events(db, "lot-expired")] == ["P-2", "P-1"]

    moved = TODAY + timedelta(days=8)
    await db.execute(update(Lot).where(col(Lot.id) == past.id).values(expires_on=moved))
    await expiry.upkeep(db, later)
    assert [event["lot"] for event in await _events(db, "lot-expiring")] == ["P-1", "P-3", "P-2"]
