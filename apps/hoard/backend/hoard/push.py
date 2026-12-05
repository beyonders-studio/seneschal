"""Pushing what is available to each store: a push queued for each listing
whose item's stock changed, once the change commits, sent by a worker the
app's lifespan runs, retried with the store's compare-and-set where it has
one, and reconciled on Initiative's schedule. Each push is kept as the push
log (:class:`hoard.records.StockPush`).

* **Noting**: a change to an item's stock notes the item on its session
  (:func:`note`, through ``hoard.listings.note_changed``). Once the session
  commits, the running :func:`push_forever` queues a push for each of the
  item's listings at each of its store's mapped locations (:func:`queue`), in
  whole units of what is available there (``hoard.summary``), unless
  the store was last pushed that already. One push waits per listing and
  location at a time: a newer change sets the waiting one's quantity.
* **Sending** (:func:`send`): each due push is sent with what is available
  when it is sent, and what the store was last pushed as the quantity it
  compares first. A store holding something else answers what it holds,
  which the push compares next time, after a wait in which Hoard may copy in
  the order that changed it. A push the store does not take is tried again
  later, waiting longer each time, and given up on after
  :data:`MAX_ATTEMPTS`, or at once when the store says it never will, as for
  stock it works out itself; its error says why.
* **Reconciling** (:func:`reconcile`), on Initiative's schedule, as a job
  (``hoard.sync``): the store's locations are read again, then what is
  available at each mapped one, of the items whose available the store
  changed since the last read (``Store.stock_since``), or of every item once
  a day (:func:`read_from`). Hoard's figure is the one
  that counts: where the store holds other than Hoard last pushed it, and
  no order of the last few minutes (:data:`SETTLE`) can explain it, Hoard
  pushes its own back, compared against the store's, and the push log keeps
  the store's figure (:attr:`PushError.STORE_CHANGED`). A listing the store
  doesn't count, or doesn't stock at the location, is held back from
  pushing there until a read finds it counted and stocked; one the store
  refuses for good, as for stock it works out itself, until
  :data:`TRY_AGAIN_AFTER` has passed. Then each listing
  is pushed where what is available is not what the store was last pushed.
* **Pruning** (:func:`prune`), on ``upkeep``: pushes finished more than
  :data:`KEEP_FINISHED` ago leave the push log, but for the last one each
  listing was pushed at each location, which the next push compares with,
  and the one holding it back there.
* **The baseline** (:func:`baseline`), at the end of a store's sync: each
  listing is recorded as pushed what is available at each mapped location,
  without asking the store, which the sync made hold that already.

Whether the store counts a listing's stock is kept on the listing
(``Listing.tracked``), from each read of its product and of its levels. One
the store doesn't count is never pushed, from the baseline on: a push for it
is held back with :attr:`PushError.UNTRACKED_IN_STORE`, and one queued before
a read found it so is given up on. Once a read finds it counted, it is pushed
again.

Only a synced store is pushed anything (``hoard.store_sync``): a pending
store's listings are neither queued nor sent.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, event, func, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session
from sqlmodel import col, select

from hoard import channels, summary
from hoard.channels import ConnectError, Connector, ConnectRefused, StockSet, StoreLevel
from hoard.records import Listing, PushStatus, StockPush, Store, StoreLocation
from seneschal_core import organizations
from seneschal_core.api import Plugin
from seneschal_core.db import WriteSession
from seneschal_core.initiative_api import InitiativeRefused, InitiativeUnavailable
from seneschal_core.runners import Runner

logger = logging.getLogger(__name__)


class PushError(StrEnum):
    """Why a push was not taken, beside the store's own refusals
    (:class:`hoard.channels.ConnectError`): codes pages translate."""

    #: The store's connection was cleared.
    STORE_NOT_CONNECTED = "STORE_NOT_CONNECTED"
    #: The listing no longer sells an item.
    LISTING_UNLINKED = "LISTING_UNLINKED"
    #: The store's location no longer sells a Hoard location's stock.
    LOCATION_UNMAPPED = "LOCATION_UNMAPPED"
    #: The store held something else than Hoard last pushed it.
    STORE_HOLDS_OTHER = "STORE_HOLDS_OTHER"
    #: Initiative could not hand over the store's connection.
    INITIATIVE_UNAVAILABLE = "INITIATIVE_UNAVAILABLE"
    #: What is available was changed in the store, not by an order, so the
    #: push puts back Hoard's figure; the detail is what the store held.
    STORE_CHANGED = "STORE_CHANGED"
    #: The store doesn't count the item's stock, and sells it without limit.
    UNTRACKED_IN_STORE = "UNTRACKED_IN_STORE"
    #: The store doesn't stock the item at the location, and sells none there.
    NOT_STOCKED_IN_STORE = "NOT_STOCKED_IN_STORE"


#: Why a listing is held back from pushing at a location: the last push
#: there was given up for it, and the reconcile takes pushing up again once
#: the store's level says otherwise.
HELD_BACK = frozenset({PushError.UNTRACKED_IN_STORE, PushError.NOT_STOCKED_IN_STORE})

#: How often every organization's due pushes are sent, besides after a commit.
SWEEP_SECONDS = 60.0
#: :func:`push_forever`, as the metrics report it. A pass waits up to
#: :data:`SWEEP_SECONDS` for work, and an organization's turn sends every due
#: push, each store's in batches at the pace the store's budget allows, a call
#: taking up to thirty seconds and retried when the store is busy: many
#: minutes, after a change to much of the stock.
RUNNER = Runner("stock_push", stale_after=15 * SWEEP_SECONDS)
#: The wait before a push is tried again, doubling with each attempt, up to
#: :data:`LONGEST_WAIT`.
FIRST_WAIT = timedelta(seconds=30)
LONGEST_WAIT = timedelta(hours=6)
#: The attempts a push is given before it is given up on.
MAX_ATTEMPTS = 10
#: How long a push the store took, or that was given up on, stays in the push log.
KEEP_FINISHED = timedelta(days=30)
#: How long a listing the store refused for good is held back at a location
#: before it is pushed again, in case the store no longer works its stock out.
TRY_AGAIN_AFTER = timedelta(days=30)
#: A level the store changed this recently is left for the next reconcile:
#: an order Hoard hasn't copied in yet may have changed it.
SETTLE = timedelta(minutes=5)
#: How long before the last reconcile began the next reads the store's
#: levels from: past what :data:`SETTLE` left for it, and past any difference
#: between Initiative's clock and the store's.
OVERLAP = timedelta(minutes=10)
#: The minutes of a day, over which organizations' daily reads of every level
#: are spread.
_DAY_MINUTES = 24 * 60
#: The lock one process holds while it sends an organization's pushes.
_PUSH_LOCK = "SELECT pg_try_advisory_xact_lock(hashtext('hoard.stock_pushes'), :organization)"
#: Where a session notes the items whose stock it changed, by organization.
_NOTED = "hoard.noted_items"


def note(db: WriteSession, item_id: int) -> None:
    """Note that ``db`` changed an item's stock, for its listings to be pushed
    once it commits."""
    noted: dict[int, set[int]] = db.info.setdefault(_NOTED, {})
    noted.setdefault(db.organization_id, set()).add(item_id)


def forget_noted(db: WriteSession) -> None:
    """Forget the items ``db`` noted, so that its commit queues no push."""
    db.info.pop(_NOTED, None)


def synced() -> Any:
    """Whether a store has been synced, and so is pushed what is available."""
    return col(Store.connected) & col(Store.imported_at).is_not(None)


def whole(quantity: Decimal) -> int:
    """What a store is told it may sell of ``quantity``: whole units, none below nothing."""
    return max(0, int(quantity.to_integral_value(ROUND_FLOOR)))


def _agrees(store_quantity: int, quantity: int) -> bool:
    """Whether a store holding ``store_quantity`` holds what Hoard pushes it,
    ``quantity``: the same, or below none where Hoard pushes none, as after
    the store sold past what it had, which Hoard counts as short. Setting
    none over it would add units the store never had."""
    return store_quantity == quantity or (quantity == 0 and store_quantity < 0)


def _key() -> str:
    return secrets.token_hex(16)


def _wait(attempts: int) -> timedelta:
    return min(FIRST_WAIT * 2 ** min(attempts, 20), LONGEST_WAIT)


async def _last_pushed(
    db: WriteSession, listing_id: int, store_location_id: int
) -> StockPush | None:
    found = await db.exec(
        select(StockPush)
        .where(
            StockPush.listing_id == listing_id,
            StockPush.store_location_id == store_location_id,
            StockPush.status == PushStatus.PUSHED,
        )
        .order_by(col(StockPush.pushed_at).desc(), col(StockPush.id).desc())
        .limit(1)
    )
    return found.first()


def _code(error: str | None) -> str | None:
    """The code of a reason a push keeps, ``CODE`` or ``CODE: detail``."""
    return None if error is None else error.split(": ", 1)[0]


def _held(stock_push: StockPush | None, now: datetime) -> str | None:
    """The code of why ``stock_push``, the last finished at its listing and
    location, holds pushing there back, if it does: a reason a read of the
    store's level clears (:data:`HELD_BACK`), or, until
    :data:`TRY_AGAIN_AFTER`, a refusal the store never gets past
    (:data:`hoard.channels.NEVER_SET`)."""
    if stock_push is None or stock_push.status != PushStatus.FAILED:
        return None
    code = _code(stock_push.error)
    if code in HELD_BACK:
        return code
    if code in channels.NEVER_SET and (
        stock_push.created_at is None or stock_push.created_at > now - TRY_AGAIN_AFTER
    ):
        return code
    return None


async def _last_finished(
    db: WriteSession, listing_id: int, store_location_id: int
) -> StockPush | None:
    found = await db.exec(
        select(StockPush)
        .where(
            StockPush.listing_id == listing_id,
            StockPush.store_location_id == store_location_id,
            StockPush.status != PushStatus.QUEUED,
        )
        .order_by(col(StockPush.id).desc())
        .limit(1)
    )
    return found.first()


async def _waiting(db: WriteSession, listing_id: int, store_location_id: int) -> StockPush | None:
    found = await db.exec(
        select(StockPush)
        .where(
            StockPush.listing_id == listing_id,
            StockPush.store_location_id == store_location_id,
            StockPush.status == PushStatus.QUEUED,
        )
        .order_by(col(StockPush.id))
        .limit(1)
    )
    return found.first()


async def _queue_one(
    db: WriteSession, listing_id: int, store_location_id: int, quantity: int
) -> StockPush | None:
    waiting = await _waiting(db, listing_id, store_location_id)
    if waiting is not None:
        if waiting.quantity != quantity:
            _set_quantity(waiting, quantity)
            db.add(waiting)
        return waiting
    last = await _last_pushed(db, listing_id, store_location_id)
    if last is not None and last.quantity == quantity:
        return None
    last_finished = await _last_finished(db, listing_id, store_location_id)
    held = _held(last_finished, datetime.now(UTC))
    # Only a listing the store counts is queued: its own word decides.
    if held is not None and held != PushError.UNTRACKED_IN_STORE:
        return None
    queued = StockPush(
        organization_id=db.organization_id,
        listing_id=listing_id,
        store_location_id=store_location_id,
        quantity=quantity,
        compare_quantity=None if last is None else last.quantity,
        idempotency_key=_key(),
    )
    db.add(queued)
    return queued


def _set_quantity(stock_push: StockPush, quantity: int) -> None:
    """Change what a waiting push sets; one already tried is a new push to the store."""
    stock_push.quantity = quantity
    if stock_push.attempts:
        stock_push.idempotency_key = _key()


async def _hold_untracked(
    db: WriteSession, listing_id: int, store_location_id: int, quantity: int
) -> None:
    """Hold back pushing to a listing the store doesn't count at a store
    location, sending nothing: the push waiting there given up, or, where none
    waits and pushing isn't held back for it already, one logged given up
    with Hoard's figure, ``quantity``, so that the listing says why."""
    waiting = await _waiting(db, listing_id, store_location_id)
    if waiting is not None:
        _give_up(waiting, PushError.UNTRACKED_IN_STORE)
        db.add(waiting)
        return
    last = await _last_finished(db, listing_id, store_location_id)
    if _held(last, datetime.now(UTC)) == PushError.UNTRACKED_IN_STORE:
        return
    db.add(
        StockPush(
            organization_id=db.organization_id,
            listing_id=listing_id,
            store_location_id=store_location_id,
            quantity=quantity,
            idempotency_key=_key(),
            status=PushStatus.FAILED,
            error=PushError.UNTRACKED_IN_STORE.value,
        )
    )


async def queue(
    db: WriteSession, item_ids: Iterable[int], *, store_id: int | None = None
) -> list[StockPush]:
    """Queue a push for each listing of ``item_ids`` in a synced store, or
    in ``store_id``'s alone, at each of the store's mapped locations, where
    what is available is not what the store was last pushed. A listing the
    store doesn't count is held back instead. Answers the pushes queued or
    changed."""
    ids = sorted(set(item_ids))
    if not ids:
        return []
    query = (
        select(Listing)
        .join(Store, col(Store.id) == Listing.store_id)
        .where(col(Listing.item_id).in_(ids), synced())
        .order_by(col(Listing.id))
    )
    if store_id is not None:
        query = query.where(Listing.store_id == store_id)
    found = list((await db.exec(query)).all())
    mapped: dict[int, list[StoreLocation]] = defaultdict(list)
    located = await db.exec(
        select(StoreLocation)
        .where(
            col(StoreLocation.store_id).in_({listing.store_id for listing in found}),
            col(StoreLocation.location_id).is_not(None),
        )
        .order_by(col(StoreLocation.id))
    )
    for store_location in located.all():
        mapped[store_location.store_id].append(store_location)
    available: dict[tuple[int, int], int] = {}
    queued: list[StockPush] = []
    for listing in found:
        assert listing.item_id is not None
        for store_location in mapped[listing.store_id]:
            assert store_location.location_id is not None
            where = (listing.item_id, store_location.location_id)
            if where not in available:
                available[where] = whole((await summary.stock_at(db, *where)).available)
            if not listing.tracked:
                await _hold_untracked(db, listing.id, store_location.id, available[where])
                continue
            made = await _queue_one(db, listing.id, store_location.id, available[where])
            if made is not None:
                queued.append(made)
    if queued:
        # Once the session commits, the running worker sends what this queued.
        db.info.setdefault(_NOTED, {}).setdefault(db.organization_id, set())
    await db.flush()
    return queued


def _puts_back(stock_push: StockPush) -> bool:
    """Whether ``stock_push`` puts back Hoard's figure over one changed in the store."""
    return _code(stock_push.error) == PushError.STORE_CHANGED


def _pushed(stock_push: StockPush, now: datetime) -> None:
    stock_push.status = PushStatus.PUSHED
    stock_push.attempts += 1
    stock_push.pushed_at = now
    if not _puts_back(stock_push):
        # One putting Hoard's figure back keeps what the store held, for the log.
        stock_push.error = None


def _later(stock_push: StockPush, error: str, now: datetime) -> None:
    stock_push.attempts += 1
    stock_push.error = error
    if stock_push.attempts >= MAX_ATTEMPTS:
        stock_push.status = PushStatus.FAILED
    else:
        stock_push.next_attempt_at = now + _wait(stock_push.attempts - 1)


def _give_up(stock_push: StockPush, error: PushError) -> None:
    stock_push.status = PushStatus.FAILED
    stock_push.error = error.value


#: A due push, the listing it sets and the store location it sets it at.
_Due = tuple[StockPush, Listing, StoreLocation]


async def _connector(
    plugin: Plugin, community_ref: str, store: Store, due: list[_Due], now: datetime
) -> Connector | None:
    """The store's connector, or None once each push is put off or given up on."""
    if store.connected:
        try:
            connector = await channels.connect(plugin, community_ref, store.channel)
        except ConnectRefused as refused:
            for stock_push, _, _ in due:
                _later(stock_push, refused.reason, now)
            return None
        except (InitiativeRefused, InitiativeUnavailable):
            for stock_push, _, _ in due:
                _later(stock_push, PushError.INITIATIVE_UNAVAILABLE.value, now)
            return None
        if connector is not None:
            return connector
    for stock_push, _, _ in due:
        _give_up(stock_push, PushError.STORE_NOT_CONNECTED)
    return None


async def _ready(db: WriteSession, due: list[_Due]) -> list[_Due]:
    """The pushes that may be sent, each setting what is available now."""
    ready = []
    for stock_push, listing, store_location in due:
        if listing.item_id is None:
            _give_up(stock_push, PushError.LISTING_UNLINKED)
        elif store_location.location_id is None:
            _give_up(stock_push, PushError.LOCATION_UNMAPPED)
        elif not listing.tracked:
            # Queued before a read found the store doesn't count it.
            _give_up(stock_push, PushError.UNTRACKED_IN_STORE)
        else:
            quantity = whole(
                (await summary.stock_at(db, listing.item_id, store_location.location_id)).available
            )
            if quantity != stock_push.quantity:
                _set_quantity(stock_push, quantity)
            ready.append((stock_push, listing, store_location))
    return ready


async def _send_batch(connector: Connector, batch: list[_Due], now: datetime) -> None:
    compares = connector.capabilities.compare_and_set
    sets = [
        StockSet(
            product_id=listing.product_id,
            variant_id=listing.variant_id,
            inventory_item_id=listing.inventory_item_id,
            location_id=store_location.external_id,
            quantity=stock_push.quantity,
            compare_quantity=stock_push.compare_quantity if compares else None,
            idempotency_key=stock_push.idempotency_key,
        )
        for stock_push, listing, store_location in batch
    ]
    try:
        results = await connector.push_available(sets)
    except ConnectRefused as refused:
        for stock_push, _, _ in batch:
            _later(stock_push, refused.reason, now)
        return
    answered = {result.idempotency_key: result for result in results}
    for stock_push, _, _ in batch:
        result = answered.get(stock_push.idempotency_key)
        if result is None:
            _later(stock_push, ConnectError.STORE_UNREACHABLE.value, now)
        elif result.pushed or (
            result.store_quantity is not None
            and _agrees(result.store_quantity, stock_push.quantity)
        ):
            _pushed(stock_push, now)
        elif result.final:
            stock_push.attempts += 1
            stock_push.status = PushStatus.FAILED
            stock_push.error = result.error
        elif result.store_quantity is not None:
            stock_push.compare_quantity = result.store_quantity
            stock_push.idempotency_key = _key()
            # A put back refused for an order placed since the store was read
            # still puts back the change it was queued for.
            reason = stock_push.error if _puts_back(stock_push) else None
            _later(stock_push, reason or PushError.STORE_HOLDS_OTHER.value, now)
        else:
            _later(stock_push, result.error or ConnectError.STORE_UNREACHABLE.value, now)


async def send(
    plugin: Plugin, organization_id: int, connectors: Mapping[int, Connector] | None = None
) -> None:
    """Send the organization's due pushes, each store's in batches as large as
    it takes, through ``connectors``' connector for a store where it holds one,
    else the one its connection holds now. Nothing is sent while the
    organization is not working (:attr:`~seneschal_core.organizations.Organization.working`)."""
    async with plugin.database.session() as db:
        organization = await organizations.get(db, organization_id)
    if organization is None or not organization.working:
        return
    async with plugin.database.write_session(organization_id, actor=None) as db:
        locked = await db.execute(text(_PUSH_LOCK), {"organization": organization_id})
        if not locked.scalar_one():
            return
        now = datetime.now(UTC)
        found = await db.exec(
            select(StockPush, Listing, StoreLocation, Store)
            .join(Listing, col(Listing.id) == StockPush.listing_id)
            .join(StoreLocation, col(StoreLocation.id) == StockPush.store_location_id)
            .join(Store, col(Store.id) == Listing.store_id)
            .where(
                StockPush.status == PushStatus.QUEUED,
                StockPush.next_attempt_at <= now,
                col(Store.imported_at).is_not(None),
            )
            .order_by(col(StockPush.id))
        )
        stores: dict[int, Store] = {}
        due: dict[int, list[_Due]] = defaultdict(list)
        for stock_push, listing, store_location, store in found.all():
            stores[store.id] = store
            due[store.id].append((stock_push, listing, store_location))
        for store_id, pushes in due.items():
            connector = (connectors or {}).get(store_id) or await _connector(
                plugin, organization.community_ref, stores[store_id], pushes, now
            )
            if connector is None:
                continue
            ready = await _ready(db, pushes)
            size = max(1, connector.capabilities.batch_size)
            for start in range(0, len(ready), size):
                await _send_batch(connector, ready[start : start + size], now)
        await db.commit()


def read_from(
    since: datetime | None, whole_at: datetime | None, now: datetime, organization_id: int
) -> datetime | None:
    """Since when the reconcile reads the store's stock: :data:`OVERLAP`
    before ``since``, when its last read began. None, to read it whole, when
    it was never read whole, or once a day: when the organization's day has
    turned since ``whole_at``, its last whole read. A whole read finds what a
    read of changes misses, such as an item the store stopped counting, which
    moves no available. Each organization's day turns at a time of its own,
    an hour from its neighbours', so that their whole reads are spread."""
    if since is None or whole_at is None:
        return None
    turn = timedelta(minutes=organization_id * 61 % _DAY_MINUTES)
    if (whole_at - turn).date() != (now - turn).date():
        return None
    return since - OVERLAP


@dataclass
class _Standing:
    """Where each of a store's listings stands at each of its locations, by
    the push log, keyed by listing and store location."""

    #: What it was last pushed.
    pushed: dict[tuple[int, int], int]
    #: The push waiting to be sent.
    waiting: dict[tuple[int, int], StockPush]
    #: The code of why pushing is held back.
    held: dict[tuple[int, int], str]


async def _standing(db: WriteSession, store_id: int, now: datetime) -> _Standing:
    listed = col(StockPush.listing_id).in_(select(Listing.id).where(Listing.store_id == store_id))
    pair = (col(StockPush.listing_id), col(StockPush.store_location_id))
    standing = _Standing({}, {}, {})
    pushed = await db.exec(
        select(StockPush)
        .where(listed, StockPush.status == PushStatus.PUSHED)
        .ext(distinct_on(*pair))
        .order_by(*pair, col(StockPush.pushed_at).desc(), col(StockPush.id).desc())
    )
    for stock_push in pushed.all():
        if stock_push.store_location_id is not None:
            standing.pushed[stock_push.listing_id, stock_push.store_location_id] = (
                stock_push.quantity
            )
    waiting = await db.exec(
        select(StockPush)
        .where(listed, StockPush.status == PushStatus.QUEUED)
        .order_by(col(StockPush.id).desc())
    )
    for stock_push in waiting.all():
        if stock_push.store_location_id is not None:
            standing.waiting[stock_push.listing_id, stock_push.store_location_id] = stock_push
    finished = await db.exec(
        select(StockPush)
        .where(listed, StockPush.status != PushStatus.QUEUED)
        .ext(distinct_on(*pair))
        .order_by(*pair, col(StockPush.id).desc())
    )
    for stock_push in finished.all():
        held = _held(stock_push, now)
        if held is not None and stock_push.store_location_id is not None:
            standing.held[stock_push.listing_id, stock_push.store_location_id] = held
    return standing


def _put_back(
    db: WriteSession,
    pair: tuple[int, int],
    waiting: StockPush | None,
    quantity: int,
    store_quantity: int,
    reason: PushError | None,
) -> None:
    """Push ``quantity`` to a listing at a store location (``pair``), compared
    against what the store holds there, ``store_quantity``: the push waiting
    there changed, or a new one queued. A ``reason`` is kept with what the
    store held."""
    error = None if reason is None else f"{reason.value}: {store_quantity}"
    if waiting is None:
        db.add(
            StockPush(
                organization_id=db.organization_id,
                listing_id=pair[0],
                store_location_id=pair[1],
                quantity=quantity,
                compare_quantity=store_quantity,
                idempotency_key=_key(),
                error=error,
            )
        )
        return
    if waiting.attempts and (waiting.quantity, waiting.compare_quantity) != (
        quantity,
        store_quantity,
    ):
        waiting.idempotency_key = _key()
    waiting.quantity = quantity
    waiting.compare_quantity = store_quantity
    waiting.error = error or waiting.error
    db.add(waiting)


def _hold_back(
    db: WriteSession,
    pair: tuple[int, int],
    standing: _Standing,
    reason: PushError,
    quantity: int,
    store_quantity: int,
) -> None:
    """Give up pushing to a listing at a store location (``pair``) for
    ``reason``: the waiting push, or, where none waits and pushing isn't
    held back for it already, one logged given up, which holds it back."""
    waiting = standing.waiting.get(pair)
    if waiting is not None:
        _give_up(waiting, reason)
        db.add(waiting)
    elif standing.held.get(pair) != reason:
        db.add(
            StockPush(
                organization_id=db.organization_id,
                listing_id=pair[0],
                store_location_id=pair[1],
                quantity=quantity,
                compare_quantity=store_quantity,
                idempotency_key=_key(),
                status=PushStatus.FAILED,
                error=reason.value,
            )
        )


async def _reconcile_levels(
    db: WriteSession, store: Store, levels: Sequence[StoreLevel], now: datetime
) -> None:
    """Act on what the store holds at its mapped locations, ``levels``: hold
    a listing back from pushing where the store doesn't count or stock it,
    and take pushing up again once it does. Wherever the store holds neither
    what Hoard last pushed it nor Hoard's figure, push Hoard's figure back,
    keeping what the store held; where it holds Hoard's figure, the push
    :func:`queue` makes records it. A level changed within :data:`SETTLE` of
    ``now`` is left for the next reconcile."""
    if not levels:
        return
    located = await db.exec(
        select(StoreLocation).where(
            StoreLocation.store_id == store.id, col(StoreLocation.location_id).is_not(None)
        )
    )
    mapped = {store_location.external_id: store_location for store_location in located.all()}
    sold = await db.exec(
        select(Listing)
        .where(
            Listing.store_id == store.id,
            col(Listing.item_id).is_not(None),
            col(Listing.inventory_item_id).is_not(None),
        )
        .order_by(col(Listing.id))
    )
    selling: dict[str, list[Listing]] = defaultdict(list)
    for listing in sold.all():
        selling[str(listing.inventory_item_id)].append(listing)
    standing = await _standing(db, store.id, now)
    available: dict[tuple[int, int], int] = {}
    for level in levels:
        store_location = mapped.get(level.location_id)
        if store_location is None:
            continue
        for listing in selling.get(level.inventory_item_id, []):
            assert listing.item_id is not None and store_location.location_id is not None
            if listing.tracked != level.tracked:
                # The level says what the product read says, and is newer.
                listing.tracked = level.tracked
                db.add(listing)
            pair = (listing.id, store_location.id)
            where = (listing.item_id, store_location.location_id)
            if where not in available:
                available[where] = whole((await summary.stock_at(db, *where)).available)
            figure = available[where]
            held = standing.held.get(pair)
            if held is not None and held not in HELD_BACK:
                # Refused for good: no read of the level clears it.
                continue
            if not level.tracked:
                _hold_back(
                    db, pair, standing, PushError.UNTRACKED_IN_STORE, figure, level.available
                )
            elif not level.active:
                _hold_back(
                    db, pair, standing, PushError.NOT_STOCKED_IN_STORE, figure, level.available
                )
            elif held is not None:
                _put_back(db, pair, standing.waiting.get(pair), figure, level.available, None)
            elif (
                level.available != standing.pushed.get(pair)
                and not _agrees(level.available, figure)
                and (level.updated_at is None or level.updated_at <= now - SETTLE)
            ):
                _put_back(
                    db,
                    pair,
                    standing.waiting.get(pair),
                    figure,
                    level.available,
                    PushError.STORE_CHANGED,
                )
    await db.flush()


async def reconcile(
    plugin: Plugin, organization_id: int, store: Store, connector: Connector
) -> None:
    """Read the store's locations again, and what is available at each one
    mapped, since :func:`read_from` says, from the store's marks, which a
    read that succeeds moves on. Put back Hoard's figure wherever the store
    changed it, and hold back the listings it doesn't count or stock
    (:func:`_reconcile_levels`). Then push each listing what is available
    wherever it is not what the store was last pushed, or the last push was
    given up on for a reason that doesn't hold it back."""
    # Imported here: listings notes changes through this module.
    from hoard import listings

    now = datetime.now(UTC)
    try:
        locations = await connector.locations()
    except ConnectRefused as refused:
        logger.info("could not read a %s store's locations: %s", store.channel.value, refused)
        return
    async with plugin.database.write_session(organization_id, actor=None) as db:
        kept = await listings.keep_locations(db, store, locations)
        mapped = [location.external_id for location in kept if location.location_id is not None]
        marks = await db.get_one(Store, store.id, populate_existing=True)
        since = read_from(marks.stock_since, marks.stock_whole_at, now, organization_id)
        await db.commit()
    levels: list[StoreLevel] | None = None
    if mapped:
        try:
            levels = await connector.levels(mapped, since)
        except ConnectRefused as refused:
            # The marks stay, so the next reconcile reads on from them.
            logger.info("could not read a %s store's stock: %s", store.channel.value, refused)
    async with plugin.database.write_session(organization_id, actor=None) as db:
        if levels is not None:
            await _reconcile_levels(db, store, levels, now)
            marks = await db.get_one(Store, store.id, populate_existing=True)
            marks.stock_since = now
            if since is None:
                marks.stock_whole_at = now
            db.add(marks)
        sold = await db.exec(
            select(Listing.item_id)
            .where(Listing.store_id == store.id, col(Listing.item_id).is_not(None))
            .distinct()
        )
        await queue(
            db, [item_id for item_id in sold.all() if item_id is not None], store_id=store.id
        )
        await db.commit()
    await send(plugin, organization_id, {store.id: connector})


async def prune(db: WriteSession, now: datetime | None = None) -> None:
    """Remove the pushes finished, taken or given up on, before
    :data:`KEEP_FINISHED` ago, but for the last one each listing was pushed at
    each of its store's locations, and the last one finished there where it
    holds pushing back."""
    pair = (col(StockPush.listing_id), col(StockPush.store_location_id))
    last = (
        select(StockPush.id)
        .where(StockPush.status == PushStatus.PUSHED)
        .ext(distinct_on(*pair))
        .order_by(*pair, col(StockPush.pushed_at).desc(), col(StockPush.id).desc())
    )
    finished = (
        select(StockPush.id, StockPush.status, StockPush.error)
        .where(StockPush.status != PushStatus.QUEUED)
        .ext(distinct_on(*pair))
        .order_by(*pair, col(StockPush.id).desc())
        .subquery()
    )
    holding = select(finished.c.id).where(
        finished.c.status == PushStatus.FAILED,
        func.split_part(finished.c.error, ": ", 1).in_(sorted(HELD_BACK | channels.NEVER_SET)),
    )
    await db.execute(
        delete(StockPush).where(
            col(StockPush.status) != PushStatus.QUEUED,
            col(StockPush.created_at) < (now or datetime.now(UTC)) - KEEP_FINISHED,
            col(StockPush.id).not_in(last),
            col(StockPush.id).not_in(holding),
        )
    )


async def drop_queued(db: WriteSession, store: Store) -> None:
    """Remove the store's pushes still waiting to be sent."""
    listed = select(Listing.id).where(Listing.store_id == store.id)
    await db.execute(
        delete(StockPush).where(
            col(StockPush.status) == PushStatus.QUEUED, col(StockPush.listing_id).in_(listed)
        )
    )


async def baseline(db: WriteSession, store: Store) -> int:
    """Record each of the store's linked listings as pushed, at each of its
    mapped locations, what is available there now, without asking the store;
    where it was last pushed that already, nothing is added. A listing the
    store doesn't count is recorded held back instead. Answers how many were
    recorded pushed."""
    located = await db.exec(
        select(StoreLocation)
        .where(StoreLocation.store_id == store.id, col(StoreLocation.location_id).is_not(None))
        .order_by(col(StoreLocation.id))
    )
    store_locations = list(located.all())
    sold = await db.exec(
        select(Listing)
        .where(Listing.store_id == store.id, col(Listing.item_id).is_not(None))
        .order_by(col(Listing.id))
    )
    now = datetime.now(UTC)
    available: dict[tuple[int, int], int] = {}
    recorded = 0
    for listing in sold.all():
        assert listing.item_id is not None
        for store_location in store_locations:
            assert store_location.location_id is not None
            where = (listing.item_id, store_location.location_id)
            if where not in available:
                available[where] = whole((await summary.stock_at(db, *where)).available)
            if not listing.tracked:
                await _hold_untracked(db, listing.id, store_location.id, available[where])
                continue
            last = await _last_pushed(db, listing.id, store_location.id)
            if last is not None and last.quantity == available[where]:
                continue
            db.add(
                StockPush(
                    organization_id=db.organization_id,
                    listing_id=listing.id,
                    store_location_id=store_location.id,
                    quantity=available[where],
                    idempotency_key=_key(),
                    status=PushStatus.PUSHED,
                    pushed_at=now,
                )
            )
            recorded += 1
    await db.flush()
    return recorded


async def queue_noted(plugin: Plugin, organization_id: int, item_ids: Iterable[int]) -> None:
    """Queue the pushes for items whose stock a commit changed."""
    async with plugin.database.write_session(organization_id, actor=None) as db:
        await queue(db, item_ids)
        await db.commit()


class _Pusher:
    """The items whose stock commits changed, by organization, and the signal that one did."""

    def __init__(self) -> None:
        self.noted: dict[int, set[int]] = {}
        self.woken = asyncio.Event()


#: The running :func:`push_forever`'s pusher, if one runs.
_pusher: _Pusher | None = None


@event.listens_for(WriteSession.sync_session_class, "after_commit")
def _wake(session: Session) -> None:
    noted: dict[int, set[int]] | None = session.info.pop(_NOTED, None)
    if noted and _pusher is not None:
        for organization_id, item_ids in noted.items():
            _pusher.noted.setdefault(organization_id, set()).update(item_ids)
        _pusher.woken.set()


@event.listens_for(WriteSession.sync_session_class, "after_soft_rollback")
def _forget(session: Session, _transaction: Any) -> None:
    session.info.pop(_NOTED, None)


async def _push(plugin: Plugin, organization_id: int, item_ids: set[int] | None = None) -> None:
    try:
        if item_ids is not None:
            await queue_noted(plugin, organization_id, item_ids)
        await send(plugin, organization_id)
    except Exception:
        logger.exception("could not push organization %s's stock", organization_id)


async def _push_noted(plugin: Plugin, pusher: _Pusher) -> None:
    """Queue and send what commits changed since this was last called."""
    noted, pusher.noted = pusher.noted, {}
    for organization_id in sorted(noted):
        RUNNER.tick()
        await _push(plugin, organization_id, noted[organization_id])


async def push_forever(plugin: Plugin, *, sweep_seconds: float = SWEEP_SECONDS) -> None:
    """Send every organization's queued pushes, again and again, until
    cancelled: an organization's as soon as a commit changes stock there,
    once its pushes are queued, and every organization's each ``sweep_seconds``.
    A sweep sees to what commits changed before each organization it sends,
    so a change never waits for the sweep to finish."""
    global _pusher
    pusher = _pusher = _Pusher()
    swept: float | None = None
    try:
        while True:
            RUNNER.tick()
            pusher.woken.clear()
            await _push_noted(plugin, pusher)
            if swept is None or time.monotonic() - swept >= sweep_seconds:
                swept = time.monotonic()
                working: set[int] = set()
                try:
                    async with plugin.database.session() as db:
                        working = await organizations.working(db)
                except Exception:
                    logger.exception("could not list the organizations to push stock for")
                for organization_id in sorted(working):
                    await _push_noted(plugin, pusher)
                    RUNNER.tick()
                    await _push(plugin, organization_id)
            with suppress(TimeoutError):
                async with asyncio.timeout(sweep_seconds):
                    await pusher.woken.wait()
    finally:
        if _pusher is pusher:
            _pusher = None
