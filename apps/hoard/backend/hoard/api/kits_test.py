"""Kits, and what one uses, through the API."""

from __future__ import annotations

from decimal import Decimal

from sqlmodel import select

from hoard import plugin_manifest
from hoard.records import OrganizationSettings, Recipe, Unit
from seneschal_core.db import WriteSession


async def _kitting(db: WriteSession) -> None:
    db.add(OrganizationSettings(organization_id=db.organization_id, kits=True))
    await db.commit()


async def test_a_kit_is_added_read_with_its_cost_changed_and_deleted(
    client, sign_in, db: WriteSession, material, lot, unit: Unit
):
    wax = await material("Hard wax")
    strips = await material("Strips")
    await lot(wax.id, "W-1", "1000", unit_cost="0.02")
    await _kitting(db)
    await sign_in(client, (plugin_manifest.SEE_COSTS,))

    made = await client.post(
        "/api/v1/kits",
        json={
            "name": " Brazilian ",
            "lines": [
                {"item_id": wax.id, "written": "25", "unit_id": unit.id},
                {"item_id": strips.id, "written": "4"},
            ],
        },
    )
    assert made.status_code == 201, made.text
    kit = made.json()
    assert (kit["name"], kit["status"]) == ("Brazilian", "active")
    assert [
        (line["item"]["name"], Decimal(line["quantity"]), line["tracking_unit_id"])
        for line in kit["lines"]
    ] == [("Hard wax", 25, unit.id), ("Strips", 4, unit.id)]
    # Strips never had a cost, so what one costs leaves them out.
    assert Decimal(kit["lines"][0]["cost"]["amount"]) == Decimal("0.5")
    assert kit["lines"][1]["cost"]["amount"] is None
    assert (Decimal(kit["cost"]["total"]), kit["cost"]["incomplete"]) == (
        Decimal("0.5"),
        True,
    )

    taken = await client.post("/api/v1/kits", json={"name": "Brazilian"})
    assert (taken.status_code, taken.json()) == (409, {"detail": "KIT_NAME_TAKEN"})
    repeated = await client.post(
        "/api/v1/kits",
        json={
            "name": "Twice",
            "lines": [{"item_id": wax.id, "written": "1"}, {"item_id": wax.id, "written": "2"}],
        },
    )
    assert (repeated.status_code, repeated.json()) == (422, {"detail": "RECIPE_LINE_REPEATED"})

    changed = await client.put(
        f"/api/v1/kits/{kit['id']}",
        json={"name": "Brazilian wax", "status": "archived", "lines": []},
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["name"], changed.json()["lines"]) == ("Brazilian wax", [])
    assert (await client.get("/api/v1/kits")).json() == []
    listed = (await client.get("/api/v1/kits", params={"include_archived": True})).json()
    assert [each["name"] for each in listed] == ["Brazilian wax"]

    deleted = await client.delete(f"/api/v1/kits/{kit['id']}")
    assert deleted.status_code == 204
    missing = await client.get(f"/api/v1/kits/{kit['id']}")
    assert (missing.status_code, missing.json()) == (404, {"detail": "NOT_FOUND"})


async def test_a_kit_reads_no_cost_to_a_member_who_doesnt_see_costs(
    client, sign_in, db: WriteSession, material
):
    wax = await material("Hard wax")
    await _kitting(db)
    await sign_in(client)

    made = await client.post(
        "/api/v1/kits",
        json={"name": "Brow wax", "lines": [{"item_id": wax.id, "written": "5"}]},
    )

    assert made.json()["cost"] is None
    assert made.json()["lines"][0]["cost"] is None


async def test_a_kits_recipe_is_read_only_with_it_and_a_draft_is_worked_out_with_making_off(
    client, sign_in, db: WriteSession, material
):
    wax = await material("Hard wax")
    db.add(OrganizationSettings(organization_id=db.organization_id, kits=True, making=False))
    await db.commit()
    await sign_in(client)

    made = await client.post(
        "/api/v1/kits",
        json={"name": "Brow wax", "lines": [{"item_id": wax.id, "written": "5"}]},
    )
    assert made.status_code == 201, made.text
    recipe = (await db.exec(select(Recipe).where(Recipe.kit_id == made.json()["id"]))).one()

    assert (await client.get("/api/v1/recipes")).json()["items"] == []
    missing = await client.get(f"/api/v1/recipes/{recipe.id}")
    assert (missing.status_code, missing.json()) == (404, {"detail": "NOT_FOUND"})
    # Working a draft out changes nothing, so it is answered while making is off.
    worked = await client.post(
        "/api/v1/recipes/preview", json={"lines": [{"item_id": wax.id, "written": "5"}]}
    )
    assert worked.status_code == 200, worked.text
    assert Decimal(worked.json()["lines"][0]["quantity"]) == 5
    refused = await client.post("/api/v1/recipes", json={"base_id": wax.id, "lines": []})
    assert (refused.status_code, refused.json()) == (409, {"detail": "MAKING_OFF"})
