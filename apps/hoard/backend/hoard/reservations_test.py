"""Reservations: what a store's draft orders hold, where, and until when."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlmodel import col, select

from hoard import listings, reservations, summary
from hoard.channels import StoreDraft, StoreLine
from hoard.records import (
    Channel,
    Location,
    Product,
    Recipe,
    RecipeLine,
    Reservation,
    Store,
    StoreLocation,
)
from hoard.stock import add_product
from seneschal_core.db import WriteSession


@pytest.fixture
async def store(db: WriteSession) -> Store:
    store = Store(organization_id=db.organization_id, channel=Channel.SHOPIFY, connected=True)
    db.add(store)
    await db.flush()
    return store


@pytest.fixture
def noted(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The items whose listings were noted, in turn."""
    found: list[int] = []

    async def note_changed(_db: WriteSession, item_id: int) -> None:
        found.append(item_id)

    monkeypatch.setattr(listings, "note_changed", note_changed)
    return found


def _line(variant: str, quantity: str) -> StoreLine:
    return StoreLine(
        id=f"l-{variant}",
        title=variant,
        quantity=Decimal(quantity),
        price=Decimal(0),
        variant_id=variant,
    )


async def _held(db: WriteSession) -> list[tuple[str, int, int, Decimal]]:
    """What the store's drafts hold, but those at none."""
    found = await db.exec(
        select(
            Reservation.external_id,
            Reservation.item_id,
            Reservation.location_id,
            Reservation.quantity,
        )
        .where(Reservation.quantity > 0)
        .order_by(col(Reservation.external_id), col(Reservation.item_id))
    )
    return [tuple(row) for row in found.all()]


async def test_a_draft_holds_its_lines_parts_at_the_stores_first_mapped_location(
    db: WriteSession, main: Location, store: Store, noted: list[int]
):
    back_room = Location(organization_id=db.organization_id, name="Back room")
    db.add(back_room)
    await db.flush()
    for external_id, at in (("market", None), ("loc-2", back_room), ("loc-1", main)):
        db.add(
            StoreLocation(
                organization_id=db.organization_id,
                store_id=store.id,
                external_id=external_id,
                location_id=None if at is None else at.id,
            )
        )
    _, tea = await add_product(db, Product(name="Tea"))
    _, cup = await add_product(db, Product(name="Cup"))
    box, tea_set = await add_product(db, Product(name="Tea set", bundle=True))
    recipe = Recipe(organization_id=db.organization_id, product_id=box.id)
    db.add(recipe)
    await db.flush()
    db.add(
        RecipeLine(
            organization_id=db.organization_id,
            recipe_id=recipe.id,
            item_id=cup.id,
            quantity=Decimal(2),
            written=Decimal(2),
        )
    )
    await db.flush()
    items = {"v-tea": tea.id, "v-set": tea_set.id}

    async def item_of(line: StoreLine) -> int | None:
        return items.get(line.variant_id or "")

    until = datetime.now(UTC) + timedelta(days=1)
    draft = StoreDraft(
        id="d-1",
        lines=(_line("v-tea", "2"), _line("v-set", "1"), _line("v-unknown", "5")),
        reserved_until=until,
    )
    assert await reservations.keep(db, store, "d-1", draft, item_of)

    # The set holds its cups, and the line Hoard doesn't know holds nothing.
    assert await _held(db) == [
        ("d-1", item, back_room.id, Decimal(quantity))
        for item, quantity in sorted(((tea.id, 2), (cup.id, 2)))
    ]
    assert (await summary.stock_at(db, cup.id, back_room.id)).committed == 2
    assert noted == sorted((tea.id, cup.id))
    assert await reservations.drafts(db, store) == ["d-1"]
    # Kept again as it is, nothing changes.
    assert not await reservations.keep(db, store, "d-1", draft, item_of)


async def test_a_draft_no_longer_open_or_reserving_holds_nothing(
    db: WriteSession, store: Store, noted: list[int]
):
    _, tea = await add_product(db, Product(name="Tea"))

    async def item_of(_line: StoreLine) -> int | None:
        return tea.id

    now = datetime.now(UTC)
    reserving = StoreDraft(
        id="d-1", lines=(_line("v-tea", "2"),), reserved_until=now + timedelta(hours=1)
    )
    for ended in (
        StoreDraft(
            id="d-1", lines=reserving.lines, reserved_until=reserving.reserved_until, open=False
        ),
        StoreDraft(id="d-1", lines=reserving.lines),
        None,
    ):
        assert await reservations.keep(db, store, "d-1", reserving, item_of, now)
        assert await reservations.keep(db, store, "d-1", ended, item_of, now)
        assert await _held(db) == []
    # Nor one whose moment has passed.
    later = now + timedelta(hours=2)
    assert not await reservations.keep(db, store, "d-1", reserving, item_of, later)
    assert not await reservations.end(db, store, "d-1")


async def test_a_copy_of_a_draft_older_than_the_one_kept_changes_nothing(
    db: WriteSession, main: Location, store: Store, noted: list[int]
):
    _, tea = await add_product(db, Product(name="Tea"))

    async def item_of(_line: StoreLine) -> int | None:
        return tea.id

    now = datetime.now(UTC)
    until = now + timedelta(days=1)

    def copy(quantity: str, minutes_ago: int) -> StoreDraft:
        return StoreDraft(
            id="d-1",
            lines=(_line("v-tea", quantity),),
            reserved_until=until,
            updated_at=now - timedelta(minutes=minutes_ago),
        )

    assert await reservations.keep(db, store, "d-1", copy("2", 10), item_of)
    assert not await reservations.keep(db, store, "d-1", copy("5", 20), item_of)
    assert await _held(db) == [("d-1", tea.id, main.id, Decimal(2))]
    # Ended once its order is copied in, a copy read before then, as the
    # reconcile's may be, holds nothing again; nor does one of a draft deleted.
    assert await reservations.end(db, store, "d-1")
    assert not await reservations.keep(db, store, "d-1", copy("2", 1), item_of)
    assert await _held(db) == []
    assert await reservations.keep(db, store, "d-2", copy("1", 5), item_of)
    assert await reservations.keep(db, store, "d-2", None, item_of)
    assert not await reservations.keep(db, store, "d-2", copy("1", 1), item_of)
    assert await _held(db) == []


async def test_a_reservation_past_its_moment_counts_nothing_and_ends_lapsed(
    db: WriteSession, main: Location, store: Store, noted: list[int]
):
    _, tea = await add_product(db, Product(name="Tea"))
    _, mug = await add_product(db, Product(name="Mug"))
    now = datetime.now(UTC)
    for draft_id, item, until in (
        ("d-1", tea, now + timedelta(days=1)),
        ("d-2", mug, now - timedelta(minutes=1)),
    ):
        db.add(
            Reservation(
                organization_id=db.organization_id,
                store_id=store.id,
                external_id=draft_id,
                item_id=item.id,
                location_id=main.id,
                quantity=Decimal(3),
                reserved_until=until,
            )
        )
    await db.flush()

    # What has lapsed counts nothing, though the reconcile hasn't ended it yet.
    assert (await summary.stock_at(db, mug.id)).committed == 0
    assert (await summary.stock_at(db, tea.id)).committed == 3
    assert await reservations.drafts(db, store) == ["d-1"]

    await reservations.end_lapsed(db, store)
    assert await _held(db) == [("d-1", tea.id, main.id, Decimal(3))]
    assert noted == [mug.id]
