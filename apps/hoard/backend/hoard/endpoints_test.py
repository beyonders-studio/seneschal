"""The reads Hoard's widgets draw, called as Initiative calls them: at
``POST /v1/endpoints``, with a context token naming the community."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from hoard import plugin_manifest, store_sync
from hoard.records import Channel, OrganizationSettings, Store
from hoard.reports_test import _read
from seneschal_core.db import WriteSession


async def _call(client, initiative_stand_in, community_ref: str, endpoint: str, **claims: Any):
    token = initiative_stand_in.context(endpoint, community_ref=community_ref, **claims)
    return await client.post(
        "/v1/endpoints",
        json={"endpoint": endpoint, "params": {}},
        headers={"Authorization": f"Bearer {token}"},
    )


async def test_the_reorder_endpoint_answers_its_returns_side_by_side(
    client, initiative_stand_in, community_ref, db: WriteSession, material
):
    await material("Flour", low_stock_limit=Decimal(5))
    await material("Salt")
    await db.commit()

    answer = await _call(client, initiative_stand_in, community_ref, plugin_manifest.REORDER)

    assert answer.status_code == 200
    assert answer.json() == {
        "endpoint": plugin_manifest.REORDER,
        "actor": "installation",
        "result": {
            "kind": ["material"],
            "name": ["Flour"],
            "unit": ["g"],
            "on_hand": ["0"],
            "low_stock_limit": ["5.000000"],
        },
    }


async def test_the_valuation_endpoint_answers_the_total_and_its_currency(
    client, initiative_stand_in, community_ref, db: WriteSession, material, buy
):
    flour = await material("Flour")
    await buy((flour, "3", "1.5"))
    await db.commit()

    answer = await _call(client, initiative_stand_in, community_ref, plugin_manifest.VALUATION)

    assert answer.status_code == 200
    assert answer.json()["result"] == {"total": "4.500000", "currency": "USD"}


async def test_the_shopify_sync_summary_says_whether_and_since_when_it_synced(
    client, initiative_stand_in, community_ref, db: WriteSession
):
    async def summary() -> dict[str, Any]:
        answer = await _call(
            client, initiative_stand_in, community_ref, plugin_manifest.SHOPIFY_SYNC
        )
        assert answer.status_code == 200, answer.text
        return answer.json()["result"]

    assert await summary() == {"synced": False, "syncing": False, "synced_at": None}

    store = Store(organization_id=db.organization_id, channel=Channel.SHOPIFY, connected=True)
    db.add(store)
    await db.flush()
    await store_sync.queue(db, store, "https://initiative.test/hooks", [], [], started_by=None)
    await db.commit()
    assert await summary() == {"synced": False, "syncing": True, "synced_at": None}

    store.imported_at = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)
    db.add(store)
    await db.commit()
    assert (await summary())["synced"] is True
    assert (await summary())["synced_at"] == "2026-12-03T09:30:00+00:00"


async def test_an_unavailable_community_reads_nothing(client, initiative_stand_in, community_ref):
    answer = await _call(
        client,
        initiative_stand_in,
        community_ref,
        plugin_manifest.REORDER,
        community_status="suspended",
    )

    assert (answer.status_code, answer.json()) == (403, {"detail": "COMMUNITY_UNAVAILABLE"})


async def test_sheets_to_fix_say_which_view_of_their_widget_they_are(
    client, initiative_stand_in, community_ref, db: WriteSession, material
):
    await material("Glycolic peel", needs_sds=True)
    await db.commit()

    sheets = await _read(client, initiative_stand_in, community_ref, plugin_manifest.SDS_MISSING)

    assert sheets == {
        "material": ["Glycolic peel"],
        "problem": ["missing"],
        "revised_on": [None],
        "view": "sds",
    }


async def test_a_read_of_what_is_turned_off_answers_no_rows_and_says_so(
    client, initiative_stand_in, community_ref, db: WriteSession
):
    db.add(OrganizationSettings(organization_id=db.organization_id, making=False, selling=False))
    await db.commit()

    for endpoint, feature in (
        (plugin_manifest.MAKE_NEXT, "making"),
        (plugin_manifest.COST_TO_MAKE, "making"),
        (plugin_manifest.ALLERGEN_MATRIX, "selling"),
        (plugin_manifest.SALES_BY_WEEK, "selling"),
    ):
        answered = await _read(client, initiative_stand_in, community_ref, endpoint)
        assert answered["off"] == feature, endpoint
        assert all(answered[key] == [] for key in answered if key not in ("off", "view"))
