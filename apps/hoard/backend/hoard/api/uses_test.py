"""Uses, recording what was used up, through the API."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from hoard import kits, plugin_manifest, recipes
from hoard.records import Kit, Location, OrganizationSettings, Recipe, Use
from hoard.stock import on_hand
from seneschal_core.db import WriteSession


async def test_a_use_is_previewed_recorded_changed_and_deleted(
    client, sign_in, db: WriteSession, main: Location, material, lot
):
    today = date.today()
    wax = await material("Hard wax", warn_days=30)
    cotton = await material("Cotton")
    await lot(wax.id, "W-1", "40", expires_on=today + timedelta(days=10), unit_cost="0.02")
    later = await lot(
        wax.id, "W-2", "1000", expires_on=today + timedelta(days=300), unit_cost="0.02"
    )
    await lot(cotton.id, "C-1", "100")
    brazilian = await kits.save_kit(
        db, Kit(name="Brazilian"), Recipe(), [recipes.Line(wax.id, Decimal(25))]
    )
    db.add(OrganizationSettings(organization_id=db.organization_id, kits=True))
    await db.commit()
    await sign_in(client, (plugin_manifest.SEE_COSTS,))
    body = {
        "kits": [{"kit_id": brazilian.id, "count": 2}],
        "extras": [{"item_id": cotton.id, "quantity": "3"}],
    }

    preview = await client.post("/api/v1/uses/preview", json=body)

    assert preview.status_code == 200, preview.text
    lines = preview.json()["lines"]
    assert [
        (
            line["item"]["name"],
            line["kit_id"],
            Decimal(line["quantity"]),
            line["lot"]["number"],
            line["lot"]["expiry"],
            line["assumed"],
        )
        for line in lines
    ] == [
        ("Hard wax", brazilian.id, 40, "W-1", "expiring", True),
        ("Hard wax", brazilian.id, 10, "W-2", None, True),
        ("Cotton", None, 3, "C-1", None, True),
    ]
    assert [lot["number"] for lot in lines[0]["lots"]] == ["W-1", "W-2"]
    assert await on_hand(db, wax.id, main.id) == 1040

    recorded = await client.post(
        "/api/v1/uses",
        json={
            **body,
            "lots": [{"item_id": wax.id, "lot_id": later.id}],
            "notes": "Busy day",
        },
    )

    assert recorded.status_code == 201, recorded.text
    use = recorded.json()
    assert (use["dated_on"], use["location_id"], use["notes"]) == (str(today), main.id, "Busy day")
    assert use["kits"] == [{"kit_id": brazilian.id, "name": "Brazilian", "count": 2}]
    assert [(line["lot"]["number"], line["assumed"]) for line in use["lines"]] == [
        ("W-2", False),
        ("C-1", True),
    ]
    # 50 g of wax at 2 cents, and 3 cotton at 1.
    assert Decimal(use["cost"]) == Decimal(4)
    listed = (await client.get("/api/v1/uses")).json()
    assert (listed["total"], listed["items"][0]["drawn"]) == (1, 2)
    # A kit's uses.
    used = (await client.get("/api/v1/uses", params={"kit_id": brazilian.id})).json()
    assert used["total"] == 1

    kept = {"kits": [{"kit_id": brazilian.id, "count": 1}]}
    undated = await client.put(f"/api/v1/uses/{use['id']}", json=kept)
    assert undated.status_code == 422
    changed = await client.put(
        f"/api/v1/uses/{use['id']}",
        json=kept | {"dated_on": use["dated_on"], "location_id": use["location_id"]},
    )
    assert changed.status_code == 200, changed.text
    assert [Decimal(line["quantity"]) for line in changed.json()["lines"]] == [25]
    assert changed.json()["notes"] is None
    assert await on_hand(db, cotton.id, main.id) == 100

    assert (await client.delete(f"/api/v1/uses/{use['id']}")).status_code == 204
    assert await on_hand(db, wax.id, main.id) == 1040
    assert (await client.get("/api/v1/uses")).json()["total"] == 0


async def test_a_use_is_refused_when_empty_or_naming_another_items_lot(
    client, sign_in, db: WriteSession, material, lot
):
    wax = await material("Hard wax")
    cotton = await material("Cotton")
    cotton_lot = await lot(cotton.id, "C-1", "10")
    brazilian = await kits.save_kit(
        db, Kit(name="Brazilian"), Recipe(), [recipes.Line(wax.id, Decimal(25))]
    )
    db.add(OrganizationSettings(organization_id=db.organization_id, kits=True))
    await db.commit()
    await sign_in(client)

    empty = await client.post("/api/v1/uses", json={})
    mismatched = await client.post(
        "/api/v1/uses",
        json={
            "kits": [{"kit_id": brazilian.id, "count": 1}],
            "lots": [{"item_id": wax.id, "lot_id": cotton_lot.id}],
        },
    )
    unknown = await client.post("/api/v1/uses", json={"kits": [{"kit_id": 999_999, "count": 1}]})

    assert (empty.status_code, empty.json()["code"]) == (422, "USE_EMPTY")
    assert (mismatched.status_code, mismatched.json()["code"]) == (422, "USE_LOT_MISMATCH")
    assert (unknown.status_code, unknown.json()["code"]) == (404, "NOT_FOUND")


async def test_the_report_reads_what_uses_drew_by_item(
    client, sign_in, db: WriteSession, main: Location, material, lot
):
    wax = await material("Hard wax")
    await lot(wax.id, "W-1", "1000")
    brazilian = await kits.save_kit(
        db, Kit(name="Brazilian"), Recipe(), [recipes.Line(wax.id, Decimal(25))]
    )
    monday = date(2026, 11, 23)
    use_day = monday + timedelta(days=1)
    await kits.record(
        db,
        Use(dated_on=use_day, location_id=main.id),
        [kits.Counted(brazilian.id, 3)],
    )
    await db.commit()
    await sign_in(client)
    period = {"start": str(monday), "end": str(monday + timedelta(days=6))}

    against = (await client.get("/api/v1/reports/drawn-against-counted", params=period)).json()[
        "items"
    ]
    backwards = await client.get(
        "/api/v1/reports/drawn-against-counted",
        params={"start": period["end"], "end": period["start"]},
    )

    assert [
        (row["item"]["name"], Decimal(row["drawn"]), Decimal(row["missing"])) for row in against
    ] == [("Hard wax", 75, 0)]
    assert (backwards.status_code, backwards.json()["code"]) == (422, "PERIOD_INVALID")
