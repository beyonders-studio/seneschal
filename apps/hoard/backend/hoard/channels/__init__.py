"""Sales channels: what Hoard asks of a store, whichever channel it is on.

Each channel has a **connector** (:class:`Connector`), built by
:func:`connector_for` from the values the community's connection holds: what
an admin typed, and the managed values Hoard's ``after_connect`` answered
(``hoard.channels.hooks``). Initiative hands them over with the install's
configuration, the secrets decrypted, and :func:`connect` reads them there. A
connector holds no database session: callers record what it answers.

A channel's store may instead be reached through another plug-in of Hoard's
publisher that connected it (:data:`BORROWED`): Hoard's connection borrows
that plug-in's, holds only what its ``after_connect`` answered, and is lent
the other connection's token by Initiative (:func:`lent_by`). While it holds
values, :func:`connect` reads the store through it rather than the channel's
own connection. That plug-in's events say what changed at the store
(:meth:`Borrowed.nudge`).

A connector:

* checks the connection (:meth:`Connector.check`) and keeps the store's
  webhook subscriptions, aimed at Initiative's address for Hoard;
* reads and edits the store's products, and creates one: the store's titles,
  descriptions, images, options, prices and visibility stay the store's,
  and Hoard keeps a copy of what it last read (``hoard.listings``);
* reads every product in bulk (:meth:`Connector.import_products`), for a
  store's sync;
* lists the store's locations, and sets what is available at each;
* reads, in bulk, what each inventory item cost and what is available of it
  at each location (:meth:`Connector.stock_levels`), for a store's sync;
* reads what is available at some of the store's locations, of every item
  or of those whose available changed since a moment, with whether the
  store stocks each item there and counts its stock
  (:meth:`Connector.levels`), for the reconcile;
* reads the store's orders, with their fulfillments, what the store took
  back into stock of what it sent, what came back through its returns and
  whether that went back into stock, and whether a company bought them, and
  pushes a shipment back as a fulfillment;
* reads the store's draft orders that reserve stock (:class:`StoreDraft`),
  where the store lets Hoard read them, and which order a part of an order
  still to send belongs to (:meth:`Connector.order_of`);
* reads a webhook delivery Initiative checked and forwarded as a
  :class:`Nudge`: which record changed, which Hoard refetches, with the body
  of an order's delivery, and reads that body as the order it describes, for
  an order the store no longer returns; it reads none of the connection's
  values, so a connector built with none parses both;
* imports the orders of the window the store keeps (``history_days``);
* lists the fields the store defines for its products and variants
  (:meth:`Connector.fields`), with the entries a field picks from, reads
  their values (:meth:`Connector.field_values`), in bulk for every product,
  and writes them (:meth:`Connector.set_field_values`).

A store refusing what Hoard asks raises :class:`ConnectRefused`, with a code
pages translate.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from hoard.channels.tokens import Lent
from hoard.records import Channel, FieldOwner
from seneschal_core.api import Plugin
from seneschal_core.initiative_api import InitiativeRefused, InitiativeUnavailable


class ConnectError(StrEnum):
    """Why a store refused what Hoard asked: codes pages translate."""

    #: The address is not the store's own, such as its ``myshopify.com`` one.
    STORE_ADDRESS_INVALID = "STORE_ADDRESS_INVALID"
    #: The store refused the credentials.
    STORE_CREDENTIALS_REFUSED = "STORE_CREDENTIALS_REFUSED"
    #: The store's app was not granted every permission Hoard needs; the
    #: refusal's detail names those missing.
    STORE_SCOPES_MISSING = "STORE_SCOPES_MISSING"
    #: The store refused the app a bulk query: the store turns them on in the
    #: app's settings, and off again after a month without one. The refusal's
    #: detail is the store's message.
    STORE_BULK_QUERIES_OFF = "STORE_BULK_QUERIES_OFF"
    #: The store did not answer, or answered with an error.
    STORE_UNREACHABLE = "STORE_UNREACHABLE"
    #: The store refused a webhook subscription.
    STORE_SUBSCRIPTION_REFUSED = "STORE_SUBSCRIPTION_REFUSED"
    #: Initiative no longer lends the token of the connection Hoard borrows:
    #: the plug-in that made it was removed, or its connection cleared or
    #: changed. The refusal's detail is Initiative's.
    STORE_NOT_LENT = "STORE_NOT_LENT"
    #: Hoard has no connector for the channel yet.
    CHANNEL_UNSUPPORTED = "CHANNEL_UNSUPPORTED"


class ConnectRefused(Exception):
    """The store refused: ``code`` says why, and ``detail`` what, where a code
    names something, such as the permissions missing."""

    def __init__(self, code: ConnectError, detail: str | None = None) -> None:
        super().__init__(code.value if detail is None else f"{code.value}: {detail}")
        self.code = code
        self.detail = detail

    @property
    def reason(self) -> str:
        """The code, and its detail after ``": "``, as a store keeps it
        (:attr:`hoard.records.Store.last_check_error`)."""
        return str(self)


class NudgeTopic(StrEnum):
    """What a webhook says changed at the store."""

    #: An order, its payment, fulfillment, cancellation or refund.
    ORDER = "order"
    #: A product or one of its variants.
    PRODUCT = "product"
    #: The stock of an inventory item, changed in the store.
    INVENTORY = "inventory"
    #: A part of an order still to send, moved to another location, routed or
    #: rescheduled: its order is refetched.
    ORDER_PART = "order_part"
    #: A draft order, made, changed or deleted.
    DRAFT = "draft"


@dataclass(frozen=True)
class Capabilities:
    """What a channel's stores can do."""

    #: Stock is kept per location.
    multi_location: bool
    #: Setting stock can check what the store holds first.
    compare_and_set: bool
    #: A retried push is recognised as the same push.
    idempotency: bool
    #: The most stock settings one push carries.
    batch_size: int
    #: How many days back the store's orders can be read; None for all.
    history_days: int | None
    #: A bundle's parts arrive as lines of their own.
    bundles: bool
    #: An order can be fulfilled in parts on dates of their own, as a prepaid
    #: subscription is.
    scheduled_fulfillments: bool


@dataclass(frozen=True)
class Connected:
    """A connection the store accepted: the store's own address, what it calls
    itself, and the secret its webhooks are signed with; None through a lent
    token, whose webhooks are the lender's."""

    shop_domain: str
    account_label: str | None
    signing_secret: str | None


@dataclass(frozen=True)
class StoreImage:
    url: str
    alt: str | None = None
    #: The store's id for it; None for one not yet in the store.
    id: str | None = None


@dataclass(frozen=True)
class StoreVariant:
    """One form of a store's product, by its options."""

    #: None for one not yet in the store.
    id: str | None
    title: str
    sku: str | None = None
    price: Decimal | None = None
    #: Each option's value, such as ``{"Size": "Large"}``.
    options: Mapping[str, str] = field(default_factory=dict)
    #: What the store keeps its stock under, where that is not the variant.
    inventory_item_id: str | None = None
    #: Whether the store counts its stock: one it doesn't sells without
    #: limit, whatever it is set. None where the read didn't say. Hoard never
    #: writes it, so it is no part of whether a variant changed.
    tracked: bool | None = field(default=None, compare=False)


@dataclass(frozen=True)
class StoreProduct:
    """A store's product as the store keeps it."""

    #: None for one not yet in the store.
    id: str | None
    title: str
    #: As the store keeps it: HTML.
    description: str | None = None
    #: The store's word for whether it sells it, such as ``active`` or ``draft``.
    status: str | None = None
    #: The names of its options, in order.
    options: Sequence[str] = ()
    variants: Sequence[StoreVariant] = ()
    images: Sequence[StoreImage] = ()
    #: The store's sales channels showing it, by the store's ids.
    published_on: Sequence[str] = ()
    updated_at: datetime | None = None
    product_type: str | None = None
    vendor: str | None = None
    tags: Sequence[str] = ()


@dataclass(frozen=True)
class StoreStock:
    """What the store holds of one inventory item: what one cost, where the
    store keeps that, and what is available at each of its locations, by the
    store's location id."""

    inventory_item_id: str
    unit_cost: Decimal | None
    available: Mapping[str, int]


@dataclass(frozen=True)
class StoreLevel:
    """What is available of one inventory item at one of the store's
    locations, by the store's ids."""

    inventory_item_id: str
    location_id: str
    available: int
    #: Whether the store stocks the item at the location: it sells none of
    #: what an inactive level holds.
    active: bool = True
    #: Whether the store counts the item's stock: it sells one it doesn't
    #: without limit, whatever it is set.
    tracked: bool = True
    #: When the store last changed what is available there.
    updated_at: datetime | None = None


@dataclass(frozen=True)
class StoreLine:
    """A line of a store's order."""

    id: str
    title: str
    #: How many were ordered, with any since refunded or removed.
    quantity: Decimal
    #: What one sold for.
    price: Decimal
    product_id: str | None = None
    variant_id: str | None = None
    sku: str | None = None
    #: The store's id for the bundle this line is a part of.
    bundle_id: str | None = None
    #: The selling plan of a subscription's line.
    selling_plan: str | None = None
    #: How many it sells now, after the store's edits and refunds; None when
    #: that is all of ``quantity``.
    current_quantity: Decimal | None = None
    #: How many the store refunded.
    refunded_quantity: Decimal = Decimal(0)
    #: How many of those refunded the store had sent already. They leave what
    #: it sells now but stay sent, so they are no part of what it still has
    #: to send.
    refunded_sent: Decimal = Decimal(0)
    #: How many of it the store took back into stock after sending it, by the
    #: store's location it went back into, through a refund.
    restocked: Mapping[str, Decimal] = field(default_factory=dict)
    #: How many of it came back through a return and went back into stock, by
    #: the store's location: never one ``restocked`` counts too.
    returned_restocked: Mapping[str, Decimal] = field(default_factory=dict)
    #: How many of it came back through a return and were not put back into
    #: stock, as unsellable.
    returned_not_restocked: Decimal = Decimal(0)


@dataclass(frozen=True)
class StoreFulfillment:
    """Lines of a store's order sent from one of its locations, or due to be."""

    #: None for one not yet in the store.
    id: str | None
    #: The store's location it is sent from.
    location_id: str | None
    #: Each line sent, by the store's line id, and how many.
    lines: Mapping[str, Decimal]
    shipped_at: datetime | None = None
    #: When a scheduled part is due to be sent.
    due_on: date | None = None
    cancelled: bool = False
    tracking_number: str | None = None
    tracking_company: str | None = None
    tracking_url: str | None = None


@dataclass(frozen=True)
class StoreOrder:
    """A store's order. Its customer stays in the store: Hoard keeps the
    store's number for them and nothing else."""

    id: str
    number: str
    ordered_at: datetime
    lines: Sequence[StoreLine]
    paid: bool = False
    cancelled: bool = False
    #: Whether every line was fulfilled.
    fulfilled: bool = False
    currency: str | None = None
    shipping: Decimal = Decimal(0)
    tax: Decimal = Decimal(0)
    discount: Decimal = Decimal(0)
    #: What the store has refunded of it.
    refunded: Decimal = Decimal(0)
    #: The store's number for its customer; None for an order with none.
    customer: str | None = None
    #: Whether the store's buyer is a company, which buys wholesale.
    company: bool = False
    #: Whether it was sold in person, at the store's point of sale.
    in_person: bool = False
    #: The store's id for the location it was rung up at, sold in person.
    retail_location: str | None = None
    #: Whether it looks like one delivery of a subscription paid for on an
    #: earlier order: its goods came to nothing, and the store marks it a
    #: subscription's. Some subscription apps make one for each delivery of
    #: a prepaid plan, beside the paid order, which may still hold every
    #: delivery; Hoard holds each once (``hoard.sync``).
    prepaid_delivery: bool = False
    fulfillments: Sequence[StoreFulfillment] = ()
    #: Whether the parts still to send were read with it, so that
    #: ``fulfillments`` holds every one the store scheduled for a later day;
    #: a store that doesn't let Hoard read them has none. A copy that did not
    #: read them, as the history import's, leaves Hoard's deliveries and
    #: routes as they are.
    schedule_read: bool = False
    #: When the copy began reading the parts still to send. Moving or
    #: rescheduling one leaves the order's ``updated_at`` as it was, so a
    #: copy read before the one Hoard kept them from leaves them as they are.
    parts_read_at: datetime | None = None
    updated_at: datetime | None = None
    #: Whether the store made it from a draft order, which may have reserved
    #: its stock until then.
    from_draft: bool = False


@dataclass(frozen=True)
class StoreDraft:
    """A store's draft order, as far as it reserves stock: its lines, and the
    moment the store reserves their stock until; None for a draft that
    reserves none. A draft completed into an order is no longer ``open``,
    and names that order."""

    id: str
    lines: Sequence[StoreLine] = ()
    reserved_until: datetime | None = None
    open: bool = True
    #: The store's id for the order completing it made.
    order_id: str | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class StoreField:
    """A field a store defines for its products or its variants."""

    owner: FieldOwner
    namespace: str
    key: str
    #: What the store calls it.
    name: str
    #: The store's name for its type, such as ``single_line_text_field`` or
    #: ``list.metaobject_reference``.
    type: str
    #: For a field that picks from a fixed list: each entry's name, by the
    #: value the store keeps for it.
    choices: Mapping[str, str] = field(default_factory=dict)
    #: How many products or variants hold a value of it.
    count: int = 0

    @property
    def handle(self) -> str:
        """``namespace.key``, as the store names it."""
        return f"{self.namespace}.{self.key}"


@dataclass(frozen=True)
class FieldValue:
    """A field's value on a store's product or variant, as the store keeps it:
    text, a list as JSON. None for no value."""

    #: The store's id for the product or variant.
    owner_id: str
    #: The field's ``namespace.key``.
    handle: str
    #: The field's type, as :attr:`StoreField.type`.
    type: str
    value: str | None


#: Fields' values on what was read: each product's and variant's, by the
#: store's id, each field's value by its ``namespace.key``. One read and
#: holding none of the fields asked for maps to an empty dict.
FieldValues = dict[str, dict[str, str]]


@dataclass(frozen=True)
class StockSet:
    """Setting what is available of a listing at one of the store's locations."""

    product_id: str
    variant_id: str | None
    inventory_item_id: str | None
    #: The store's location; None where the store has one.
    location_id: str | None
    quantity: int
    #: What Hoard last knew the store held, for a store that compares first.
    compare_quantity: int | None
    #: Makes a retry the same push.
    idempotency_key: str


#: The codes a connector gives the refusals a store never gets past
#: (:attr:`PushResult.final`): the store works out the item's stock itself,
#: as for a bundle made of its products.
NEVER_SET = frozenset({"NON_MUTABLE_INVENTORY_ITEM"})


@dataclass(frozen=True)
class PushResult:
    """What the store did with one :class:`StockSet`, by its key."""

    idempotency_key: str
    pushed: bool
    #: What the store holds, when it refused because that was not
    #: ``compare_quantity``.
    store_quantity: int | None = None
    #: Why it refused, otherwise.
    error: str | None = None
    #: The store will never take it, as for stock it works out itself.
    final: bool = False


@dataclass(frozen=True)
class Nudge:
    """A webhook's word that a record changed at the store."""

    topic: NudgeTopic
    #: The store's id for the record.
    external_id: str
    #: The delivery's body, kept for one that describes an order whole
    #: (:meth:`Connector.webhook_order` reads it); None otherwise.
    body: Mapping[str, Any] | None = None


class Connector(Protocol):
    """A store, as Hoard asks things of it."""

    capabilities: Capabilities

    async def check(self) -> Connected:
        """Check the connection's values at the store, and the permissions the
        store's app was granted."""
        ...

    async def subscribe(self, address: str) -> None:
        """Make the webhook subscriptions Hoard needs that the store lacks,
        aimed at ``address``."""
        ...

    async def unsubscribe(self, address: str) -> None:
        """Remove the subscriptions aimed at ``address``."""
        ...

    def products(self, since: datetime | None = None) -> AsyncIterator[StoreProduct]:
        """Every product, or those changed since ``since``."""
        ...

    async def product(self, product_id: str) -> StoreProduct | None:
        """One product, or None when the store has none by that id."""
        ...

    async def save_product(self, product: StoreProduct) -> StoreProduct:
        """Write ``product``'s edits to the store, and answer it as the store
        keeps it now."""
        ...

    async def create_product(self, product: StoreProduct) -> StoreProduct:
        """Make ``product`` in the store, and answer it with the store's ids."""
        ...

    async def locations(self) -> dict[str, str]:
        """The store's locations: each one's name, by the store's id."""
        ...

    async def stock_levels(self) -> list[StoreStock]:
        """Every inventory item's cost and what is available of it at each
        location, read in bulk."""
        ...

    async def levels(
        self, location_ids: Sequence[str], since: datetime | None = None
    ) -> list[StoreLevel]:
        """What is available at each of ``location_ids``, inactive levels
        included: of every inventory item, or of those whose available the
        store changed since ``since``."""
        ...

    async def push_available(self, sets: Sequence[StockSet]) -> list[PushResult]:
        """Set what is available, at most ``capabilities.batch_size`` at a time."""
        ...

    def orders(self, since: datetime | None = None) -> AsyncIterator[StoreOrder]:
        """Every order the store lets Hoard read, or those changed since ``since``."""
        ...

    async def order(self, order_id: str) -> StoreOrder | None:
        """One order, or None when the store has none by that id."""
        ...

    async def push_fulfillment(self, order_id: str, fulfillment: StoreFulfillment) -> str:
        """Record a shipment at the store as a fulfillment of the order's lines,
        and answer the store's id for it."""
        ...

    async def order_of(self, part_id: str) -> str | None:
        """The store's id for the order a part still to send belongs to, by
        the store's id for the part; None when the store has none by it."""
        ...

    def draft_orders(self, since: datetime | None = None) -> AsyncIterator[StoreDraft]:
        """The draft orders changed since ``since``, or, for None, those still
        open; none where the store doesn't let Hoard read them."""
        ...

    async def draft_order(self, draft_id: str) -> StoreDraft | None:
        """One draft order, or None when the store has none by that id, or
        doesn't let Hoard read them."""
        ...

    async def completed_drafts(self, draft_ids: Sequence[str]) -> dict[str, str]:
        """Of the draft orders ``draft_ids`` names, those completed into an
        order, each with the store's id for that order."""
        ...

    def parse_webhook(self, headers: Mapping[str, str], body: str) -> Nudge | None:
        """What a delivery Initiative checked says changed, or None for one
        Hoard does not act on."""
        ...

    def webhook_order(self, body: Mapping[str, Any]) -> StoreOrder | None:
        """The order a body kept on a :class:`Nudge` describes, or None for
        one that describes none."""
        ...

    def import_history(self) -> AsyncIterator[StoreOrder]:
        """The orders of the window the store keeps, read in bulk."""
        ...

    def import_products(self) -> AsyncIterator[StoreProduct]:
        """Every product, read in bulk."""
        ...

    async def fields(self) -> list[StoreField]:
        """The fields the store defines for its products and its variants."""
        ...

    async def field_values(
        self, handles: Mapping[FieldOwner, Sequence[str]], product_ids: Sequence[str] | None
    ) -> FieldValues:
        """The values of the fields ``handles`` names, on the products of
        ``product_ids`` and their variants, or, for None, on every product,
        read in bulk."""
        ...

    async def set_field_values(self, values: Sequence[FieldValue]) -> list[FieldValue]:
        """Write each of ``values``, a None one taking the value off, and
        answer them as the store keeps them now."""
        ...


def _shopify(values: Mapping[str, Any], lent: Lent | None) -> Connector:
    from hoard.channels import shopify

    return shopify.connector(values, lent)


#: How each channel's connector is built from its connection's values, and
#: the token it is lent, if any.
CONNECTORS: dict[Channel, Callable[[Mapping[str, Any], Lent | None], Connector]] = {
    Channel.SHOPIFY: _shopify,
}

#: How long a lent token is kept when Initiative doesn't say when it expires.
LENT_SECONDS = 300.0


@dataclass(frozen=True)
class Borrowed:
    """Hoard's connection to a channel's store through another plug-in's
    (``borrow`` in its manifest), and that plug-in's events about the store."""

    #: Hoard's connection.
    connection: str
    #: The plug-in that lends its connection, and that connection.
    plugin: str
    lent: str
    #: The events Hoard hears, by name: what each says changed, and the key
    #: of its payload naming the record, by the store's id for it.
    events: Mapping[str, tuple[NudgeTopic, str]]

    def event_type(self, name: str) -> str:
        """The event ``name`` as a subscription names it."""
        return f"plugin.{self.plugin}.{name}"

    def nudge(self, event_type: str, payload: Mapping[str, Any]) -> Nudge | None:
        """What one of its events says changed, or None for one Hoard doesn't hear."""
        name = event_type.removeprefix(f"plugin.{self.plugin}.")
        heard = self.events.get(name) if name != event_type else None
        if heard is None:
            return None
        topic, key = heard
        external_id = payload.get(key)
        return Nudge(topic, external_id) if isinstance(external_id, str) and external_id else None


_ORDER = (NudgeTopic.ORDER, "order_id")
_PRODUCT = (NudgeTopic.PRODUCT, "product_id")

#: The connection Hoard borrows for each channel's store, where it borrows one.
BORROWED: dict[Channel, Borrowed] = {
    Channel.SHOPIFY: Borrowed(
        connection="shopify-store",
        plugin="beyonders-studio.shopify",
        lent="store",
        events={
            "order-placed": _ORDER,
            "order-updated": _ORDER,
            "order-paid": _ORDER,
            "order-fulfilled": _ORDER,
            "order-cancelled": _ORDER,
            "order-refunded": _ORDER,
            "return-requested": _ORDER,
            "product-created": _PRODUCT,
            "product-changed": _PRODUCT,
            "product-deleted": _PRODUCT,
            "stock-changed": (NudgeTopic.INVENTORY, "inventory_item_id"),
        },
    ),
}


def channel_of(connection: object) -> Channel:
    """The channel whose store ``connection`` connects: one named for the
    channel, or one borrowed for it. Raises ValueError for neither."""
    for channel, borrowed in BORROWED.items():
        if connection == borrowed.connection:
            return channel
    return Channel(connection)


def borrows(connection: object) -> bool:
    """Whether ``connection`` is one Hoard borrows."""
    return any(connection == borrowed.connection for borrowed in BORROWED.values())


def order_page(channel: Channel, shop_domain: str, order_id: str) -> str | None:
    """Where the store's admin shows one of its orders, by the store's id for
    it; None for a channel Hoard knows no such address of."""
    if channel is Channel.SHOPIFY:
        return f"https://{shop_domain}/admin/orders/{order_id.rsplit('/', 1)[-1]}"
    return None


def connector_for(
    channel: Channel, values: Mapping[str, Any], lent: Lent | None = None
) -> Connector:
    """The connector for ``channel``'s store, from its connection's values,
    and the token it is ``lent``, if it borrows one."""
    build = CONNECTORS.get(channel)
    if build is None:
        raise ConnectRefused(ConnectError.CHANNEL_UNSUPPORTED)
    return build(values, lent)


def lent_by(plugin: Plugin, community_ref: str, connection_ref: str) -> Lent:
    """The token Initiative lends the community's connection that
    ``connection_ref`` names."""

    async def issue() -> tuple[str, float]:
        try:
            token = await plugin.api.connection_token(community_ref, connection_ref)
        except InitiativeRefused as refused:
            raise ConnectRefused(ConnectError.STORE_NOT_LENT, str(refused.detail)) from None
        except InitiativeUnavailable as unavailable:
            raise ConnectRefused(ConnectError.STORE_UNREACHABLE, str(unavailable)) from None
        lifetime = LENT_SECONDS if token.expires_at is None else token.expires_at - time.time()
        return token.access_token, lifetime

    return Lent(connection_ref, issue)


async def held(
    plugin: Plugin, community_ref: str, channel: Channel
) -> tuple[Mapping[str, Any], str | None] | None:
    """The values the community's connection to its store on ``channel``
    holds now, and the handle of one Hoard borrows: the borrowed connection
    while it holds values, else the channel's own; None while neither does."""
    config = await plugin.api.installation_config(community_ref)
    connections, refs = config.get("connections"), config.get("connection_refs")
    if not isinstance(connections, dict):
        return None
    borrowed = BORROWED.get(channel)
    if borrowed is not None:
        values = connections.get(borrowed.connection)
        ref = refs.get(borrowed.connection) if isinstance(refs, dict) else None
        if isinstance(values, dict) and values and isinstance(ref, str) and ref:
            return values, ref
    values = connections.get(channel.value)
    return (values, None) if isinstance(values, dict) and values else None


async def connect(plugin: Plugin, community_ref: str, channel: Channel) -> Connector | None:
    """The connector for the community's store on ``channel``, from the values
    its connection holds now (:func:`held`); None while it holds none."""
    found = await held(plugin, community_ref, channel)
    if found is None:
        return None
    values, ref = found
    return connector_for(
        channel, values, None if ref is None else lent_by(plugin, community_ref, ref)
    )
