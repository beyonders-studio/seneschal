"""Reservations: what a store's draft orders reserve. A draft that reserves
its items' stock until a moment takes that stock out of what the store
sells, so Hoard commits it too, until then, at the Hoard location the store's
first mapped location sells from, and tells the store it may sell the rest.

Each draft is kept as the store has it now (:func:`keep`), from its webhooks
and the reconcile (``hoard.sync``): what its lines sell, a bundle as its
recipe's parts, each item once (:class:`~hoard.records.Reservation`). A
draft no longer open, completed into an order or deleted, or one no longer
reserving, holds nothing, and one completed into an order ends as that
order is copied in, so that its stock is never held twice. What is reserved
counts until its moment, as the summary reads the time (``hoard.summary``),
so nothing goes stale; the reconcile ends those past it (:func:`end_lapsed`).
One a draft no longer makes stays at none until then, with when the store
last changed the draft, so that a copy of the draft read before that, as
the reconcile's may be, changes nothing. Whatever starts, changes or ends a
reservation notes its items for their listings (``hoard.listings``).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func
from sqlmodel import col, select

from hoard import listings, recipes, units
from hoard.channels import StoreDraft, StoreLine
from hoard.records import Product, Recipe, Reservation, Store, StoreLocation, Variation
from hoard.stock import main_location
from seneschal_core.db import WriteSession

#: The item a draft's line sells, through its listing; None for none.
ItemOf = Callable[[StoreLine], Awaitable[int | None]]


async def _location(db: WriteSession, store: Store) -> int:
    """Where the store's drafts reserve stock: its first mapped location, or
    the main location."""
    found = await db.exec(
        select(StoreLocation.location_id)
        .where(StoreLocation.store_id == store.id, col(StoreLocation.location_id).is_not(None))
        .order_by(col(StoreLocation.id))
        .limit(1)
    )
    location_id = found.first()
    return location_id if location_id is not None else (await main_location(db)).id


async def _parts(db: WriteSession, item_id: int, quantity: Decimal) -> list[tuple[int, Decimal]]:
    """What ``quantity`` of an item holds: a bundle's variation, its recipe's
    parts, each its share; any other item, itself."""
    variation = await db.get(Variation, item_id)
    if variation is None or not (await db.get_one(Product, variation.product_id)).bundle:
        return [(item_id, quantity)]
    recipe = (
        await db.exec(select(Recipe).where(Recipe.product_id == variation.product_id))
    ).first()
    if recipe is None:
        return [(item_id, quantity)]
    return [
        (line.item_id, units.scaled(quantity, units.each(line.quantity, recipe.batch_quantity)))
        for line in (await recipes.lines_of(db, [recipe.id]))[recipe.id]
    ]


async def _set(
    db: WriteSession,
    store: Store,
    draft_id: str,
    wanted: dict[int, Decimal],
    until: datetime | None,
    stamp: datetime | None,
) -> bool:
    """Make the draft's reservations ``wanted``, by item, until ``until``, as
    the store had the draft at ``stamp``, noting the items whose changed; one
    no longer wanted stays at none until its moment. Nothing changes when the
    store changed the draft after ``stamp``. The draft's reservations are
    locked until the work commits, so that another copy of it waits, then
    finds whether it is older. Answers whether any changed."""
    held = (
        await db.exec(
            select(Reservation)
            .where(Reservation.store_id == store.id, Reservation.external_id == draft_id)
            .with_for_update()
        )
    ).all()
    if stamp is not None and any(
        reservation.store_updated_at is not None and reservation.store_updated_at > stamp
        for reservation in held
    ):
        return False
    location_id = await _location(db, store) if wanted else None
    changed: set[int] = set()
    for reservation in held:
        quantity = wanted.pop(reservation.item_id, Decimal(0))
        now = (reservation.quantity, reservation.location_id, reservation.reserved_until)
        kept = (
            (quantity, location_id, until)
            if quantity > 0 and location_id is not None and until is not None
            else (Decimal(0), reservation.location_id, reservation.reserved_until)
        )
        if now != kept:
            reservation.quantity, reservation.location_id, reservation.reserved_until = kept
            changed.add(reservation.item_id)
        if stamp is not None:
            reservation.store_updated_at = stamp
    if location_id is not None and until is not None:
        for item_id, quantity in wanted.items():
            db.add(
                Reservation(
                    organization_id=db.organization_id,
                    store_id=store.id,
                    external_id=draft_id,
                    item_id=item_id,
                    location_id=location_id,
                    quantity=quantity,
                    reserved_until=until,
                    store_updated_at=stamp,
                )
            )
            changed.add(item_id)
    await db.flush()
    for item_id in sorted(changed):
        await listings.note_changed(db, item_id)
    return bool(changed)


async def keep(
    db: WriteSession,
    store: Store,
    draft_id: str,
    found: StoreDraft | None,
    item_of: ItemOf,
    now: datetime | None = None,
) -> bool:
    """Keep what the store's draft ``draft_id`` reserves as the store has it
    now, ``found``, or None once the store has no such draft: what its lines
    sell, while it is open and reserves them past ``now``. A line whose item
    Hoard doesn't know reserves nothing. A copy older than the one kept
    changes nothing; a draft gone is gone as of ``now``. Answers whether any
    reservation changed."""
    now = now or datetime.now(UTC)
    wanted: dict[int, Decimal] = defaultdict(Decimal)
    until = None
    if (
        found is not None
        and found.open
        and found.reserved_until is not None
        and found.reserved_until > now
    ):
        until = found.reserved_until
        for line in found.lines:
            item_id = await item_of(line)
            if item_id is None or line.quantity <= 0:
                continue
            for part_id, quantity in await _parts(db, item_id, line.quantity):
                if quantity > 0:
                    wanted[part_id] += quantity
    stamp = now if found is None else found.updated_at
    return await _set(db, store, draft_id, dict(wanted), until, stamp)


async def end(db: WriteSession, store: Store, draft_id: str) -> bool:
    """End what the store's draft ``draft_id`` reserves, as once it is
    completed into an order, for good. Answers whether it reserved
    anything."""
    return await _set(db, store, draft_id, {}, None, datetime.now(UTC))


async def drafts(db: WriteSession, store: Store) -> list[str]:
    """The store's drafts that reserve something now, by the store's id."""
    found = await db.exec(
        select(Reservation.external_id)
        .where(
            Reservation.store_id == store.id,
            Reservation.reserved_until > func.now(),
            Reservation.quantity > 0,
        )
        .distinct()
        .order_by(col(Reservation.external_id))
    )
    return list(found.all())


async def end_lapsed(db: WriteSession, store: Store, now: datetime | None = None) -> None:
    """End the store's reservations whose moment has passed by ``now``, noting
    their items, so that their listings are pushed what is available again."""
    lapsed = await db.exec(
        select(Reservation).where(
            Reservation.store_id == store.id, Reservation.reserved_until <= (now or func.now())
        )
    )
    items: set[int] = set()
    for reservation in lapsed.all():
        if reservation.quantity > 0:
            items.add(reservation.item_id)
        await db.delete(reservation)
    await db.flush()
    for item_id in sorted(items):
        await listings.note_changed(db, item_id)
