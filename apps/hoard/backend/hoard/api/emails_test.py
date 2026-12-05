"""Suppliers' emails forwarded to Hoard's address: kept, matched to their
purchase, and read, picked and downloaded from the pages."""

from __future__ import annotations

import base64
from email.message import EmailMessage

import httpx2
import pytest

from hoard.plugin_manifest import SEE_COSTS
from seneschal_core.db import WriteSession
from seneschal_core.testing import InitiativeStandIn

SALES = "sales@mill.test"


async def _send(client, stand_in: InitiativeStandIn, community_ref: str, message: EmailMessage):
    """Post ``message`` to the email hook, as Initiative does once a member sends it."""
    token = stand_in.lifecycle("email", community_ref=community_ref)
    raw = base64.b64encode(message.as_bytes()).decode()
    return await client.post(
        "/v1/hooks/email",
        json={"member": "member-forwarding", "message": raw},
        headers={"Authorization": f"Bearer {token}"},
    )


def _email(subject: str, text: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = "A member <member@example.test>"
    message["To"] = "hoard@acme.in.example.test"
    message["Subject"] = subject
    message.set_content(text)
    return message


def _contacts(stand_in: InitiativeStandIn, *items: dict) -> None:
    stand_in.routes[("GET", "/contacts/")] = lambda _request: httpx2.Response(
        200, json={"items": list(items), "has_next": False}
    )


async def test_an_email_naming_one_open_purchases_code_is_kept_with_it(
    client, sign_in, initiative_stand_in, community_ref, db: WriteSession, buy
):
    wanted, other = await buy(), await buy()
    closed = await buy(paid=True)
    await db.commit()
    message = _email(
        f"Fwd: {wanted.code.lower()} has shipped",
        f"Not {other.code}X, nor {closed.code}: it was paid.",
    )
    message.add_attachment(b"%PDF-1.7", maintype="application", subtype="pdf", filename="bill.pdf")

    for _ in range(2):  # Initiative delivers it again: it is kept once.
        assert (await _send(client, initiative_stand_in, community_ref, message)).status_code == 204

    await sign_in(client, (SEE_COSTS,))
    listed = (await client.get(f"/api/v1/emails?purchase_id={wanted.id}")).json()
    assert listed["total"] == 1
    [email] = listed["items"]
    assert email | {"created_at": None} == {
        "id": email["id"],
        "purchase_id": wanted.id,
        "subject": message["Subject"],
        "sender": None,
        "attachments": [{"name": "bill.pdf", "content_type": "application/pdf", "size": 8}],
        "created_at": None,
        "created_by": "member-forwarding",
    }
    attachment = await client.get(f"/api/v1/emails/{email['id']}/attachments/0")
    assert (attachment.content, attachment.headers["content-disposition"]) == (
        b"%PDF-1.7",
        "attachment; filename*=UTF-8''bill.pdf",
    )
    whole = await client.get(f"/api/v1/emails/{email['id']}/message")
    assert whole.content == message.as_bytes()
    missing = await client.get(f"/api/v1/emails/{email['id']}/attachments/1")
    assert (missing.status_code, missing.json()) == (404, {"detail": "NOT_FOUND"})


def _inline(sender_line: str) -> EmailMessage:
    return _email(
        "Fwd: Your order",
        f"Is this ours?\n\n---------- Forwarded message ---------\n{sender_line}\n"
        "Subject: Your order\n\nIt ships Monday.",
    )


@pytest.mark.parametrize(
    "forwarded",
    [
        _inline(f"From: Mill Sales <{SALES.upper()}>"),
        _inline(f"*From:* Mill Sales [mailto:{SALES}]"),
        "attached",
    ],
    ids=["inline", "inline-bold-mailto", "attached"],
)
async def test_a_forwarded_email_is_kept_with_its_senders_one_open_purchase(
    client, sign_in, initiative_stand_in, community_ref, db: WriteSession, buy, forwarded
):
    # The sender is a person at the supplier: the purchase names the supplier.
    wanted = await buy(supplier_contact_id=9)
    await buy(supplier_contact_id=10)
    await db.commit()
    _contacts(
        initiative_stand_in,
        {"id": 31, "name": "Mill Sales", "emails": [{"value": SALES}], "organization": {"id": 9}},
    )
    if forwarded == "attached":
        original = _email("Your order", "It ships Monday.")
        original.replace_header("From", f"Mill Sales <{SALES}>")
        forwarded = _email("Fwd: Your order", "Is this ours?")
        forwarded.add_attachment(original)

    assert (await _send(client, initiative_stand_in, community_ref, forwarded)).status_code == 204

    await sign_in(client, (SEE_COSTS,))
    [email] = (await client.get(f"/api/v1/emails?purchase_id={wanted.id}")).json()["items"]
    assert email["sender"] == SALES


async def test_an_email_hoard_cannot_match_waits_for_someone_to_pick_its_purchase(
    client, sign_in, initiative_stand_in, community_ref, db: WriteSession, buy
):
    one, two = await buy(supplier_contact_id=9), await buy(supplier_contact_id=9)
    await db.commit()
    _contacts(initiative_stand_in, {"id": 9, "name": "Mill", "emails": [{"value": SALES}]})
    # It names both purchases, and its sender supplies both.
    both = _inline(f"From: Mill <{SALES}>")
    both.set_content(f"{one.code} and {two.code}\n\nFrom: Mill <{SALES}>")
    assert (await _send(client, initiative_stand_in, community_ref, both)).status_code == 204

    await sign_in(client, (SEE_COSTS,))
    [waiting] = (await client.get("/api/v1/emails")).json()["items"]
    assert waiting["purchase_id"] is None

    picked = await client.patch(f"/api/v1/emails/{waiting['id']}", json={"purchase_id": two.id})
    assert picked.json()["purchase_id"] == two.id
    assert (await client.get("/api/v1/emails")).json() == {"items": [], "total": 0}
    unknown = await client.patch(f"/api/v1/emails/{waiting['id']}", json={"purchase_id": 0})
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "NOT_FOUND"})

    # Deleting its purchase leaves it waiting again; deleting it is for good.
    assert (await client.delete(f"/api/v1/purchases/{two.id}")).status_code == 204
    assert (await client.get("/api/v1/emails")).json()["total"] == 1
    assert (await client.delete(f"/api/v1/emails/{waiting['id']}")).status_code == 204
    assert (await client.get("/api/v1/emails")).json()["total"] == 0


async def test_only_a_member_who_sees_costs_reads_the_emails(client, sign_in):
    await sign_in(client)

    refused = await client.get("/api/v1/emails")

    assert (refused.status_code, refused.json()) == (403, {"detail": "COSTS_HIDDEN"})
