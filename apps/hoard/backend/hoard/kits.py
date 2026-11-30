"""Kits and uses (:class:`~hoard.records.Kit`, :class:`~hoard.records.Use`).

A **kit** is what is used up together doing one piece of work, such as the
supplies of a facial. Its recipe (``hoard.recipes``) holds what one uses:
materials that carry stock, bases, and variations of products that are not
bundles, each written by amount in a unit that converts to its item's
tracking unit and kept in that unit. Every kit has one, and it makes nothing.
What the work is, when it is booked and for whom belong to the software that
runs the work: it records what was used here.

A **use** records what was used up at a location on a day: a day's tally, or
one piece of work. It counts how many of each kit were used, and may draw
extras: more of an item than usual, or a one-off. Recording it draws at once,
as ``use`` adjustments: each kit's lines times its count, and each extra. A
line draws from the lot named for its item, or else from lots Hoard assumes,
as a run's lines do (``hoard.stock.assume_lots``): opened lots first, in the
order the item's picking rule takes them, and lots past their expiry last,
so that expired stock is drawn only when nothing else is there. What the
lots don't hold draws on no lot. A lot on hold is never drawn, and an item
whose category records every lot is drawn only from a lot named for it
(``hoard.holds``).

Changing a use draws it again from the start; deleting it puts back what it
drew. Either re-derives each item's cost (``hoard.costing``), and what a use
drew is valued at the item's average on its day.

A report reads uses over a period (:func:`drawn_against_counted`): per item,
what uses drew against what stocktakes found missing. The gap is what was
used beyond what was recorded, wasted or lost.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import delete, func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import costing, holds, recipes
from hoard.holds import HoldError
from hoard.recipes import RecipeError, RecipeRefused
from hoard.records import (
    PLACES,
    Adjustment,
    AdjustmentKind,
    Kit,
    Lot,
    Recipe,
    RecipeLine,
    Use,
    UseKit,
    UseLine,
)
from hoard.stock import assume_lots
from hoard.units import UnitError
from seneschal_core.db import WriteSession


class KitError(StrEnum):
    """Why a change to a kit or a use was refused: codes pages translate."""

    #: Another kit has the name.
    KIT_NAME_TAKEN = "KIT_NAME_TAKEN"
    #: A use has recorded it, so it is archived rather than deleted.
    KIT_USED = "KIT_USED"
    #: A use counts no kit and draws no extra.
    USE_EMPTY = "USE_EMPTY"
    #: A use counts one kit twice.
    USE_KIT_REPEATED = "USE_KIT_REPEATED"
    #: A lot named for an item is not one of that item's at the use's location.
    USE_LOT_MISMATCH = "USE_LOT_MISMATCH"


class KitRefused(Exception):
    def __init__(self, code: KitError | RecipeError | UnitError | HoldError) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True)
class Counted:
    """A kit a use used, and how many."""

    kit_id: int
    count: int


@dataclass
class Draw:
    """What a use draws of one item, in its tracking unit, and from which lot."""

    item_id: int
    quantity: Decimal
    lot_id: int | None = None
    #: Whether Hoard assumed the lot, rather than it being named.
    assumed: bool = False
    #: The kit it is drawn for, by its place among the use's; None for an extra.
    kit: int | None = None


async def _worked(db: AsyncSession, lines: Sequence[recipes.Line]) -> list[Decimal]:
    """Each line's quantity in its item's tracking unit, refused unless each
    is what a kit may use, written in a unit that converts."""
    try:
        await recipes.check_kinds(db, [line.item_id for line in lines])
        worked = await recipes.work_out(db, Recipe(), lines)
    except RecipeRefused as refused:
        raise KitRefused(refused.code) from None
    return worked.figures.quantities


async def save_kit(
    db: WriteSession, kit: Kit, recipe: Recipe, lines: Sequence[recipes.Line]
) -> Kit:
    """Save ``kit`` and ``recipe``, its recipe, holding ``lines`` in their
    order in place of any it held: one of the kit, written by amount."""
    named = select(Kit.id).where(Kit.name == kit.name)
    if kit.id is not None:
        named = named.where(Kit.id != kit.id)
    if (await db.exec(named)).first() is not None:
        raise KitRefused(KitError.KIT_NAME_TAKEN)
    kit.organization_id = db.organization_id
    db.add(kit)
    await db.flush()
    recipe.kit_id = kit.id
    recipe.batch_quantity = Decimal(1)
    recipe.by_ratio = False
    try:
        await recipes.save(db, recipe, lines)
    except RecipeRefused as refused:
        raise KitRefused(refused.code) from None
    return kit


async def remove_kit(db: WriteSession, kit: Kit) -> None:
    """Delete a kit no use has recorded, and its recipe."""
    used = await db.exec(select(UseKit.id).where(UseKit.kit_id == kit.id))
    if used.first() is not None:
        raise KitRefused(KitError.KIT_USED)
    await db.delete(kit)
    await db.flush()


async def recipes_of(db: AsyncSession, kit_ids: Iterable[int]) -> dict[int, Recipe]:
    """Each kit's recipe, by the kit."""
    found = await db.exec(select(Recipe).where(col(Recipe.kit_id).in_(list(kit_ids))))
    return {recipe.kit_id: recipe for recipe in found if recipe.kit_id is not None}


async def lines_of(db: AsyncSession, kit_ids: Iterable[int]) -> dict[int, list[RecipeLine]]:
    """What one of each kit uses: its recipe's lines, in their order."""
    ids = list(kit_ids)
    held = await recipes_of(db, ids)
    lines = await recipes.lines_of(db, [recipe.id for recipe in held.values()])
    return {kit_id: lines[held[kit_id].id] if kit_id in held else [] for kit_id in ids}


async def plan(
    db: AsyncSession,
    location_id: int,
    dated_on: date,
    kits: Sequence[Counted],
    extras: Sequence[recipes.Line] = (),
    lots: Mapping[int, int] | None = None,
) -> list[Draw]:
    """What a use at a location on ``dated_on`` would draw: each of
    ``kits``' lines times its count, then each of ``extras``, every
    item's from the lot ``lots`` names for it, or from lots Hoard assumes."""
    lots = lots or {}
    if not kits and not extras:
        raise KitRefused(KitError.USE_EMPTY)
    if len({counted.kit_id for counted in kits}) != len(kits):
        raise KitRefused(KitError.USE_KIT_REPEATED)
    for item_id, lot_id in lots.items():
        lot = await db.get(Lot, lot_id)
        if lot is None or (lot.item_id, lot.location_id) != (item_id, location_id):
            raise KitRefused(KitError.USE_LOT_MISMATCH)
    held = await lines_of(db, [counted.kit_id for counted in kits])
    wanted = [
        Draw(line.item_id, (line.quantity * counted.count).quantize(PLACES), kit=place)
        for place, counted in enumerate(kits)
        for line in held[counted.kit_id]
    ]
    if extras:
        quantities = await _worked(db, extras)
        wanted += [
            Draw(extra.item_id, quantity.quantize(PLACES))
            for extra, quantity in zip(extras, quantities, strict=True)
        ]
    for draw in wanted:
        draw.lot_id = lots.get(draw.item_id)
    draws = await assume_lots(db, location_id, wanted, replace, fresh_on=dated_on)
    refused = await holds.refusal(db, [(draw.item_id, draw.lot_id) for draw in draws])
    if refused is not None:
        raise KitRefused(refused)
    return draws


async def drawn_items(db: AsyncSession, use_id: int) -> set[int]:
    """The items a use drew."""
    found = await db.exec(select(UseLine.item_id).where(UseLine.use_id == use_id).distinct())
    return set(found.all())


async def record(
    db: WriteSession,
    use: Use,
    kits: Sequence[Counted],
    extras: Sequence[recipes.Line] = (),
    lots: Mapping[int, int] | None = None,
    *,
    _drew: Iterable[int] = (),
) -> Use:
    """Record ``use``: the kits it used, and what they and its extras draw,
    out of stock at once."""
    draws = await plan(db, use.location_id, use.dated_on, kits, extras, lots)
    use.organization_id = db.organization_id
    db.add(use)
    await db.flush()
    counted = [
        UseKit(
            organization_id=db.organization_id,
            use_id=use.id,
            kit_id=each.kit_id,
            count=each.count,
        )
        for each in kits
    ]
    db.add_all(counted)
    await db.flush()
    lines = [
        UseLine(
            organization_id=db.organization_id,
            use_id=use.id,
            use_kit_id=None if draw.kit is None else counted[draw.kit].id,
            item_id=draw.item_id,
            lot_id=draw.lot_id,
            quantity=draw.quantity,
            assumed=draw.assumed,
        )
        for draw in draws
    ]
    db.add_all(lines)
    await db.flush()
    db.add_all(
        Adjustment(
            organization_id=db.organization_id,
            item_id=line.item_id,
            location_id=use.location_id,
            lot_id=line.lot_id,
            kind=AdjustmentKind.USE,
            dated_on=use.dated_on,
            change=-line.quantity,
            use_line_id=line.id,
        )
        for line in lines
    )
    await db.flush()
    for item_id in sorted({draw.item_id for draw in draws} | set(_drew)):
        await costing.rederive(db, item_id)
    return use


async def _undraw(db: WriteSession, use: Use) -> set[int]:
    """Take back what ``use`` drew, its counts with it. Answers the items it drew."""
    drew = await drawn_items(db, use.id)
    await db.execute(delete(UseLine).where(col(UseLine.use_id) == use.id))
    await db.execute(delete(UseKit).where(col(UseKit.use_id) == use.id))
    await db.flush()
    return drew


async def rewrite(
    db: WriteSession,
    use: Use,
    kits: Sequence[Counted],
    extras: Sequence[recipes.Line] = (),
    lots: Mapping[int, int] | None = None,
) -> Use:
    """Record ``use`` again, as changed: what it drew goes back, and it draws anew."""
    drew = await _undraw(db, use)
    return await record(db, use, kits, extras, lots, _drew=drew)


async def remove(db: WriteSession, use: Use) -> None:
    """Delete ``use``, putting back what it drew."""
    drew = await _undraw(db, use)
    await db.delete(use)
    await db.flush()
    for item_id in sorted(drew):
        await costing.rederive(db, item_id)


@dataclass(frozen=True)
class DrawnAgainstCounted:
    """One item's use over a period: what uses drew, against what stocktakes
    found missing, each in its tracking unit."""

    item_id: int
    #: What uses drew.
    drawn: Decimal
    #: What stocktakes found missing, less what they found over.
    missing: Decimal
    #: What adjustments by hand took out, less what they put in: waste, with its reasons.
    discarded: Decimal


async def drawn_against_counted(
    db: AsyncSession, start: date, end: date
) -> list[DrawnAgainstCounted]:
    """Each item uses drew from from ``start`` to ``end``: what they drew,
    what stocktakes found missing over the same days, and what was thrown
    away by hand, at every location."""

    def out(kind: AdjustmentKind):
        return func.coalesce(-func.sum(Adjustment.change).filter(col(Adjustment.kind) == kind), 0)

    rows = await db.exec(
        select(
            col(Adjustment.item_id),
            out(AdjustmentKind.USE),
            out(AdjustmentKind.STOCKTAKE),
            out(AdjustmentKind.MANUAL),
        )
        .where(Adjustment.dated_on >= start, Adjustment.dated_on <= end)
        .group_by(col(Adjustment.item_id))
        .having(func.count().filter(col(Adjustment.kind) == AdjustmentKind.USE) > 0)
        .order_by(col(Adjustment.item_id))
    )
    return [
        DrawnAgainstCounted(
            item_id, *(Decimal(amount).quantize(PLACES) for amount in (drawn, missing, discarded))
        )
        for item_id, drawn, missing, discarded in rows.all()
    ]
