"""The dev seed still fits Hoard's API, and the dev sign-in still signs a
browser in: so the editor's "Hoard" launch works on the next checkout."""

from __future__ import annotations

import dev
import pytest
from httpx2 import AsyncClient

from hoard import plugin_manifest
from hoard.core.config import Settings


async def test_the_seed_fills_an_organization_through_the_api(client: AsyncClient, sign_in):
    await sign_in(client, (plugin_manifest.SEE_COSTS,), admin=True)

    made = await dev.fill(client)

    assert (await client.get("/api/v1/setups")).json()["started"]
    materials = (await client.get("/api/v1/materials")).json()
    assert len(materials["items"]) == made["materials"]
    runs = (await client.get("/api/v1/runs")).json()["items"]
    assert sorted(run["status"] for run in runs) == [
        "completed",
        "completed",
        "in_progress",
        "not_started",
    ]
    orders = (await client.get("/api/v1/orders")).json()["items"]
    assert sorted(order["status"] for order in orders) == ["open", "shipped"]


@pytest.mark.parametrize("key", dev.PEOPLE)
async def test_each_dev_cookie_signs_a_browser_in_as_its_person(
    client: AsyncClient, settings: Settings, organization_id: int, key: str
):
    person = dev.PEOPLE[key]
    name, _, rest = dev.set_cookie(settings, organization_id, person).partition("=")
    client.cookies.set(name, rest.split(";")[0])

    me = (await client.get("/api/v1/auth/me")).json()

    assert (me["member_ref"], me["admin"], me["initiative_id"], me["page"]) == (
        person.member_ref,
        person.admin,
        person.initiative_id,
        person.page,
    )
    assert (plugin_manifest.SEE_COSTS in me["permissions"]) is person.sees_costs
