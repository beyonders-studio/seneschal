"""Safety data sheets: which materials need one, and the binder of them.

A material **needs** a safety data sheet when it says so
(:attr:`Material.needs_sds`), else when its category does
(:attr:`Category.needs_sds`). Its **sheets** are the Initiative files linked
to it as one (:attr:`DocumentRole.SDS`), each with the date it was revised,
as the sheet says.

The **binder** (:func:`binder`) lists every material that needs a sheet or
has one, active ones first: its sheets, the most recently revised first,
where it is stocked, and two flags. A material is **missing** its sheet when
it needs one and has none; its sheet is **old** when the organization reviews
sheets every so many years (:attr:`OrganizationSettings.sds_review_years`)
and its newest was revised longer ago than that, or doesn't say when.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, false, func, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard.records import (
    Category,
    DocumentLink,
    DocumentRole,
    ItemStatus,
    Material,
    OrganizationSettings,
    StockLevel,
)


def needs_sds() -> ColumnElement[bool]:
    """Whether a material needs a sheet, in a query of materials joined,
    outer, to their categories."""
    return func.coalesce(col(Material.needs_sds), col(Category.needs_sds), false())


def _sheets() -> ColumnElement[bool]:
    """Whether a document link is a sheet."""
    return col(DocumentLink.role) == DocumentRole.SDS.value


async def needed(db: AsyncSession, material_ids: Iterable[int]) -> dict[int, bool]:
    """Whether each material needs a sheet."""
    ids = list(set(material_ids))
    if not ids:
        return {}
    found = await db.exec(
        select(Material.id, needs_sds())
        .outerjoin(Category, col(Category.id) == Material.category_id)
        .where(col(Material.id).in_(ids))
    )
    return {material_id: bool(needs) for material_id, needs in found.all()}


async def sheets(db: AsyncSession, material_ids: Iterable[int]) -> dict[int, list[DocumentLink]]:
    """Each material's sheets, the most recently revised first, one that
    doesn't say when last."""
    ids = list(set(material_ids))
    found: dict[int, list[DocumentLink]] = defaultdict(list)
    if not ids:
        return found
    links = await db.exec(
        select(DocumentLink)
        .where(_sheets(), col(DocumentLink.material_id).in_(ids))
        .order_by(
            col(DocumentLink.revised_on).desc().nulls_last(),
            col(DocumentLink.id).desc(),
        )
    )
    for link in links.all():
        if link.material_id is not None:
            found[link.material_id].append(link)
    return found


async def missing_ids(db: AsyncSession, material_ids: Iterable[int]) -> set[int]:
    """Of ``material_ids``, the ones that need a sheet and have none."""
    ids = list(set(material_ids))
    needs = await needed(db, ids)
    held = await sheets(db, [material_id for material_id, needs in needs.items() if needs])
    return {material_id for material_id, needs in needs.items() if needs and not held[material_id]}


def is_old(newest: DocumentLink | None, review_years: int | None, today: date) -> bool:
    """Whether a material's newest sheet is due for review ``today``."""
    if newest is None or review_years is None:
        return False
    if newest.revised_on is None:
        return True
    try:
        due = newest.revised_on.replace(year=newest.revised_on.year + review_years)
    except ValueError:
        # The 29th of February, in a year that has none.
        due = newest.revised_on.replace(year=newest.revised_on.year + review_years, day=28)
    return due <= today


@dataclass
class Entry:
    """A material in the binder."""

    material: Material
    #: Whether it needs a sheet.
    needed: bool
    #: Its sheets, the most recently revised first.
    sheets: list[DocumentLink]
    #: What is on hand at every location.
    on_hand: Decimal = Decimal(0)
    #: The locations holding some of it.
    stocked_at: list[int] = field(default_factory=list)

    @property
    def missing(self) -> bool:
        return self.needed and not self.sheets

    def old(self, review_years: int | None, today: date) -> bool:
        return is_old(self.sheets[0] if self.sheets else None, review_years, today)


async def review_years(db: AsyncSession) -> int | None:
    """How many years after its revision a sheet is due for review; None never."""
    return (await db.exec(select(OrganizationSettings.sds_review_years))).first()


async def binder(db: AsyncSession) -> list[Entry]:
    """Every material that needs a sheet or has one: active ones first, then
    by name."""
    held = select(DocumentLink.material_id).where(_sheets())
    found = await db.exec(
        select(Material, needs_sds())
        .outerjoin(Category, col(Category.id) == Material.category_id)
        .where(or_(needs_sds(), col(Material.id).in_(held)))
        .order_by(
            col(Material.status) != ItemStatus.ACTIVE,
            func.lower(Material.name),
            col(Material.id),
        )
    )
    entries = [Entry(material, bool(needs), []) for material, needs in found.all()]
    by_id = {entry.material.id: entry for entry in entries}
    for material_id, linked in (await sheets(db, by_id)).items():
        by_id[material_id].sheets = linked
    levels = await db.exec(
        select(col(StockLevel.item_id), col(StockLevel.location_id), col(StockLevel.quantity))
        .where(col(StockLevel.item_id).in_(list(by_id)))
        .order_by(col(StockLevel.location_id))
    )
    for item_id, location_id, quantity in levels.all():
        entry = by_id[item_id]
        entry.on_hand += quantity
        if quantity > 0:
            entry.stocked_at.append(location_id)
    return entries
