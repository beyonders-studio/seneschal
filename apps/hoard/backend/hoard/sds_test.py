"""Safety data sheets: which materials need one, and the binder of them."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hoard import sds
from hoard.records import (
    Adjustment,
    AdjustmentKind,
    Category,
    CategoryKind,
    DocumentLink,
    DocumentRole,
    ItemStatus,
    Location,
)
from hoard.stock import adjust
from seneschal_core.db import WriteSession


async def _category(db: WriteSession, name: str, needs_sds: bool) -> Category:
    category = Category(
        organization_id=db.organization_id,
        kind=CategoryKind.MATERIAL,
        name=name,
        needs_sds=needs_sds,
    )
    db.add(category)
    await db.flush()
    return category


async def _sheet(
    db: WriteSession, material_id: int, file_id: int, revised_on: date | None
) -> DocumentLink:
    link = DocumentLink(
        organization_id=db.organization_id,
        file_id=file_id,
        material_id=material_id,
        role=DocumentRole.SDS,
        revised_on=revised_on,
    )
    db.add(link)
    await db.flush()
    return link


async def test_a_material_needs_a_sheet_by_its_own_say_else_its_categorys(
    db: WriteSession, material
):
    chemicals = await _category(db, "Chemicals", needs_sds=True)
    supplies = await _category(db, "Supplies", needs_sds=False)
    acetone = await material("Acetone", category_id=chemicals.id)
    gloves = await material("Gloves", category_id=supplies.id)
    soap = await material("Soap", category_id=chemicals.id, needs_sds=False)
    bleach = await material("Bleach", needs_sds=True)
    loose = await material("Cotton")

    assert await sds.needed(db, [acetone.id, gloves.id, soap.id, bleach.id, loose.id]) == {
        acetone.id: True,
        gloves.id: False,
        soap.id: False,
        bleach.id: True,
        loose.id: False,
    }
    await _sheet(db, bleach.id, 7, date(2025, 3, 1))
    assert await sds.missing_ids(db, [acetone.id, gloves.id, bleach.id]) == {acetone.id}


def test_a_sheet_is_due_for_review_its_years_after_its_revision():
    sheet = DocumentLink(file_id=1, revised_on=date(2023, 6, 1))
    undated = DocumentLink(file_id=2)
    leap = DocumentLink(file_id=3, revised_on=date(2024, 2, 29))

    assert not sds.is_old(sheet, None, date(2030, 1, 1))
    assert not sds.is_old(sheet, 3, date(2026, 5, 31))
    assert sds.is_old(sheet, 3, date(2026, 6, 1))
    assert sds.is_old(undated, 3, date(2026, 6, 1))
    assert not sds.is_old(None, 3, date(2026, 6, 1))
    assert sds.is_old(leap, 1, date(2025, 2, 28))


async def test_the_binder_lists_what_needs_a_sheet_or_has_one_with_where_it_is_stocked(
    db: WriteSession, main: Location, material
):
    chemicals = await _category(db, "Chemicals", needs_sds=True)
    room = Location(organization_id=db.organization_id, name="Treatment room")
    db.add(room)
    await db.flush()
    peel = await material("Peel", category_id=chemicals.id)
    acetone = await material("acetone", category_id=chemicals.id)
    wax = await material("Wax")
    gone = await material("Old disinfectant", needs_sds=True, status=ItemStatus.ARCHIVED)
    await material("Gloves")
    older = await _sheet(db, wax.id, 8, date(2022, 1, 1))
    newer = await _sheet(db, wax.id, 9, date(2025, 1, 1))
    for location, quantity in ((main, "2"), (room, "1")):
        await adjust(
            db,
            Adjustment(
                item_id=peel.id,
                location_id=location.id,
                kind=AdjustmentKind.MANUAL,
                dated_on=date(2026, 11, 2),
                change=Decimal(quantity),
            ),
        )

    entries = await sds.binder(db)

    assert [(e.material.name, e.needed, e.missing) for e in entries] == [
        ("acetone", True, True),
        ("Peel", True, True),
        ("Wax", False, False),
        ("Old disinfectant", True, True),
    ]
    by_name = {entry.material.name: entry for entry in entries}
    assert (by_name["Peel"].on_hand, by_name["Peel"].stocked_at) == (3, [main.id, room.id])
    assert [link.id for link in by_name["Wax"].sheets] == [newer.id, older.id]
    assert by_name["Wax"].old(3, date(2027, 6, 1)) is False
    assert by_name["Wax"].old(2, date(2027, 6, 1)) is True
    assert acetone.id in {entry.material.id for entry in entries}
    assert gone.id == entries[-1].material.id
