"""Once the organization sells at an event, each reconcile keeps its
subscription to its calendar events in Initiative, and each delivery of their
changes has the selling events it names read again. Once a store reached
through a borrowed connection has synced, it keeps one to that plug-in's
events too, and each event leaves a nudge for the record it names."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlmodel import select

from hoard import calendar_changes, nudges
from hoard.channels import BORROWED
from hoard.records import (
    Channel,
    Hearing,
    InitiativeSubscription,
    SellingEvent,
    Store,
    StoreNudge,
)
from seneschal_core.db import WriteSession
from seneschal_core.testing import InitiativeStandIn

ORIGIN = "https://hoard.example.com"
SECRET = "s3cret"


@pytest.fixture
def served(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Hoard at a public ``https`` address, which Initiative delivers to."""
    monkeypatch.setattr(app.state.plugin.sign_in, "app_origin", ORIGIN)
    return app


async def _sells_at(db: WriteSession, event_id: int, title: str) -> datetime:
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=28)
    db.add(
        SellingEvent(
            organization_id=db.organization_id,
            event_id=event_id,
            initiative_id=12,
            title=title,
            starts_at=start,
            ends_at=start + timedelta(days=2),
        )
    )
    await db.commit()
    return start


def _event(stand_in: InitiativeStandIn, event_id: int, title: str, start: datetime) -> None:
    stand_in.routes[("GET", f"/calendar-events/{event_id}")] = lambda _request: httpx2.Response(
        200,
        json={
            "id": event_id,
            "title": title,
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(days=2)).isoformat(),
            "initiative_id": 12,
        },
    )


async def _reconcile(client, stand_in: InitiativeStandIn, community_ref: str, **claims: Any):
    token = stand_in.lifecycle("schedule", community_ref=community_ref, **claims)
    answer = await client.post(
        "/v1/hooks/schedule",
        json={"schedule": "reconcile", "since": None},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert answer.status_code == 204, answer.text


async def test_each_reconcile_keeps_one_subscription_at_hoards_address(
    served: FastAPI, client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    sent: list[tuple[str, str, Any]] = []

    def subscription(request: httpx2.Request) -> httpx2.Response:
        sent.append(
            (request.method, request.url.path.split("/c/0", 1)[1], json.loads(request.content))
        )
        if request.method == "PATCH":
            return httpx2.Response(200, json={"id": 6})
        return httpx2.Response(201, json={"id": 5 + len(sent), "hmac_secret": SECRET})

    routes = initiative_stand_in.routes
    routes[("POST", "/webhooks/subscriptions")] = subscription
    routes[("PATCH", "/webhooks/subscriptions/6")] = subscription

    async def kept() -> InitiativeSubscription:
        db.expire_all()
        return (await db.exec(select(InitiativeSubscription))).one()

    # Nothing to hear before the organization sells at an event.
    await _reconcile(client, initiative_stand_in, community_ref)
    assert sent == []

    _event(initiative_stand_in, 77, "Fall con", await _sells_at(db, 77, "Fall con"))
    await _reconcile(client, initiative_stand_in, community_ref)
    await _reconcile(client, initiative_stand_in, community_ref)
    assert sent == [
        (
            "POST",
            "/webhooks/subscriptions",
            {
                "target_url": f"{ORIGIN}/v1/deliveries",
                "event_types": list(calendar_changes.EVENT_TYPES),
                "fields": ["title", "start_at", "end_at"],
            },
        )
    ]
    first = await kept()
    assert (first.subscription_id, first.plugin_install_id) == (6, 1)
    assert SECRET not in first.secret

    # Hoard moved: its subscription follows.
    served.state.plugin.sign_in.app_origin = "https://stock.example.com"
    await _reconcile(client, initiative_stand_in, community_ref)
    assert sent[1] == (
        "PATCH",
        "/webhooks/subscriptions/6",
        {"target_url": "https://stock.example.com/v1/deliveries"},
    )
    assert (await kept()).target_url == "https://stock.example.com/v1/deliveries"

    # A reinstall registers its own.
    await _reconcile(client, initiative_stand_in, community_ref, plugin_install_id=2)
    assert [method for method, _, _ in sent] == ["POST", "PATCH", "POST"]
    again = await kept()
    assert (again.subscription_id, again.plugin_install_id) == (8, 2)


def _delivery(
    community_ref: str, subscription_id: int, *event_ids: int, secret: str = SECRET
) -> tuple[bytes, dict[str, str]]:
    return _signed(
        community_ref,
        subscription_id,
        [
            {
                "event_type": "calendar_events.updated",
                "action": "updated",
                "initiative_id": 12,
                "resource": {"type": "calendar_events", "id": event_id},
                "parents": [{"type": "calendars", "id": 3}],
                "changed": ["start_at"],
            }
            for event_id in event_ids
        ],
        secret,
    )


def _signed(
    community_ref: str, subscription_id: int, changes: list[dict[str, Any]], secret: str = SECRET
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "event_id": "evt-1",
            "subscription_id": subscription_id,
            "community_ref": community_ref,
            "actor_ref": None,
            "actor_plugin": None,
            "occurred_at": "2026-12-07T19:00:00Z",
            "changes": changes,
        }
    ).encode()
    timestamp = str(int(time.time()))
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return body, {
        "Content-Type": "application/json",
        "X-Initiative-Timestamp": timestamp,
        "X-Initiative-Signature": f"sha256={mac.hexdigest()}",
        "X-Initiative-Event-ID": "evt-1",
    }


async def test_a_delivery_has_the_selling_events_it_names_read_again(
    served: FastAPI, client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    start = await _sells_at(db, 77, "Fall con")
    await _sells_at(db, 78, "Spring market")
    db.add(
        InitiativeSubscription(
            organization_id=db.organization_id,
            hears=Hearing.CALENDAR,
            subscription_id=6,
            secret=served.state.plugin.sign_in.sealer.seal(
                "initiative-subscription", {"secret": SECRET}
            ),
            target_url=f"{ORIGIN}/v1/deliveries",
            plugin_install_id=1,
        )
    )
    await db.commit()
    read: list[str] = []

    def answering(response: httpx2.Response):
        def answer(request: httpx2.Request) -> httpx2.Response:
            read.append(request.url.path.rsplit("/", 1)[1])
            return response

        return answer

    moved = start + timedelta(days=7)
    routes = initiative_stand_in.routes
    routes[("GET", "/calendar-events/77")] = answering(
        httpx2.Response(
            200,
            json={
                "id": 77,
                "title": "Fall con",
                "start_at": moved.isoformat(),
                "end_at": (moved + timedelta(days=2)).isoformat(),
                "initiative_id": 12,
            },
        )
    )
    routes[("GET", "/calendar-events/78")] = answering(httpx2.Response(404, json={}))

    async def deliver(body: bytes, headers: dict[str, str]) -> int:
        answer = await client.post("/v1/deliveries", content=body, headers=headers)
        return answer.status_code

    # Signed with another secret, or for a subscription Hoard doesn't keep.
    assert await deliver(*_delivery(community_ref, 6, 77, secret="guessed")) == 401
    assert await deliver(*_delivery(community_ref, 9, 77)) == 404
    assert await deliver(*_delivery("community-unknown", 6, 77)) == 404
    assert read == []

    # Fall con moved a week; Spring market was deleted; event 90 isn't sold at.
    assert await deliver(*_delivery(community_ref, 6, 77, 78, 90)) == 202
    assert sorted(read) == ["77", "78"]
    db.expire_all()
    events = {event.event_id: event for event in (await db.exec(select(SellingEvent))).all()}
    assert (events[77].starts_at, events[77].cancelled_at) == (moved, None)
    assert events[78].cancelled_at is not None


async def _synced_store(db: WriteSession) -> Store:
    store = Store(
        organization_id=db.organization_id,
        channel=Channel.SHOPIFY,
        shop_domain="tea.myshopify.com",
        connected=True,
        imported_at=datetime.now(UTC),
    )
    db.add(store)
    await db.commit()
    return store


async def test_a_reconcile_subscribes_to_a_borrowed_stores_events_once_it_has_synced(
    served: FastAPI, client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    sent: list[Any] = []

    def subscription(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return httpx2.Response(201, json={"id": 40 + len(sent), "hmac_secret": SECRET})

    initiative_stand_in.routes[("POST", "/webhooks/subscriptions")] = subscription
    await _synced_store(db)

    # Synced through the store's own connection: its webhooks are Hoard's.
    initiative_stand_in.connections[community_ref] = {"shopify": {"shop_domain": "x"}}
    await _reconcile(client, initiative_stand_in, community_ref)
    assert sent == []

    borrowed = BORROWED[Channel.SHOPIFY]
    initiative_stand_in.connections[community_ref] = {
        borrowed.connection: {"shop_domain": "tea.myshopify.com"}
    }
    initiative_stand_in.connection_refs[community_ref] = {borrowed.connection: "ref-1"}
    await _reconcile(client, initiative_stand_in, community_ref)
    await _reconcile(client, initiative_stand_in, community_ref)
    assert sent == [
        {"target_url": f"{ORIGIN}/v1/deliveries", "event_types": list(nudges.EVENT_TYPES)}
    ]
    assert "plugin.beyonders-studio.shopify.order-updated" in nudges.EVENT_TYPES
    db.expire_all()
    [kept] = (await db.exec(select(InitiativeSubscription))).all()
    assert (kept.hears, kept.subscription_id) == (Hearing.STORE, 41)


async def test_a_borrowed_stores_events_leave_a_nudge_for_each_record_they_name(
    served: FastAPI, client, initiative_stand_in: InitiativeStandIn, community_ref, db: WriteSession
):
    store_id = (await _synced_store(db)).id
    db.add(
        InitiativeSubscription(
            organization_id=db.organization_id,
            hears=Hearing.STORE,
            subscription_id=7,
            secret=served.state.plugin.sign_in.sealer.seal(
                "initiative-subscription", {"secret": SECRET}
            ),
            target_url=f"{ORIGIN}/v1/deliveries",
            plugin_install_id=1,
        )
    )
    await db.commit()

    def event(name: str, payload: dict[str, Any], plugin: str = "beyonders-studio.shopify"):
        return {
            "event_type": f"plugin.{plugin}.{name}",
            "plugin": plugin,
            "initiative_id": None,
            "payload": payload,
        }

    order = "gid://shopify/Order/1"
    changes = [
        event("order-placed", {"order_id": order, "name": "#1001"}),
        event("order-updated", {"order_id": order}),
        event("product-deleted", {"product_id": "gid://shopify/Product/2"}),
        event("stock-changed", {"inventory_item_id": "gid://shopify/InventoryItem/3"}),
        # One Hoard doesn't hear, one naming nothing, and another plug-in's.
        event("order-tagged", {"order_id": order}),
        event("stock-changed", {"inventory_item_id": None}),
        event("order-placed", {"order_id": "gid://shopify/Order/9"}, plugin="acme.shop"),
    ]
    body, headers = _signed(community_ref, 7, changes)
    answer = await client.post("/v1/deliveries", content=body, headers=headers)
    assert answer.status_code == 202
    db.expire_all()
    left = (await db.exec(select(StoreNudge).where(StoreNudge.store_id == store_id))).all()
    assert sorted((nudge.topic, nudge.external_id, nudge.body) for nudge in left) == [
        ("inventory", "gid://shopify/InventoryItem/3", None),
        ("order", order, None),
        ("product", "gid://shopify/Product/2", None),
    ]
