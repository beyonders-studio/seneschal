"""Safety data sheets: the binder of every material that needs a sheet or has
one (``hoard.sds``), each sheet named as the member viewing it may see it.

A sheet is named from Initiative acting for the member (``hoard.api.files``).
Until they let Hoard read their files, the binder still lists every material
and its flags, with its sheets unnamed, and says it could not name them.
"""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from hoard import sds
from hoard.api.documents import member_file
from hoard.api.files import MEMBER_READ, FileError, FileFound
from hoard.records import DocumentLink, ItemStatus
from seneschal_core.api import OrganizationSessionDep, PluginDep, SessionDep

router = APIRouter(prefix="/sds", tags=["sds"])


class SdsSheetRead(BaseModel):
    """One of a material's safety data sheets."""

    #: The document link's id.
    id: int
    file_id: int
    #: The file's name; null when the member may not open it, it is gone, or
    #: Hoard may not yet read their files.
    name: str | None
    #: When it was revised, as it says.
    revised_on: date | None


class SdsEntryRead(BaseModel):
    """A material in the binder."""

    material_id: int
    name: str
    status: ItemStatus
    category_id: int | None
    #: The unit its stock is counted in.
    tracking_unit_id: int
    #: Whether it needs a sheet, by its own say or its category's.
    needed: bool
    #: Whether it needs one and has none.
    missing: bool
    #: Whether its newest sheet is due for review.
    old: bool
    #: What is on hand at every location.
    on_hand: Decimal
    #: The locations holding some of it.
    stocked_at: list[int]
    #: Its sheets, the most recently revised first.
    sheets: list[SdsSheetRead]


class SdsBinderRead(BaseModel):
    """Every material that needs a sheet or has one, active ones first."""

    #: How many years after its revision a sheet is due for review; null never.
    review_years: int | None
    #: Whether the sheets could be named: false until the member lets Hoard
    #: read their files.
    named: bool
    entries: list[SdsEntryRead]


async def _names(
    plugin: PluginDep, session: SessionDep, links: list[DocumentLink]
) -> tuple[dict[int, FileFound | None], bool]:
    """Each sheet's file as the member may see it, and whether they could be
    read at all."""
    try:
        files = await asyncio.gather(
            *(member_file(plugin, session, link.file_id) for link in links)
        )
    except HTTPException as refused:
        if refused.detail != FileError.FILES_CONSENT_REQUIRED:
            raise
        return {}, False
    return {link.id: file for link, file in zip(links, files, strict=True)}, True


@router.get("", responses=MEMBER_READ)
async def read_sds_binder(
    db: OrganizationSessionDep, plugin: PluginDep, session: SessionDep
) -> SdsBinderRead:
    """The binder: every material that needs a safety data sheet or has one,
    with its sheets, where it is stocked, and whether it is missing a sheet or
    its newest is due for review."""
    entries = await sds.binder(db)
    years = await sds.review_years(db)
    today = date.today()
    files, named = await _names(plugin, session, [link for each in entries for link in each.sheets])
    return SdsBinderRead(
        review_years=years,
        named=named,
        entries=[
            SdsEntryRead(
                material_id=entry.material.id,
                name=entry.material.name,
                status=entry.material.status,
                category_id=entry.material.category_id,
                tracking_unit_id=entry.material.tracking_unit_id,
                needed=entry.needed,
                missing=entry.missing,
                old=entry.old(years, today),
                on_hand=entry.on_hand,
                stocked_at=entry.stocked_at,
                sheets=[
                    SdsSheetRead(
                        id=link.id,
                        file_id=link.file_id,
                        name=file.name if (file := files.get(link.id)) else None,
                        revised_on=link.revised_on,
                    )
                    for link in entry.sheets
                ],
            )
            for entry in entries
        ],
    )
