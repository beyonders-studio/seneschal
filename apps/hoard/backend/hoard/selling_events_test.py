"""An event's button keeps what the organization expects of an event it sells
at, with the event's title and dates as Initiative answers them, and shows
the details as Hoard's fields on the event. Each reconcile keeps them in step,
an event deleted cancelled."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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


def _answer(event_id: int, title: str, start: datetime, end: datetime) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": event_id,
            "title": title,
            "start_at": start.isoformat(),
            "end_at": end.isoformat(),
            "initiative_id": 12,
        },
    )


async def test_each_reconcile_keeps_the_events_not_over_in_step_and_a_deleted_one_cancelled(
    client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    now = datetime.now(UTC).replace(microsecond=0)
    week = timedelta(days=7)
    for event_id, title, start in (
        (77, "Fall con", now + 4 * week),
        (78, "Spring market", now + 8 * week),
        (79, "Old fair", now - 2 * week),
        (80, "Members' night", now + 2 * week),
    ):
        db.add(
            SellingEvent(
                organization_id=db.organization_id,
                event_id=event_id,
                initiative_id=12,
                title=title,
                starts_at=start,
                ends_at=start + timedelta(days=2),
                tables=2,
            )
        )
    await db.commit()
    read: list[str] = []

    def answering(response: httpx2.Response):
        def answer(request: httpx2.Request) -> httpx2.Response:
            read.append(request.url.path.rsplit("/", 1)[1])
            return response

        return answer

    routes = initiative_stand_in.routes
    # Fall con moved a week and was renamed; Spring market was deleted; Old fair
    # is over; Hoard may no longer read Members' night.
    moved = _answer(77, "Fall con 2027", now + 5 * week, now + 5 * week + timedelta(days=2))
    routes[("GET", "/calendar-events/77")] = answering(moved)
    deleted = httpx2.Response(404, json={"detail": "CALENDAR_EVENT_NOT_FOUND"})
    routes[("GET", "/calendar-events/78")] = answering(deleted)
    routes[("GET", "/calendar-events/79")] = answering(_answer(79, "Renamed", now, now))
    refused = httpx2.Response(403, json={"detail": "FORBIDDEN"})
    routes[("GET", "/calendar-events/80")] = answering(refused)

    async def reconcile() -> dict[int, SellingEvent]:
        token = initiative_stand_in.lifecycle("schedule", community_ref=community_ref)
        answer = await client.post(
            "/v1/hooks/schedule",
            json={"schedule": "reconcile", "since": None},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert answer.status_code == 204, answer.text
        db.expire_all()
        return {event.event_id: event for event in (await db.exec(select(SellingEvent))).all()}

    events = await reconcile()

    assert read == ["80", "77", "78"]
    assert (events[77].title, events[77].starts_at, events[77].cancelled_at) == (
        "Fall con 2027",
        now + 5 * week,
        None,
    )
    assert events[77].tables == 2
    assert events[78].cancelled_at is not None
    assert (events[79].title, events[79].cancelled_at) == ("Old fair", None)
    assert (events[80].title, events[80].cancelled_at) == ("Members' night", None)

    # Spring market was restored.
    restored = _answer(78, "Spring market", now + 8 * week, now + 8 * week + timedelta(days=2))
    routes[("GET", "/calendar-events/78")] = answering(restored)

    events = await reconcile()

    assert events[78].cancelled_at is None
