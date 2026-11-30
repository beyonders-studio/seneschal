"""What a route may ask of the page's member."""

from __future__ import annotations

from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from hoard import plugin_manifest
from hoard.api import router as api_router
from hoard.api.deps import AdminDep, SeesCostsDep
from hoard.records import OrganizationSettings, Unit
from seneschal_core.api import install
from seneschal_core.db import WriteSession


async def test_costs_show_to_a_member_holding_the_permission_and_admin_routes_to_admins(
    app: FastAPI, sign_in
):
    probe = FastAPI()
    install(probe, app.state.plugin)
    probe.include_router(api_router)

    @probe.get("/costs")
    async def sees_costs(sees: SeesCostsDep) -> bool:
        return sees

    @probe.get("/admin")
    async def administer(session: AdminDep) -> str:
        return session.member_ref

    async with AsyncClient(transport=ASGITransport(app=probe), base_url="http://test") as client:
        await sign_in(client)
        assert (await client.get("/costs")).json() is False
        refused = await client.get("/admin")
        assert (refused.status_code, refused.json()) == (403, {"detail": "ADMIN_ONLY"})

        await sign_in(client, (plugin_manifest.SEE_COSTS,), admin=True, initiative_id=None)
        assert (await client.get("/costs")).json() is True
        assert (await client.get("/admin")).status_code == 200


async def test_what_an_organization_turned_off_refuses_a_change_and_still_reads(
    client, sign_in, db: WriteSession, unit: Unit
):
    db.add(OrganizationSettings(organization_id=db.organization_id, making=False, selling=False))
    await db.commit()
    await sign_in(client, admin=True)

    for path, body, code in (
        ("/api/v1/bases", {"name": "Blend", "tracking_unit_id": unit.id}, "MAKING_OFF"),
        ("/api/v1/products", {"name": "Serum"}, "SELLING_OFF"),
        ("/api/v1/orders", {}, "SELLING_OFF"),
    ):
        refused = await client.post(path, json=body)
        assert (refused.status_code, refused.json()) == (409, {"detail": code})
    for path in ("/api/v1/bases", "/api/v1/products", "/api/v1/recipes", "/api/v1/runs"):
        assert (await client.get(path)).status_code == 200
    made = await client.post(
        "/api/v1/materials", json={"name": "Gloves", "tracking_unit_id": unit.id}
    )
    assert made.status_code == 201

    await client.put("/api/v1/settings", json={"making": True})
    assert (
        await client.post("/api/v1/bases", json={"name": "Blend", "tracking_unit_id": unit.id})
    ).status_code == 201


async def test_kits_are_off_until_turned_on(client, sign_in, db: WriteSession):
    await sign_in(client, admin=True)

    # No settings yet: kits are off, as the setting starts.
    refused = await client.post("/api/v1/kits", json={"name": "Facial"})
    assert (refused.status_code, refused.json()) == (409, {"detail": "KITS_OFF"})
    assert (await client.get("/api/v1/kits")).status_code == 200
    assert (await client.get("/api/v1/uses")).status_code == 200

    await client.put("/api/v1/settings", json={"kits": True})
    assert (await client.post("/api/v1/kits", json={"name": "Facial"})).status_code == 201
