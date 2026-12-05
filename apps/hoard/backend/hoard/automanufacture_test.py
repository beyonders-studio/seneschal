"""Auto-manufacture: which say holds for a variation, and what a store order
that claims its stock makes, a delivery scheduled for later once it comes
due."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlmodel import col, select

from hoard import automanufacture, recipes, runs
from hoard.recipes import Line
from hoard.records import (
    AutoManufacture,
    Channel,
    Item,
    Location,
    Order,
    OrderLine,
    OrderLineDelivery,
    OrderLineRoute,
    OrderStatus,
    OrganizationSettings,
    OutboxEvent,
    Product,
    ProductionRun,
    Recipe,
    RecipeLine,
    RunStatus,
    Store,
    Variation,
)
from hoard.stock import add_product, add_variation, on_hand
from seneschal_core.db import WriteSession


async def _made_from(db: WriteSession, variation: Variation, material, quantity: str) -> None:
    """A recipe making ``variation`` from ``quantity`` of ``material`` a batch."""
    recipe = Recipe(organization_id=db.organization_id, variation_id=variation.id)
    db.add(recipe)
    await db.flush()
    db.add(
        RecipeLine(
            organization_id=db.organization_id,
            recipe_id=recipe.id,
            item_id=material.id,
            quantity=Decimal(quantity),
            written=Decimal(quantity),
        )
    )
    await db.flush()


async def _lines(db: WriteSession, order: Order) -> list[OrderLine]:
    found = await db.exec(
        select(OrderLine)
        .where(OrderLine.order_id == order.id)
        .order_by(col(OrderLine.id))
        .execution_options(populate_existing=True)
    )
    return list(found.all())


async def _synced_store(db: WriteSession) -> Store:
    store = Store(
        organization_id=db.organization_id,
        channel=Channel.SHOPIFY,
        connected=True,
        imported_at=datetime.now(UTC),
    )
    db.add(store)
    await db.flush()
    return store


async def _deliver(db: WriteSession, line: OrderLine, *due: date) -> None:
    """Schedule one of ``line`` for each day ``due``."""
    for at, due_on in enumerate(due):
        db.add(
            OrderLineDelivery(
                organization_id=db.organization_id,
                order_line_id=line.id,
                external_id=f"fo-{line.id}-{at}",
                due_on=due_on,
                quantity=Decimal(1),
            )
        )
    await db.flush()


async def _runs(db: WriteSession) -> list[tuple[int, Decimal | None, RunStatus]]:
    found = await db.exec(select(ProductionRun).order_by(col(ProductionRun.id)))
    return [(run.item_id, run.actual_quantity, run.status) for run in found.all()]


async def test_a_variation_takes_its_own_say_then_its_products_then_the_organizations(
    db: WriteSession,
):
    product, plain = await add_product(db, Product(name="Tea"))
    large = await add_variation(
        db,
        Variation(
            product_id=product.id,
            attributes={"size": "large"},
            auto_manufacture=AutoManufacture.ALWAYS,
        ),
    )
    assert await automanufacture.rule_for(db, plain) is AutoManufacture.OFF

    db.add(
        OrganizationSettings(
            organization_id=db.organization_id, auto_manufacture=AutoManufacture.OUT_OF_STOCK
        )
    )
    await db.flush()
    assert await automanufacture.rule_for(db, plain) is AutoManufacture.OUT_OF_STOCK

    product.auto_manufacture = AutoManufacture.OFF
    await db.flush()
    assert await automanufacture.rule_for(db, plain) is AutoManufacture.OFF
    assert await automanufacture.rule_for(db, large) is AutoManufacture.ALWAYS


async def test_a_claimed_order_makes_what_it_sells_as_each_variation_says(
    db: WriteSession, main: Location, material, buy, lot, sell
):
    leaf = await material("Leaf")
    await buy((leaf, "100", "1"))
    _, always = await add_product(db, Product(name="Chai", auto_manufacture=AutoManufacture.ALWAYS))
    _, short = await add_product(
        db, Product(name="Sencha", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    )
    _, never = await add_product(db, Product(name="Oolong"))
    _, no_recipe = await add_product(
        db, Product(name="Mug", auto_manufacture=AutoManufacture.ALWAYS)
    )
    for variation in (always, short, never):
        await _made_from(db, variation, leaf, "2")
    # Sencha is bought as well as made: what was bought is stock too.
    await buy((short, "3", "1"))
    # Another open order commits one of the three on hand.
    await sell((short.id, "1", "4"))

    order = await sell(
        (always.id, "2", "4"),
        (always.id, "1", "4"),
        (short.id, "5", "4"),
        (never.id, "1", "4"),
        (no_recipe.id, "1", "4"),
    )
    await automanufacture.on_claimed(db, order)

    # All three of chai, and what sencha lacks: five less the two left.
    assert await _runs(db) == [
        (always.id, 3, RunStatus.COMPLETED),
        (short.id, 3, RunStatus.COMPLETED),
    ]
    assert (await on_hand(db, always.id), await on_hand(db, short.id)) == (3, 6)
    assert await on_hand(db, leaf.id) == 100 - 2 * 6
    # Its average follows both: three bought at 1, three made of 2 of leaf at 1.
    assert (await db.get_one(Item, short.id)).average_cost == Decimal("1.5")
    made = [line.production_run_id is not None for line in await _lines(db, order)]
    assert made == [True, True, True, False, False]
    recorded = await db.exec(select(OutboxEvent).where(col(OutboxEvent.name).like("run-%")))
    assert recorded.all() == []

    # Claimed again, nothing more is made.
    await automanufacture.on_claimed(db, order)
    assert len(await _runs(db)) == 2


async def test_a_made_product_held_by_what_is_sold_is_not_made_in_turn(
    db: WriteSession, material, sell
):
    steel = await material("Steel")
    _, infuser = await add_product(
        db, Product(name="Tea infuser", auto_manufacture=AutoManufacture.ALWAYS)
    )
    _, gift = await add_product(
        db, Product(name="Gift box", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    )
    await _made_from(db, infuser, steel, "5")
    await _made_from(db, gift, infuser, "1")

    order = await sell((gift.id, "2", "20"))
    await automanufacture.on_claimed(db, order)

    # Only the gift boxes are made, of infusers there are none of: the
    # infuser goes negative and isn't made, though it has a recipe.
    assert await _runs(db) == [(gift.id, 2, RunStatus.COMPLETED)]
    assert (await on_hand(db, gift.id), await on_hand(db, infuser.id)) == (2, -2)
    assert await on_hand(db, steel.id) == 0


async def test_what_is_held_at_another_location_is_made_there_as_its_stock_lacks(
    db: WriteSession, main: Location, material, buy, lot, sell
):
    back_room = Location(organization_id=db.organization_id, name="Back room")
    db.add(back_room)
    await db.flush()
    leaf = await material("Leaf")
    await lot(leaf.id, "L-1", "10", location=back_room)
    _, chai = await add_product(
        db, Product(name="Chai", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    )
    await _made_from(db, chai, leaf, "1")
    await buy((chai, "3", "1"))
    order = await sell((chai.id, "4", "4"))
    [line] = await _lines(db, order)
    # The store sends two of the four from the back room, which has none.
    db.add(
        OrderLineRoute(
            organization_id=db.organization_id,
            order_line_id=line.id,
            external_id="fo-2",
            location_id=back_room.id,
            quantity=Decimal(2),
        )
    )
    await db.flush()

    await automanufacture.on_claimed(db, order)

    made = await db.exec(select(ProductionRun.location_id, ProductionRun.actual_quantity))
    assert made.all() == [(back_room.id, 2)]
    [line] = await _lines(db, order)
    assert line.production_run_id is not None


async def test_a_delivery_come_due_is_made_where_it_is_held(
    db: WriteSession, main: Location, material, sell
):
    back_room = Location(organization_id=db.organization_id, name="Back room")
    db.add(back_room)
    _, chai = await add_product(db, Product(name="Chai", auto_manufacture=AutoManufacture.ALWAYS))
    await _made_from(db, chai, await material("Leaf"), "1")
    store = await _synced_store(db)
    order = await sell((chai.id, "2", "4"), store_id=store.id, external_id="o-1")
    [line] = await _lines(db, order)
    claimed_on, first, second = date(2026, 11, 2), date(2026, 11, 17), date(2026, 12, 2)
    # One from the back room, still unsent when the next, from the shop, comes due.
    for external_id, due_on in (("fo-b", first), ("fo-a", second)):
        db.add(
            OrderLineDelivery(
                organization_id=db.organization_id,
                order_line_id=line.id,
                external_id=external_id,
                due_on=due_on,
                quantity=Decimal(1),
            )
        )
    await db.flush()
    db.add(
        OrderLineRoute(
            organization_id=db.organization_id,
            order_line_id=line.id,
            external_id="fo-b",
            location_id=back_room.id,
            due_on=first,
            quantity=Decimal(1),
        )
    )
    await db.flush()

    await automanufacture.on_claimed(db, order, claimed_on)
    for today in (first, second):
        await automanufacture.upkeep(db, today)

    made = await db.exec(
        select(ProductionRun.location_id, ProductionRun.actual_quantity).order_by(
            col(ProductionRun.id)
        )
    )
    assert made.all() == [(back_room.id, 1), (main.id, 1)]


async def test_what_a_store_order_makes_makes_the_bases_it_uses_first(
    db: WriteSession, material, base, sell
):
    leaf, tin = await material("Leaf"), await material("Tin")
    kit = await base("Packaging kit", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    await recipes.save(db, Recipe(base_id=kit.id), [Line(tin.id, Decimal(1))])
    _, chai = await add_product(db, Product(name="Chai", auto_manufacture=AutoManufacture.ALWAYS))
    await recipes.save(
        db, Recipe(variation_id=chai.id), [Line(leaf.id, Decimal(2)), Line(kit.id, Decimal(1))]
    )

    order = await sell((chai.id, "3", "4"))
    await automanufacture.on_claimed(db, order)

    # The kits are made as the chai's run completes, so it takes none below zero.
    assert await _runs(db) == [
        (chai.id, 3, RunStatus.COMPLETED),
        (kit.id, 3, RunStatus.COMPLETED),
    ]
    assert (await on_hand(db, kit.id), await on_hand(db, tin.id)) == (0, -3)


async def test_nothing_is_made_while_the_organization_doesnt_make_things(
    db: WriteSession, main: Location, material, buy, sell
):
    leaf = await material("Leaf")
    await buy((leaf, "100", "1"))
    _, chai = await add_product(db, Product(name="Chai", auto_manufacture=AutoManufacture.ALWAYS))
    await _made_from(db, chai, leaf, "2")
    db.add(OrganizationSettings(organization_id=db.organization_id, making=False))
    await db.flush()

    await automanufacture.on_claimed(db, await sell((chai.id, "2", "4")))

    assert await _runs(db) == []


async def test_a_line_sent_in_deliveries_makes_each_once_it_comes_due(
    db: WriteSession, material, buy, sell
):
    leaf = await material("Leaf")
    await buy((leaf, "100", "1"))
    _, chai = await add_product(db, Product(name="Chai", auto_manufacture=AutoManufacture.ALWAYS))
    await _made_from(db, chai, leaf, "1")
    store = await _synced_store(db)
    order = await sell((chai.id, "3", "4"), store_id=store.id, external_id="o-1")
    [line] = await _lines(db, order)
    claimed_on, later = date(2026, 11, 2), timedelta(days=15)
    await _deliver(db, line, claimed_on + later, claimed_on + 2 * later)

    # Only what is due is made as the order claims its stock.
    await automanufacture.on_claimed(db, order, claimed_on)
    await automanufacture.upkeep(db, claimed_on + timedelta(days=1))
    assert await _runs(db) == [(chai.id, 1, RunStatus.COMPLETED)]

    # Each later delivery is made once its day comes, and only once.
    for _ in range(2):
        await automanufacture.upkeep(db, claimed_on + later)
    await automanufacture.upkeep(db, claimed_on + 2 * later)
    assert await _runs(db) == [(chai.id, 1, RunStatus.COMPLETED)] * 3
    first, second, third = (
        await db.exec(select(ProductionRun.id).order_by(col(ProductionRun.id)))
    ).all()
    named = await db.exec(
        select(OrderLineDelivery.production_run_id).order_by(col(OrderLineDelivery.due_on))
    )
    assert named.all() == [second, third]
    [line] = await _lines(db, order)
    assert (line.claimed_quantity, line.production_run_id) == (3, first)

    # A delivery's run, reopened, can be deleted, and the delivery names none.
    run = await db.get_one(ProductionRun, third)
    await runs.reopen(db, run)
    await runs.delete_run(db, run)
    named = await db.exec(
        select(OrderLineDelivery.production_run_id).order_by(col(OrderLineDelivery.due_on))
    )
    assert named.all() == [second, None]


async def test_a_delivery_made_an_order_of_its_own_is_made_once(
    db: WriteSession, material, buy, sell
):
    leaf = await material("Leaf")
    await buy((leaf, "100", "1"))
    _, chai = await add_product(db, Product(name="Chai", auto_manufacture=AutoManufacture.ALWAYS))
    await _made_from(db, chai, leaf, "1")
    store = await _synced_store(db)
    plan = await sell((chai.id, "3", "4"), store_id=store.id, external_id="o-1")
    [line] = await _lines(db, plan)
    claimed_on, later = date(2026, 11, 2), timedelta(days=15)
    await _deliver(db, line, claimed_on + later, claimed_on + 2 * later)
    await automanufacture.on_claimed(db, plan, claimed_on)
    await automanufacture.upkeep(db, claimed_on + later)
    assert len(await _runs(db)) == 2

    async def delivery(external_id: str, on: date) -> OrderLine:
        """A free order for one delivery of the plan, claiming its stock ``on``."""
        order = await sell((chai.id, "1", "0"), store_id=store.id, external_id=external_id)
        [own] = await _lines(db, order)
        own.delivers_line_id = line.id
        await db.flush()
        await automanufacture.on_claimed(db, order, on)
        return own

    # The second, made already on the plan, is not made again, nor once its
    # order is cancelled and delivers nothing.
    second = await delivery("o-2", claimed_on + later)
    assert len(await _runs(db)) == 2
    cancelled = await db.get_one(Order, second.order_id)
    cancelled.status, second.delivers_line_id = OrderStatus.CANCELLED, None
    await db.flush()
    await automanufacture.upkeep(db, claimed_on + later + timedelta(days=1))
    assert len(await _runs(db)) == 2

    # The third, ordered ahead of its day, is made on its day, once.
    await delivery("o-3", claimed_on + later + timedelta(days=2))
    assert len(await _runs(db)) == 2
    await automanufacture.upkeep(db, claimed_on + 2 * later)
    assert len(await _runs(db)) == 3


async def test_each_variation_made_once_its_deliveries_come_due_names_its_run(
    db: WriteSession, material, buy, sell
):
    leaf = await material("Leaf")
    await buy((leaf, "100", "1"))
    made = []
    for name in ("Chai", "Mint"):
        _, variation = await add_product(
            db, Product(name=name, auto_manufacture=AutoManufacture.ALWAYS)
        )
        await _made_from(db, variation, leaf, "1")
        made.append(variation)
    store = await _synced_store(db)
    order = await sell(
        *((variation.id, "1", "4") for variation in made), store_id=store.id, external_id="o-1"
    )
    claimed_on, due_on = date(2026, 11, 2), date(2026, 11, 17)
    for line in await _lines(db, order):
        await _deliver(db, line, due_on)
    await automanufacture.on_claimed(db, order, claimed_on)
    assert await _runs(db) == []

    await automanufacture.upkeep(db, due_on)
    ran = await db.exec(select(ProductionRun.id).order_by(col(ProductionRun.id)))
    assert [line.production_run_id for line in await _lines(db, order)] == ran.all()
