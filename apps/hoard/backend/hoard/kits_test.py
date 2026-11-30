"""Kits and uses: what a kit uses, recording what was used up, which
draws that from stock at once, and the reports on them."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlmodel import col, select

from hoard import cogs, kits, opening, recall, recipes, stocktakes, trace
from hoard.holds import HoldError
from hoard.kits import Counted, KitError, KitRefused
from hoard.recipes import RecipeError
from hoard.records import (
    Adjustment,
    AdjustmentKind,
    CategoryKind,
    Kit,
    Location,
    Lot,
    Recipe,
    RecipeLine,
    Stocktake,
    Unit,
    Use,
    UseKit,
    UseLine,
)
from hoard.stock import on_hand
from seneschal_core.db import WriteSession

DAY = date(2026, 11, 30)


async def _kilogram(db: WriteSession) -> Unit:
    kilogram = Unit(organization_id=db.organization_id, name="kg", standard="kilogram")
    db.add(kilogram)
    await db.flush()
    return kilogram


async def _kit(db: WriteSession, name: str, *lines: recipes.Line) -> Kit:
    return await kits.save_kit(db, Kit(name=name), Recipe(), lines)


async def _refused(call) -> object:
    with pytest.raises(KitRefused) as refusal:
        await call
    return refusal.value.code


async def _use(db: WriteSession, *counted: Counted, **fields) -> Use:
    extras = fields.pop("extras", ())
    lots = fields.pop("lots", None)
    main = (await db.exec(select(Location).where(col(Location.main)))).one()
    use = Use(dated_on=fields.pop("dated_on", DAY), location_id=main.id, **fields)
    return await kits.record(db, use, counted, extras, lots)


async def _drawn(db: WriteSession, use: Use) -> list[tuple[int, int | None, Decimal, bool]]:
    lines = await db.exec(select(UseLine).where(UseLine.use_id == use.id).order_by(col(UseLine.id)))
    return [(line.item_id, line.lot_id, line.quantity, line.assumed) for line in lines]


async def test_a_kit_keeps_what_one_uses_in_its_recipe_in_each_items_tracking_unit(
    db: WriteSession, material
):
    kilogram = await _kilogram(db)
    wax = await material("Hard wax")
    strips = await material("Strips")

    brazilian = await _kit(
        db,
        "Brazilian",
        recipes.Line(wax.id, Decimal("0.025"), kilogram.id),
        recipes.Line(strips.id, Decimal(4)),
    )

    held = (await kits.lines_of(db, [brazilian.id]))[brazilian.id]
    assert [(line.item_id, line.quantity, line.written, line.unit_id) for line in held] == [
        (wax.id, Decimal(25), Decimal("0.025"), kilogram.id),
        # Written in no unit, a line is in its item's tracking unit, as a recipe's is.
        (strips.id, Decimal(4), Decimal(4), strips.tracking_unit_id),
    ]
    # Saved again, its recipe's lines are replaced, and it keeps one recipe.
    recipe = (await kits.recipes_of(db, [brazilian.id]))[brazilian.id]
    assert (recipe.batch_quantity, recipe.by_ratio) == (Decimal(1), False)
    recipe.minutes = 30
    await kits.save_kit(db, brazilian, recipe, [recipes.Line(wax.id, Decimal(20))])
    held = (await kits.lines_of(db, [brazilian.id]))[brazilian.id]
    assert [(line.item_id, line.quantity) for line in held] == [(wax.id, Decimal(20))]
    kept = (await db.exec(select(Recipe).where(Recipe.kit_id == brazilian.id))).all()
    assert [each.minutes for each in kept] == [30]

    assert (
        await _refused(
            kits.save_kit(
                db,
                Kit(name="Twice"),
                Recipe(),
                [recipes.Line(wax.id, Decimal(1)), recipes.Line(wax.id, Decimal(2))],
            )
        )
        == RecipeError.RECIPE_LINE_REPEATED
    )
    assert (
        await _refused(kits.save_kit(db, Kit(name="Brazilian"), Recipe(), []))
        == KitError.KIT_NAME_TAKEN
    )
    assert (
        await _refused(
            kits.save_kit(db, Kit(name="Nothing"), Recipe(), [recipes.Line(999_999, Decimal(1))])
        )
        == RecipeError.RECIPE_LINE_KIND
    )


async def test_recording_a_use_draws_each_kits_lines_times_its_count_and_its_extras(
    db: WriteSession, main: Location, material, lot
):
    wax = await material("Hard wax")
    gloves = await material("Gloves")
    tub = await lot(wax.id, "W-1", "1000", unit_cost="0.02")
    box = await lot(gloves.id, "G-1", "100", unit_cost="0.1")
    brazilian = await _kit(
        db, "Brazilian", recipes.Line(wax.id, Decimal(25)), recipes.Line(gloves.id, Decimal(2))
    )
    brow = await _kit(db, "Brow wax", recipes.Line(wax.id, Decimal(5)))

    use = await _use(
        db,
        Counted(brazilian.id, 2),
        Counted(brow.id, 3),
        extras=[recipes.Line(wax.id, Decimal(10))],
    )

    assert await _drawn(db, use) == [
        (wax.id, tub.id, Decimal(50), True),
        (gloves.id, box.id, Decimal(4), True),
        (wax.id, tub.id, Decimal(15), True),
        (wax.id, tub.id, Decimal(10), True),
    ]
    counted = await db.exec(select(UseKit).where(UseKit.use_id == use.id))
    assert sorted((each.kit_id, each.count) for each in counted) == [
        (brazilian.id, 2),
        (brow.id, 3),
    ]
    adjustments = (
        await db.exec(
            select(Adjustment)
            .where(Adjustment.kind == AdjustmentKind.USE)
            .order_by(col(Adjustment.id))
        )
    ).all()
    assert [(each.item_id, each.change, each.unit_cost) for each in adjustments] == [
        (wax.id, Decimal(-50), Decimal("0.02")),
        (gloves.id, Decimal(-4), Decimal("0.1")),
        (wax.id, Decimal(-15), Decimal("0.02")),
        (wax.id, Decimal(-10), Decimal("0.02")),
    ]
    assert {each.dated_on for each in adjustments} == {DAY}
    assert await on_hand(db, wax.id, main.id) == 925
    assert await on_hand(db, gloves.id, main.id) == 96
    # A kit that uses nothing yet is counted, and draws nothing.
    empty = await _kit(db, "Consultation")
    counted_only = await _use(db, Counted(empty.id, 1))
    assert await _drawn(db, counted_only) == []
    assert await _refused(_use(db)) == KitError.USE_EMPTY
    assert (
        await _refused(_use(db, Counted(brow.id, 1), Counted(brow.id, 2)))
        == KitError.USE_KIT_REPEATED
    )


async def test_a_use_draws_opened_lots_first_and_expired_lots_last(
    db: WriteSession, main: Location, material, lot
):
    peel = await material("Peel")
    expired = await lot(peel.id, "P-0", "100", expires_on=DAY - timedelta(days=1))
    fresh = await lot(peel.id, "P-1", "100", expires_on=DAY + timedelta(days=100))
    opened = await opening.open_lot(db, fresh, Decimal(10), DAY)
    facial = await _kit(db, "Peel facial", recipes.Line(peel.id, Decimal(30)))

    first = await _use(db, Counted(facial.id, 1))
    # Only the expired lot is left once the rest is drawn, and past it, no lot.
    rest = await _use(db, Counted(facial.id, 6))

    assert await _drawn(db, first) == [
        (peel.id, opened.id, Decimal(10), True),
        (peel.id, fresh.id, Decimal(20), True),
    ]
    assert await _drawn(db, rest) == [
        (peel.id, fresh.id, Decimal(70), True),
        (peel.id, expired.id, Decimal(100), True),
        (peel.id, None, Decimal(10), False),
    ]
    assert await on_hand(db, peel.id, main.id) == -10


async def test_a_use_draws_an_item_from_the_lot_named_for_it(
    db: WriteSession, main: Location, material, lot, hold
):
    lash = await material("Lash adhesive")
    older = await lot(lash.id, "L-1", "5", dated_on=DAY - timedelta(days=60))
    newer = await lot(lash.id, "L-2", "5")
    held = await lot(lash.id, "L-3", "5")
    await hold(held)
    elsewhere = Location(organization_id=db.organization_id, name="Room 2")
    db.add(elsewhere)
    await db.flush()
    away = await lot(lash.id, "L-4", "5", location=elsewhere)
    lift = await _kit(db, "Lash lift", recipes.Line(lash.id, Decimal(2)))

    named = await _use(db, Counted(lift.id, 1), lots={lash.id: newer.id})
    assumed = await _use(db, Counted(lift.id, 1))

    assert await _drawn(db, named) == [(lash.id, newer.id, Decimal(2), False)]
    assert await _drawn(db, assumed) == [(lash.id, older.id, Decimal(2), True)]
    assert (
        await _refused(_use(db, Counted(lift.id, 1), lots={lash.id: away.id}))
        == KitError.USE_LOT_MISMATCH
    )
    assert (
        await _refused(_use(db, Counted(lift.id, 1), lots={lash.id: held.id}))
        == HoldError.LOT_ON_HOLD
    )


async def test_changing_a_use_draws_it_again_and_deleting_it_puts_back_what_it_drew(
    db: WriteSession, main: Location, material, lot
):
    wax = await material("Hard wax")
    cotton = await material("Cotton")
    await lot(wax.id, "W-1", "100")
    await lot(cotton.id, "C-1", "100")
    brazilian = await _kit(db, "Brazilian", recipes.Line(wax.id, Decimal(25)))
    use = await _use(db, Counted(brazilian.id, 2))

    await kits.rewrite(db, use, [Counted(brazilian.id, 1)], [recipes.Line(cotton.id, Decimal(3))])

    assert [(item, quantity) for item, _, quantity, _ in await _drawn(db, use)] == [
        (wax.id, Decimal(25)),
        (cotton.id, Decimal(3)),
    ]
    assert (await on_hand(db, wax.id, main.id), await on_hand(db, cotton.id, main.id)) == (75, 97)

    await kits.remove(db, use)

    assert (await on_hand(db, wax.id, main.id), await on_hand(db, cotton.id, main.id)) == (
        100,
        100,
    )
    assert (await db.exec(select(UseLine))).first() is None
    assert (
        await db.exec(select(Adjustment).where(Adjustment.kind == AdjustmentKind.USE))
    ).first() is None


async def test_a_kit_a_use_recorded_is_archived_rather_than_deleted(
    db: WriteSession, main: Location, material
):
    wax = await material("Hard wax")
    unused = await _kit(db, "Unused", recipes.Line(wax.id, Decimal(1)))
    done = await _kit(db, "Done", recipes.Line(wax.id, Decimal(1)))
    await _use(db, Counted(done.id, 1))

    await kits.remove_kit(db, unused)

    assert await db.get(Kit, unused.id) is None
    # Its recipe goes with it.
    assert (await db.exec(select(Recipe).where(Recipe.kit_id == unused.id))).first() is None
    assert (await db.exec(select(RecipeLine))).all() != []
    held = await kits.lines_of(db, [done.id])
    assert len(held[done.id]) == 1
    assert await _refused(kits.remove_kit(db, done)) == KitError.KIT_USED


async def test_the_report_sets_what_uses_drew_against_counts_and_cost_of_goods_apart(
    db: WriteSession, main: Location, material, lot
):
    wax = await material("Hard wax")
    cotton = await material("Cotton")
    await lot(wax.id, "W-1", "1000", dated_on=DAY - timedelta(days=30), unit_cost="0.02")
    await lot(cotton.id, "C-1", "50", dated_on=DAY - timedelta(days=30))
    brazilian = await _kit(db, "Brazilian", recipes.Line(wax.id, Decimal(25)))
    brow = await _kit(db, "Brow wax", recipes.Line(wax.id, Decimal(5)))
    monday = DAY - timedelta(days=DAY.weekday())
    await _use(db, Counted(brazilian.id, 2), Counted(brow.id, 1), dated_on=monday)
    await _use(db, Counted(brazilian.id, 1), dated_on=monday + timedelta(days=2))
    # 80 g of wax were drawn that week; the count finds 100 g more gone.
    stocktake = Stocktake(
        organization_id=db.organization_id,
        kind=CategoryKind.MATERIAL,
        location_id=main.id,
        dated_on=monday + timedelta(days=6),
    )
    rows = {row.item_id: row for row in await stocktakes.start_stocktake(db, stocktake)}
    await stocktakes.confirm_row(db, rows[wax.id], Decimal(820))
    await _use(db, Counted(brow.id, 4), dated_on=monday + timedelta(days=7))

    against = await kits.drawn_against_counted(db, monday, monday + timedelta(days=6))

    # Cotton was drawn by no use, so it has no row.
    assert [(row.item_id, row.drawn, row.missing, row.discarded) for row in against] == [
        (wax.id, Decimal(80), Decimal(100), Decimal(0)),
    ]

    goods = await cogs.cost_of_goods(db, monday, monday + timedelta(days=13))
    # 80 g, then 20 g, drawn at 2 cents a gram; what the count found missing
    # stays in the cost of goods.
    assert goods.supplies_used == Decimal("2.000000")
    assert goods.cost_of_goods == goods.opening + goods.purchases - Decimal(2) - goods.closing


async def test_a_lot_a_use_drew_from_is_not_opened_again_and_undone(
    db: WriteSession, material, lot
):
    peel = await material("Peel", open_days=30)
    sealed = await lot(peel.id, "P-1", "10")
    opened = await opening.open_lot(db, sealed, Decimal(2), DAY)
    facial = await _kit(db, "Peel facial", recipes.Line(peel.id, Decimal(1)))
    await _use(db, Counted(facial.id, 1))

    await db.refresh(opened)
    assert opened.balance == 1
    assert not await opening.undoable(db, opened)
    assert (await db.get(Lot, sealed.id)) is not None


async def test_a_trace_and_a_recall_reach_the_uses_that_drew_a_lot(
    db: WriteSession, main: Location, material, lot
):
    peel = await material("Jessner's peel")
    recalled = await lot(peel.id, "J-1", "100")
    other = await lot(peel.id, "J-2", "100")
    facial = await _kit(db, "Peel", recipes.Line(peel.id, Decimal(5)))
    used = await _use(db, Counted(facial.id, 1), lots={peel.id: recalled.id})
    await _use(db, Counted(facial.id, 2), lots={peel.id: other.id})

    traced = await trace.forward(db, recalled.id)

    # Only the use that drew the recalled lot.
    [step] = traced.steps
    assert (step.kind, step.record_id, step.contact_id) == (trace.StepKind.USE, used.id, None)
    assert (step.lot_id, step.quantity, step.assumed) == (recalled.id, Decimal(5), False)
    gathered = await recall.gather(db, await trace.recall(db, lot_id=recalled.id))
    assert list(gathered.uses) == [used.id]
    written = recall.pdf(gathered, {}, DAY)
    assert written.startswith(b"%PDF")
