"""Production runs: lines from a recipe, assumed lots, completing and reopening,
what a run costs, and the events it records."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlmodel import col, select

from hoard import purchases, recipes, runs
from hoard.holds import HoldError
from hoard.records import (
    Adjustment,
    AdjustmentKind,
    AutoManufacture,
    Category,
    CategoryKind,
    DefaultHoldReason,
    Hold,
    HoldReason,
    Item,
    Location,
    Lot,
    OrganizationSettings,
    OutboxEvent,
    Picking,
    Product,
    ProductionRun,
    ProductionRunLine,
    PurchaseLine,
    Recipe,
    RecipeLine,
    RunStatus,
)
from hoard.stock import StockError, add_product, adjust, on_hand
from seneschal_core.db import WriteSession


async def _recipe(
    db: WriteSession, *lines: tuple[Any, str], batch: str = "1", **output: int
) -> Recipe:
    recipe = Recipe(organization_id=db.organization_id, batch_quantity=Decimal(batch), **output)
    db.add(recipe)
    await db.flush()
    for position, (item, quantity) in enumerate(lines):
        db.add(
            RecipeLine(
                organization_id=db.organization_id,
                recipe_id=recipe.id,
                item_id=item.id,
                quantity=Decimal(quantity),
                written=Decimal(quantity),
                position=position,
            )
        )
    await db.flush()
    return recipe


async def _open(
    db: WriteSession, item_id: int, location: Location, batches: str = "1", **fields
) -> ProductionRun:
    run = ProductionRun(
        code=await runs.next_code(db),
        item_id=item_id,
        location_id=location.id,
        planned_batches=Decimal(batches),
        **fields,
    )
    return await runs.open_run(db, run)


async def _complete(db: WriteSession, run: ProductionRun, made: str, day: int) -> ProductionRun:
    await runs.complete(db, run, Decimal(made), date(2026, 11, day))
    await db.refresh(run)
    return run


async def _average(db: WriteSession, item_id: int) -> Decimal:
    return (
        await db.exec(
            select(Item.average_cost)
            .where(Item.id == item_id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def _lot(
    db: WriteSession,
    item_id: int,
    location: Location,
    number: str,
    quantity: str,
    dated_on: date,
    expires_on: date | None = None,
) -> Lot:
    """A lot that starts with ``quantity``, at a unit cost of one."""
    lot = Lot(
        organization_id=db.organization_id,
        item_id=item_id,
        location_id=location.id,
        number=number,
        dated_on=dated_on,
        expires_on=expires_on,
    )
    db.add(lot)
    await db.flush()
    await adjust(
        db,
        Adjustment(
            item_id=item_id,
            location_id=location.id,
            lot_id=lot.id,
            kind=AdjustmentKind.STARTING,
            dated_on=dated_on,
            change=Decimal(quantity),
            unit_cost=Decimal(1),
        ),
    )
    return lot


async def _lines(
    db: WriteSession, run: ProductionRun
) -> list[tuple[int, Decimal, int | None, bool]]:
    return [
        (line.item_id, line.quantity, line.lot_id, line.assumed)
        for line in await runs.lines(db, run.id)
    ]


async def test_completing_a_run_moves_stock_into_its_output_lot_at_its_cost(
    db: WriteSession, main: Location, material, base, buy
):
    flour, sugar = await material("Flour"), await material("Sugar")
    await buy((flour, "10", "2"), (sugar, "5", "4"))
    dough = await base("Dough")
    await _recipe(db, (flour, "2"), (sugar, "1"), batch="3", base_id=dough.id)

    run = await _open(db, dough.id, main, batches="2", expires_on=date(2026, 12, 1))
    assert [(item, quantity) for item, quantity, _, _ in await _lines(db, run)] == [
        (flour.id, 4),
        (sugar.id, 2),
    ]
    # Opening a run moves no stock.
    assert await on_hand(db, flour.id) == 10

    run = await _complete(db, run, "5", 3)
    assert (run.status, run.actual_quantity, run.completed_on, run.started_on) == (
        RunStatus.COMPLETED,
        5,
        date(2026, 11, 3),
        date(2026, 11, 3),
    )
    assert (await on_hand(db, flour.id), await on_hand(db, sugar.id)) == (6, 3)
    assert await on_hand(db, dough.id) == 5
    lot = await db.get_one(Lot, run.output_lot_id)
    await db.refresh(lot)
    assert (lot.item_id, lot.number, lot.balance, lot.expires_on) == (
        dough.id,
        run.code,
        5,
        date(2026, 12, 1),
    )
    # What it consumed, 4 at 2 and 2 at 4, over the 5 it made.
    assert await _average(db, dough.id) == Decimal("3.2")
    assert not run.uncosted
    # Each line drew on its purchase's lot, assumed.
    assert all(lot_id is not None and assumed for *_, lot_id, assumed in await _lines(db, run))

    with pytest.raises(runs.RunRefused) as refused:
        await runs.complete(db, run, Decimal(1), date(2026, 11, 4))
    assert refused.value.code is runs.RunError.RUN_COMPLETED


async def test_a_line_assumes_the_earliest_expiry_then_the_first_in(
    db: WriteSession, main: Location, material, base
):
    flour, salt = await material("Flour"), await material("Salt")
    late = await _lot(db, flour.id, main, "A", "3", date(2026, 11, 1), date(2026, 12, 10))
    soon = await _lot(db, flour.id, main, "B", "2", date(2026, 11, 2), date(2026, 12, 5))
    lasting = await _lot(db, flour.id, main, "C", "10", date(2026, 10, 1))
    first_salt = await _lot(db, salt.id, main, "S1", "5", date(2026, 10, 1))
    chosen_salt = await _lot(db, salt.id, main, "S2", "5", date(2026, 11, 1))
    dough = await base("Dough")
    await _recipe(db, (flour, "6"), (salt, "1"), base_id=dough.id)

    run = await _open(db, dough.id, main)
    salt_line = (await runs.lines(db, run.id))[1]
    await runs.record_lot(db, run, salt_line, chosen_salt.id)
    await _complete(db, run, "6", 3)

    assert sorted(await _lines(db, run), key=lambda line: (line[0], line[2] or 0)) == sorted(
        [
            (flour.id, 2, soon.id, True),
            (flour.id, 3, late.id, True),
            (flour.id, 1, lasting.id, True),
            (salt.id, 1, chosen_salt.id, False),
        ],
        key=lambda line: (line[0], line[2] or 0),
    )
    await db.refresh(first_salt)
    assert first_salt.balance == 5

    # A lot of another item is refused.
    other = await _open(db, dough.id, main)
    with pytest.raises(runs.RunRefused) as refused:
        await runs.record_lot(db, other, (await runs.lines(db, other.id))[0], first_salt.id)
    assert refused.value.code is runs.RunError.RUN_LOT_MISMATCH


async def test_a_run_given_no_expiry_takes_its_earliest_lots(
    db: WriteSession, main: Location, material, base
):
    flour, salt, water = await material("Flour"), await material("Salt"), await material("Water")
    await _lot(db, flour.id, main, "A", "2", date(2026, 11, 1), date(2026, 12, 10))
    await _lot(db, flour.id, main, "B", "8", date(2026, 11, 2), date(2027, 1, 1))
    await _lot(db, salt.id, main, "S", "5", date(2026, 11, 1), date(2026, 12, 20))
    await _lot(db, water.id, main, "W", "5", date(2026, 11, 1))
    dough = await base("Dough")
    await _recipe(db, (flour, "4"), (salt, "1"), (water, "1"), base_id=dough.id)

    # The earliest of the lots its lines drew, the lot that never expires aside.
    run = await _complete(db, await _open(db, dough.id, main), "4", 3)
    lot = await db.get_one(Lot, run.output_lot_id)
    assert (run.expires_on, lot.expires_on) == (None, date(2026, 12, 10))

    # Reopened and completed again, it infers afresh.
    await runs.reopen(db, run)
    run = await _complete(db, run, "4", 4)
    assert (await db.get_one(Lot, run.output_lot_id)).expires_on == date(2026, 12, 10)

    # Its own expiry wins.
    given = await _complete(
        db, await _open(db, dough.id, main, expires_on=date(2027, 6, 1)), "4", 5
    )
    assert (await db.get_one(Lot, given.output_lot_id)).expires_on == date(2027, 6, 1)

    # Drawing only on lots that never expire, it never expires.
    plain = await base("Plain")
    await _recipe(db, (water, "1"), base_id=plain.id)
    run = await _complete(db, await _open(db, plain.id, main), "1", 3)
    assert (await db.get_one(Lot, run.output_lot_id)).expires_on is None


async def test_more_than_the_lots_hold_draws_the_rest_on_no_lot(
    db: WriteSession, main: Location, material, base
):
    flour = await material("Flour")
    held = await _lot(db, flour.id, main, "A", "2", date(2026, 11, 1))
    dough = await base("Dough")
    await _recipe(db, (flour, "5"), base_id=dough.id)

    run = await _complete(db, await _open(db, dough.id, main), "5", 3)
    assert await _lines(db, run) == [(flour.id, 2, held.id, True), (flour.id, 3, None, False)]
    assert await on_hand(db, flour.id) == -3


async def test_reopening_a_run_takes_back_what_it_moved(
    db: WriteSession, main: Location, material, base
):
    flour = await material("Flour")
    await _lot(db, flour.id, main, "A", "2", date(2026, 11, 1))
    await _lot(db, flour.id, main, "B", "8", date(2026, 11, 2))
    dough = await base("Dough")
    await _recipe(db, (flour, "4"), base_id=dough.id)
    run = await _complete(db, await _open(db, dough.id, main), "4", 3)
    lot_id = run.output_lot_id

    await runs.reopen(db, run)
    await db.refresh(run)
    assert (run.status, run.actual_quantity, run.completed_on, run.output_lot_id) == (
        RunStatus.IN_PROGRESS,
        None,
        None,
        None,
    )
    # The assumed lines are one line again, naming no lot.
    assert await _lines(db, run) == [(flour.id, 4, None, False)]
    assert (await on_hand(db, flour.id), await on_hand(db, dough.id)) == (10, 0)
    assert await db.get(Lot, lot_id) is None
    made = await db.exec(select(Adjustment).where(Adjustment.production_run_id == run.id))
    assert made.all() == []
    assert await _average(db, dough.id) == 0

    with pytest.raises(runs.RunRefused) as refused:
        await runs.reopen(db, run)
    assert refused.value.code is runs.RunError.RUN_NOT_COMPLETED

    # Once something else draws on its output lot, it can't be reopened.
    run = await _complete(db, run, "4", 4)
    await adjust(
        db,
        Adjustment(
            item_id=dough.id,
            location_id=main.id,
            lot_id=run.output_lot_id,
            kind=AdjustmentKind.MANUAL,
            dated_on=date(2026, 11, 5),
            change=Decimal(-1),
        ),
    )
    with pytest.raises(runs.RunRefused) as refused:
        await runs.reopen(db, run)
    assert refused.value.code is StockError.LOT_IN_USE


async def test_a_purchase_corrected_flows_through_runs_to_what_they_made(
    db: WriteSession, main: Location, material, base, buy
):
    flour = await material("Flour")
    purchase = await buy((flour, "10", "2"), dated_on=date(2026, 11, 1))
    dough = await base("Dough")
    await _recipe(db, (flour, "4"), base_id=dough.id)
    product, bread = await add_product(db, Product(name="Bread"))
    await _recipe(db, (dough, "2"), variation_id=bread.id)

    await _complete(db, await _open(db, dough.id, main), "4", 3)
    await _complete(db, await _open(db, bread.id, main), "1", 4)
    assert (await _average(db, dough.id), await _average(db, bread.id)) == (2, 4)

    line = (
        await db.exec(select(PurchaseLine).where(PurchaseLine.purchase_id == purchase.id))
    ).one()
    line.unit_cost = Decimal(3)
    await purchases.rederive_purchase(db, purchase)
    assert await _average(db, flour.id) == 3
    # Flour at 3: dough costs 12 over 4, and bread two of those.
    assert (await _average(db, dough.id), await _average(db, bread.id)) == (3, 6)


async def test_counting_purchase_tax_in_cost_flows_through_runs_to_what_they_made(
    db: WriteSession, main: Location, material, base, buy
):
    flour = await material("Flour")
    await buy((flour, "10", "2"), tax=Decimal(10))
    await buy((flour, "10", "2"))
    dough = await base("Dough")
    await _recipe(db, (flour, "4"), base_id=dough.id)
    run = await _complete(db, await _open(db, dough.id, main), "4", 3)
    output = (
        await db.exec(
            select(Adjustment).where(
                Adjustment.production_run_id == run.id,
                col(Adjustment.production_run_line_id).is_(None),
            )
        )
    ).one()

    async def costs() -> tuple[Decimal, Decimal, Decimal]:
        await db.refresh(output)
        return await _average(db, flour.id), await _average(db, dough.id), output.unit_cost

    assert await costs() == (2, 2, 2)

    settings = OrganizationSettings(organization_id=db.organization_id, purchase_tax_in_cost=True)
    db.add(settings)
    await purchases.rederive_taxed_purchases(db)
    # The 10 of tax lands on the first 10 flour at 3, so 20 average 2.5, and
    # dough costs 10 over 4.
    assert await costs() == (Decimal("2.5"), Decimal("2.5"), Decimal("2.5"))

    settings.purchase_tax_in_cost = False
    await purchases.rederive_taxed_purchases(db)
    assert await costs() == (2, 2, 2)


async def test_a_run_consuming_what_cost_nothing_is_uncosted_until_it_does(
    db: WriteSession, main: Location, material, base, buy
):
    sugar = await material("Sugar")
    syrup = await base("Syrup")
    await _recipe(db, (sugar, "2"), base_id=syrup.id)

    run = await _complete(db, await _open(db, syrup.id, main), "2", 5)
    assert run.uncosted
    assert await _average(db, syrup.id) == 0

    # Sugar bought before the run's date costs it.
    await buy((sugar, "4", "5"), dated_on=date(2026, 11, 1))
    await db.refresh(run)
    assert not run.uncosted
    assert await _average(db, syrup.id) == 5


async def test_runs_record_their_events_and_low_stock(
    db: WriteSession, main: Location, material, base, buy
):
    flour = await material("Flour", low_stock_limit=Decimal(7))
    await buy((flour, "10", "2"))
    dough = await base("Dough")
    await _recipe(db, (flour, "4"), base_id=dough.id)

    run = await _open(db, dough.id, main, initiative_id=12)
    later = await _open(db, dough.id, main, status=RunStatus.IN_PROGRESS)
    await runs.start(db, run, date(2026, 11, 2))
    with pytest.raises(runs.RunRefused):
        await runs.start(db, run, date(2026, 11, 2))
    await _complete(db, run, "4", 3)

    recorded = await db.exec(
        select(OutboxEvent)
        .where(col(OutboxEvent.name).in_(["run-started", "run-completed", "stock-low"]))
        .order_by(col(OutboxEvent.id))
    )
    assert [
        (event.name, event.payload.get("run_id"), event.initiative_id) for event in recorded
    ] == [
        ("run-started", later.id, None),
        ("run-started", run.id, 12),
        ("stock-low", None, None),
        ("run-completed", run.id, 12),
    ]


async def test_planning_batches_scales_the_lines_and_a_run_needs_a_recipe(
    db: WriteSession, main: Location, material, base
):
    flour = await material("Flour")
    dough = await base("Dough")
    await _recipe(db, (flour, "3"), base_id=dough.id)
    run = await _open(db, dough.id, main, batches="2")

    await runs.plan_batches(db, run, Decimal(3))
    assert await _lines(db, run) == [(flour.id, 9, None, False)]

    with pytest.raises(runs.RunRefused) as refused:
        await _open(db, flour.id, main)
    assert refused.value.code is runs.RunError.RUN_NO_RECIPE

    await runs.delete_run(db, run)
    assert (await db.exec(select(ProductionRunLine))).all() == []


async def test_a_run_made_at_once_moves_stock_and_records_no_events(
    db: WriteSession, main: Location, material, base, buy
):
    flour = await material("Flour")
    await buy((flour, "10", "2"))
    dough = await base("Dough")
    await _recipe(db, (flour, "2"), batch="4", base_id=dough.id)

    run = await runs.make(db, dough.id, main.id, Decimal(6), date(2026, 11, 5), initiative_id=3)

    assert run is not None
    assert (run.status, run.planned_batches, run.actual_quantity, run.initiative_id) == (
        RunStatus.COMPLETED,
        Decimal("1.5"),
        6,
        3,
    )
    assert (await on_hand(db, flour.id), await on_hand(db, dough.id)) == (7, 6)
    recorded = await db.exec(select(OutboxEvent).where(col(OutboxEvent.name).like("run-%")))
    assert recorded.all() == []
    # Without a recipe, nothing is made.
    assert await runs.make(db, flour.id, main.id, Decimal(1), date(2026, 11, 5)) is None


async def test_a_run_draws_no_lot_on_hold_and_names_a_recorded_one(
    db: WriteSession, main: Location, material, base, hold
):
    jars = Category(organization_id=db.organization_id, kind=CategoryKind.MATERIAL, name="Jars")
    jars.picking = Picking.RECORDED
    db.add(jars)
    await db.flush()
    flour, jar = await material("Flour"), await material("Jar", category_id=jars.id)
    held = await _lot(db, flour.id, main, "F-1", "5", date(2026, 10, 1))
    free = await _lot(db, flour.id, main, "F-2", "5", date(2026, 11, 1))
    jar_lot = await _lot(db, jar.id, main, "J-1", "9", date(2026, 11, 1))
    await hold(held)
    jam = await base("Jam")
    await _recipe(db, (flour, "2"), (jar, "1"), base_id=jam.id)
    run = await _open(db, jam.id, main)
    flour_line, jar_line = await runs.lines(db, run.id)

    with pytest.raises(runs.RunRefused) as refused:
        await runs.record_lot(db, run, flour_line, held.id)
    assert refused.value.code is HoldError.LOT_ON_HOLD
    with pytest.raises(runs.RunRefused) as refused:
        await runs.complete(db, run, Decimal(1), date(2026, 11, 3))
    assert refused.value.code is HoldError.LOT_REQUIRED

    await runs.record_lot(db, run, jar_line, jar_lot.id)
    await _complete(db, run, "1", 3)
    assert sorted(await _lines(db, run)) == sorted(
        [(flour.id, 2, free.id, True), (jar.id, 1, jar_lot.id, False)]
    )
    # A lot put on hold after it was named is refused when the run completes.
    again = await _open(db, jam.id, main)
    flour_line, jar_line = await runs.lines(db, again.id)
    await runs.record_lot(db, again, jar_line, jar_lot.id)
    await hold(jar_lot)
    with pytest.raises(runs.RunRefused) as refused:
        await runs.complete(db, again, Decimal(1), date(2026, 11, 4))
    assert refused.value.code is HoldError.LOT_ON_HOLD


async def test_what_cures_goes_on_hold_until_its_cure_time_has_passed(
    db: WriteSession, main: Location, material, base
):
    lye = await material("Lye")
    await _lot(db, lye.id, main, "L-1", "10", date(2026, 11, 1))
    soap = await base("Soap", cure_days=28)
    await _recipe(db, (lye, "1"), base_id=soap.id)

    run = await _complete(db, await _open(db, soap.id, main), "4", 3)

    cure = (await db.exec(select(Hold).where(Hold.lot_id == run.output_lot_id))).one()
    reason = await db.get_one(HoldReason, cure.reason_id)
    assert (reason.key, cure.ready_on, cure.run_id, cure.ended) == (
        DefaultHoldReason.CURING.value,
        date(2026, 12, 1),
        run.id,
        None,
    )
    placed = await db.exec(select(OutboxEvent).where(OutboxEvent.name == "hold-placed"))
    assert [event.payload["lot_id"] for event in placed] == [run.output_lot_id]

    # Reopening the run takes its lot, and its hold, back.
    await runs.reopen(db, run)
    assert (await db.exec(select(Hold))).all() == []


async def _made(db: WriteSession, item_id: int) -> list[ProductionRun]:
    """The runs that made ``item_id``."""
    found = await db.exec(
        select(ProductionRun)
        .where(ProductionRun.item_id == item_id)
        .order_by(col(ProductionRun.id))
        .execution_options(populate_existing=True)
    )
    return list(found.all())


async def test_a_run_makes_first_what_it_is_short_of_a_base_set_to_make(
    db: WriteSession, main: Location, material, base, product, buy
):
    flour = await material("Flour")
    await buy((flour, "20", "2"))
    dough = await base("Dough", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    await _recipe(db, (flour, "2"), base_id=dough.id)
    kept = await _lot(db, dough.id, main, "D-1", "1", date(2026, 11, 1))
    bread = await product("Bread")
    await _recipe(db, (dough, "3"), variation_id=bread.id)

    run = await _open(db, bread.id, main, initiative_id=12)
    run = await _complete(db, run, "1", 5)

    # What the dough on hand doesn't cover, made on the day, in the run's initiative.
    [made] = await _made(db, dough.id)
    assert (
        made.status,
        made.actual_quantity,
        made.completed_on,
        made.location_id,
        made.initiative_id,
    ) == (RunStatus.COMPLETED, 2, date(2026, 11, 5), main.id, 12)
    assert await on_hand(db, flour.id) == 16
    # The line drew what was on hand, then what was made.
    assert await _lines(db, run) == [
        (dough.id, 1, kept.id, True),
        (dough.id, 2, made.output_lot_id, True),
    ]
    assert await on_hand(db, dough.id) == 0

    # Reopening the run leaves what made the dough completed, and the dough on hand.
    await runs.reopen(db, run)
    [made] = await _made(db, dough.id)
    assert made.status is RunStatus.COMPLETED
    assert await on_hand(db, dough.id) == 3


async def test_stock_on_hold_or_expired_is_not_counted_against_what_is_short(
    db: WriteSession, main: Location, material, base, product, hold
):
    flour = await material("Flour")
    dough = await base("Dough", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    await _recipe(db, (flour, "1"), base_id=dough.id)
    await hold(await _lot(db, dough.id, main, "D-1", "4", date(2026, 11, 1)))
    await _lot(db, dough.id, main, "D-2", "2", date(2026, 10, 1), date(2026, 11, 2))
    await _lot(db, dough.id, main, "D-3", "1", date(2026, 11, 1))
    bread = await product("Bread")
    await _recipe(db, (dough, "3"), variation_id=bread.id)

    await _complete(db, await _open(db, bread.id, main), "1", 5)

    assert [run.actual_quantity for run in await _made(db, dough.id)] == [2]


async def test_a_base_set_to_always_make_is_made_inside_another(
    db: WriteSession, main: Location, material, base, product
):
    sugar, flour = await material("Sugar"), await material("Flour")
    syrup = await base("Syrup", auto_manufacture=AutoManufacture.ALWAYS)
    await _recipe(db, (sugar, "1"), base_id=syrup.id)
    await _lot(db, syrup.id, main, "S-1", "10", date(2026, 11, 1))
    dough = await base("Dough", auto_manufacture=AutoManufacture.OUT_OF_STOCK)
    await _recipe(db, (flour, "2"), (syrup, "1"), base_id=dough.id)
    bread = await product("Bread")
    await _recipe(db, (dough, "2"), variation_id=bread.id)

    await _complete(db, await _open(db, bread.id, main, batches="2"), "2", 5)

    # Bread takes four dough, which is made, and takes four syrup, which is
    # made though ten are on hand.
    assert [run.actual_quantity for run in await _made(db, dough.id)] == [4]
    assert [run.actual_quantity for run in await _made(db, syrup.id)] == [4]
    assert (await on_hand(db, dough.id), await on_hand(db, syrup.id)) == (0, 10)
    assert (await on_hand(db, sugar.id), await on_hand(db, flour.id)) == (-4, -8)


async def test_a_base_is_not_made_for_a_line_naming_its_lot_nor_without_a_recipe(
    db: WriteSession, main: Location, material, base, product
):
    flour = await material("Flour")
    dough = await base("Dough", auto_manufacture=AutoManufacture.ALWAYS)
    await _recipe(db, (flour, "1"), base_id=dough.id)
    named = await _lot(db, dough.id, main, "D-1", "5", date(2026, 11, 1))
    glaze = await base("Glaze", auto_manufacture=AutoManufacture.ALWAYS)
    bread = await product("Bread")
    await _recipe(db, (dough, "3"), (glaze, "1"), variation_id=bread.id)

    run = await _open(db, bread.id, main)
    dough_line, _ = await runs.lines(db, run.id)
    await runs.record_lot(db, run, dough_line, named.id)
    await _complete(db, run, "1", 5)

    assert await _made(db, dough.id) == []
    # Glaze has no recipe to make it from, so the run takes it below zero.
    assert await _made(db, glaze.id) == []
    assert (await on_hand(db, dough.id), await on_hand(db, glaze.id)) == (2, -1)


async def test_a_run_takes_lines_its_recipe_does_not_hold_and_loses_them(
    db: WriteSession, main: Location, material, base
):
    flour, salt, wrap = (
        await material("Flour"),
        await material("Salt"),
        await material("Wrap", inventoriable=False),
    )
    dough = await base("Dough")
    await _recipe(db, (flour, "4"), base_id=dough.id)
    held = await _lot(db, salt.id, main, "S1", "5", date(2026, 11, 1))
    run = await _open(db, dough.id, main)

    added = await runs.add_line(db, run, salt.id, Decimal(2), held.id)
    flour_line, _ = await runs.lines(db, run.id)
    await runs.remove_line(db, run, flour_line)
    assert await _lines(db, run) == [(salt.id, 2, held.id, False)]
    # Planning batches scales a line added like any other.
    await runs.plan_batches(db, run, Decimal(2))
    assert await _lines(db, run) == [(salt.id, 4, held.id, False)]

    for item_id, code in [
        (dough.id, runs.RunError.RUN_LINE_OUTPUT),
        (wrap.id, recipes.RecipeError.RECIPE_LINE_KIND),
    ]:
        with pytest.raises(runs.RunRefused) as refused:
            await runs.add_line(db, run, item_id, Decimal(1))
        assert refused.value.code is code

    await _complete(db, run, "8", 3)
    assert await on_hand(db, salt.id) == 1
    for changing in (
        runs.add_line(db, run, salt.id, Decimal(1)),
        runs.remove_line(db, run, added),
    ):
        with pytest.raises(runs.RunRefused) as refused:
            await changing
        assert refused.value.code is runs.RunError.RUN_COMPLETED


async def test_a_line_split_over_two_lots_draws_on_each(
    db: WriteSession, main: Location, material, base
):
    flour = await material("Flour")
    old = await _lot(db, flour.id, main, "A", "3", date(2026, 10, 1))
    new = await _lot(db, flour.id, main, "B", "10", date(2026, 11, 1))
    dough = await base("Dough")
    await _recipe(db, (flour, "8"), base_id=dough.id)
    run = await _open(db, dough.id, main)
    [line] = await runs.lines(db, run.id)
    await runs.record_lot(db, run, line, new.id)

    await runs.split_line(db, run, line, Decimal(3), old.id)
    assert await _lines(db, run) == [(flour.id, 5, new.id, False), (flour.id, 3, old.id, False)]
    for quantity in ("5", "6"):
        with pytest.raises(runs.RunRefused) as refused:
            await runs.split_line(db, run, line, Decimal(quantity))
        assert refused.value.code is runs.RunError.RUN_SPLIT_TOO_MUCH

    await _complete(db, run, "8", 3)
    await db.refresh(old)
    await db.refresh(new)
    assert (old.balance, new.balance) == (0, 5)

    # Reopening keeps the lots someone named, each on its own line.
    await runs.reopen(db, run)
    assert await _lines(db, run) == [(flour.id, 5, new.id, False), (flour.id, 3, old.id, False)]
