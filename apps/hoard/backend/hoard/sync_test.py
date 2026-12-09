"""Store orders in, against a store kept in memory: orders copied,
committing stock once placed and claiming it once paid; deliveries scheduled
for later; refunds; restocks and returns; older copies skipped; bundles
split; fulfillments shipped; cancellations; the history import; the nudge worker, with the
webhook's body for an order the store no longer returns; and the
reconcile."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select

from hoard import channels, listings, orders, push, recipes, shipments, summary, sync
from hoard.channels import (
    StoreDraft,
    StoreFulfillment,
    StoreLine,
    StoreOrder,
    StoreProduct,
    StoreVariant,
)
from hoard.channels.fake import FakeConnector
from hoard.records import (
    AutoManufacture,
    Channel,
    Listing,
    Location,
    MatchedBy,
    Order,
    OrderLine,
    OrderLineDelivery,
    OrderLineRoute,
    OrderStatus,
    Product,
    ProductionRun,
    Recipe,
    RecipeLine,
    Reservation,
    ReturnLine,
    Shipment,
    ShipmentLine,
    ShipmentStatus,
    Store,
    StoreLocation,
    StoreNudge,
    StoreProductCopy,
    Variation,
)
from hoard.stock import add_product, on_hand
from seneschal_core import jobs
from seneschal_core.api import Plugin
from seneschal_core.db import Database, WriteSession
from seneschal_core.sessions import Sessions
from seneschal_core.testing import InitiativeStandIn, new_key_pem

#: Before any store in these tests was connected.
LONG_AGO = datetime(2026, 1, 5, 9, tzinfo=UTC)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeConnector:
    """The store every Shopify connection reaches."""
    store = FakeConnector()
    monkeypatch.setitem(channels.CONNECTORS, Channel.SHOPIFY, lambda values, lent: store)
    return store


@pytest.fixture
async def plugin(
    serving_database: Database, initiative_stand_in: InitiativeStandIn
) -> AsyncIterator[Plugin]:
    plugin = Plugin(
        database=serving_database,
        initiative=initiative_stand_in.initiative(),
        api=initiative_stand_in.api(),
        sessions=Sessions(app="hoard", private_key_pem=new_key_pem(), cookie_secure=False),
    )
    yield plugin
    await plugin.initiative.aclose()
    await plugin.api.aclose()


@pytest.fixture
async def store(db: WriteSession) -> Store:
    """A synced store."""
    store = Store(
        organization_id=db.organization_id,
        channel=Channel.SHOPIFY,
        shop_domain="tea.myshopify.com",
        connected=True,
        imported_at=datetime.now(UTC),
    )
    db.add(store)
    await db.flush()
    return store


Sold = Callable[..., Awaitable[Variation]]


@pytest.fixture
def sold(db: WriteSession, store: Store) -> Sold:
    """Add a product whose one variation the store lists as ``variant``."""

    async def sold(name: str, variant: str, **fields: Any) -> Variation:
        _, variation = await add_product(db, Product(name=name, **fields))
        db.add(
            Listing(
                organization_id=db.organization_id,
                store_id=store.id,
                product_id=f"p-{variant}",
                variant_id=variant,
                item_id=variation.id,
                matched_by=MatchedBy.SKU,
            )
        )
        await db.flush()
        return variation

    return sold


def _line(line_id: str, variant: str, quantity: str, price: str = "5", **fields: Any) -> StoreLine:
    return StoreLine(
        id=line_id,
        title=variant,
        quantity=Decimal(quantity),
        price=Decimal(price),
        product_id=f"p-{variant}",
        variant_id=variant,
        **fields,
    )


def _order(*lines: StoreLine, order_id: str = "o-1", **fields: Any) -> StoreOrder:
    return StoreOrder(
        id=order_id,
        number=fields.pop("number", "#1001"),
        ordered_at=datetime(2026, 11, 10, 9, tzinfo=UTC),
        lines=lines,
        **fields,
    )


def _sent(fulfillment_id: str, lines: dict[str, str], **fields: Any) -> StoreFulfillment:
    return StoreFulfillment(
        id=fulfillment_id,
        location_id="loc-1",
        lines={line_id: Decimal(quantity) for line_id, quantity in lines.items()},
        shipped_at=fields.pop("shipped_at", datetime.now(UTC) + timedelta(minutes=1)),
        **fields,
    )


def _due(fulfillment_id: str, lines: dict[str, str], due_on: date) -> StoreFulfillment:
    """A part of an order the store has still to send, scheduled for ``due_on``."""
    return StoreFulfillment(
        id=fulfillment_id,
        location_id="loc-1",
        lines={line_id: Decimal(quantity) for line_id, quantity in lines.items()},
        due_on=due_on,
    )


async def _shipments(db: WriteSession, order: Order) -> list[Shipment]:
    found = await db.exec(
        select(Shipment)
        .where(Shipment.order_id == order.id)
        .order_by(col(Shipment.id))
        .execution_options(populate_existing=True)
    )
    return list(found.all())


async def _sent_lines(db: WriteSession, shipment: Shipment) -> list[tuple[int, Decimal]]:
    found = await db.exec(
        select(ShipmentLine.item_id, col(ShipmentLine.quantity))
        .where(ShipmentLine.shipment_id == shipment.id)
        .order_by(col(ShipmentLine.id))
    )
    return [(item_id, quantity) for item_id, quantity in found.all()]


async def _lines(db: WriteSession, order: Order) -> list[OrderLine]:
    found = await db.exec(
        select(OrderLine).where(OrderLine.order_id == order.id).order_by(col(OrderLine.id))
    )
    return list(found.all())


async def test_a_store_order_commits_once_placed_and_ships_with_its_fulfillment(
    db: WriteSession, main: Location, store: Store, fake: FakeConnector, sold: Sold, lot
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")

    order = await sync.copy_order(db, store, fake, _order(_line("l-1", "v-tea", "2")))
    assert (order.code, order.external_number, order.status, order.location_id) == (
        "SH-1001",
        "#1001",
        OrderStatus.PENDING,
        main.id,
    )
    [line] = await _lines(db, order)
    assert (line.item_id, line.quantity, line.price, line.external_line_id) == (
        tea.id,
        2,
        5,
        "l-1",
    )
    # Not paid yet, it commits its stock all the same, as the store does.
    assert (await summary.stock_at(db, tea.id)).committed == 2

    paid = _order(_line("l-1", "v-tea", "2"), paid=True, shipping=Decimal(4))
    order = await sync.copy_order(db, store, fake, paid)
    assert (order.status, order.paid, order.shipping) == (OrderStatus.OPEN, True, 4)
    assert (await summary.stock_at(db, tea.id)).committed == 2

    sent = _sent("f-1", {"l-1": "2"}, tracking_number="1Z99")
    fulfilled = replace(paid, fulfilled=True, fulfillments=[sent])
    for _ in range(2):
        order = await sync.copy_order(db, store, fake, fulfilled)
    assert order.status is OrderStatus.SHIPPED
    [shipment] = await _shipments(db, order)
    assert (shipment.status, shipment.external_id, shipment.tracking, shipment.shipped_on) == (
        ShipmentStatus.SHIPPED,
        "f-1",
        "1Z99",
        sent.shipped_at.date() if sent.shipped_at else None,
    )
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (8, 0)
    [shipped] = await shipments.lines(db, shipment.id)
    assert shipped.lot_id is not None and shipped.assumed

    # The store cancels the fulfillment: what it moved comes back, and the
    # order is open again.
    cancelled = replace(paid, fulfillments=[replace(sent, cancelled=True)])
    order = await sync.copy_order(db, store, fake, cancelled)
    [shipment] = await _shipments(db, order)
    assert (order.status, shipment.status) == (OrderStatus.OPEN, ShipmentStatus.CANCELLED)
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (10, 2)


async def test_an_unpaid_store_order_makes_nothing_until_it_is_paid(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, material, buy
):
    leaf = await material("Leaf")
    await buy((leaf, "10", "1"))
    tea = await sold("Tea", "v-tea", auto_manufacture=AutoManufacture.ALWAYS)
    await recipes.save(db, Recipe(variation_id=tea.id), [recipes.Line(leaf.id, Decimal(1))])
    unpaid = _order(_line("l-1", "v-tea", "2"))

    await sync.copy_order(db, store, fake, unpaid)
    assert (await summary.stock_at(db, tea.id)).committed == 2
    assert (await db.exec(select(ProductionRun))).all() == []

    order = await sync.copy_order(db, store, fake, replace(unpaid, paid=True))
    [line] = await _lines(db, order)
    assert line.production_run_id is not None
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (2, 2)


async def test_a_prepaid_subscription_commits_only_the_deliveries_that_are_due(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, lot
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "1")
    today, month = date.today(), timedelta(days=30)
    # Three months of one tin each, the first due now.
    prepaid = _order(
        _line("l-1", "v-tea", "3", selling_plan="plan-1"),
        paid=True,
        fulfillments=[
            _due("fo-1", {"l-1": "1"}, today),
            _due("fo-2", {"l-1": "1"}, today + month),
            _due("fo-3", {"l-1": "1"}, today + 2 * month),
        ],
        schedule_read=True,
    )
    for _ in range(2):
        order = await sync.copy_order(db, store, fake, prepaid)
    [line] = await _lines(db, order)
    assert (await summary.stock_at(db, tea.id)).committed == 1
    assert dict(await orders.short(db, order)) == {}

    # Each commits once its day comes.
    assert (await summary.stock_at(db, tea.id, today=today + month)).committed == 2
    assert dict(await orders.short(db, order, today + 2 * month)) == {line.id: 2}

    # The last is refunded, and the store no longer schedules it.
    refunded = _line(
        "l-1",
        "v-tea",
        "3",
        selling_plan="plan-1",
        current_quantity=Decimal(2),
        refunded_quantity=Decimal(1),
    )
    cut = replace(prepaid, lines=[refunded], fulfillments=prepaid.fulfillments[:2])
    await sync.copy_order(db, store, fake, cut)
    held = await db.exec(select(OrderLineDelivery.external_id).order_by(col(OrderLineDelivery.id)))
    assert held.all() == ["fo-1", "fo-2"]
    assert (await summary.stock_at(db, tea.id)).committed == 1
    assert (await summary.stock_at(db, tea.id, today=today + 2 * month)).committed == 2


async def test_a_free_order_delivering_a_bundle_plan_holds_the_bundle_once(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold
):
    _, _, box = await _tea_set(db, sold)
    today, month = date.today(), timedelta(days=30)
    plan = _order(
        _line("l-1", "v-set", "3", "30", selling_plan="plan-1"),
        paid=True,
        customer="c-7",
        fulfillments=[_due("fo-2", {"l-1": "1"}, today), _due("fo-3", {"l-1": "2"}, today + month)],
        schedule_read=True,
    )
    await sync.copy_order(db, store, fake, plan)
    second = _order(
        _line("l-2", "v-set", "1", "0", selling_plan="plan-1"),
        order_id="o-2",
        number="#1002",
        paid=True,
        customer="c-7",
        prepaid_delivery=True,
    )
    await sync.copy_order(db, store, fake, second)

    # The free order holds the second set; the plan no longer does.
    sold_so_far = await summary.sales(db, [box.id])
    assert sold_so_far[box.id].whole.bundles_committed == 1


async def test_a_copy_that_did_not_read_the_schedule_keeps_it(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold
):
    tea = await sold("Tea", "v-tea")
    later = date.today() + timedelta(days=30)
    prepaid = _order(
        _line("l-1", "v-tea", "2"),
        paid=True,
        fulfillments=[_due("fo-2", {"l-1": "1"}, later)],
        schedule_read=True,
    )
    await sync.copy_order(db, store, fake, prepaid)

    # As the history import, or a webhook's body, copies it.
    await sync.copy_order(db, store, fake, replace(prepaid, fulfillments=[], schedule_read=False))
    assert (await summary.stock_at(db, tea.id)).committed == 1

    # Read again, the store schedules nothing more: all of it is due.
    await sync.copy_order(db, store, fake, replace(prepaid, fulfillments=[]))
    assert (await summary.stock_at(db, tea.id)).committed == 2


async def test_a_free_order_delivering_a_prepaid_plan_commits_its_delivery_once(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, lot
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "5")
    today, month = date.today(), timedelta(days=30)
    # Three months paid up front, the first sent, the second due today; the
    # store still holds every delivery on it.
    plan = _order(
        _line("l-1", "v-tea", "3", selling_plan="plan-1"),
        paid=True,
        customer="c-7",
        fulfillments=[
            _sent("f-1", {"l-1": "1"}),
            _due("fo-2", {"l-1": "1"}, today),
            _due("fo-3", {"l-1": "1"}, today + month),
        ],
        schedule_read=True,
    )
    # A subscription app's free order for the second, read before the plan.
    second = replace(
        _order(
            _line("l-2", "v-tea", "1", price="0", selling_plan="plan-1"),
            order_id="o-2",
            number="#1002",
            paid=True,
            customer="c-7",
            prepaid_delivery=True,
        ),
        ordered_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    delivering = await sync.copy_order(db, store, fake, second)
    assert (await summary.stock_at(db, tea.id)).committed == 1
    held = await sync.copy_order(db, store, fake, plan)
    [plan_line], [delivery] = await _lines(db, held), await _lines(db, delivering)
    assert delivery.delivers_line_id == plan_line.id
    assert (await summary.stock_at(db, tea.id)).committed == 1

    # The third, due next month and not yet made an order, is held on the plan.
    assert (await summary.stock_at(db, tea.id, today=today + month)).committed == 2

    # Cancelled, the free order delivers nothing, and the plan holds it again.
    await sync.copy_order(db, store, fake, replace(second, cancelled=True))
    [delivery] = await _lines(db, delivering)
    assert delivery.delivers_line_id is None
    assert (await summary.stock_at(db, tea.id)).committed == 1
    assert (await summary.stock_at(db, tea.id, today=today + month)).committed == 2


async def test_a_free_order_stands_in_only_for_a_later_delivery_of_its_customers_paid_plan(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, lot
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "9")
    today, month = date.today(), timedelta(days=30)
    # Three months, the first not yet sent, and not yet paid.
    plan = _order(
        _line("l-1", "v-tea", "3", selling_plan="plan-1"),
        customer="c-7",
        fulfillments=[
            _due("fo-2", {"l-1": "1"}, today + month),
            _due("fo-3", {"l-1": "1"}, today + 2 * month),
        ],
        schedule_read=True,
    )
    held = await sync.copy_order(db, store, fake, plan)
    # The second month's free order, made early, and another customer's.
    free = _line("l-2", "v-tea", "1", price="0", selling_plan="plan-1")
    second = _order(
        free, order_id="o-2", number="#1002", paid=True, customer="c-7", prepaid_delivery=True
    )
    other = replace(second, id="o-9", number="#1009", customer="c-8")
    delivering = await sync.copy_order(db, store, fake, second)
    stranger = await sync.copy_order(db, store, fake, other)
    [delivery] = await _lines(db, delivering)
    assert delivery.delivers_line_id is None

    # Paid, the plan's second month is the free order's; the first stays its own.
    await sync.copy_order(db, store, fake, replace(plan, paid=True))
    [plan_line], [delivery], [elsewhere] = (
        await _lines(db, held),
        await _lines(db, delivering),
        await _lines(db, stranger),
    )
    assert delivery.delivers_line_id == plan_line.id and elsewhere.delivers_line_id is None
    assert (await summary.stock_at(db, tea.id)).committed == 3
    assert (await summary.stock_at(db, tea.id, today=today + month)).committed == 3
    assert (await summary.stock_at(db, tea.id, today=today + 2 * month)).committed == 4

    # Named no customer, it delivers nothing of the plan.
    await sync.copy_order(db, store, fake, replace(second, customer=None))
    [delivery] = await _lines(db, delivering)
    assert delivery.delivers_line_id is None


def _open(
    part_id: str, lines: dict[str, str], location_id: str = "loc-1", due_on: date | None = None
) -> StoreFulfillment:
    """A part of an order the store has still to send from ``location_id``."""
    return StoreFulfillment(
        id=part_id,
        location_id=location_id,
        lines={line_id: Decimal(quantity) for line_id, quantity in lines.items()},
        due_on=due_on,
    )


async def test_a_line_is_held_where_the_store_will_send_it_from(
    db: WriteSession,
    main: Location,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    lot,
    monkeypatch: pytest.MonkeyPatch,
):
    noted: list[int] = []

    async def note_changed(_db: WriteSession, item_id: int) -> None:
        noted.append(item_id)

    monkeypatch.setattr(listings, "note_changed", note_changed)
    back_room = Location(organization_id=db.organization_id, name="Back room")
    db.add(back_room)
    await db.flush()
    await _store_location(db, store, "loc-1", main)
    await _store_location(db, store, "loc-2", back_room)
    await _store_location(db, store, "market", None)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "1")
    today, month = date.today(), timedelta(days=30)
    # Six: two from the shop, two from the back room, one from a location
    # mapped nowhere, and one from the back room next month.
    split = _order(
        _line("l-1", "v-tea", "6"),
        paid=True,
        fulfillments=[
            _open("fo-1", {"l-1": "2"}),
            _open("fo-2", {"l-1": "2"}, "loc-2"),
            _open("fo-3", {"l-1": "1"}, "market"),
            _open("fo-4", {"l-1": "1"}, "loc-2", today + month),
        ],
        schedule_read=True,
        parts_read_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    order = await sync.copy_order(db, store, fake, split)
    assert order.location_id == main.id
    routes = await db.exec(select(OrderLineRoute.external_id, OrderLineRoute.location_id))
    assert sorted(routes.all()) == [("fo-2", back_room.id), ("fo-4", back_room.id)]

    async def committed(at: Location, on: date = today) -> Decimal:
        return (await summary.stock_at(db, tea.id, at.id, on)).committed

    assert (await committed(main), await committed(back_room)) == (3, 2)
    assert (await committed(main, today + month), await committed(back_room, today + month)) == (
        3,
        3,
    )
    # Short where it is held: the shop's one tin for three, none for the back room's two.
    [line] = await _lines(db, order)
    assert dict(await orders.short(db, order)) == {line.id: 4}

    # The store moves the shop's part to the back room: it is held there now,
    # and the item is pushed again, at every location.
    noted.clear()
    moved = replace(
        split,
        fulfillments=[_open("fo-1", {"l-1": "2"}, "loc-2"), *split.fulfillments[1:]],
        parts_read_at=datetime.now(UTC),
    )
    order = await sync.copy_order(db, store, fake, moved)
    assert order.location_id == main.id
    assert (await committed(main), await committed(back_room)) == (1, 4)
    assert noted == [tea.id]

    # A copy read before the move, as the reconcile's may be, though the move
    # left the order's own stamp as it was, puts nothing back.
    await sync.copy_order(db, store, fake, split)
    assert (await committed(main), await committed(back_room)) == (1, 4)


async def test_a_unit_refunded_once_sent_leaves_what_is_left_to_send(
    db: WriteSession, main: Location, store: Store, fake: FakeConnector, sold: Sold, lot
):
    await _store_location(db, store, "loc-1", main)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    part_sent = _order(
        _line("l-1", "v-tea", "3"), paid=True, fulfillments=[_sent("f-1", {"l-1": "2"})]
    )
    order = await sync.copy_order(db, store, fake, part_sent)

    async def figures() -> tuple[Decimal, Decimal]:
        at = await summary.stock_at(db, tea.id, main.id)
        return at.on_hand, at.committed

    assert await figures() == (8, 1)

    # One sent is refunded, and comes back into the store's stock: one is
    # still to send, as the store has it.
    back = _line(
        "l-1",
        "v-tea",
        "3",
        current_quantity=Decimal(2),
        refunded_quantity=Decimal(1),
        restocked={"loc-1": Decimal(1)},
    )
    await sync.copy_order(db, store, fake, replace(part_sent, lines=[back]))
    assert await figures() == (9, 1)

    # Another sent is refunded without coming back.
    kept = replace(back, current_quantity=Decimal(1), refunded_quantity=Decimal(2))
    await sync.copy_order(
        db, store, fake, replace(part_sent, lines=[replace(kept, refunded_sent=Decimal(2))])
    )
    assert await figures() == (9, 1)

    # What comes back by hand, refunded or not, leaves it as it was.
    [shipment] = await _shipments(db, order)
    [sent_line] = await shipments.lines(db, shipment.id)
    await shipments.record_return(db, sent_line, Decimal(1), date.today(), damaged=False)
    assert await figures() == (10, 1)


async def test_a_refund_before_shipping_releases_what_the_line_committed(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    lot,
    monkeypatch: pytest.MonkeyPatch,
):
    noted: list[int] = []

    async def note_changed(_db: WriteSession, item_id: int) -> None:
        noted.append(item_id)

    monkeypatch.setattr(listings, "note_changed", note_changed)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    paid = _order(_line("l-1", "v-tea", "3"), paid=True, customer="99", currency="eur")
    order = await sync.copy_order(db, store, fake, paid)
    assert ((await summary.stock_at(db, tea.id)).committed, order.store_customer) == (3, "99")
    # In the store's currency, which profit counts apart from the organization's.
    assert order.currency == "EUR"
    noted.clear()

    # Two of the three refunded: the line commits the one it still sells.
    refunded = _line("l-1", "v-tea", "3", current_quantity=Decimal(1), refunded_quantity=Decimal(2))
    order = await sync.copy_order(
        db, store, fake, replace(paid, lines=[refunded], refunded=Decimal(10))
    )
    [line] = await _lines(db, order)
    assert (line.quantity, line.current_quantity, line.refunded_quantity) == (3, 1, 2)
    assert (order.status, order.refunded, (await summary.stock_at(db, tea.id)).committed) == (
        OrderStatus.OPEN,
        10,
        1,
    )
    assert noted == [tea.id]

    whole = replace(refunded, current_quantity=Decimal(0), refunded_quantity=Decimal(3))
    await sync.copy_order(db, store, fake, replace(paid, lines=[whole]))
    assert ((await summary.stock_at(db, tea.id)).committed, await on_hand(db, tea.id)) == (0, 10)


async def test_a_refund_after_shipping_moves_no_stock(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, lot
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    shipped = _order(
        _line("l-1", "v-tea", "2"),
        paid=True,
        fulfilled=True,
        fulfillments=[_sent("f-1", {"l-1": "2"})],
    )
    await sync.copy_order(db, store, fake, shipped)
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (8, 0)

    refunded = _line("l-1", "v-tea", "2", current_quantity=Decimal(0), refunded_quantity=Decimal(2))
    order = await sync.copy_order(db, store, fake, replace(shipped, lines=[refunded]))

    [shipment] = await _shipments(db, order)
    assert (order.status, shipment.status) == (OrderStatus.SHIPPED, ShipmentStatus.SHIPPED)
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (8, 0)


async def test_an_older_copy_never_replaces_a_newer_one(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold
):
    tea = await sold("Tea", "v-tea")
    newer = datetime(2026, 11, 12, tzinfo=UTC)
    paid = _order(_line("l-1", "v-tea", "2"), paid=True, updated_at=newer)
    await sync.copy_order(db, store, fake, paid)

    older = replace(paid, cancelled=True, updated_at=newer - timedelta(minutes=1))
    order = await sync.copy_order(db, store, fake, older)

    assert (order.status, order.store_updated_at) == (OrderStatus.OPEN, newer)
    assert (await summary.stock_at(db, tea.id)).committed == 2
    order = await sync.copy_order(db, store, fake, replace(older, updated_at=newer))
    assert order.status is OrderStatus.CANCELLED


async def test_a_line_of_a_product_new_to_hoard_makes_the_product(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold
):
    tea = await sold("Tea", "v-tea")
    fake.shop_products["p-v-mug"] = StoreProduct(
        id="p-v-mug", title="Mug", variants=[StoreVariant(id="v-mug", title="Mug", sku="MUG")]
    )
    found = _order(_line("l-1", "v-tea", "1"), _line("l-2", "v-mug", "2"), paid=True)

    # The mug matches nothing: it is made in Hoard, as the sync makes products.
    order = await sync.copy_order(db, store, fake, found)

    mug = (await db.exec(select(Listing).where(Listing.variant_id == "v-mug"))).one()
    made = await db.get_one(Variation, mug.item_id)
    assert (made.sku, (await db.get_one(Product, made.product_id)).name) == ("MUG", "Mug")
    assert [line.item_id for line in await _lines(db, order)] == [tea.id, made.id]


async def _tea_set(db: WriteSession, sold: Sold) -> tuple[Variation, Variation, Variation]:
    """A cup, a saucer, and a tea set bundling one cup and two saucers."""
    cup, saucer = await sold("Cup", "v-cup"), await sold("Saucer", "v-saucer")
    box = await sold("Tea set", "v-set", bundle=True)
    recipe = Recipe(organization_id=db.organization_id, product_id=box.product_id)
    db.add(recipe)
    await db.flush()
    for item, quantity in ((cup, "1"), (saucer, "2")):
        db.add(
            RecipeLine(
                organization_id=db.organization_id,
                recipe_id=recipe.id,
                item_id=item.id,
                quantity=Decimal(quantity),
                written=Decimal(quantity),
            )
        )
    await db.flush()
    return cup, saucer, box


async def test_a_bundle_is_split_into_its_parts(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold
):
    cup, saucer, box = await _tea_set(db, sold)

    # Sold whole: Hoard splits it as its recipe holds it.
    whole = _order(_line("l-1", "v-set", "3", "30"), paid=True)
    order = await sync.copy_order(db, store, fake, whole)
    [bundle, *parts] = await _lines(db, order)
    assert (bundle.item_id, bundle.bundle_line_id) == (box.id, None)
    assert [(part.item_id, part.quantity, part.price, part.bundle_line_id) for part in parts] == [
        (cup.id, 3, 0, bundle.id),
        (saucer.id, 6, 0, bundle.id),
    ]

    # Sent as its parts: the store's parts are its parts.
    in_parts = _order(
        _line("p-2", "v-saucer", "2", "0", bundle_id="b-1"),
        _line("b-1", "v-set", "1", "10"),
        _line("p-1", "v-cup", "1", "0", bundle_id="b-1"),
        order_id="o-2",
        number="#1002",
        paid=True,
    )
    other = await sync.copy_order(db, store, fake, in_parts)
    [bundle, *parts] = await _lines(db, other)
    assert (bundle.item_id, bundle.external_line_id) == (box.id, "b-1")
    assert sorted((part.external_line_id, part.bundle_line_id) for part in parts) == [
        ("p-1", bundle.id),
        ("p-2", bundle.id),
    ]
    assert (
        (await summary.stock_at(db, cup.id)).committed,
        (await summary.stock_at(db, box.id)).committed,
    ) == (4, 0)

    # A fulfillment of the bundle sends its parts.
    sent = replace(whole, fulfilled=True, fulfillments=[_sent("f-1", {"l-1": "2"})])
    order = await sync.copy_order(db, store, fake, sent)
    [shipment] = await _shipments(db, order)
    assert await _sent_lines(db, shipment) == [(cup.id, 2), (saucer.id, 4)]


async def test_a_bundles_parts_follow_its_deliveries(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold
):
    cup, saucer, box = await _tea_set(db, sold)
    today = date.today()
    # Two sets, one now and one next month.
    prepaid = _order(
        _line("l-1", "v-set", "2", "30"),
        paid=True,
        fulfillments=[
            _due("fo-1", {"l-1": "1"}, today),
            _due("fo-2", {"l-1": "1"}, today + timedelta(days=30)),
        ],
        schedule_read=True,
    )

    await sync.copy_order(db, store, fake, prepaid)

    assert (
        (await summary.stock_at(db, cup.id)).committed,
        (await summary.stock_at(db, saucer.id)).committed,
        (await summary.summarise(db, [box.id]))[box.id].committed,
    ) == (1, 2, 1)


async def test_cancelling_a_shipped_order_brings_nothing_back(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, lot
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    shipped = _order(
        _line("l-1", "v-tea", "3"),
        paid=True,
        fulfilled=True,
        fulfillments=[_sent("f-1", {"l-1": "3"})],
    )
    await sync.copy_order(db, store, fake, shipped)

    later = datetime(2026, 11, 20, tzinfo=UTC)
    order = await sync.copy_order(
        db, store, fake, replace(shipped, cancelled=True, updated_at=later)
    )

    # As in the store: what was sent comes back only when the store restocks it.
    assert order.status is OrderStatus.CANCELLED
    assert await on_hand(db, tea.id) == 7
    assert (await db.exec(select(ReturnLine))).all() == []


async def _store_location(
    db: WriteSession, store: Store, external_id: str, location: Location | None
) -> None:
    db.add(
        StoreLocation(
            organization_id=db.organization_id,
            store_id=store.id,
            external_id=external_id,
            location_id=None if location is None else location.id,
        )
    )
    await db.flush()


async def test_what_the_store_restocks_of_what_it_sent_comes_back_once(
    db: WriteSession, main: Location, store: Store, fake: FakeConnector, sold: Sold, lot
):
    back_room = Location(organization_id=db.organization_id, name="Back room")
    db.add(back_room)
    await db.flush()
    await _store_location(db, store, "loc-1", main)
    await _store_location(db, store, "loc-2", back_room)
    await _store_location(db, store, "loc-9", None)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    shipped = _order(
        _line("l-1", "v-tea", "3"),
        paid=True,
        fulfilled=True,
        fulfillments=[_sent("f-1", {"l-1": "3"})],
    )
    await sync.copy_order(db, store, fake, shipped)
    assert await on_hand(db, tea.id, main.id) == 7

    # One goes back into the shop's stock, and a webhook delivers it twice.
    one_back = _line(
        "l-1",
        "v-tea",
        "3",
        current_quantity=Decimal(2),
        refunded_quantity=Decimal(1),
        restocked={"loc-1": Decimal(1)},
    )
    for _ in range(2):
        await sync.copy_order(db, store, fake, replace(shipped, lines=[one_back]))
    assert await on_hand(db, tea.id, main.id) == 8

    # Another goes back into the back room, and one into a location mapped nowhere.
    more_back = replace(
        one_back,
        current_quantity=Decimal(0),
        refunded_quantity=Decimal(3),
        restocked={"loc-1": Decimal(1), "loc-2": Decimal(1), "loc-9": Decimal(1)},
    )
    order = await sync.copy_order(db, store, fake, replace(shipped, lines=[more_back]))
    assert (await on_hand(db, tea.id, main.id), await on_hand(db, tea.id, back_room.id)) == (8, 1)
    [shipment] = await _shipments(db, order)
    [sent_line] = await shipments.lines(db, shipment.id)
    assert (await shipments.returned(db, [sent_line.id]))[sent_line.id] == 2


async def _returned(db: WriteSession, order: Order) -> list[tuple[Decimal, bool]]:
    """What came back of the order's one shipment: each return's quantity,
    and whether it was written off as damaged."""
    [shipment] = await _shipments(db, order)
    [sent_line] = await shipments.lines(db, shipment.id)
    found = await db.exec(
        select(ReturnLine.quantity, ReturnLine.damaged)
        .where(ReturnLine.shipment_line_id == sent_line.id)
        .order_by(col(ReturnLine.id))
    )
    return [(quantity, damaged) for quantity, damaged in found.all()]


async def test_what_a_return_put_back_into_stock_comes_back_once_and_the_rest_is_written_off(
    db: WriteSession, main: Location, store: Store, fake: FakeConnector, sold: Sold, lot
):
    await _store_location(db, store, "loc-1", main)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    shipped = _order(
        _line("l-1", "v-tea", "3"),
        paid=True,
        fulfilled=True,
        fulfillments=[_sent("f-1", {"l-1": "3"})],
    )
    order = await sync.copy_order(db, store, fake, shipped)
    assert await on_hand(db, tea.id, main.id) == 7

    # One comes back into the shop's stock, and the order is read again.
    restocked = _line("l-1", "v-tea", "3", returned_restocked={"loc-1": Decimal(1)})
    for _ in range(2):
        await sync.copy_order(db, store, fake, replace(shipped, lines=[restocked]))
    assert await on_hand(db, tea.id, main.id) == 8

    # Another comes back unsellable: written off, kept for tracing its lot.
    unsellable = replace(restocked, returned_not_restocked=Decimal(1))
    for _ in range(2):
        await sync.copy_order(db, store, fake, replace(shipped, lines=[unsellable]))
    assert await on_hand(db, tea.id, main.id) == 8
    assert await _returned(db, order) == [(1, False), (1, True)]


async def test_a_unit_restocked_by_a_refund_then_by_its_return_comes_back_once(
    db: WriteSession, main: Location, store: Store, fake: FakeConnector, sold: Sold, lot
):
    await _store_location(db, store, "loc-1", main)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    shipped = _order(
        _line("l-1", "v-tea", "2"),
        paid=True,
        fulfilled=True,
        fulfillments=[_sent("f-1", {"l-1": "2"})],
    )
    order = await sync.copy_order(db, store, fake, shipped)

    # Read before the store let Hoard read its returns: the refund says it.
    by_refund = _line(
        "l-1",
        "v-tea",
        "2",
        current_quantity=Decimal(1),
        refunded_quantity=Decimal(1),
        restocked={"loc-1": Decimal(1)},
    )
    await sync.copy_order(db, store, fake, replace(shipped, lines=[by_refund]))
    # Read since: the return says it of the same unit, and the refund made
    # through it no longer does.
    by_return = replace(by_refund, restocked={}, returned_restocked={"loc-1": Decimal(1)})
    await sync.copy_order(db, store, fake, replace(shipped, lines=[by_return]))

    assert await on_hand(db, tea.id, main.id) == 9
    assert await _returned(db, order) == [(1, False)]


async def test_a_return_into_a_location_mapped_nowhere_takes_nothing(
    db: WriteSession, main: Location, store: Store, fake: FakeConnector, sold: Sold, lot
):
    await _store_location(db, store, "loc-1", main)
    await _store_location(db, store, "loc-9", None)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    shipped = _order(
        _line("l-1", "v-tea", "2"),
        paid=True,
        fulfilled=True,
        fulfillments=[_sent("f-1", {"l-1": "2"})],
    )
    order = await sync.copy_order(db, store, fake, shipped)

    elsewhere = _line("l-1", "v-tea", "2", returned_restocked={"loc-9": Decimal(1)})
    await sync.copy_order(db, store, fake, replace(shipped, lines=[elsewhere]))

    assert await on_hand(db, tea.id, main.id) == 8
    assert await _returned(db, order) == []


async def test_a_fulfillment_from_a_location_mapped_nowhere_moves_no_stock(
    db: WriteSession, store: Store, fake: FakeConnector, sold: Sold, lot
):
    await _store_location(db, store, "market", None)
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    sold_at_market = _order(
        _line("l-1", "v-tea", "2"),
        paid=True,
        fulfilled=True,
        fulfillments=[replace(_sent("f-1", {"l-1": "2"}), location_id="market")],
    )
    order = await sync.copy_order(db, store, fake, sold_at_market)
    [shipment] = await _shipments(db, order)
    assert (order.status, shipment.status) == (OrderStatus.SHIPPED, ShipmentStatus.SHIPPED)
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (10, 0)


async def test_the_history_import_copies_orders_moving_no_stock_but_what_is_open(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    lot,
    plugin: Plugin,
    organization_id: int,
):
    tea = await sold("Tea", "v-tea")
    await lot(tea.id, "T-1", "10")
    await db.commit()
    before = _sent("f-1", {"l-1": "4"}, shipped_at=LONG_AGO)
    fake.history = [
        _order(_line("l-1", "v-tea", "4"), paid=True, fulfilled=True, fulfillments=[before]),
        _order(_line("l-2", "v-tea", "1"), order_id="o-2", number="#1002", paid=True),
        _order(_line("l-3", "v-tea", "2"), order_id="o-3", number="#1003"),
    ]
    # A draft reserving stock as the store is synced holds it from the start.
    reserving = datetime.now(UTC) + timedelta(days=1)
    fake.shop_drafts["d-1"] = StoreDraft("d-1", [_line("dl-1", "v-tea", "1")], reserving)

    await sync.import_history(plugin, organization_id, store, fake)

    found = await db.exec(
        select(Order).order_by(col(Order.code)).execution_options(populate_existing=True)
    )
    copied = found.all()
    assert [(order.code, order.status) for order in copied] == [
        ("SH-1001", OrderStatus.SHIPPED),
        ("SH-1002", OrderStatus.OPEN),
        ("SH-1003", OrderStatus.PENDING),
    ]
    [shipment] = await _shipments(db, copied[0])
    assert (shipment.status, shipment.shipped_on) == (ShipmentStatus.SHIPPED, LONG_AGO.date())
    # What was sent before the store was connected moved nothing; the open
    # and the unpaid orders commit theirs, and the draft its.
    assert (await on_hand(db, tea.id), (await summary.stock_at(db, tea.id)).committed) == (10, 4)
    await db.refresh(store)
    assert store.orders_since is not None


async def test_a_store_order_a_company_bought_is_wholesale(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
):
    await sold("Tea", "v-tea")
    await db.commit()
    fake.history = [
        _order(_line(f"l-{at}", "v-tea", "1"), order_id=f"o-{at}", number=f"#{at}", **fields)
        for at, fields in enumerate([{"customer": "8", "company": True}, {"customer": "8"}], 1)
    ]

    async def marks() -> dict[str | None, bool]:
        found = await db.exec(
            select(Order.external_id, Order.wholesale).execution_options(populate_existing=True)
        )
        return dict(found.all())

    await sync.import_history(plugin, organization_id, store, fake)

    assert await marks() == {"o-1": True, "o-2": False}

    # A copy that no longer names the company keeps the order wholesale.
    for at, company in ((1, False), (2, True)):
        found = _order(_line(f"l-{at}", "v-tea", "1"), order_id=f"o-{at}", company=company)
        await sync.copy_order(db, store, fake, found)
    await db.commit()
    assert await marks() == {"o-1": True, "o-2": True}


async def test_the_worker_refetches_what_each_nudge_names(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
    monkeypatch: pytest.MonkeyPatch,
):
    matched: list[list[str | None]] = []

    async def adopt(_db: WriteSession, _store: Store, products: Iterable[StoreProduct]) -> None:
        matched.append([product.id for product in products])

    monkeypatch.setattr(listings, "adopt", adopt)
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    await sold("Tea", "v-tea")
    fake.shop_orders["o-1"] = _order(_line("l-1", "v-tea", "1"), paid=True)
    fake.shop_products["p-x"] = StoreProduct(id="p-x", title="Mugs")
    for topic, record in (("order", "o-1"), ("product", "p-x"), ("order", "o-gone")):
        db.add(
            StoreNudge(
                organization_id=db.organization_id,
                store_id=store.id,
                topic=topic,
                external_id=record,
            )
        )
    await db.commit()

    await sync.work(plugin, organization_id)

    [order] = (await db.exec(select(Order))).all()
    assert (order.external_id, order.status) == ("o-1", OrderStatus.OPEN)
    assert matched == [["p-x"]]
    found = await db.exec(select(StoreNudge).execution_options(populate_existing=True))
    assert all(nudge.done_at is not None for nudge in found.all())

    # A store that refuses leaves the nudge waiting, to be tried again later.
    fake.refuse = channels.ConnectError.STORE_UNREACHABLE
    db.add(
        StoreNudge(
            organization_id=db.organization_id, store_id=store.id, topic="order", external_id="o-1"
        )
    )
    await db.commit()
    await sync.work(plugin, organization_id)
    waiting = await db.exec(
        select(StoreNudge)
        .where(col(StoreNudge.done_at).is_(None))
        .execution_options(populate_existing=True)
    )
    [nudge] = waiting.all()
    assert nudge.attempts == 1
    assert nudge.next_attempt_at > datetime.now(UTC)


async def test_a_product_nudge_keeps_the_copy_makes_new_products_and_forgets_gone_ones(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
):
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    moment = datetime(2026, 11, 14, tzinfo=UTC)
    mug = StoreProduct(
        id="p-mug",
        title="Mug",
        variants=[StoreVariant(id="v-mug", title="Mug", sku="MUG", price=Decimal(9))],
        updated_at=moment,
    )

    async def nudged(product_id: str) -> None:
        db.add(
            StoreNudge(
                organization_id=db.organization_id,
                store_id=store.id,
                topic="product",
                external_id=product_id,
            )
        )
        await db.commit()
        await sync.work(plugin, organization_id)

    # Made in the store after the sync: made in Hoard, its copy kept.
    fake.shop_products["p-mug"] = mug
    await nudged("p-mug")
    listing = (await db.exec(select(Listing))).one()
    made = await db.get_one(Variation, listing.item_id)
    copy = (await db.exec(select(StoreProductCopy))).one()
    assert (copy.title, listing.price, made.sku) == ("Mug", 9, "MUG")

    # Changed in the store: the copy follows, and Hoard's product is left alone.
    fake.shop_products["p-mug"] = replace(mug, title="Big mug", updated_at=moment + timedelta(1))
    await nudged("p-mug")
    copy = (await db.exec(select(StoreProductCopy).execution_options(populate_existing=True))).one()
    assert copy.title == "Big mug"
    assert (await db.get_one(Product, made.product_id, populate_existing=True)).name == "Mug"

    # Deleted in the store: its listing and copy go, Hoard's product stays.
    del fake.shop_products["p-mug"]
    await nudged("p-mug")
    assert (await db.exec(select(Listing))).all() == []
    assert (await db.exec(select(StoreProductCopy))).all() == []
    assert await db.get(Variation, made.id, populate_existing=True) is not None


async def test_a_pending_stores_nudges_are_let_go(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
):
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    await sold("Tea", "v-tea")
    fake.shop_orders["o-1"] = _order(_line("l-1", "v-tea", "1"), paid=True)
    store.imported_at = None
    db.add(store)
    db.add(
        StoreNudge(
            organization_id=db.organization_id, store_id=store.id, topic="order", external_id="o-1"
        )
    )
    await db.commit()

    await sync.work(plugin, organization_id)

    assert (await db.exec(select(Order))).all() == []
    nudge = (await db.exec(select(StoreNudge).execution_options(populate_existing=True))).one()
    assert nudge.done_at is not None


async def test_an_order_the_store_no_longer_returns_is_kept_from_its_webhook(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
):
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    tea = await sold("Tea", "v-tea")
    paid = _order(_line("l-1", "v-tea", "2"), paid=True, updated_at=LONG_AGO)
    await sync.copy_order(db, store, fake, paid)
    refunded = _line("l-1", "v-tea", "2", current_quantity=Decimal(0), refunded_quantity=Decimal(2))
    # The store answers neither order any more; Hoard holds only the first.
    for found in (
        replace(paid, lines=[refunded], updated_at=LONG_AGO + timedelta(days=70)),
        _order(_line("l-9", "v-tea", "1"), order_id="o-9", number="#1009", paid=True),
    ):
        nudge = fake.parse_webhook(*fake.order_webhook(found))
        assert nudge is not None and nudge.body is not None
        db.add(
            StoreNudge(
                organization_id=db.organization_id,
                store_id=store.id,
                topic=nudge.topic.value,
                external_id=nudge.external_id,
                body=dict(nudge.body),
            )
        )
    await db.commit()

    await sync.work(plugin, organization_id)

    [order] = (await db.exec(select(Order).execution_options(populate_existing=True))).all()
    [line] = await _lines(db, order)
    assert (order.external_id, line.current_quantity, line.refunded_quantity) == ("o-1", 0, 2)
    assert (await summary.stock_at(db, tea.id)).committed == 0


async def _work(
    db: WriteSession, plugin: Plugin, organization_id: int, store: Store, *nudges: tuple[str, str]
) -> None:
    """Leave a nudge for each topic and record, and work them."""
    for topic, record in nudges:
        db.add(
            StoreNudge(
                organization_id=db.organization_id,
                store_id=store.id,
                topic=topic,
                external_id=record,
            )
        )
    await db.commit()
    await sync.work(plugin, organization_id)


async def test_a_parts_nudge_refetches_its_order(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
):
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    await sold("Tea", "v-tea")
    fake.shop_orders["o-1"] = _order(_line("l-1", "v-tea", "1"), paid=True)
    fake.part_orders["fo-1"] = "o-1"

    await _work(db, plugin, organization_id, store, ("order_part", "fo-1"), ("order_part", "x"))

    assert (await db.exec(select(Order.external_id))).all() == ["o-1"]


async def test_a_draft_holds_what_it_reserves_until_its_order_does(
    db: WriteSession,
    main: Location,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
):
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    tea = await sold("Tea", "v-tea")
    until = datetime.now(UTC) + timedelta(days=1)
    fake.shop_drafts["d-1"] = StoreDraft("d-1", [_line("dl-1", "v-tea", "2")], until)
    fake.shop_drafts["d-2"] = StoreDraft("d-2", [_line("dl-2", "v-tea", "1")], until)
    # One that reserves nothing holds nothing.
    fake.shop_drafts["d-3"] = StoreDraft("d-3", [_line("dl-3", "v-tea", "4")])
    await _work(
        db, plugin, organization_id, store, ("draft", "d-1"), ("draft", "d-2"), ("draft", "d-3")
    )

    async def committed() -> Decimal:
        return (await summary.stock_at(db, tea.id, main.id)).committed

    assert await committed() == 3

    # The first is completed: its order is copied in with it, and holds its
    # stock alone from then on.
    fake.shop_drafts["d-1"] = replace(fake.shop_drafts["d-1"], open=False, order_id="o-1")
    fake.shop_orders["o-1"] = _order(_line("l-1", "v-tea", "2"), from_draft=True)
    await _work(db, plugin, organization_id, store, ("draft", "d-1"))
    assert (await db.exec(select(Order.external_id))).all() == ["o-1"]
    assert await committed() == 3

    # The second's order is heard of first: its draft holds nothing more once
    # the order is copied in.
    fake.shop_drafts["d-2"] = replace(fake.shop_drafts["d-2"], open=False, order_id="o-2")
    made = _order(_line("l-2", "v-tea", "1"), order_id="o-2", number="#1002", from_draft=True)
    await sync.copy_order(db, store, fake, made)
    assert await committed() == 3
    assert (await db.exec(select(Reservation).where(Reservation.quantity > 0))).all() == []


async def test_the_reconcile_copies_in_what_changed(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    monkeypatch: pytest.MonkeyPatch,
):
    matched: list[str | None] = []

    async def adopt(_db: WriteSession, _store: Store, products: Iterable[StoreProduct]) -> None:
        matched.extend(product.id for product in products)

    monkeypatch.setattr(listings, "adopt", adopt)
    await sold("Tea", "v-tea")
    since = datetime(2026, 11, 1, tzinfo=UTC)
    store.orders_since = store.products_since = since
    await db.commit()
    # Changed a day before the store's stamps, a moment before, and a day after.
    moments = [since - timedelta(days=1), since - timedelta(minutes=5), since + timedelta(days=1)]
    for number, moment in enumerate(moments):
        fake.shop_products[f"p-{number}"] = StoreProduct(
            id=f"p-{number}", title="Tea", updated_at=moment
        )
    fake.shop_orders["o-1"] = _order(_line("l-1", "v-tea", "1"), paid=True, updated_at=moments[0])
    fake.shop_orders["o-2"] = _order(
        _line("l-2", "v-tea", "1"), order_id="o-2", number="#1002", updated_at=moments[1]
    )

    await sync.reconcile(plugin, organization_id, store, fake)

    # What changed just before the stamps, as the last reconcile read, is read again.
    assert matched == ["p-1", "p-2"]
    found = await db.exec(select(Order.external_id))
    assert found.all() == ["o-2"]
    await db.refresh(store)
    assert store.orders_since is not None and store.orders_since > since
    assert store.products_since == store.orders_since

    # A store whose orders were never stamped as read reads every one again.
    store.orders_since = None
    await db.commit()
    await sync.reconcile(plugin, organization_id, store, fake)
    found = await db.exec(select(Order.external_id).order_by(col(Order.external_id)))
    assert found.all() == ["o-1", "o-2"]


async def test_the_reconcile_keeps_the_drafts_changed_and_ends_lapsed_reservations(
    db: WriteSession,
    main: Location,
    store: Store,
    fake: FakeConnector,
    sold: Sold,
    plugin: Plugin,
    organization_id: int,
    monkeypatch: pytest.MonkeyPatch,
):
    noted: list[int] = []

    async def note_changed(_db: WriteSession, item_id: int) -> None:
        noted.append(item_id)

    monkeypatch.setattr(listings, "note_changed", note_changed)
    tea, mug = await sold("Tea", "v-tea"), await sold("Mug", "v-mug")
    now = datetime.now(UTC)
    store.orders_since = store.products_since = now - timedelta(hours=1)
    # One run out since the last reconcile.
    db.add(
        Reservation(
            organization_id=db.organization_id,
            store_id=store.id,
            external_id="d-old",
            item_id=mug.id,
            location_id=main.id,
            quantity=Decimal(1),
            reserved_until=now - timedelta(minutes=1),
        )
    )
    await db.commit()
    later = now + timedelta(days=1)
    fake.shop_drafts["d-1"] = StoreDraft(
        "d-1", [_line("dl-1", "v-tea", "2")], later, updated_at=now - timedelta(minutes=30)
    )
    # Changed before the last reconcile read: not read again.
    fake.shop_drafts["d-0"] = StoreDraft(
        "d-0", [_line("dl-0", "v-tea", "5")], later, updated_at=now - timedelta(days=1)
    )

    await sync.reconcile(plugin, organization_id, store, fake)

    found = await db.exec(
        select(Reservation.external_id, Reservation.quantity).execution_options(
            populate_existing=True
        )
    )
    assert found.all() == [("d-1", 2)]
    assert sorted(noted) == [tea.id, mug.id]


async def test_the_reconcile_job_copies_in_then_reconciles_the_stock(
    db: WriteSession,
    store: Store,
    fake: FakeConnector,
    plugin: Plugin,
    organization_id: int,
    initiative_stand_in: InitiativeStandIn,
    community_ref: str,
    monkeypatch: pytest.MonkeyPatch,
):
    ran: list[tuple[str, int, FakeConnector]] = []

    def recording(name: str):
        async def step(_plugin, _organization_id, kept: Store, connector) -> None:
            ran.append((name, kept.id, connector))

        return step

    monkeypatch.setattr(sync, "reconcile", recording("orders"))
    monkeypatch.setattr(push, "reconcile", recording("stock"))
    handlers = {sync.RECONCILE_JOB: sync.run_reconcile}
    await sync.queue_reconcile(db, store)
    await db.commit()

    # Without the connection's values, it is left alone.
    await jobs.work(plugin, organization_id, handlers)
    assert ran == []

    initiative_stand_in.connections[community_ref] = {"shopify": {"shop": "tea.myshopify.com"}}
    await sync.queue_reconcile(db, store)
    await db.commit()
    await jobs.work(plugin, organization_id, handlers)

    assert ran == [("orders", store.id, fake), ("stock", store.id, fake)]


async def test_a_nudge_left_wakes_the_worker_for_its_organization(
    serving_database: Database, store: Store, db: WriteSession, monkeypatch: pytest.MonkeyPatch
):
    await db.commit()
    waker = sync._Waker()
    monkeypatch.setattr(sync, "_waker", waker)
    async with serving_database.write_session(db.organization_id, actor=None) as other:
        await other.execute(
            insert(StoreNudge).values(
                organization_id=other.organization_id,
                store_id=store.id,
                topic="order",
                external_id="o-1",
            )
        )
        assert not waker.woken.is_set()
        await other.commit()

    assert waker.woken.is_set()
    assert waker.due == {db.organization_id}
