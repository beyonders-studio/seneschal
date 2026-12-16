"""Initiative files linked to lots, products, materials, bases and
production runs (``hoard.documents``), each a document or a material's safety
data sheet with the date it was revised (``hoard.sds``), and the backup period
the organization's rules ask for (``hoard.backups``).

A linked file's name is read from Initiative acting for the member viewing
the page (``hoard.api.files``), so a file they may not open is listed without
it, and only a file they may open is linked.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from enum import StrEnum

from fastapi import APIRouter, status
from pydantic import BaseModel
from sqlmodel import SQLModel, select

from hoard import backups, documents
from hoard.api.adjustments import Responses
from hoard.api.files import MEMBER_READ, FileFound, file_found, read_for_member, unavailable
from hoard.api.settings import found
from hoard.records import (
    Base,
    DocumentLink,
    DocumentRole,
    Lot,
    Material,
    OrganizationSettings,
    Product,
    ProductionRun,
    Regime,
)
from seneschal_core.api import (
    ItemList,
    OrganizationSessionDep,
    PluginDep,
    SessionDep,
    WriteSessionDep,
    refuse,
)
from seneschal_core.initiative_api import InitiativeRefused
from seneschal_core.sessions import SessionClaims

router = APIRouter(prefix="/documents", tags=["documents"])

#: The record each way of naming one is.
_RECORDS: dict[str, type[SQLModel]] = {
    "lot_id": Lot,
    "product_id": Product,
    "material_id": Material,
    "base_id": Base,
    "run_id": ProductionRun,
}


class DocumentError(StrEnum):
    """Why a document was refused."""

    #: A document is linked to exactly one lot, product, material, base or run.
    ONE_RECORD_REQUIRED = "ONE_RECORD_REQUIRED"
    #: Only a material has a safety data sheet.
    SDS_MATERIAL_ONLY = "SDS_MATERIAL_ONLY"
    #: No file the member may open has that id.
    FILE_NOT_FOUND = "FILE_NOT_FOUND"


class DocumentCreate(BaseModel):
    """A file to link, the one lot, product, material, base or production run
    it is linked to, and what it is to it: a material's safety data sheet,
    with the date it was revised, or a document."""

    file_id: int
    lot_id: int | None = None
    product_id: int | None = None
    material_id: int | None = None
    base_id: int | None = None
    run_id: int | None = None
    role: DocumentRole | None = None
    revised_on: date | None = None


class DocumentUpdate(BaseModel):
    """What a linked file is to its record, and when a safety data sheet was
    revised: each left as it is unless sent, and cleared with null."""

    role: DocumentRole | None = None
    revised_on: date | None = None


def _one_record(**named: int | None) -> tuple[str, int]:
    """The one record ``named`` names, as its column and id, or 422
    ``ONE_RECORD_REQUIRED``."""
    given = [(name, record_id) for name, record_id in named.items() if record_id is not None]
    if len(given) != 1:
        raise refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, DocumentError.ONE_RECORD_REQUIRED)
    return given[0]


class DocumentRead(BaseModel):
    """A linked file."""

    #: The link's id.
    id: int
    file_id: int
    #: The file's name; None when the member may not open it, or it is gone.
    name: str | None
    file_type: str | None
    #: What it is to its record; null for a document.
    role: DocumentRole | None
    #: When a safety data sheet was revised, as it says.
    revised_on: date | None
    created_at: datetime
    created_by: str | None


def _read(link: DocumentLink, file: FileFound | None) -> DocumentRead:
    return DocumentRead(
        id=link.id,
        file_id=link.file_id,
        name=file.name if file else None,
        file_type=file.file_type if file else None,
        role=link.role,
        revised_on=link.revised_on,
        created_at=link.created_at,
        created_by=link.created_by,
    )


def _role_fits(role: DocumentRole | None, material_id: int | None) -> None:
    """Refuse (422) a safety data sheet linked to anything but a material."""
    if role is DocumentRole.SDS and material_id is None:
        raise refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, DocumentError.SDS_MATERIAL_ONLY)


async def member_file(plugin: PluginDep, session: SessionClaims, file_id: int) -> FileFound | None:
    """The file the member may open by ``file_id``, without its body, or None."""
    try:
        answer = await read_for_member(
            plugin, session, f"/files/{file_id}", {"include_content": "false"}
        )
    except InitiativeRefused as refused:
        if refused.status_code >= 500:
            raise unavailable() from None
        return None
    return file_found(answer)


_LIST: Responses = {**MEMBER_READ, 422: {"description": "ONE_RECORD_REQUIRED"}}


@router.get("", responses=_LIST)
async def list_documents(
    db: OrganizationSessionDep,
    plugin: PluginDep,
    session: SessionDep,
    lot_id: int | None = None,
    product_id: int | None = None,
    material_id: int | None = None,
    base_id: int | None = None,
    run_id: int | None = None,
) -> ItemList[DocumentRead]:
    """The files linked to one lot, product, material, base or production run,
    in the order they were linked, each named as the member may see it."""
    name, record_id = _one_record(
        lot_id=lot_id,
        product_id=product_id,
        material_id=material_id,
        base_id=base_id,
        run_id=run_id,
    )
    linked = await documents.links(db, **{name: record_id})
    files = await asyncio.gather(*(member_file(plugin, session, link.file_id) for link in linked))
    return ItemList(items=[_read(link, file) for link, file in zip(linked, files, strict=True)])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        **MEMBER_READ,
        404: {"description": "NOT_FOUND, FILE_NOT_FOUND"},
        422: {"description": "ONE_RECORD_REQUIRED, SDS_MATERIAL_ONLY"},
    },
)
async def link_document(
    body: DocumentCreate, db: WriteSessionDep, plugin: PluginDep, session: SessionDep
) -> DocumentRead:
    """Link a file the member may open to one lot, product, material, base or
    production run, as a document or a material's safety data sheet; linking
    it again answers the link, as what it is now sent as."""
    name, record_id = _one_record(**body.model_dump(exclude={"file_id", "role", "revised_on"}))
    _role_fits(body.role, body.material_id)
    await found(db, _RECORDS[name], record_id)
    file = await member_file(plugin, session, body.file_id)
    if file is None:
        raise refuse(status.HTTP_404_NOT_FOUND, DocumentError.FILE_NOT_FOUND)
    link = await documents.link(db, body.file_id, **{name: record_id})
    if (link.role, link.revised_on) != (body.role, body.revised_on):
        link.sqlmodel_update({"role": body.role, "revised_on": body.revised_on})
        db.add(link)
    await db.commit()
    await db.refresh(link)
    return _read(link, file)


@router.patch(
    "/{document_id}",
    responses={
        **MEMBER_READ,
        404: {"description": "NOT_FOUND"},
        422: {"description": "SDS_MATERIAL_ONLY"},
    },
)
async def update_document(
    document_id: int,
    body: DocumentUpdate,
    db: WriteSessionDep,
    plugin: PluginDep,
    session: SessionDep,
) -> DocumentRead:
    """Change what a linked file is to its record, or when a safety data sheet
    was revised."""
    link = await found(db, DocumentLink, document_id)
    changes = body.model_dump(include=body.model_fields_set)
    _role_fits(changes.get("role", link.role), link.material_id)
    link.sqlmodel_update(changes)
    db.add(link)
    await db.commit()
    await db.refresh(link)
    return _read(link, await member_file(plugin, session, link.file_id))


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"description": "NOT_FOUND"}},
)
async def unlink_document(document_id: int, db: WriteSessionDep) -> None:
    """Unlink a file; the file stays in Initiative."""
    await db.delete(await found(db, DocumentLink, document_id))
    await db.commit()


class DocumentBackupPeriod(BaseModel):
    """How long the organization's rules ask for records to be kept."""

    #: The longest any of the rules it keeps records for asks; None for none.
    months: int | None


@router.get("/backup-period")
async def read_backup_period(db: OrganizationSessionDep) -> DocumentBackupPeriod:
    """How long the rules the organization keeps records for ask them kept:
    the longest any of them asks."""
    settings = (await db.exec(select(OrganizationSettings))).first()
    ticked = settings.regimes if settings else []
    return DocumentBackupPeriod(months=backups.period(Regime(regime) for regime in ticked))
