"""Suppliers' emails a member forwards to Hoard's address, read and matched to
the purchase they are about.

Hoard matches an email to an open purchase, one not paid or with a line still
on order (:func:`open_purchases`):

1. **By its code** (:func:`by_code`): the email, or the email it forwards,
   names exactly one open purchase's code, as a word of its own, in its subject
   or text.
2. **By its sender** (:func:`by_supplier`): the email it forwards was sent
   from an address of one of the community's contacts, and that contact, or the
   organization it belongs to, supplies exactly one open purchase. The member
   who forwarded it vouches for it. Its sender is read from the forwarded email
   (:func:`read`): its headers when it was forwarded as an attachment, or the
   first ``From:`` line a mail app writes above one forwarded inline.

Any other email waits for someone to pick its purchase.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Any

from sqlalchemy import or_
from sqlmodel import col, exists, select

from hoard.records import Purchase, PurchaseLine
from seneschal_core.db import OrganizationSession

#: The most of a subject Hoard keeps.
SUBJECT_MAX = 1000
#: The most of an attachment's name Hoard keeps.
NAME_MAX = 255
#: The tags an HTML email's text breaks its lines at.
_BREAKS = frozenset({"br", "p", "div", "tr", "li", "blockquote", "h1", "h2", "h3", "hr"})


@dataclass(frozen=True)
class Read:
    """What Hoard reads from an email."""

    subject: str
    #: The address of whoever sent the email it forwards; None when it forwards none.
    sender: str | None
    #: Its subject and text, and the forwarded email's, in lower case.
    words: str
    #: Each attachment's ``name``, ``content_type`` and ``size`` in bytes.
    attachments: list[dict[str, Any]]


class _Text(HTMLParser):
    """An HTML email's text, a line at each block."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        self.handle_starttag(tag, ())

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _text(message: EmailMessage) -> str:
    """An email's text: its plain text, or its HTML's; none when it can't be read."""
    body = message.get_body(preferencelist=("plain", "html"))
    if not isinstance(body, EmailMessage):
        return ""
    try:
        content = body.get_content()
    except (LookupError, ValueError):
        return ""
    if body.get_content_subtype() != "html":
        return content
    parser = _Text()
    parser.feed(content)
    return "".join(parser.parts)


def _address(value: str) -> str | None:
    """The address in a ``From`` header's value, in lower case, written as
    ``Name <address>``, ``Name [mailto:address]`` or alone."""
    value = value.replace("[mailto:", "<").replace("]", ">").replace("mailto:", "")
    address = parseaddr(value)[1].strip().lower()
    return address if "@" in address else None


def _inline_sender(text: str) -> str | None:
    """The sender a mail app writes above an email forwarded inline: the
    address on the text's first ``From:`` line, quoted or bold as it may be."""
    for line in text.splitlines():
        line = line.lstrip("> \t").replace("*", "")
        if line[:5].lower() == "from:":
            return _address(line[5:])
    return None


def _forwarded(message: EmailMessage) -> EmailMessage | None:
    """The email ``message`` forwards as an attachment, if it does."""
    for part in message.iter_attachments():
        if part.get_content_type() == "message/rfc822":
            inner = part.get_content()
            return inner if isinstance(inner, EmailMessage) else None
    return None


def attachments(message: Message) -> Iterator[Message]:
    """An email's attachments, the forwarded email's among them, in order:
    each part that is a file, named or sent as an attachment."""
    for part in message.walk():
        if not part.is_multipart() and (
            part.get_filename() or part.get_content_disposition() == "attachment"
        ):
            yield part


def _size(content: object) -> int:
    return len(content) if isinstance(content, bytes) else 0


def parse(raw: bytes) -> EmailMessage:
    """The email ``raw`` holds, read with the standard library's current policy."""
    return message_from_bytes(raw, policy=policy.default)


def read(raw: bytes) -> Read:
    """What Hoard reads from the email ``raw`` holds."""
    message = parse(raw)
    subject = str(message.get("subject", "")).strip()
    text = _text(message)
    forwarded = _forwarded(message)
    if forwarded is None:
        sender, inner = _inline_sender(text), ""
    else:
        sender = _address(str(forwarded.get("from", "")))
        inner = f"{forwarded.get('subject', '')}\n{_text(forwarded)}"
    return Read(
        subject=subject[:SUBJECT_MAX],
        sender=sender,
        words=f"{subject}\n{text}\n{inner}".lower(),
        attachments=[
            {
                "name": (part.get_filename() or "")[:NAME_MAX] or None,
                "content_type": part.get_content_type(),
                "size": _size(part.get_payload(decode=True)),
            }
            for part in attachments(message)
        ],
    )


@dataclass(frozen=True)
class OpenPurchase:
    id: int
    code: str
    supplier_contact_id: int | None


async def open_purchases(db: OrganizationSession) -> list[OpenPurchase]:
    """The purchases not paid, or with a line still on order."""
    on_order = exists().where(
        col(PurchaseLine.purchase_id) == Purchase.id, col(PurchaseLine.received_on).is_(None)
    )
    found = await db.exec(
        select(Purchase.id, Purchase.code, Purchase.supplier_contact_id).where(
            or_(col(Purchase.paid).is_(False), on_order)
        )
    )
    return [OpenPurchase(*row) for row in found.all()]


def _names(words: str, code: str) -> bool:
    """Whether ``words`` holds ``code`` as a word of its own: with no letter or
    digit right before or after it."""
    start = words.find(code)
    while start != -1:
        end = start + len(code)
        before = words[start - 1] if start else " "
        after = words[end] if end < len(words) else " "
        if not before.isalnum() and not after.isalnum():
            return True
        start = words.find(code, start + 1)
    return False


def _only(ids: Iterable[int]) -> int | None:
    found = set(ids)
    return found.pop() if len(found) == 1 else None


def by_code(purchases: Sequence[OpenPurchase], words: str) -> int | None:
    """The one open purchase whose code ``words`` names, if only one is."""
    return _only(p.id for p in purchases if _names(words, p.code.lower()))


def suppliers(contacts: Iterable[dict[str, Any]], sender: str) -> set[int]:
    """The contacts with the address ``sender``, as Initiative lists them, and
    the organizations they belong to."""
    found: set[int] = set()
    for contact in contacts:
        addresses = contact.get("emails") or []
        if not isinstance(contact.get("id"), int) or not any(
            isinstance(e, dict) and str(e.get("value", "")).strip().lower() == sender
            for e in addresses
        ):
            continue
        found.add(contact["id"])
        organization = contact.get("organization")
        if isinstance(organization, dict) and isinstance(organization.get("id"), int):
            found.add(organization["id"])
    return found


def by_supplier(purchases: Sequence[OpenPurchase], supplier_ids: set[int]) -> int | None:
    """The one open purchase from one of ``supplier_ids``, if only one is."""
    return _only(p.id for p in purchases if p.supplier_contact_id in supplier_ids)
