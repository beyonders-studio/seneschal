"""The hooks a store's connection calls, each naming its channel's connection
in ``body["connection"]``:

* ``after_connect``: an admin saved the connection. Its connector checks the
  typed values at the store, and the permissions its app was granted; the
  answer is the store's own address and the secret its webhooks are signed
  with, as managed values. Nothing is written to the store: the store is
  pending until someone syncs it (``hoard.store_sync``), which subscribes to
  its webhooks. A store that refuses is refused, and its reason kept on the
  store (``last_check_error``).
* ``setup``: what Initiative asks an admin before the store syncs, and,
  given their answers, the sync queued (``hoard.store_setup``). Asked while
  the store is connected, never synced and not syncing; otherwise there is
  nothing to set up. A store that can't be read says why.
* ``revoke``: the connection was cleared or replaced. The subscriptions made
  with the values it held are removed, and the store is no longer connected
  if those values were its own.
* ``webhook``: a delivery Initiative checked and routed here, for a synced
  store. What it says changed is left as a nudge
  (:class:`~hoard.records.StoreNudge`), which ``hoard.sync`` works. One nudge
  waits per record until the worker takes it: an order's keeps the newest
  body delivered for it. The hook answers Initiative's delivery, so it waits
  on no row the worker holds.

and the schedules, by ``body["schedule"]``, for each synced store:

* ``reconcile``: each synced store's reconcile queued as a job, and the call
  answered at once: what changed since the store's last reconcile copied in
  (``hoard.sync``), and Hoard's stock put back and pushed where the store
  holds something else (``hoard.push``). Each reads on from the store's own
  marks, not from the schedule's ``since``. Then the selling events not over
  yet are read again from Initiative (``hoard.selling_events``), and the
  subscription to their changes kept (``hoard.calendar_changes``);
* ``upkeep``: each synced store's subscriptions finished, the push log
  pruned (``hoard.push``), the holds whose ready date has come noted
  (``hoard.holds``), the lots come to expire soon or expired noted
  (``hoard.expiry``), the jobs finished a week ago pruned
  (``seneschal_core.jobs``), the backups' parts past their deadline
  (``seneschal_core.parts``), and the deliveries of store orders come due
  made where auto-manufacture says so (``hoard.automanufacture``).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select

from hoard import (
    automanufacture,
    calendar_changes,
    channels,
    expiry,
    holds,
    plugin_manifest,
    push,
    selling_events,
    stock,
    store_setup,
    store_sync,
    sync,
)
from hoard.channels import Connected, ConnectError, ConnectRefused
from hoard.records import Channel, Store, StoreNudge
from seneschal_core import jobs, organizations, parts
from seneschal_core.api import ErrorCode
from seneschal_core.db import OrganizationSession, WriteSession
from seneschal_core.platform import (
    HookBodyInvalid,
    HookCall,
    HookHandler,
    organization_session,
    write_session,
)

logger = logging.getLogger(__name__)

#: How many times a webhook tries to leave its nudge while the worker takes
#: the one waiting meanwhile.
LEAVE_TRIES = 3

#: The most of a refusal's message Initiative shows (the plug-in contract's
#: ``textLength``).
MESSAGE_LENGTH = 120

#: What an admin who saved a store's connection is told to fix, by why the
#: store refused it.
WHAT_TO_FIX = {
    ConnectError.STORE_ADDRESS_INVALID: (
        "That isn't the store's own address. Use the one ending in myshopify.com."
    ),
    ConnectError.STORE_CREDENTIALS_REFUSED: (
        "The store didn't accept the client ID and secret. Check the app is installed on it."
    ),
    ConnectError.STORE_SCOPES_MISSING: (
        "The store's app is missing permissions Hoard needs. Check it has each one listed."
    ),
    ConnectError.STORE_UNREACHABLE: "The store couldn't be reached. Try again in a moment.",
    ConnectError.STORE_SUBSCRIPTION_REFUSED: (
        "The store didn't let Hoard hear about its orders and products."
    ),
    ConnectError.CHANNEL_UNSUPPORTED: "Hoard can't connect to this kind of store yet.",
}

#: What Shopify answers a token request for a store outside the app's
#: organization.
SHOP_NOT_PERMITTED = "shop_not_permitted"

#: What a setup tells an admin: the store couldn't be read for it, there is
#: nothing left to set up, or what they chose was asked before something changed.
STORE_UNREAD = "Hoard couldn't read the store"
NOTHING_TO_SET_UP = "There's nothing left to set up: the store is syncing, or synced."
SETUP_CHANGED = "The store or Hoard changed while you were choosing. Open the setup again."
READ_ONLY = "Hoard is read-only in this community for now, so the store can't sync."


def webhook_address(public_api_url: str) -> str:
    """Initiative's address for Hoard's webhooks, under its public API."""
    return f"{public_api_url.rstrip('/')}/plugin-hooks/{plugin_manifest.PUBLIC_ID}"


def _channel(body: Mapping[str, Any]) -> Channel:
    try:
        return Channel(body.get("connection"))
    except ValueError:
        raise HookBodyInvalid("connection is not a channel Hoard sells on") from None


def _values(body: Mapping[str, Any]) -> Mapping[str, Any]:
    values = body.get("values") or {}
    if not isinstance(values, dict):
        raise HookBodyInvalid("values is not an object")
    return values


def _what_to_fix(refused: ConnectRefused) -> str:
    """What the admin who saved the connection is told: the missing
    permissions by name when they fit, and the organization the app must
    belong to when the store is outside it."""
    detail = refused.detail or ""
    if refused.code is ConnectError.STORE_SCOPES_MISSING and detail:
        named = f"The store's app is missing permissions Hoard needs: {detail}."
        if len(named) <= MESSAGE_LENGTH:
            return named
    if refused.code is ConnectError.STORE_CREDENTIALS_REFUSED and SHOP_NOT_PERMITTED in detail:
        return "The app has to be made in the Shopify organization that owns this store."
    return WHAT_TO_FIX[refused.code]


async def _store(db: OrganizationSession, channel: Channel, *, lock: bool = True) -> Store | None:
    query = select(Store).where(Store.channel == channel)
    found = await db.exec(query.with_for_update() if lock else query)
    return found.first()


async def _keep(
    db: WriteSession,
    channel: Channel,
    connected: Connected | None = None,
    refused: ConnectRefused | None = None,
) -> Store:
    """The organization's store on ``channel``, made on first sight, as its
    connection was just saved or refused."""
    store = await _store(db, channel)
    if store is None:
        store = Store(organization_id=db.organization_id, channel=channel)
        db.add(store)
    if connected is not None:
        store.shop_domain = connected.shop_domain
        store.account_label = connected.account_label
        store.connected = True
    store.last_check_error = refused.reason if refused is not None else None
    await db.flush()
    return store


async def _pending(db: OrganizationSession, store: Store | None) -> bool:
    """Whether ``store`` is connected, never synced and not syncing."""
    return (
        store is not None
        and store.connected
        and store.imported_at is None
        and not store_sync.syncing(await store_sync.sync_job(db, store))
    )


def _setup_refused(message: str) -> dict[str, Any]:
    return {"refuse": True, "message": {"en": message}}


def _newer(
    connector: channels.Connector, body: Mapping[str, Any], held: Mapping[str, Any] | None
) -> bool:
    """Whether an order's webhook ``body`` describes it as the store changed
    it no earlier than ``held`` does."""
    if held is None:
        return True
    found, kept = connector.webhook_order(body), connector.webhook_order(held)
    if found is None or kept is None:
        return found is not None
    return (
        found.updated_at is None or kept.updated_at is None or found.updated_at >= kept.updated_at
    )


async def _leave(
    db: WriteSession, connector: channels.Connector, store: Store, nudge: channels.Nudge
) -> None:
    """Leave ``nudge`` for the worker: a new one, or the one waiting for its
    record, given the body when it is the newer. One the worker has taken is
    left alone, and a new one waits after it: the waiting one is locked only
    by another delivery or for the moment the worker takes it, never while
    the worker refetches its record."""
    for _ in range(LEAVE_TRIES):
        made = await db.execute(
            insert(StoreNudge)
            .values(
                organization_id=db.organization_id,
                store_id=store.id,
                topic=nudge.topic.value,
                external_id=nudge.external_id,
                body=None if nudge.body is None else dict(nudge.body),
            )
            .on_conflict_do_nothing(
                index_elements=["organization_id", "store_id", "topic", "external_id"],
                index_where=text("done_at IS NULL AND taken_at IS NULL"),
            )
            .returning(col(StoreNudge.id))
        )
        if made.first() is not None:
            return
        waiting = (
            await db.exec(
                select(StoreNudge)
                .where(
                    StoreNudge.store_id == store.id,
                    StoreNudge.topic == nudge.topic.value,
                    StoreNudge.external_id == nudge.external_id,
                    col(StoreNudge.done_at).is_(None),
                    col(StoreNudge.taken_at).is_(None),
                )
                .with_for_update()
            )
        ).first()
        if waiting is not None:
            if nudge.body is not None and _newer(connector, nudge.body, waiting.body):
                waiting.body = dict(nudge.body)
                await db.flush()
            return
    # The worker kept taking the waiting nudge: the reconcile reads the record.
    logger.info("left no nudge for a %s record", nudge.topic.value)


def hooks(address: str) -> dict[str, HookHandler]:
    """The hooks and schedules of Hoard's store connections, with
    Initiative's webhook ``address`` for Hoard."""

    async def after_connect(call: HookCall) -> dict[str, Any]:
        channel = _channel(call.body)
        connector = channels.connector_for(channel, _values(call.body))
        try:
            connected = await connector.check()
        except ConnectRefused as refused:
            async with write_session(call) as db:
                await _keep(db, channel, refused=refused)
                await db.commit()
            return {"refuse": True, "message": {"en": _what_to_fix(refused)}}
        async with write_session(call) as db:
            await _keep(db, channel, connected=connected)
            await db.commit()
        return {
            "values": {
                "shop_domain": connected.shop_domain,
                "signing_secret": connected.signing_secret,
            },
            "account_label": connected.account_label,
        }

    async def setup(call: HookCall) -> dict[str, Any]:
        channel = _channel(call.body)
        connector = channels.connector_for(channel, _values(call.body))
        if call.answers is None:
            async with organization_session(call) as db:
                if not await _pending(db, await _store(db, channel, lock=False)):
                    return {"steps": []}
                locations, properties = await store_setup.held(db)
        try:
            # The store is read outside the transaction, which holds no row meanwhile.
            store_locations = await connector.locations()
            found_fields = await connector.fields()
        except ConnectRefused as refused:
            logger.info("could not read a %s store to set it up: %s", channel.value, refused)
            if call.answers is not None:
                return _setup_refused(_what_to_fix(refused))
            return {
                "steps": [{"title": {"en": STORE_UNREAD}, "text": {"en": _what_to_fix(refused)}}],
                "submit": {"en": "Try again"},
            }
        if call.answers is None:
            return store_setup.steps(
                store_setup.setup(store_locations, found_fields, locations, properties)
            )
        try:
            async with write_session(call) as db:
                store = await _store(db, channel)
                if store is None or not await _pending(db, store):
                    return _setup_refused(NOTHING_TO_SET_UP)
                locations, properties = await store_setup.held(db)
                asked = store_setup.setup(store_locations, found_fields, locations, properties)
                main = await stock.main_location(db)
                try:
                    chosen, fields = store_setup.chosen(asked, call.answers, main.id)
                except store_setup.SetupChanged:
                    return _setup_refused(SETUP_CHANGED)
                await store_sync.queue(db, store, address, chosen, fields, started_by=None)
                await db.commit()
        except HTTPException as refused:
            if refused.detail != ErrorCode.READ_ONLY:
                raise
            return _setup_refused(READ_ONLY)
        return {}

    async def revoke(call: HookCall) -> None:
        channel = _channel(call.body)
        values = _values(call.body)
        connector = channels.connector_for(channel, values)
        try:
            await connector.unsubscribe(address)
        except ConnectRefused as refused:
            # The store no longer takes these values: nothing there is left to remove.
            logger.info("could not unsubscribe from a %s store: %s", channel.value, refused)
        async with write_session(call) as db:
            store = await _store(db, channel)
            if store is not None and store.shop_domain == values.get("shop_domain"):
                store.connected = False
            await db.commit()

    async def webhook(call: HookCall) -> None:
        channel = _channel(call.body)
        headers, body = call.body.get("headers"), call.body.get("body")
        if not isinstance(headers, dict) or not isinstance(body, str):
            raise HookBodyInvalid("a webhook carries its headers and body")
        connector = channels.connector_for(channel, {})
        nudge = connector.parse_webhook(
            {str(name).lower(): str(value) for name, value in headers.items()}, body
        )
        if nudge is None:
            return
        async with write_session(call) as db:
            store = await _store(db, channel, lock=False)
            if store is None or not store.connected or store.imported_at is None:
                return
            await _leave(db, connector, store, nudge)
            await db.commit()

    async def schedule(call: HookCall) -> None:
        name = call.body.get("schedule")
        if name not in ("reconcile", "upkeep"):
            raise HookBodyInvalid("schedule is not one Hoard declares")
        async with organization_session(call) as db:
            organization_id = db.organization_id
            found = await db.exec(select(Store).where(push.synced()).order_by(col(Store.id)))
            stores = list(found.all())
        if organization_id is None:
            return
        if name == "reconcile":
            # A community that may not change has nothing copied in or put back.
            async with call.plugin.database.session() as db:
                organization = await organizations.get(db, organization_id)
            if (
                organization is None
                or organization.read_only
                or call.claims.community_status in organizations.READ_ONLY
            ):
                return
            # A large store's reconcile takes minutes: longer than Initiative
            # waits for the call's answer.
            async with write_session(call) as db:
                for store in stores:
                    await sync.queue_reconcile(db, store)
                await db.commit()
            await selling_events.keep_in_step(call)
            await calendar_changes.keep_subscribed(call)
            return
        async with write_session(call) as db:
            await push.prune(db)
            await holds.upkeep(db)
            await expiry.upkeep(db)
            await jobs.prune(db)
            await parts.prune(db)
            await db.commit()
        try:
            async with write_session(call) as db:
                await automanufacture.upkeep(db)
                await db.commit()
        except Exception:
            # Kept apart, so that the stores' subscriptions are still finished.
            logger.exception("could not make the deliveries of store orders come due")
        for store in stores:
            connector = await channels.connect(
                call.plugin, call.claims.community_ref, store.channel
            )
            if connector is None:
                continue
            try:
                await connector.subscribe(address)
            except ConnectRefused as refused:
                async with write_session(call) as db:
                    await _keep(db, store.channel, refused=refused)
                    await db.commit()

    return {
        "after_connect": after_connect,
        "setup": setup,
        "revoke": revoke,
        "webhook": webhook,
        "schedule": schedule,
    }
