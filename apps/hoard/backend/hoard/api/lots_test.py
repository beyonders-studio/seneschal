"""A lot on its own page: what it is a lot of, and its open hold."""

from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import select

from hoard.records import Lot, Product
from hoard.stock import add_product
from seneschal_core.db import WriteSession


async def test_a_lot_reads_with_its_item_and_its_open_hold(
    client, sign_in, db: WriteSession, material, lot, hold
):
    flour = await material("Flour")
    plain = await lot(flour.id, "F-1", "3")
    _, chai = await add_product(db, Product(name="Chai"))
    curing = await lot(chai.id, "C-1", "5")
    held = await hold(curing)
    await db.commit()
    await sign_in(client)

    bought = (await client.get(f"/api/v1/lots/{plain.id}")).json()
    made = (await client.get(f"/api/v1/lots/{curing.id}")).json()
    missing = await client.get("/api/v1/lots/999999")

    assert (bought["number"], bought["item"]["name"], bought["product_id"]) == (
        "F-1",
        "Flour",
        None,
    )
    assert (bought["on_hold"], bought["hold"], bought["created_by"]) == (False, None, "member-ref")
    assert (made["item"]["kind"], made["product_id"], made["on_hold"]) == (
        "variation",
        chai.product_id,
        True,
    )
    assert (made["hold"]["id"], made["hold"]["reason_id"]) == (held.id, held.reason_id)
    assert (missing.status_code, missing.json()) == (404, {"detail": "NOT_FOUND"})


async def test_a_lot_holding_stock_says_when_it_expires_soon_or_has_expired(
    client, sign_in, db: WriteSession, material, lot
):
    today = date.today()
    peel = await material("Peel", warn_days=10)
    soon = await lot(peel.id, "P-1", "1", expires_on=today + timedelta(days=10))
    past = await lot(peel.id, "P-2", "1", expires_on=today - timedelta(days=1))
    later = await lot(peel.id, "P-3", "1", expires_on=today + timedelta(days=11))
    await db.commit()
    await sign_in(client)

    read = [(await client.get(f"/api/v1/lots/{each.id}")).json() for each in (soon, past, later)]
    page = (await client.get(f"/api/v1/materials/{peel.id}")).json()

    assert [each["expiry"] for each in read] == ["expiring", "expired", None]
    assert [(each["number"], each["expiry"]) for each in page["lots"]] == [
        ("P-1", "expiring"),
        ("P-2", "expired"),
        ("P-3", None),
    ]


async def test_a_lot_is_opened_into_a_lot_of_its_own_and_that_is_undone(
    client, sign_in, db: WriteSession, material, lot, hold
):
    today = date.today()
    adhesive = await material("Adhesive", open_days=42)
    sealed = await lot(adhesive.id, "A-1", "6", expires_on=today + timedelta(days=200))
    held = await lot(adhesive.id, "A-2", "1")
    await hold(held)
    await db.commit()
    await sign_in(client)

    response = await client.post(
        f"/api/v1/lots/{sealed.id}/open", json={"quantity": "1", "opened_on": str(today)}
    )
    assert response.status_code == 201
    opened = response.json()
    assert (opened["number"], opened["balance"], opened["opened_on"]) == (
        "A-1",
        "1.000000",
        str(today),
    )
    assert (opened["opened_from_id"], opened["expires_on"]) == (
        sealed.id,
        str(today + timedelta(days=42)),
    )
    assert (opened["open_days"], opened["opening_undoable"]) == (42, True)
    page = (await client.get(f"/api/v1/materials/{adhesive.id}")).json()
    assert [(each["number"], each["balance"], each["opened_on"]) for each in page["lots"]] == [
        ("A-1", "5.000000", None),
        ("A-1", "1.000000", str(today)),
        ("A-2", "1.000000", None),
    ]

    async def refused(path: str, **body: str) -> tuple[int, dict]:
        answer = await client.post(path, json={"quantity": "1", **body})
        return answer.status_code, answer.json()

    assert await refused(f"/api/v1/lots/{opened['id']}/open") == (409, {"detail": "LOT_OPENED"})
    assert await refused(f"/api/v1/lots/{held.id}/open") == (409, {"detail": "LOT_ON_HOLD"})
    assert await refused(f"/api/v1/lots/{sealed.id}/open", quantity="6") == (
        409,
        {"detail": "OPEN_OVER_BALANCE"},
    )
    assert (
        await client.post(f"/api/v1/lots/{sealed.id}/open", json={"quantity": "0"})
    ).status_code == 422
    assert (
        await client.post("/api/v1/lots/999999/open", json={"quantity": "1"})
    ).status_code == 404

    not_opened = await client.delete(f"/api/v1/lots/{sealed.id}/opening")
    assert (not_opened.status_code, not_opened.json()) == (409, {"detail": "LOT_NOT_OPENED"})
    assert (await client.delete(f"/api/v1/lots/{opened['id']}/opening")).status_code == 204
    assert (await client.get(f"/api/v1/lots/{opened['id']}")).status_code == 404
    assert (await client.get(f"/api/v1/lots/{sealed.id}")).json()["balance"] == "6.000000"
    assert (await db.exec(select(Lot.id).where(Lot.opened_from_id == sealed.id))).all() == []
