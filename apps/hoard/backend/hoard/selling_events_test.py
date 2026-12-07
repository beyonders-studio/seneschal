"""An event's button keeps what the organization expects of an event it sells
at, with the event's title and dates as Initiative answers them, and shows
the details as Hoard's fields on the event."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx2
from sqlmodel import select

from hoard import plugin_manifest
from hoard.records import Channel, SellingEvent, Store, StoreLocation
from seneschal_core.db import WriteSession
from seneschal_core.testing import InitiativeStandIn

EVENT = {"type": "calendar_event", "id": 77}


async def _call(client, stand_in, community_ref: str, endpoint: str, params=None, **claims: Any):
    token = stand_in.context(endpoint, community_ref=community_ref, **claims)
    return await client.post(
        "/v1/endpoints",
        json={"endpoint": endpoint, "params": params or {}},
        headers={"Authorization": f"Bearer {token}"},
    )


async def _details(client, stand_in, community_ref: str, params: dict[str, str], **claims: Any):
    claims = {"viewer": "viewer-1", "subject": EVENT, "initiative_id": 12, **claims}
    return await _call(
        client, stand_in, community_ref, plugin_manifest.SELLING_DETAILS, params, **claims
    )


def _event(stand_in: InitiativeStandIn, title: str, start: str, end: str) -> None:
    """Initiative answers event 77 as ``title``, from ``start`` to ``end``."""
    stand_in.routes[("GET", "/calendar-events/77")] = lambda _request: httpx2.Response(
        200,
        json={
            "id": 77,
            "title": title,
            "start_at": start,
            "end_at": end,
            "initiative_id": 12,
        },
    )


async def _places(db: WriteSession, *names: str) -> list[StoreLocation]:
    store = Store(organization_id=db.organization_id, channel=Channel.SHOPIFY, connected=True)
    db.add(store)
    await db.flush()
    places = [
        StoreLocation(
            organization_id=db.organization_id,
            store_id=store.id,
            external_id=f"gid://shopify/Location/{index}",
            name=name,
        )
        for index, name in enumerate(names, start=1)
    ]
    db.add_all(places)
    await db.flush()
    return places


async def test_an_events_details_are_kept_with_its_dates_and_shown_on_it(
    client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    seattle, portland = await _places(db, "Seattle", "Portland")
    await db.commit()
    _event(initiative_stand_in, "Fall con", "2027-09-03T16:00:00Z", "2027-09-06T01:00:00Z")

    answer = await _details(
        client,
        initiative_stand_in,
        community_ref,
        {
            "attendance_low": "2000",
            "attendance_high": "3000",
            "tables": "2",
            "sells_at": str(seattle.id),
            "prep_days": "3",
        },
    )

    assert answer.status_code == 200, answer.text
    event = (await db.exec(select(SellingEvent))).one()
    assert (event.event_id, event.initiative_id, event.title, event.created_by) == (
        77,
        12,
        "Fall con",
        "viewer-1",
    )
    assert (event.starts_at, event.ends_at) == (
        datetime(2027, 9, 3, 16, tzinfo=UTC),
        datetime(2027, 9, 6, 1, tzinfo=UTC),
    )
    assert initiative_stand_in.metadata[(community_ref, "calendar_event", 77)] == {
        "hoard.attendance_low": 2000,
        "hoard.attendance_high": 3000,
        "hoard.tables": 2,
        "hoard.sells_at": "Seattle",
        "hoard.prep_days": 3,
    }

    # The event moved and was renamed; only tables and the place are asked anew.
    _event(initiative_stand_in, "Fall con 2027", "2027-09-10T16:00:00Z", "2027-09-13T01:00:00Z")
    answer = await _details(
        client,
        initiative_stand_in,
        community_ref,
        {"attendance_low": "", "tables": "3", "sells_at": str(portland.id)},
    )

    assert answer.status_code == 200, answer.text
    await db.refresh(event)
    assert (event.title, event.starts_at.day, event.attendance_low, event.tables) == (
        "Fall con 2027",
        10,
        2000,
        3,
    )
    assert initiative_stand_in.metadata[(community_ref, "calendar_event", 77)] == {
        "hoard.attendance_low": 2000,
        "hoard.attendance_high": 3000,
        "hoard.tables": 3,
        "hoard.sells_at": "Portland",
        "hoard.prep_days": 3,
    }


async def test_details_that_do_not_hold_together_are_refused(
    client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    _event(initiative_stand_in, "Market", "2027-05-01T15:00:00Z", "2027-05-01T23:00:00Z")

    backwards = await _details(
        client,
        initiative_stand_in,
        community_ref,
        {"attendance_low": "500", "attendance_high": "100"},
    )
    nowhere = await _details(client, initiative_stand_in, community_ref, {"sells_at": "999"})
    negative = await _details(client, initiative_stand_in, community_ref, {"tables": "-1"})
    on_a_task = await _details(
        client, initiative_stand_in, community_ref, {}, subject={"type": "task", "id": 77}
    )
    initiative_stand_in.routes[("GET", "/calendar-events/77")] = lambda _request: httpx2.Response(
        404, json={"detail": "CALENDAR_EVENT_NOT_FOUND"}
    )
    unseen = await _details(client, initiative_stand_in, community_ref, {"tables": "1"})

    assert [
        (refused.status_code, refused.json()["detail"])
        for refused in (backwards, nowhere, negative, on_a_task, unseen)
    ] == [
        (400, "ATTENDANCE_RANGE"),
        (404, "PLACE_NOT_FOUND"),
        (400, "REQUEST_INVALID"),
        (400, "REQUEST_INVALID"),
        (404, "NOT_FOUND"),
    ]
    assert (await db.exec(select(SellingEvent))).all() == []
    assert initiative_stand_in.metadata == {}


async def test_the_form_offers_the_stores_locations_by_name(
    client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    seattle, portland = await _places(db, "Seattle", "Portland")
    await db.commit()

    answer = await _call(client, initiative_stand_in, community_ref, plugin_manifest.SELLING_PLACES)

    assert answer.status_code == 200, answer.text
    assert answer.json()["result"] == {
        "place": [str(portland.id), str(seattle.id)],
        "place_name": ["Portland", "Seattle"],
    }
