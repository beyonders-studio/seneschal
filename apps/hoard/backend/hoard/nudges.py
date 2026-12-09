"""What changed at a store, left for the worker as a nudge
(:class:`~hoard.records.StoreNudge`), which ``hoard.sync`` works.

A webhook Initiative checked and routed to Hoard leaves one
(``hoard.channels.hooks``), and so does an event of the plug-in whose
connection Hoard borrows for the store (:func:`heard`), delivered to the
subscription ``hoard.calendar_changes`` keeps for them. One nudge waits per
record until the worker takes it: an order's keeps the newest body delivered
for it. Leaving one waits on no row the worker holds.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from initiative_plugin_sdk.deliveries import PluginEvent
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select

from hoard import channels
from hoard.records import Store, StoreNudge
from seneschal_core.api import Plugin
from seneschal_core.db import WriteSession
from seneschal_core.organizations import Organization

logger = logging.getLogger(__name__)

#: How many times a webhook tries to leave its nudge while the worker takes
#: the one waiting meanwhile.
LEAVE_TRIES = 3

#: The events of the plug-ins Hoard borrows a store's connection from that it
#: subscribes to.
EVENT_TYPES = tuple(
    borrowed.event_type(name) for borrowed in channels.BORROWED.values() for name in borrowed.events
)


def newer(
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


async def leave(
    db: WriteSession, connector: channels.Connector | None, store: Store, nudge: channels.Nudge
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
            if (
                connector is not None
                and nudge.body is not None
                and newer(connector, nudge.body, waiting.body)
            ):
                waiting.body = dict(nudge.body)
                await db.flush()
            return
    # The worker kept taking the waiting nudge: the reconcile reads the record.
    logger.info("left no nudge for a %s record", nudge.topic.value)


async def heard(plugin: Plugin, organization: Organization, events: Sequence[PluginEvent]) -> None:
    """Leave a nudge for each record ``events`` say changed, at the
    organization's synced store on the channel whose connection their plug-in
    lends, in an organization that may change."""
    found = [
        (channel, nudge)
        for event in events
        for channel, borrowed in channels.BORROWED.items()
        if (nudge := borrowed.nudge(event.event_type, event.payload)) is not None
    ]
    if organization.read_only or not found:
        return
    async with plugin.database.write_session(organization.id, actor=None) as db:
        for channel, nudge in found:
            store = (await db.exec(select(Store).where(Store.channel == channel))).first()
            if store is not None and store.connected and store.imported_at is not None:
                await leave(db, None, store, nudge)
        await db.commit()
