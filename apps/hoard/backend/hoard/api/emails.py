"""Suppliers' emails a member forwards to Hoard's address: the ``email`` hook
that keeps each one, matched to its purchase where it can be (``hoard.emails``),
and the routes that list a purchase's emails, or those waiting for one, pick an
email's purchase, and download it or its attachments.

An email often says what was paid, so only a member who sees costs reads them
(``COSTS_HIDDEN`` otherwise).
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime
from itertools import islice
from typing import Annotated, Any, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer
from sqlmodel import col, select

from hoard import emails
from hoard.api.adjustments import NOT_FOUND, known
from hoard.api.contacts import community_items
from hoard.api.deps import HoardError, SeesCostsDep
from hoard.api.shapes import Page, PageDep
from hoard.purchases import PurchaseError
from hoard.records import Email, Purchase
from seneschal_core.api import OrganizationSessionDep, WriteSessionDep, refuse
from seneschal_core.db import OrganizationSession
from seneschal_core.platform import HookCall, organization_session, write_session


def _sees_costs(sees_costs: SeesCostsDep) -> None:
    if not sees_costs:
        raise refuse(status.HTTP_403_FORBIDDEN, PurchaseError.COSTS_HIDDEN)


router = APIRouter(prefix="/emails", tags=["emails"], dependencies=[Depends(_sees_costs)])

#: How a download is sent: always saved, never shown in the page.
_DOWNLOAD_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private"}
#: An email read without the message it holds.
_WITHOUT_MESSAGE = defer(cast(Any, Email.message))


async def keep(call: HookCall) -> None:
    """Keep the email a member sent to Hoard's address, with the purchase it
    is about when Hoard can tell which; one kept already is kept once."""
    assert call.message is not None
    raw = call.message
    digest = hashlib.sha256(raw).digest()
    found = await asyncio.to_thread(emails.read, raw)
    async with organization_session(call) as db:
        if (await db.exec(select(Email.id).where(Email.digest == digest))).first():
            return
        purchases = await emails.open_purchases(db)
    purchase_id = emails.by_code(purchases, found.words)
    if purchase_id is None and found.sender and any(p.supplier_contact_id for p in purchases):
        contacts = await community_items(call.plugin, call.claims.community_ref)
        purchase_id = emails.by_supplier(purchases, emails.suppliers(contacts, found.sender))
    async with write_session(call) as db:
        db.add(
            Email(
                organization_id=db.organization_id,
                purchase_id=purchase_id,
                digest=digest,
                subject=found.subject,
                sender=found.sender,
                attachments=found.attachments,
                message=raw,
            )
        )
        try:
            await db.commit()
        except IntegrityError:
            # Delivered again while the first delivery was being kept.
            await db.rollback()


class EmailAttachment(BaseModel):
    name: str | None
    content_type: str
    #: In bytes.
    size: int


class EmailRead(BaseModel):
    """An email, as a purchase's page lists it."""

    id: int
    #: The purchase it is about; none while it waits for one.
    purchase_id: int | None
    subject: str
    #: The address of whoever sent the email it forwards; none when it forwards none.
    sender: str | None
    #: Its attachments, in order: download each by its place among them.
    attachments: list[EmailAttachment]
    #: When it arrived.
    created_at: datetime
    #: The member who forwarded it.
    created_by: str | None


def _email(email: Email) -> EmailRead:
    return EmailRead.model_validate(email, from_attributes=True)


async def _found(db: OrganizationSession, email_id: int) -> Email:
    """The email ``email_id`` names, without the message it holds, or 404."""
    found = await db.get(Email, email_id, options=[_WITHOUT_MESSAGE])
    if found is None:
        raise refuse(status.HTTP_404_NOT_FOUND, HoardError.NOT_FOUND)
    return found


@router.get("")
async def list_emails(
    db: OrganizationSessionDep,
    page: PageDep,
    purchase_id: Annotated[int | None, Query()] = None,
) -> Page[EmailRead]:
    """A purchase's emails, or with no ``purchase_id`` those waiting for
    someone to pick theirs, the latest first."""
    condition = (
        col(Email.purchase_id).is_(None)
        if purchase_id is None
        else col(Email.purchase_id) == purchase_id
    )
    total = (await db.exec(select(func.count()).select_from(Email).where(condition))).one()
    found = await db.exec(
        select(Email)
        .options(_WITHOUT_MESSAGE)
        .where(condition)
        .order_by(col(Email.id).desc())
        .offset(page.offset)
        .limit(page.limit)
    )
    return Page(items=[_email(email) for email in found.all()], total=total)


class EmailUpdate(BaseModel):
    #: The purchase it is about; none to leave it waiting for one.
    purchase_id: int | None


@router.patch("/{email_id}", responses=NOT_FOUND)
async def update_email(db: WriteSessionDep, email_id: int, body: EmailUpdate) -> EmailRead:
    """Pick the purchase an email is about, or leave it waiting for one."""
    email = await _found(db, email_id)
    if body.purchase_id is not None:
        await known(db, Purchase, body.purchase_id)
    email.purchase_id = body.purchase_id
    await db.commit()
    return _email(await _found(db, email_id))


@router.delete("/{email_id}", status_code=status.HTTP_204_NO_CONTENT, responses=NOT_FOUND)
async def delete_email(db: WriteSessionDep, email_id: int) -> None:
    """Delete an email, such as one forwarded by mistake."""
    await db.delete(await _found(db, email_id))
    await db.commit()


def _download(content: bytes, media_type: str, name: str) -> Response:
    return Response(
        content,
        media_type=media_type,
        headers={
            **_DOWNLOAD_HEADERS,
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
        },
    )


@router.get("/{email_id}/message", responses=NOT_FOUND, response_class=Response)
async def download_email(db: OrganizationSessionDep, email_id: int) -> Response:
    """The email exactly as it was received, to open in a mail app."""
    email = await known(db, Email, email_id)
    return _download(email.message, "message/rfc822", "email.eml")


@router.get("/{email_id}/attachments/{index}", responses=NOT_FOUND, response_class=Response)
async def download_attachment(db: OrganizationSessionDep, email_id: int, index: int) -> Response:
    """The email's attachment at ``index`` among its attachments."""
    email = await known(db, Email, email_id)
    part: Any = None
    if index >= 0:
        message = await asyncio.to_thread(emails.parse, email.message)
        part = next(islice(emails.attachments(message), index, None), None)
    if part is None:
        raise refuse(status.HTTP_404_NOT_FOUND, HoardError.NOT_FOUND)
    content = part.get_payload(decode=True)
    return _download(
        content if isinstance(content, bytes) else b"",
        part.get_content_type(),
        part.get_filename() or "attachment",
    )
