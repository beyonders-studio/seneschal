"""Queueing, sending and reconciling stock pushes, against a store kept in memory."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import update
from sqlmodel import col, select

from hoard import channels, listings, orders, push, recipes, runs
from hoard.channels import ConnectError, StoreProduct, StoreVariant
from hoard.channels.fake import FakeConnector
from hoard.records import (
    Channel,
    Listing,
    Location,
    MatchedBy,
    Product,
    ProductionRun,
    PushStatus,
    Recipe,
    StockPush,
    Store,
    StoreLocation,
    Variation,
)
from hoard.stock import add_product, on_hand, transfer
from seneschal_core import organizations
from seneschal_core.api import Plugin
from seneschal_core.db import Database, WriteSession
from seneschal_core.organizations import PluginStatus
from seneschal_core.testing import InitiativeStandIn

DAY = date(2026, 11, 3)


@pytest.fixture
def shop(
    monkeypatch: pytest.MonkeyPatch, initiative_stand_in: InitiativeStandIn, community_ref: str
) -> FakeConnector:
    """The store the community's Shopify connection reaches."""
    fake = FakeConnector()
    monkeypatch.setitem(channels.CONNECTORS, Channel.SHOPIFY, lambda values, lent: fake)
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": fake.shop_domain}}
    return fake


@pytest.fixture
async def store(db: WriteSession) -> Store:
    """A synced store."""
    made = Store(
        organization_id=db.organization_id,
        channel=Channel.SHOPIFY,
        connected=True,
        imported_at=datetime.now(UTC),
    )
    db.add(made)
    await db.flush()
    return made


@pytest.fixture
async def shop_location(db: WriteSession, store: Store, main: Location) -> StoreLocation:
    made = StoreLocation(
        organization_id=db.organization_id,
        store_id=store.id,
        external_id="loc-1",
        name="Shop",
        location_id=main.id,
    )
    db.add(made)
    await db.flush()
    return made


@pytest.fixture
async def chai(db: WriteSession) -> Variation:
    _, variation = await add_product(db, Product(name="Chai"))
    return variation


@pytest.fixture
async def listing(db: WriteSession, store: Store, chai: Variation) -> Listing:
    made = Listing(
        organization_id=db.organization_id,
        store_id=store.id,
        product_id="p1",
        variant_id="v1",
        inventory_item_id="i1",
        item_id=chai.id,
        matched_by=MatchedBy.SKU,
    )
    db.add(made)
    await db.flush()
    return made


@pytest.fixture
def plugin(app) -> Plugin:
    return app.state.plugin


async def _pushes(served: Database, organization_id: int) -> list[StockPush]:
    async with served.organization_session(organization_id) as db:
        return list((await db.exec(select(StockPush).order_by(col(StockPush.id)))).all())


async def _due_now(db: WriteSession) -> None:
    await db.execute(
        update(StockPush).values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()


async def _until(check: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(10):
        while not await check():
            await asyncio.sleep(0.05)


def test_a_store_is_told_whole_units_and_never_less_than_none():
    assert push.whole(Decimal("3.9")) == 3
    assert push.whole(Decimal("-2")) == 0


async def test_a_push_is_queued_with_what_is_available(
    db: WriteSession, listing: Listing, shop_location: StoreLocation, chai, lot, sell
):
    await lot(chai.id, "L1", "5")
    await sell((chai.id, "2", "4"))

    [queued] = await push.queue(db, [chai.id])

    assert (queued.listing_id, queued.store_location_id) == (listing.id, shop_location.id)
    assert (queued.quantity, queued.compare_quantity, queued.status) == (3, None, PushStatus.QUEUED)

    await sell((chai.id, "1", "4"))
    [again] = await push.queue(db, [chai.id])

    assert (again.id, again.quantity, again.idempotency_key) == (
        queued.id,
        2,
        queued.idempotency_key,
    )
    assert len((await db.exec(select(StockPush))).all()) == 1


async def test_nothing_is_queued_where_the_store_was_last_pushed_as_much(
    db: WriteSession, listing: Listing, shop_location: StoreLocation, chai, lot
):
    await lot(chai.id, "L1", "4")
    db.add(
        StockPush(
            organization_id=db.organization_id,
            listing_id=listing.id,
            store_location_id=shop_location.id,
            quantity=4,
            idempotency_key="pushed",
            status=PushStatus.PUSHED,
            pushed_at=datetime.now(UTC),
        )
    )
    await db.flush()

    assert await push.queue(db, [chai.id]) == []

    await lot(chai.id, "L2", "1")
    [queued] = await push.queue(db, [chai.id])

    assert (queued.quantity, queued.compare_quantity) == (5, 4)


async def test_receiving_a_listed_variation_pushes_its_count_where_the_store_maps(
    db: WriteSession, store: Store, listing: Listing, shop_location: StoreLocation, chai, buy
):
    back_room = Location(organization_id=db.organization_id, name="Back room")
    db.add(back_room)
    await db.flush()
    await push.baseline(db, store)

    # Bought at a location no store sells from: the store's count stays.
    await buy((chai, "4", "2"), location_id=back_room.id)
    assert db.info["hoard.noted_items"] == {db.organization_id: {chai.id}}
    assert await push.queue(db, [chai.id]) == []

    await buy((chai, "3", "2"))
    [queued] = await push.queue(db, [chai.id])
    assert (queued.listing_id, queued.store_location_id, queued.quantity) == (
        listing.id,
        shop_location.id,
        3,
    )


async def test_a_run_using_a_listed_variation_pushes_its_count_and_leaves_orders_short(
    db: WriteSession,
    store: Store,
    listing: Listing,
    shop_location: StoreLocation,
    main: Location,
    chai,
    material,
    buy,
    sell,
):
    box = await material("Gift box")
    await buy((chai, "3", "2"), (box, "5", "1"))
    order = await sell((chai.id, "2", "4"))
    _, gift = await add_product(db, Product(name="Chai gift box"))
    await recipes.save(
        db,
        Recipe(variation_id=gift.id),
        [recipes.Line(chai.id, Decimal(1)), recipes.Line(box.id, Decimal(1))],
    )
    await push.baseline(db, store)
    push.forget_noted(db)

    run = ProductionRun(
        code="R-1", item_id=gift.id, location_id=main.id, planned_batches=Decimal(2)
    )
    await runs.open_run(db, run)
    await runs.complete(db, run, Decimal(2), date(2026, 11, 3))

    # Of the three, two went into gift boxes: one is left, which the open
    # order's two commit, so the store is told none and the order is short.
    assert await on_hand(db, chai.id) == 1
    assert db.info["hoard.noted_items"] == {db.organization_id: {chai.id, box.id, gift.id}}
    [queued] = await push.queue(db, [chai.id])
    assert (queued.listing_id, queued.store_location_id, queued.quantity) == (
        listing.id,
        shop_location.id,
        0,
    )
    [line] = (await orders.short(db, order)).values()
    assert line == 1


async def test_a_transfer_pushes_the_count_at_each_mapped_end_and_none_at_a_consignees(
    db: WriteSession,
    store: Store,
    listing: Listing,
    shop_location: StoreLocation,
    main: Location,
    chai,
    lot,
):
    back_room = Location(organization_id=db.organization_id, name="Back room")
    consignee = Location(
        organization_id=db.organization_id, name="Gift shop", contact_id=8, consignee=True
    )
    db.add_all([back_room, consignee])
    await db.flush()
    warehouse = StoreLocation(
        organization_id=db.organization_id,
        store_id=store.id,
        external_id="loc-2",
        location_id=back_room.id,
    )
    db.add(warehouse)
    stocked = await lot(chai.id, "C-1", "10")
    await push.baseline(db, store)
    push.forget_noted(db)

    await transfer(db, chai.id, main.id, back_room.id, Decimal(4), lot_id=stocked.id, dated_on=DAY)

    assert db.info["hoard.noted_items"] == {db.organization_id: {chai.id}}
    queued = await push.queue(db, [chai.id])
    assert sorted((each.store_location_id, each.quantity) for each in queued) == sorted(
        [(shop_location.id, 6), (warehouse.id, 4)]
    )

    # Consigned, it leaves the shop's count and is pushed nowhere.
    await transfer(db, chai.id, main.id, consignee.id, Decimal(6), lot_id=stocked.id, dated_on=DAY)
    queued = await push.queue(db, [chai.id])
    assert sorted((each.store_location_id, each.quantity) for each in queued) == sorted(
        [(shop_location.id, 0), (warehouse.id, 4)]
    )
    assert await on_hand(db, chai.id) == 10


async def test_nothing_is_queued_for_unmapped_locations_cleared_or_pending_stores(
    db: WriteSession,
    listing: Listing,
    shop_location: StoreLocation,
    store: Store,
    main: Location,
    chai,
    lot,
):
    await lot(chai.id, "L1", "4")
    shop_location.location_id = None
    db.add(shop_location)
    await db.flush()

    assert await push.queue(db, [chai.id]) == []

    shop_location.location_id = main.id
    store.connected = False
    db.add_all([shop_location, store])
    await db.flush()

    assert await push.queue(db, [chai.id]) == []

    # A pending store is pushed nothing either.
    store.connected, store.imported_at = True, None
    db.add(store)
    await db.flush()

    assert await push.queue(db, [chai.id]) == []


async def test_a_queued_push_is_sent_and_logged(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    await db.commit()

    await push.send(plugin, db.organization_id)

    [sent] = await _pushes(serving_database, db.organization_id)
    assert (sent.status, sent.quantity, sent.attempts, sent.error) == (
        PushStatus.PUSHED,
        6,
        1,
        None,
    )
    assert sent.pushed_at is not None
    assert shop.stock == {("i1", "loc-1"): 6}
    [asked] = shop.pushes
    assert (asked.product_id, asked.variant_id, asked.location_id, asked.compare_quantity) == (
        "p1",
        "v1",
        "loc-1",
        None,
    )


async def test_the_log_keeps_recent_pushes_and_the_last_one_taken(
    db: WriteSession, listing: Listing, shop_location: StoreLocation
):
    now = datetime(2026, 11, 12, tzinfo=UTC)
    long_ago = now - push.KEEP_FINISHED - timedelta(days=1)

    def logged(key: str, status: PushStatus, created_at: datetime) -> StockPush:
        return StockPush(
            organization_id=db.organization_id,
            listing_id=listing.id,
            store_location_id=shop_location.id,
            quantity=1,
            idempotency_key=key,
            status=status,
            created_at=created_at,
            pushed_at=created_at if status is PushStatus.PUSHED else None,
        )

    db.add_all(
        [
            logged("taken-before", PushStatus.PUSHED, long_ago - timedelta(days=1)),
            logged("taken-last", PushStatus.PUSHED, long_ago),
            logged("given-up", PushStatus.FAILED, long_ago),
            logged("waiting", PushStatus.QUEUED, long_ago),
            logged("given-up-lately", PushStatus.FAILED, now - timedelta(days=1)),
        ]
    )
    await db.flush()

    await push.prune(db, now)

    kept = await db.exec(select(StockPush.idempotency_key).order_by(col(StockPush.id)))
    assert kept.all() == ["taken-last", "waiting", "given-up-lately"]


async def test_the_log_keeps_the_push_that_holds_a_listing_back(
    db: WriteSession, listing: Listing, shop_location: StoreLocation
):
    now = datetime(2026, 11, 12, tzinfo=UTC)
    long_ago = now - push.KEEP_FINISHED - timedelta(days=1)

    def logged(key: str, status: PushStatus, days: int, error: str | None = None) -> StockPush:
        at = long_ago - timedelta(days=days)
        return StockPush(
            organization_id=db.organization_id,
            listing_id=listing.id,
            store_location_id=shop_location.id,
            quantity=1,
            idempotency_key=key,
            status=status,
            error=error,
            created_at=at,
            pushed_at=at if status is PushStatus.PUSHED else None,
        )

    bundle = Listing(organization_id=db.organization_id, store_id=listing.store_id, product_id="p2")
    db.add(bundle)
    await db.flush()
    refused = logged("refused", PushStatus.FAILED, 0, "NON_MUTABLE_INVENTORY_ITEM: bundle")
    refused.listing_id = bundle.id
    db.add_all(
        [
            logged("held-before", PushStatus.FAILED, 2, "UNTRACKED_IN_STORE"),
            logged("taken", PushStatus.PUSHED, 1),
            logged("holding", PushStatus.FAILED, 0, "NOT_STOCKED_IN_STORE"),
            refused,
        ]
    )
    await db.flush()

    await push.prune(db, now)

    kept = await db.exec(select(StockPush.idempotency_key).order_by(col(StockPush.id)))
    assert kept.all() == ["taken", "holding", "refused"]


async def test_a_push_sends_what_is_available_when_it_is_sent(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
    sell,
):
    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    await sell((chai.id, "4", "1"))
    await db.commit()

    # Held, and kept, while the install is on hold.
    async with serving_database.session() as registry:
        await organizations.set_plugin_status(registry, db.organization_id, PluginStatus.ON_HOLD)
        await registry.commit()
    await push.send(plugin, db.organization_id)
    [held] = await _pushes(serving_database, db.organization_id)
    assert (held.status, shop.stock) == (PushStatus.QUEUED, {})

    async with serving_database.session() as registry:
        await organizations.set_plugin_status(registry, db.organization_id, PluginStatus.ACTIVE)
        await registry.commit()
    await push.send(plugin, db.organization_id)

    [sent] = await _pushes(serving_database, db.organization_id)
    assert (sent.status, sent.quantity) == (PushStatus.PUSHED, 2)
    assert shop.stock == {("i1", "loc-1"): 2}


async def test_a_store_holding_something_else_is_compared_with_that_next(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
):
    shop.stock[("i1", "loc-1")] = 9
    await lot(chai.id, "L1", "6")
    db.add(
        StockPush(
            organization_id=db.organization_id,
            listing_id=listing.id,
            store_location_id=shop_location.id,
            quantity=5,
            idempotency_key="before",
            status=PushStatus.PUSHED,
            pushed_at=datetime.now(UTC),
        )
    )
    await db.flush()
    await push.queue(db, [chai.id])
    await db.commit()

    await push.send(plugin, db.organization_id)

    first = (await _pushes(serving_database, db.organization_id))[-1]
    assert (first.status, first.compare_quantity, first.attempts, first.error) == (
        PushStatus.QUEUED,
        9,
        1,
        "STORE_HOLDS_OTHER",
    )
    assert first.idempotency_key != shop.pushes[0].idempotency_key
    assert shop.stock == {("i1", "loc-1"): 9}

    await _due_now(db)
    await push.send(plugin, db.organization_id)

    again = (await _pushes(serving_database, db.organization_id))[-1]
    assert (again.status, again.attempts, again.error) == (PushStatus.PUSHED, 2, None)
    assert shop.stock == {("i1", "loc-1"): 6}


async def test_a_store_already_holding_what_is_pushed_counts_it_pushed(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
):
    shop.stock[("i1", "loc-1")] = 6
    await lot(chai.id, "L1", "6")
    [queued] = await push.queue(db, [chai.id])
    queued.compare_quantity = 2
    await db.commit()

    await push.send(plugin, db.organization_id)

    [sent] = await _pushes(serving_database, db.organization_id)
    assert sent.status is PushStatus.PUSHED


async def test_a_put_back_refused_for_an_order_keeps_what_the_store_held(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    [queued] = await push.queue(db, [chai.id])
    queued.compare_quantity = 9
    queued.error = "STORE_CHANGED: 9"
    await db.commit()
    # An order took one since the store was read.
    shop.stock[("i1", "loc-1")] = 8

    await push.send(plugin, db.organization_id)

    [refused] = await _pushes(serving_database, db.organization_id)
    assert (refused.status, refused.compare_quantity, refused.error) == (
        PushStatus.QUEUED,
        8,
        "STORE_CHANGED: 9",
    )
    await _due_now(db)
    await push.send(plugin, db.organization_id)

    [taken] = await _pushes(serving_database, db.organization_id)
    assert (taken.status, taken.error) == (PushStatus.PUSHED, "STORE_CHANGED: 9")
    assert shop.stock == {("i1", "loc-1"): 6}


async def test_a_refused_push_waits_longer_each_time_then_is_given_up(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    await db.commit()
    shop.refuse = ConnectError.STORE_UNREACHABLE

    await push.send(plugin, db.organization_id)

    [waiting] = await _pushes(serving_database, db.organization_id)
    assert (waiting.status, waiting.attempts, waiting.error) == (
        PushStatus.QUEUED,
        1,
        "STORE_UNREACHABLE",
    )
    assert waiting.next_attempt_at > datetime.now(UTC) + timedelta(seconds=20)

    await db.execute(update(StockPush).values(attempts=push.MAX_ATTEMPTS - 1))
    await _due_now(db)
    await push.send(plugin, db.organization_id)

    [failed] = await _pushes(serving_database, db.organization_id)
    assert (failed.status, failed.attempts) == (PushStatus.FAILED, push.MAX_ATTEMPTS)


async def test_a_push_the_store_never_takes_is_given_up_at_once(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    await db.commit()
    shop.computed = {"i1"}

    await push.send(plugin, db.organization_id)

    [failed] = await _pushes(serving_database, db.organization_id)
    assert (failed.status, failed.attempts, failed.error) == (
        PushStatus.FAILED,
        1,
        "NON_MUTABLE_INVENTORY_ITEM: computed",
    )


async def test_a_listing_the_store_refuses_for_good_is_held_back_a_while(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    async def queued() -> list[StockPush]:
        async with serving_database.write_session(db.organization_id, actor=None) as other:
            made = await push.queue(other, [chai.id])
            await other.commit()
            return made

    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    await db.commit()
    shop.computed = {"i1"}
    shop.stock[("i1", "loc-1")] = 3
    await push.send(plugin, db.organization_id)
    await lot(chai.id, "L2", "1")
    await db.commit()

    assert await queued() == []
    await push.reconcile(plugin, db.organization_id, store, shop)
    assert len(shop.pushes) == 1

    # Tried again once a while has passed.
    async with serving_database.write_session(db.organization_id, actor=None) as other:
        await other.execute(
            update(StockPush).values(created_at=datetime.now(UTC) - push.TRY_AGAIN_AFTER)
        )
        await other.commit()
    [again] = await queued()
    assert again.quantity == 7


async def test_a_push_to_a_cleared_store_is_given_up(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    store.connected = False
    db.add(store)
    await db.commit()

    await push.send(plugin, db.organization_id)

    [failed] = await _pushes(serving_database, db.organization_id)
    assert (failed.status, failed.error) == (PushStatus.FAILED, "STORE_NOT_CONNECTED")
    assert shop.pushes == []


async def test_a_committed_change_is_pushed_without_waiting_for_the_sweep(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    chai,
    lot,
    monkeypatch: pytest.MonkeyPatch,
):
    # The worker's first sweep is 40 slow organizations ahead of this one:
    # 20 seconds, twice what _until waits.
    others = set(range(-40, 0))
    send = push.send

    async def working(_db: object) -> set[int]:
        return {*others, db.organization_id}

    async def slow_send(plugin: Plugin, organization_id: int) -> None:
        if organization_id in others:
            await asyncio.sleep(0.5)
        else:
            await send(plugin, organization_id)

    monkeypatch.setattr(organizations, "working", working)
    monkeypatch.setattr(push, "send", slow_send)
    await db.commit()
    pushing = asyncio.create_task(push.push_forever(plugin, sweep_seconds=3600))
    try:
        await asyncio.sleep(0.05)
        await lot(chai.id, "L1", "7")
        await db.commit()

        async def pushed() -> bool:
            # The store hears the count before the push is marked sent, so
            # wait for both.
            sent = await _pushes(serving_database, db.organization_id)
            return shop.stock.get(("i1", "loc-1")) == 7 and any(
                push.status is PushStatus.PUSHED for push in sent
            )

        await _until(pushed)
    finally:
        pushing.cancel()
    [sent] = await _pushes(serving_database, db.organization_id)
    assert (sent.status, sent.quantity) == (PushStatus.PUSHED, 7)


async def test_a_rolled_back_change_is_not_pushed(db: WriteSession, chai, lot):
    await lot(chai.id, "L1", "7")
    assert db.info["hoard.noted_items"] == {db.organization_id: {chai.id}}

    await db.rollback()

    assert "hoard.noted_items" not in db.info


async def test_reconcile_reads_the_locations_and_pushes_what_differs(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "3")
    await db.commit()
    shop.shop_locations = {"loc-1": "Shop"}

    await push.reconcile(plugin, db.organization_id, store, shop)

    [sent] = await _pushes(serving_database, db.organization_id)
    assert (sent.status, sent.quantity) == (PushStatus.PUSHED, 3)
    assert shop.stock == {("i1", "loc-1"): 3}

    await push.reconcile(plugin, db.organization_id, store, shop)

    assert len(await _pushes(serving_database, db.organization_id)) == 1


def test_the_reconcile_reads_every_level_at_first_and_once_a_day():
    noon = datetime(2026, 11, 3, 12, tzinfo=UTC)
    later = noon + timedelta(minutes=15)
    assert push.read_from(None, None, later, 1) is None
    assert push.read_from(noon, None, later, 1) is None
    whole = datetime(2026, 11, 3, 2, 30, tzinfo=UTC)
    assert push.read_from(noon, whole, later, 1) == noon - push.OVERLAP
    # The first organization's day turns at 01:01 UTC, the second's at 02:02.
    next_day = datetime(2026, 11, 4, 1, 5, tzinfo=UTC)
    assert push.read_from(noon, whole, next_day, 1) is None
    assert push.read_from(noon, whole, next_day, 2) == noon - push.OVERLAP


async def test_reconcile_puts_back_what_was_changed_in_the_store(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.baseline(db, store)
    await db.commit()
    # Changed in the store a moment ago: perhaps by an order Hoard hasn't copied in yet.
    shop.stock[("i1", "loc-1")] = 9
    shop.stock_changed[("i1", "loc-1")] = datetime.now(UTC)

    await push.reconcile(plugin, db.organization_id, store, shop)

    assert (shop.pushes, shop.level_reads) == ([], [(["loc-1"], None)])
    async with serving_database.organization_session(db.organization_id) as served:
        marked = await served.get_one(Store, store.id)
    assert marked.stock_since is not None and marked.stock_whole_at == marked.stock_since

    shop.stock_changed[("i1", "loc-1")] -= push.SETTLE
    await push.reconcile(plugin, db.organization_id, store, shop)

    # Read on from the first read, less the overlap.
    assert shop.level_reads[1] == (["loc-1"], marked.stock_since - push.OVERLAP)

    _, put_back = await _pushes(serving_database, db.organization_id)
    assert (
        put_back.status,
        put_back.quantity,
        put_back.compare_quantity,
        put_back.error,
    ) == (PushStatus.PUSHED, 6, 9, "STORE_CHANGED: 9")
    assert shop.stock == {("i1", "loc-1"): 6}


async def test_a_store_that_sold_past_none_is_left_there_while_hoard_has_none(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
    sell,
):
    await lot(chai.id, "L1", "3")
    await push.baseline(db, store)
    await sell((chai.id, "3", "4"))
    await push.queue(db, [chai.id])
    await db.commit()
    # The store sold one more than it had.
    shop.stock[("i1", "loc-1")] = -1

    await push.reconcile(plugin, db.organization_id, store, shop)
    await push.reconcile(plugin, db.organization_id, store, shop)

    _, taken = await _pushes(serving_database, db.organization_id)
    assert (taken.status, taken.quantity, taken.error) == (PushStatus.PUSHED, 0, None)
    assert (len(shop.pushes), shop.stock) == (1, {("i1", "loc-1"): -1})


async def test_a_listing_the_store_does_not_track_is_held_back_until_it_does(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.baseline(db, store)
    await db.commit()
    shop.stock[("i1", "loc-1")] = 6
    shop.untracked = {"i1"}

    await push.reconcile(plugin, db.organization_id, store, shop)

    _, held = await _pushes(serving_database, db.organization_id)
    assert (held.status, held.error) == (PushStatus.FAILED, "UNTRACKED_IN_STORE")
    # As the reconcile left it.
    await db.refresh(listing)
    assert not listing.tracked
    await lot(chai.id, "L2", "1")
    assert await push.queue(db, [chai.id]) == []
    await db.commit()
    await push.reconcile(plugin, db.organization_id, store, shop)
    assert (len(await _pushes(serving_database, db.organization_id)), shop.pushes) == (2, [])

    shop.untracked = set()
    await push.reconcile(plugin, db.organization_id, store, shop)

    taken = (await _pushes(serving_database, db.organization_id))[-1]
    assert (taken.status, taken.quantity, taken.compare_quantity) == (PushStatus.PUSHED, 7, 6)
    assert shop.stock == {("i1", "loc-1"): 7}


async def test_a_listing_its_product_says_the_store_does_not_track_is_never_pushed(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    # Queued before a read of the product said the store doesn't count it.
    [queued] = await push.queue(db, [chai.id])
    variant = StoreVariant(id="v1", title="Tin", inventory_item_id="i1", tracked=False)
    product = StoreProduct(id="p1", title="Chai", variants=[variant])
    await listings.match(db, store, [product])
    await db.commit()

    await push.send(plugin, db.organization_id, {store.id: shop})
    assert shop.pushes == []
    # As the send left it.
    await db.refresh(queued)
    assert await push.baseline(db, store) == 0
    await lot(chai.id, "L2", "1")
    assert await push.queue(db, [chai.id]) == []
    await db.commit()
    [held] = await _pushes(serving_database, db.organization_id)
    assert (held.id, held.status, held.error) == (
        queued.id,
        PushStatus.FAILED,
        "UNTRACKED_IN_STORE",
    )

    # Counted again, it is pushed Hoard's figure.
    await listings.match(db, store, [replace(product, variants=[replace(variant, tracked=True)])])
    assert [again.quantity for again in await push.queue(db, [chai.id])] == [7]


async def test_a_push_to_a_location_the_store_does_not_stock_is_given_up(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    await push.queue(db, [chai.id])
    await db.commit()
    shop.stock[("i1", "loc-1")] = 0
    shop.inactive = {("i1", "loc-1")}

    await push.reconcile(plugin, db.organization_id, store, shop)

    [given_up] = await _pushes(serving_database, db.organization_id)
    assert (given_up.status, given_up.error) == (PushStatus.FAILED, "NOT_STOCKED_IN_STORE")
    assert shop.pushes == []


async def test_the_baseline_records_what_is_available_as_pushed_without_sending(
    db: WriteSession,
    plugin,
    serving_database,
    shop: FakeConnector,
    listing,
    shop_location,
    store,
    chai,
    lot,
):
    await lot(chai.id, "L1", "6")
    store.imported_at = None
    db.add(store)
    db.add(
        StockPush(
            organization_id=db.organization_id,
            listing_id=listing.id,
            store_location_id=shop_location.id,
            quantity=2,
            idempotency_key="left-over",
        )
    )
    await db.flush()
    # A pending store's waiting pushes are not sent.
    await db.commit()
    await push.send(plugin, db.organization_id, {store.id: shop})
    assert shop.pushes == []

    await push.drop_queued(db, store)
    assert await push.baseline(db, store) == 1
    assert await push.baseline(db, store) == 0
    store.imported_at = datetime.now(UTC)
    db.add(store)
    await db.commit()

    [recorded] = await _pushes(serving_database, db.organization_id)
    assert (recorded.status, recorded.quantity, recorded.pushed_at is not None) == (
        PushStatus.PUSHED,
        6,
        True,
    )
    assert await push.queue(db, [chai.id]) == []
    await push.reconcile(plugin, db.organization_id, store, shop)
    assert shop.pushes == []
