"""Hearing the community's calendar events, and a borrowed store, change at once.

Each reconcile keeps up to two webhook subscriptions for the organization in
Initiative (:func:`keep_subscribed`), delivered to Hoard's own address
(:data:`PATH`):

* once it sells at an event, to its calendar events being made or restored,
  renamed or moved, and deleted;
* once a store it reaches through another plug-in's connection has synced
  (``hoard.channels.BORROWED``), to that plug-in's events about the store
  (:data:`hoard.nudges.EVENT_TYPES`): the store's webhooks are that
  plug-in's.

Initiative's outbox sends each change, retrying until Hoard answers, signed
with the subscription's secret, which Hoard keeps sealed
(:class:`~hoard.records.InitiativeSubscription`). A reinstall is a new
install, which registers its own, and a subscription whose address moved is
pointed at the new one. Hoard needs a public ``https`` address and its
sealing key to be delivered to; without them, and for any delivery Initiative
gave up on, the reconcile's re-read keeps the events and the store in step
alone.

A delivery (:data:`router`) is checked by the plug-in SDK
(``initiative_plugin_sdk.deliveries``): its size, headers, timestamp and
envelope, then its signature under the secret Hoard keeps for the
subscription it names, in the community it names. Only a delivery that secret
verifies acts, and only in the organization that keeps it. Hoard answers at
once and then reads again the selling events it names
(:func:`hoard.selling_events.keep_events_in_step`), and leaves a nudge for
each store record it names (:func:`hoard.nudges.heard`), each of which comes
to the same however often a delivery arrives.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request, Response, status
from fastapi.responses import JSONResponse
from initiative_plugin_sdk.deliveries import (
    DELIVERY_MAX_BYTES,
    DeliveryRefused,
    PluginEvent,
    ResourceChange,
    read_delivery,
)
from initiative_plugin_sdk.web.sealing import Unsealable
from sqlmodel import col, select

from hoard import channels, nudges, push, selling_events
from hoard.records import Hearing, InitiativeSubscription, SellingEvent, Store
from seneschal_core.api import Plugin, PluginDep
from seneschal_core.initiative_api import InitiativeRefused, InitiativeUnavailable
from seneschal_core.organizations import Organization
from seneschal_core.platform import HookCall, organization_session, write_session

logger = logging.getLogger(__name__)

#: Where Initiative delivers the changes Hoard subscribes to.
PATH = "/v1/deliveries"
#: What Hoard hears: an event made or restored, changed, or deleted.
EVENT_TYPES = ("calendar_events.created", "calendar_events.updated", "calendar_events.deleted")
#: The columns whose change is news, those Hoard keeps; a made or deleted
#: event always is.
FIELDS = ("title", "start_at", "end_at")
#: What a subscription's secret is sealed as.
_SEALED = "initiative-subscription"

router = APIRouter(include_in_schema=False)


def _address(plugin: Plugin) -> str | None:
    """Where Initiative delivers to Hoard; None when it can't, as Hoard keeps
    no secret without its sealing key and Initiative delivers only to a public
    ``https`` address."""
    sign_in = plugin.sign_in
    if sign_in is None or not sign_in.app_origin.startswith("https://"):
        return None
    return f"{sign_in.app_origin}{PATH}"


async def keep_subscribed(call: HookCall) -> None:
    """Keep the organization's subscriptions at Hoard's address: to its
    calendar events once it sells at one, and to a borrowed store's events
    once one has synced."""
    await _keep(call, Hearing.CALENDAR, EVENT_TYPES, FIELDS, _sells)
    await _keep(call, Hearing.STORE, nudges.EVENT_TYPES, None, _borrows_a_synced_store)


async def _sells(call: HookCall) -> bool:
    """Whether the organization sells at an event."""
    async with organization_session(call) as db:
        return (await db.exec(select(SellingEvent.id).limit(1))).first() is not None


async def _borrows_a_synced_store(call: HookCall) -> bool:
    """Whether a synced store of the organization's is reached through a
    connection Hoard borrows."""
    async with organization_session(call) as db:
        found = await db.exec(
            select(Store).where(push.synced(), col(Store.channel).in_(list(channels.BORROWED)))
        )
        synced = [store.channel for store in found.all()]
    for channel in synced:
        try:
            held = await channels.held(call.plugin, call.claims.community_ref, channel)
        except (InitiativeRefused, InitiativeUnavailable) as failed:
            logger.warning("could not read Hoard's connections: %s", failed)
            return False
        if held is not None and held[1] is not None:
            return True
    return False


async def _keep(
    call: HookCall,
    hears: Hearing,
    event_types: Sequence[str],
    fields: Sequence[str] | None,
    wanted: Callable[[HookCall], Awaitable[bool]],
) -> None:
    """Keep the organization's subscription that ``hears`` at Hoard's
    address, once it is ``wanted``: registered for ``event_types`` (and the
    ``fields`` whose change is news) when it has none from this install, and
    pointed at the address when that moved."""
    sign_in, address = call.plugin.sign_in, _address(call.plugin)
    if sign_in is None or address is None:
        return
    async with organization_session(call) as db:
        kept = (
            await db.exec(
                select(InitiativeSubscription).where(col(InitiativeSubscription.hears) == hears)
            )
        ).one_or_none()
    install = call.claims.plugin_install_id
    if kept and kept.plugin_install_id == install and kept.target_url == address:
        return
    if not await wanted(call):
        return
    api, community_ref = call.plugin.api, call.claims.community_ref
    values: dict[str, Any] = {"target_url": address, "plugin_install_id": install}
    try:
        if kept and kept.plugin_install_id == install:
            try:
                await api.call(
                    community_ref,
                    "PATCH",
                    f"/webhooks/subscriptions/{kept.subscription_id}",
                    body={"target_url": address},
                )
            except InitiativeRefused as refused:
                if refused.status_code != status.HTTP_404_NOT_FOUND:
                    raise
                # Gone from Initiative: registered afresh.
                kept = None
        if not kept or kept.plugin_install_id != install:
            made = await api.call(
                community_ref,
                "POST",
                "/webhooks/subscriptions",
                body={
                    "target_url": address,
                    "event_types": list(event_types),
                    **({"fields": list(fields)} if fields else {}),
                },
            )
            if not (
                isinstance(made, dict)
                and isinstance(made.get("id"), int)
                and isinstance(made.get("hmac_secret"), str)
            ):
                raise InitiativeUnavailable("Initiative answered a subscription without its secret")
            values["subscription_id"] = made["id"]
            values["secret"] = sign_in.sealer.seal(_SEALED, {"secret": made["hmac_secret"]})
    except (InitiativeRefused, InitiativeUnavailable) as failed:
        # The next reconcile tries again.
        logger.warning("could not subscribe to %s changes: %s", hears.value, failed)
        return
    async with write_session(call) as db:
        held = (
            await db.exec(
                select(InitiativeSubscription).where(col(InitiativeSubscription.hears) == hears)
            )
        ).one_or_none()
        if held is None:
            held = InitiativeSubscription(organization_id=db.organization_id, hears=hears, **values)
        else:
            for key, value in values.items():
                setattr(held, key, value)
        db.add(held)
        await db.commit()


async def _kept(
    plugin: Plugin, community_ref: str, subscription_id: int
) -> tuple[Organization | None, str | None]:
    """The organization of ``community_ref`` and the secret it keeps for its
    subscription ``subscription_id``; None for either it doesn't have."""
    async with plugin.database.session() as db:
        found = await db.exec(
            select(Organization).where(col(Organization.community_ref) == community_ref)
        )
        organization = found.one_or_none()
    if organization is None or plugin.sign_in is None:
        return organization, None
    async with plugin.database.organization_session(organization.id) as db:
        kept = await db.exec(
            select(InitiativeSubscription.secret).where(
                col(InitiativeSubscription.subscription_id) == subscription_id
            )
        )
        sealed = kept.one_or_none()
    if sealed is None:
        return organization, None
    try:
        secret = plugin.sign_in.sealer.unseal(_SEALED, sealed).get("secret")
    except Unsealable:
        return organization, None
    return organization, secret if isinstance(secret, str) else None


async def _body(request: Request) -> bytes:
    """The delivery's exact bytes, read no further than the most one may hold."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > DELIVERY_MAX_BYTES:
            raise DeliveryRefused("too-large")
    return bytes(body)


@router.post(PATH, status_code=status.HTTP_202_ACCEPTED)
async def deliveries(request: Request, plugin: PluginDep, after: BackgroundTasks) -> Response:
    """Take one delivery of the changes the organization's subscriptions
    hear, and, once answered, read again the selling events it names and
    leave a nudge for each store record."""
    try:
        received = read_delivery(request.headers, await _body(request))
        organization, secret = await _kept(plugin, received.community_ref, received.subscription_id)
        delivery = received.verify(secret)
    except DeliveryRefused as refused:
        logger.warning("refused a delivery from Initiative: %s", refused.reason)
        return JSONResponse({"detail": refused.reason}, status_code=refused.status)
    events = {
        change.resource_id
        for change in delivery.changes
        if isinstance(change, ResourceChange)
        and change.resource_type == "calendar_events"
        and isinstance(change.resource_id, int)
    }
    if organization is not None and events:
        after.add_task(selling_events.keep_events_in_step, plugin, organization, events)
    heard = [change for change in delivery.changes if isinstance(change, PluginEvent)]
    if organization is not None and heard:
        after.add_task(nudges.heard, plugin, organization, heard)
    return Response(status_code=status.HTTP_202_ACCEPTED)
