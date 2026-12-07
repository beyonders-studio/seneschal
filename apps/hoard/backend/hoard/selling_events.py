"""The Initiative calendar events the organization sells at.

An event becomes a selling event when someone fills in its selling details
(``selling-details``, the write an event's button runs, ``subject`` naming
the event): how many people are expected, as a range, how many tables, the
store location its sales are rung up at (``selling-places`` lists them), and
how many days before it starts the stock must be ready. A detail left blank
keeps what was held. Hoard reads the event's title and when it runs from
Initiative as it saves them, and writes the details back as its fields on the
event (:func:`fields`).

Each reconcile reads again the selling events not over yet
(:func:`keep_in_step`), soonest first, and takes their title and dates as
Initiative answers them now. One Initiative no longer has is cancelled, as
deleting an event cancels it, and comes back if the event is restored. One
Initiative refuses otherwise, or doesn't answer, is left as it is until the
next reconcile. A delivery of the events' changes has the ones it names read
again at once (:func:`keep_events_in_step`, ``hoard.calendar_changes``).
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from fastapi import status
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard.api.deps import HoardError
from hoard.records import SellingEvent, StoreLocation
from seneschal_core.api import ErrorCode, Plugin, refuse
from seneschal_core.initiative_api import InitiativeRefused, InitiativeUnavailable
from seneschal_core.organizations import Organization
from seneschal_core.platform import (
    EndpointCall,
    HookCall,
    organization_session,
    write_session,
)

logger = logging.getLogger(__name__)

#: Initiative's kind for a calendar event.
CALENDAR_EVENT = "calendar_event"

#: The counts the form asks for, each kept in the column of its name.
COUNTS = ("attendance_low", "attendance_high", "tables", "prep_days")

#: The most selling events one reconcile reads again, soonest first.
PER_PASS = 100


class SellingError(StrEnum):
    """Why a selling event's details were refused."""

    #: No such event, or Hoard may not read it.
    NOT_FOUND = "NOT_FOUND"
    #: The store has no such location.
    PLACE_NOT_FOUND = "PLACE_NOT_FOUND"
    #: The low end of the expected attendance is above the high end.
    ATTENDANCE_RANGE = "ATTENDANCE_RANGE"


async def selling_places(call: EndpointCall) -> dict[str, Any]:
    """Answer ``selling-places``: the store locations sales are rung up at,
    by name."""
    async with organization_session(call) as db:
        found = await db.exec(
            select(StoreLocation.id, StoreLocation.name, StoreLocation.external_id).order_by(
                col(StoreLocation.name), col(StoreLocation.id)
            )
        )
        places = found.all()
    return {
        "place": [str(place_id) for place_id, _, _ in places],
        "place_name": [name or external_id for _, name, external_id in places],
    }


def _whole(call: EndpointCall, key: str) -> int | None:
    """``key``'s whole number, not below zero, or None when it was left blank."""
    value = call.params.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    count = call.whole(key)
    if count is None or count < 0:
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    return count


def _moment(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(value)
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError(value)
    return moment


async def _read_event(
    plugin: Plugin, community_ref: str, event_id: int, initiative_id: int | None
) -> dict[str, Any] | None:
    """The event as Initiative answers it, read narrowed to ``initiative_id``:
    its ``title``, ``starts_at``, ``ends_at`` and ``initiative_id``; None when
    Initiative has no such event, or none Hoard may read. Raises
    :class:`InitiativeRefused` for any other refusal, and
    :class:`InitiativeUnavailable` for no answer, or one Hoard can't read."""
    try:
        event = await plugin.api.call(
            community_ref,
            "GET",
            f"/calendar-events/{event_id}",
            narrowed_to=initiative_id,
        )
    except InitiativeRefused as refused:
        if refused.status_code == status.HTTP_404_NOT_FOUND:
            return None
        raise
    try:
        if not isinstance(event, dict) or not isinstance(event.get("title"), str):
            raise ValueError(event)
        found_in = event.get("initiative_id")
        return {
            "title": event["title"],
            "starts_at": _moment(event.get("start_at")),
            "ends_at": _moment(event.get("end_at")),
            "initiative_id": found_in if isinstance(found_in, int) else None,
        }
    except ValueError:
        raise InitiativeUnavailable(
            f"Initiative answered calendar event {event_id} in a shape Hoard can't read"
        ) from None


async def fields(db: AsyncSession, event: SellingEvent) -> dict[str, Any]:
    """The fields Hoard keeps on the event, as it stands; a None removes its
    field."""
    place = (
        None
        if event.store_location_id is None
        else await db.get(StoreLocation, event.store_location_id)
    )
    return {
        "hoard.attendance_low": event.attendance_low,
        "hoard.attendance_high": event.attendance_high,
        "hoard.tables": event.tables,
        "hoard.sells_at": None if place is None else place.name or place.external_id,
        "hoard.prep_days": event.prep_days,
    }


async def selling_details(call: EndpointCall) -> dict[str, Any]:
    """Answer ``selling-details`` for the subject event: its details as asked,
    a blank one keeping what was held."""
    subject = call.claims.subject
    if subject is None or subject.type != CALENDAR_EVENT:
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    counts = {key: _whole(call, key) for key in COUNTS}
    place_id = _whole(call, "sells_at")
    try:
        read = await _read_event(
            call.plugin, call.claims.community_ref, subject.id, call.claims.initiative_id
        )
    except InitiativeRefused:
        read = None
    except InitiativeUnavailable as unavailable:
        logger.warning("could not read calendar event %s: %s", subject.id, unavailable)
        raise refuse(
            status.HTTP_503_SERVICE_UNAVAILABLE, HoardError.INITIATIVE_UNAVAILABLE
        ) from None
    if read is None:
        raise refuse(status.HTTP_404_NOT_FOUND, SellingError.NOT_FOUND)
    async with write_session(call) as db:
        if place_id is not None and await db.get(StoreLocation, place_id) is None:
            raise refuse(status.HTTP_404_NOT_FOUND, SellingError.PLACE_NOT_FOUND)
        found = await db.exec(select(SellingEvent).where(SellingEvent.event_id == subject.id))
        event = found.first() or SellingEvent(
            organization_id=db.organization_id, event_id=subject.id, **read
        )
        for key, value in read.items():
            setattr(event, key, value)
        event.cancelled_at = None
        for key, value in counts.items():
            if value is not None:
                setattr(event, key, value)
        if place_id is not None:
            event.store_location_id = place_id
        low, high = event.attendance_low, event.attendance_high
        if low is not None and high is not None and low > high:
            raise refuse(status.HTTP_400_BAD_REQUEST, SellingError.ATTENDANCE_RANGE)
        db.add(event)
        await db.flush()
        values = await fields(db, event)
        await db.commit()
    try:
        await call.plugin.api.write_metadata(
            call.claims.community_ref,
            CALENDAR_EVENT,
            subject.id,
            values=values,
            narrowed_to=event.initiative_id,
        )
    except (InitiativeRefused, InitiativeUnavailable) as failed:
        # Kept in Hoard; the fields are written again with the next details.
        logger.warning("Hoard's fields on calendar event %s wait: %s", subject.id, failed)
    return {"event_id": subject.id, **{key: getattr(event, key) for key in COUNTS}}


async def keep_in_step(call: HookCall) -> None:
    """Read again the selling events not over yet, soonest first, and keep
    what Initiative answers now: an event it no longer has is cancelled, and
    one it has again comes back."""
    async with organization_session(call) as db:
        organization_id = db.organization_id
    if organization_id is not None:
        await _keep_in_step(call.plugin, call.claims.community_ref, organization_id)


async def keep_events_in_step(
    plugin: Plugin, organization: Organization, event_ids: Collection[int]
) -> None:
    """Read again the selling events among ``event_ids``, as :func:`keep_in_step`
    does, in an organization that may change."""
    if not organization.read_only:
        await _keep_in_step(plugin, organization.community_ref, organization.id, event_ids)


async def _keep_in_step(
    plugin: Plugin,
    community_ref: str,
    organization_id: int,
    event_ids: Collection[int] | None = None,
) -> None:
    """Read again the selling events among ``event_ids``, or with None the
    :data:`PER_PASS` not over yet, soonest first."""
    now = datetime.now(UTC)
    held_events = select(SellingEvent.event_id, SellingEvent.initiative_id)
    if event_ids is None:
        held_events = (
            held_events.where(col(SellingEvent.ends_at) >= now)
            .order_by(col(SellingEvent.starts_at), col(SellingEvent.id))
            .limit(PER_PASS)
        )
    else:
        held_events = held_events.where(col(SellingEvent.event_id).in_(event_ids))
    async with plugin.database.organization_session(organization_id) as db:
        held = (await db.exec(held_events)).all()
    answers: dict[int, dict[str, Any] | None] = {}
    for event_id, initiative_id in held:
        try:
            answers[event_id] = await _read_event(plugin, community_ref, event_id, initiative_id)
        except InitiativeRefused as refused:
            logger.warning(
                "Initiative refused calendar event %s (%s, %s)",
                event_id,
                refused.status_code,
                refused.detail,
            )
        except InitiativeUnavailable as unavailable:
            # The rest wait for the next reconcile.
            logger.warning("could not read calendar event %s: %s", event_id, unavailable)
            break
    if not answers:
        return
    async with plugin.database.write_session(organization_id, actor=None) as db:
        found_events = await db.exec(
            select(SellingEvent).where(col(SellingEvent.event_id).in_(answers))
        )
        for event in found_events.all():
            read = answers[event.event_id]
            if read is None:
                event.cancelled_at = event.cancelled_at or now
            else:
                for key, value in read.items():
                    setattr(event, key, value)
                event.cancelled_at = None
        await db.commit()
