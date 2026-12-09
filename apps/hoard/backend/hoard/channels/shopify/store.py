"""Hoard's :class:`~hoard.channels.Connector` for a Shopify store.

* **Checking** asks for a fresh token, reads the store's own address and
  name, and refuses an address that is not the store's ``myshopify.com`` one
  or a store whose app lacks a permission in :data:`REQUIRED_SCOPES`.
* **A lent token** (:class:`~hoard.channels.tokens.Lent`) is that of the
  connection another plug-in made to the store, whose app holds the store's
  webhooks: Hoard subscribes to none, and hears the store's changes as that
  plug-in's events (``hoard.store_events``).
* **Webhooks** are subscribed per topic in :data:`TOPICS`, and in
  :data:`RETURN_TOPICS` where the store granted :data:`RETURNS_SCOPE`, aimed
  at the address Hoard is given. A delivery names the order, product or inventory
  item that changed, by its Admin API id. Where the store granted a
  fulfillment order permission, those in :data:`PART_TOPICS` are subscribed
  too, each naming a part of an order still to send, whose order Hoard reads
  (:meth:`ShopifyConnector.order_of`); where it granted
  :data:`DRAFT_ORDERS_SCOPE`, those in :data:`DRAFT_TOPICS`, each naming a
  draft order. An order's delivery
  (:data:`ORDER_BODY_TOPICS`) keeps its body, the order in the store's REST
  shape, which is read as the order when the store no longer returns it to
  Hoard: one created more than :data:`HISTORY_DAYS` days ago.
* **Products** are read and written: title, description, status, product
  type, vendor and tags, options, variants and their prices and SKUs,
  images, and the sales channels showing it, and whether the store counts
  each variant's stock. Every product is read at once through a bulk query,
  for a store's sync.
* **Stock** is set as the ``available`` quantity of an inventory item at a
  location, one setting a call, each with its own idempotency key and the
  quantity Hoard last knew the store held. Every inventory item's cost and
  what is available of it at each location are read through a bulk query,
  for a store's sync. The reconcile reads a location's levels page by page,
  inactive ones among them, each with whether its item is tracked: every
  one, or those whose available changed since a moment.
* **Orders** carry their lines, each with how many it sells now and how
  many were refunded, the total refunded, the customer's number and nothing
  else about them, whether a company bought them (the order's purchasing
  entity, or its webhook body's ``company``), whether it was sold in
  person at the store's point of sale and the location it was rung up at
  (``sourceName`` and ``retailLocation``, or the webhook body's
  ``source_name`` and ``location_id``), whether it looks like a
  delivery of a subscription paid for on another order
  (:func:`_prepaid_delivery`), the fulfillments sent, and,
  where the store granted a fulfillment order permission, the parts still to
  send: a scheduled part carries the fulfillment order's id and the day it is
  due. An order's refunds are read only where a line sells fewer than were
  ordered or the store refunded some of it: each line's refunded count, how
  many of those were sent already (:func:`_refunded_sent`), and what was
  taken back into stock of what was sent (a ``RETURN`` restock), at the
  location it went back into. Where the store granted :data:`RETURNS_SCOPE`,
  the returns of an order that sent something are read too: what was put back
  into stock of each line at each location, and what was not, by the
  returns' dispositions; a refund made through a return then counts no
  restock of its own. Fulfillments are read all at once, those past the first few
  one by one; fulfillment orders and returns page by page.
* **Draft orders**, where the store granted :data:`DRAFT_ORDERS_SCOPE`:
  those changed since a moment, or those still open, page by page, or one by
  its id, each with the moment it reserves its items' stock until, the
  order completing it made, and, where it reserves, its lines. An order the
  store made from a draft says so (``sourceName``).
* **The history import** reads the window the store keeps through a bulk
  query: each order with its lines, not its fulfillments.
* **Fields** are the store's metafields. Their definitions are read for
  products and variants, with how many hold a value, and the entries a field
  picks from: a text field's choices, or the display names of the metaobject
  entries a reference field points at, as category metafields do, which
  needs :data:`DEFINITIONS_SCOPE` when the field names its definition. Their
  values are read for a few products at a time, by key, or for every product
  through a bulk query, and written with ``metafieldsSet``, a value taken off
  with ``metafieldsDelete``.
* **Pushing a fulfillment** stays off (:data:`PUSH_FULFILLMENTS`) until the
  permission it needs can be held by a store's own app.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx2

from hoard.channels import (
    NEVER_SET,
    Capabilities,
    Connected,
    ConnectError,
    ConnectRefused,
    FieldOwner,
    FieldValue,
    FieldValues,
    Nudge,
    NudgeTopic,
    PushResult,
    StockSet,
    StoreDraft,
    StoreField,
    StoreFulfillment,
    StoreImage,
    StoreLevel,
    StoreLine,
    StoreOrder,
    StoreProduct,
    StoreStock,
    StoreVariant,
)
from hoard.channels.shopify import queries
from hoard.channels.shopify.client import Pacer, ShopifyClient, user_errors
from hoard.channels.tokens import TOKENS, Lent, Tokens

logger = logging.getLogger(__name__)

#: The permissions a store's app is granted for Hoard to connect.
REQUIRED_SCOPES = (
    "read_customers",
    "read_locations",
    "read_metaobject_definitions",
    "read_metaobjects",
    "read_orders",
    "write_files",
    "write_inventory",
    "write_products",
    "write_publications",
)

#: Either lets Hoard read an order's fulfillment orders. Both need Shopify's
#: approval, so neither is required.
FULFILLMENT_ORDER_SCOPES = (
    "read_merchant_managed_fulfillment_orders",
    "write_merchant_managed_fulfillment_orders",
)

#: What pushing a fulfillment needs.
FULFILL_SCOPE = "write_merchant_managed_fulfillment_orders"

#: What reading an order's returns needs: without it, only refunds say what
#: went back into stock.
RETURNS_SCOPE = "read_returns"

#: What reading the store's draft orders needs: without it, Hoard doesn't see
#: the stock a draft reserves, and treats it as available.
DRAFT_ORDERS_SCOPE = "read_draft_orders"

#: What reading a reference field's entries by its definition needs. An app
#: without it is told the definition doesn't exist, not refused.
DEFINITIONS_SCOPE = "read_metaobject_definitions"

#: Whether shipments are pushed to the store as fulfillments. Off until a
#: store's own app can hold :data:`FULFILL_SCOPE`; merchants mark orders
#: fulfilled in the store meanwhile.
PUSH_FULFILLMENTS = False

#: The webhook topics Hoard subscribes to.
TOPICS = (
    "ORDERS_CREATE",
    "ORDERS_UPDATED",
    "ORDERS_CANCELLED",
    "REFUNDS_CREATE",
    "PRODUCTS_CREATE",
    "PRODUCTS_UPDATE",
    "PRODUCTS_DELETE",
    "INVENTORY_LEVELS_UPDATE",
)

#: Those Hoard subscribes to where the store granted :data:`RETURNS_SCOPE`: a
#: return processed, and one closed once what became of each unit is decided.
#: Shopify doesn't say either moves the order's ``updatedAt``, which the
#: reconcile reads orders by. Each delivery names the return's order.
RETURN_TOPICS = ("RETURNS_PROCESS", "RETURNS_CLOSE")

#: Those Hoard subscribes to where the store granted a permission in
#: :data:`FULFILLMENT_ORDER_SCOPES`: a part of an order still to send moved to
#: another location, routed when the order was placed, or given another day.
#: Shopify doesn't say that any of these moves the order's ``updatedAt``.
#: Each names the part.
PART_TOPICS = (
    "FULFILLMENT_ORDERS_MOVED",
    "FULFILLMENT_ORDERS_ORDER_ROUTING_COMPLETE",
    "FULFILLMENT_ORDERS_RESCHEDULED",
)

#: Those Hoard subscribes to where the store granted :data:`DRAFT_ORDERS_SCOPE`.
DRAFT_TOPICS = ("DRAFT_ORDERS_CREATE", "DRAFT_ORDERS_UPDATE", "DRAFT_ORDERS_DELETE")

#: Where a part's delivery names it: one moved is named as it was.
_PART_KEYS = ("fulfillment_order", "original_fulfillment_order")

#: What the store calls an order made from a draft order.
DRAFT_SOURCE = "shopify_draft_order"
#: What the store calls an order rung up at its point of sale.
POS_SOURCE = "pos"

#: The webhook topics whose body is the order whole.
ORDER_BODY_TOPICS = frozenset({"orders/create", "orders/updated", "orders/cancelled"})

#: How many days back the store lets Hoard read orders.
HISTORY_DAYS = 60

CAPABILITIES = Capabilities(
    multi_location=True,
    compare_and_set=True,
    idempotency=True,
    # One setting a call: each carries its own idempotency key.
    batch_size=1,
    history_days=HISTORY_DAYS,
    bundles=True,
    scheduled_fulfillments=True,
)

#: The most items one input list carries.
INPUT_LIMIT = 250

#: The most field values one write carries.
FIELDS_AT_ONCE = 25

#: How many of a product's variants a read of its fields' values takes.
FIELD_VARIANTS = 100

#: The store's name for each owner of a field.
_FIELD_OWNERS = {FieldOwner.PRODUCT: "PRODUCT", FieldOwner.VARIANT: "PRODUCTVARIANT"}

#: How long the history import waits between asking after its bulk query,
#: doubling from the first to the most.
BULK_POLL_SECONDS = (1.0, 30.0)

#: The fulfillment order statuses whose lines are still to send.
_OPEN_FULFILLMENT_ORDERS = frozenset({"OPEN", "SCHEDULED", "IN_PROGRESS", "ON_HOLD"})
#: Those a fulfillment can be made from now.
_FULFILLABLE = frozenset({"OPEN", "IN_PROGRESS"})

_WEBHOOK_RECORDS = {
    "orders": ("Order", "id", NudgeTopic.ORDER),
    "refunds": ("Order", "order_id", NudgeTopic.ORDER),
    "returns": ("Order", "order_id", NudgeTopic.ORDER),
    "products": ("Product", "id", NudgeTopic.PRODUCT),
    "inventory_levels": ("InventoryItem", "inventory_item_id", NudgeTopic.INVENTORY),
    "fulfillment_orders": ("FulfillmentOrder", "id", NudgeTopic.ORDER_PART),
    "draft_orders": ("DraftOrder", "id", NudgeTopic.DRAFT),
}


class ShopifyConnector:
    """A Shopify store, through the app its owner made for it, or through
    the token of another plug-in's connection to it (``lent``)."""

    capabilities = CAPABILITIES

    def __init__(
        self,
        values: Mapping[str, Any],
        *,
        lent: Lent | None = None,
        http: httpx2.AsyncClient | None = None,
        pacer: Pacer | None = None,
        tokens: Tokens = TOKENS,
        push_fulfillments: bool = PUSH_FULFILLMENTS,
    ) -> None:
        self.values = dict(values)
        self.lent = lent
        self.push_fulfillments = push_fulfillments
        self._http = http
        self._pacer = pacer
        self._tokens = tokens
        self._client: ShopifyClient | None = None

    @property
    def client(self) -> ShopifyClient:
        """The store's API, from the connection's values: the address the
        store answered once checked, else the one typed, or the one the lent
        connection holds (``domain``)."""
        if self._client is None:
            values = self.values
            self._client = ShopifyClient(
                str(values.get("shop_domain") or values.get("shop") or values.get("domain") or ""),
                str(values.get("client_id") or ""),
                str(values.get("client_secret") or ""),
                http=self._http,
                pacer=self._pacer,
                tokens=self._tokens,
                lent=self.lent,
            )
        return self._client

    def required_scopes(self) -> tuple[str, ...]:
        return (*REQUIRED_SCOPES, FULFILL_SCOPE) if self.push_fulfillments else REQUIRED_SCOPES

    async def check(self) -> Connected:
        client = self.client
        granted = await client.granted(fresh=True)
        shop = (await client.query(queries.SHOP)).get("shop") or {}
        domain = str(shop.get("myshopifyDomain") or "").lower()
        if domain != client.shop:
            raise ConnectRefused(ConnectError.STORE_ADDRESS_INVALID)
        missing = [scope for scope in self.required_scopes() if not _covers(granted, scope)]
        if missing:
            raise ConnectRefused(ConnectError.STORE_SCOPES_MISSING, ", ".join(missing))
        name = shop.get("name")
        return Connected(
            domain, name if isinstance(name, str) else None, client.client_secret or None
        )

    async def _subscriptions(self, address: str) -> list[dict[str, Any]]:
        return await self._pages(queries.WEBHOOKS, {"uri": address}, ("webhookSubscriptions",))

    async def subscribe(self, address: str) -> None:
        if self.lent is not None:
            return
        held = {subscription.get("topic") for subscription in await self._subscriptions(address)}
        returns = _covers(await self.client.granted(), RETURNS_SCOPE)
        granted = await self._granted_topics()
        for topic in (*TOPICS, *(RETURN_TOPICS if returns else ()), *granted):
            if topic in held:
                continue
            data = await self.client.query(
                queries.WEBHOOK_CREATE, {"topic": topic, "input": {"uri": address}}
            )
            try:
                user_errors(data.get("webhookSubscriptionCreate"))
            except ConnectRefused as refused:
                raise ConnectRefused(
                    ConnectError.STORE_SUBSCRIPTION_REFUSED, f"{topic}: {refused.detail}"
                ) from None

    async def _granted_topics(self) -> list[str]:
        """Those of :data:`PART_TOPICS` and :data:`DRAFT_TOPICS` whose
        permission the store granted."""
        granted = await self.client.granted()
        found: list[str] = []
        if any(_covers(granted, scope) for scope in FULFILLMENT_ORDER_SCOPES):
            found += PART_TOPICS
        if _covers(granted, DRAFT_ORDERS_SCOPE):
            found += DRAFT_TOPICS
        return found

    async def unsubscribe(self, address: str) -> None:
        if self.lent is not None:
            return
        for subscription in await self._subscriptions(address):
            data = await self.client.query(queries.WEBHOOK_DELETE, {"id": subscription["id"]})
            user_errors(data.get("webhookSubscriptionDelete"))

    # Products.

    async def products(self, since: datetime | None = None) -> AsyncIterator[StoreProduct]:
        search = None if since is None else f"updated_at:>='{_moment(since)}'"
        after: str | None = None
        while True:
            data = await self.client.query(queries.PRODUCTS, {"query": search, "after": after})
            page = data.get("products") or {}
            for node in page.get("nodes") or []:
                yield await self._product(node)
            after = _next(page)
            if after is None:
                return

    async def product(self, product_id: str) -> StoreProduct | None:
        node = (await self.client.query(queries.PRODUCT, {"id": product_id})).get("product")
        return None if node is None else await self._product(node)

    async def _product(self, node: dict[str, Any]) -> StoreProduct:
        variants = await self._rest(
            node.get("variants"), queries.VARIANTS_PAGE, {"id": node["id"]}, ("product", "variants")
        )
        return _store_product(node, variants)

    async def save_product(self, product: StoreProduct) -> StoreProduct:
        if product.id is None:
            raise ValueError("a product not yet in the store is made with create_product")
        current = await self.product(product.id)
        if current is None:
            raise ConnectRefused(ConnectError.STORE_UNREACHABLE, "the product is gone")
        data = await self.client.query(
            queries.PRODUCT_UPDATE,
            {"product": {"id": product.id, **_product_input(product)}, "media": _media(product)},
        )
        user_errors(data.get("productUpdate"))
        await self._save_images(product.id, current.images, product.images)
        await self._save_variants(product.id, current, product)
        await self._publish(product.id, current.published_on, product.published_on)
        saved = await self.product(product.id)
        if saved is None:
            raise ConnectRefused(ConnectError.STORE_UNREACHABLE, "the product is gone")
        return saved

    async def create_product(self, product: StoreProduct) -> StoreProduct:
        made: dict[str, Any] = {**_product_input(product)}
        if product.options and product.variants:
            made["productOptions"] = [
                {"name": name, "values": [{"name": value} for value in values]}
                for name, values in _option_values(product).items()
            ]
        data = await self.client.query(
            queries.PRODUCT_CREATE, {"product": made, "media": _media(product)}
        )
        payload = data.get("productCreate") or {}
        user_errors(payload)
        node = payload.get("product") or {}
        product_id = str(node["id"])
        standalone = [variant["id"] for variant in (node.get("variants") or {}).get("nodes") or []]
        if product.options and product.variants:
            for chunk in _chunks(
                [_variant_input(product, variant) for variant in product.variants]
            ):
                data = await self.client.query(
                    queries.VARIANTS_CREATE,
                    {
                        "productId": product_id,
                        "variants": chunk,
                        "strategy": "REMOVE_STANDALONE_VARIANT",
                    },
                )
                user_errors(data.get("productVariantsBulkCreate"))
        elif product.variants and standalone:
            only = _variant_input(product, product.variants[0])
            data = await self.client.query(
                queries.VARIANTS_UPDATE,
                {"productId": product_id, "variants": [{**only, "id": standalone[0]}]},
            )
            user_errors(data.get("productVariantsBulkUpdate"))
        await self._publish(product_id, (), product.published_on)
        created = await self.product(product_id)
        if created is None:
            raise ConnectRefused(ConnectError.STORE_UNREACHABLE, "the product is gone")
        return created

    async def _save_images(
        self, product_id: str, before: Sequence[StoreImage], after: Sequence[StoreImage]
    ) -> None:
        kept = {image.id: image for image in after if image.id is not None}
        changes: list[dict[str, Any]] = []
        for image in before:
            if image.id not in kept:
                changes.append({"id": image.id, "referencesToRemove": [product_id]})
            elif kept[image.id].alt != image.alt:
                changes.append({"id": image.id, "alt": kept[image.id].alt or ""})
        for chunk in _chunks(changes):
            data = await self.client.query(queries.FILES_UPDATE, {"files": chunk})
            user_errors(data.get("fileUpdate"))

    async def _save_variants(
        self, product_id: str, current: StoreProduct, product: StoreProduct
    ) -> None:
        before = {variant.id: variant for variant in current.variants if variant.id is not None}
        updates, creates = [], []
        for variant in product.variants:
            if variant.id is None:
                creates.append(_variant_input(product, variant))
            elif variant != before.get(variant.id):
                updates.append({**_variant_input(product, variant), "id": variant.id})
        kept = {variant.id for variant in product.variants}
        removed = [variant_id for variant_id in before if variant_id not in kept]
        for chunk in _chunks(updates):
            data = await self.client.query(
                queries.VARIANTS_UPDATE, {"productId": product_id, "variants": chunk}
            )
            user_errors(data.get("productVariantsBulkUpdate"))
        for chunk in _chunks(creates):
            data = await self.client.query(
                queries.VARIANTS_CREATE, {"productId": product_id, "variants": chunk}
            )
            user_errors(data.get("productVariantsBulkCreate"))
        for chunk in _chunks(removed):
            data = await self.client.query(
                queries.VARIANTS_DELETE, {"productId": product_id, "variantsIds": chunk}
            )
            user_errors(data.get("productVariantsBulkDelete"))

    async def _publish(self, product_id: str, before: Iterable[str], after: Iterable[str]) -> None:
        was, wanted = set(before), set(after)
        for document, name, publications in (
            (queries.PUBLISH, "publishablePublish", sorted(wanted - was)),
            (queries.UNPUBLISH, "publishableUnpublish", sorted(was - wanted)),
        ):
            for chunk in _chunks([{"publicationId": publication} for publication in publications]):
                data = await self.client.query(document, {"id": product_id, "input": chunk})
                user_errors(data.get(name))

    # Locations and stock.

    async def locations(self) -> dict[str, str]:
        nodes = await self._pages(queries.LOCATIONS, {}, ("locations",))
        return {str(node["id"]): str(node.get("name") or "") for node in nodes}

    async def stock_levels(self) -> list[StoreStock]:
        items, levels = await self._nested(queries.bulk_stock())
        found = []
        for item_id, node in items.items():
            available: dict[str, int] = {}
            for level in levels.get(item_id, []):
                location = _id(level.get("location"))
                for quantity in level.get("quantities") or []:
                    if location is not None and quantity.get("name") == "available":
                        available[location] = _count(quantity.get("quantity"))
            cost = node.get("unitCost")
            found.append(
                StoreStock(
                    inventory_item_id=item_id,
                    unit_cost=_decimal(cost.get("amount")) if isinstance(cost, dict) else None,
                    available=available,
                )
            )
        return found

    async def levels(
        self, location_ids: Sequence[str], since: datetime | None = None
    ) -> list[StoreLevel]:
        search = None if since is None else f"updated_at:>='{_moment(since)}'"
        found = []
        for location_id in location_ids:
            nodes = await self._pages(
                queries.LEVELS,
                {"location": location_id, "query": search},
                ("location", "inventoryLevels"),
            )
            for node in nodes:
                item_id = _id(node.get("item"))
                available = next(
                    (
                        quantity.get("quantity")
                        for quantity in node.get("quantities") or []
                        if quantity.get("name") == "available"
                    ),
                    None,
                )
                if item_id is None or not isinstance(available, int):
                    continue
                found.append(
                    StoreLevel(
                        inventory_item_id=item_id,
                        location_id=location_id,
                        available=available,
                        active=node.get("isActive") is not False,
                        tracked=(node.get("item") or {}).get("tracked") is not False,
                        updated_at=_datetime(node.get("updatedAt")),
                    )
                )
        return found

    async def push_available(self, sets: Sequence[StockSet]) -> list[PushResult]:
        return [await self._push(stock_set) for stock_set in sets]

    async def _push(self, stock_set: StockSet) -> PushResult:
        key = stock_set.idempotency_key
        if stock_set.inventory_item_id is None or stock_set.location_id is None:
            return PushResult(
                key, False, error="a Shopify listing needs its inventory item and location"
            )
        data = await self.client.query(
            queries.SET_AVAILABLE,
            {
                "idempotencyKey": key,
                "input": {
                    "name": "available",
                    "reason": "correction",
                    "referenceDocumentUri": f"hoard://stock-push/{key}",
                    "quantities": [
                        {
                            "inventoryItemId": stock_set.inventory_item_id,
                            "locationId": stock_set.location_id,
                            "quantity": stock_set.quantity,
                            # Sent as null to skip the check, which the store requires be said.
                            "changeFromQuantity": stock_set.compare_quantity,
                        }
                    ],
                },
            },
        )
        errors = (data.get("inventorySetQuantities") or {}).get("userErrors") or []
        if not errors:
            return PushResult(key, True)
        if any(error.get("code") == "CHANGE_FROM_QUANTITY_STALE" for error in errors):
            held = await self._available(stock_set.inventory_item_id, stock_set.location_id)
            return PushResult(key, False, store_quantity=held)
        never = next((error for error in errors if error.get("code") in NEVER_SET), None)
        if never is not None:
            # A code Hoard has words for, with what the store said of it.
            return PushResult(
                key, False, error=f"{never['code']}: {never.get('message')}", final=True
            )
        return PushResult(
            key, False, error="; ".join(str(error.get("message")) for error in errors)
        )

    async def _available(self, item_id: str, location_id: str) -> int | None:
        data = await self.client.query(
            queries.AVAILABLE, {"item": item_id, "location": location_id}
        )
        level = (data.get("inventoryItem") or {}).get("inventoryLevel") or {}
        for quantity in level.get("quantities") or []:
            if quantity.get("name") == "available" and isinstance(quantity.get("quantity"), int):
                return quantity["quantity"]
        return None

    # Orders.

    async def orders(self, since: datetime | None = None) -> AsyncIterator[StoreOrder]:
        search = None if since is None else f"updated_at:>='{_moment(since)}'"
        after: str | None = None
        while True:
            data = await self.client.query(queries.ORDER_IDS, {"query": search, "after": after})
            page = data.get("orders") or {}
            for node in page.get("nodes") or []:
                order = await self.order(str(node["id"]))
                if order is not None:
                    yield order
            after = _next(page)
            if after is None:
                return

    async def order(self, order_id: str) -> StoreOrder | None:
        node = (await self.client.query(queries.ORDER, {"id": order_id})).get("order")
        if node is None:
            return None
        lines = await self._rest(
            node.get("lineItems"), queries.LINES_PAGE, {"id": order_id}, ("order", "lineItems")
        )
        parts_read_at = datetime.now(UTC)
        fulfillments = [*await self._fulfillments(order_id), *await self._due(order_id)]
        # Only what was sent can come back.
        sent = any(fulfillment.shipped_at is not None for fulfillment in fulfillments)
        return _store_order(
            node,
            lines,
            fulfillments,
            await self._refunds(node, lines),
            schedule_read=True,
            parts_read_at=parts_read_at,
            returns=await self._returns(order_id) if sent else (),
        )

    async def _refunds(
        self, node: Mapping[str, Any], lines: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Every line of the order's refunds, each naming its refund
        (``refund``): read only where a line sells fewer than were ordered,
        or the store has refunded some of it."""
        if _money(node.get("totalRefundedSet")) <= 0 and not any(
            _count(line.get("currentQuantity")) < _count(line.get("quantity")) for line in lines
        ):
            return []
        order_id = str(node["id"])
        data = await self.client.query(queries.REFUNDS, {"id": order_id})
        items: list[dict[str, Any]] = []
        for refund in (data.get("order") or {}).get("refunds") or []:
            items += [
                {**item, "refund": str(refund["id"])}
                for item in await self._rest(
                    refund.get("refundLineItems"),
                    queries.REFUND_LINES_PAGE,
                    {"id": refund["id"]},
                    ("refund", "refundLineItems"),
                )
            ]
        return items

    async def _returns(self, order_id: str) -> list[dict[str, Any]]:
        """The order's returns, where the store granted :data:`RETURNS_SCOPE`:
        each with the ids of the refunds made through it (``refunds``), and
        each line of its reverse fulfillment orders, with what became of the
        units sent back (``lines``); none without the permission."""
        if not _covers(await self.client.granted(), RETURNS_SCOPE):
            return []
        found = []
        for node in await self._pages(queries.RETURNS, {"id": order_id}, ("order", "returns")):
            refunds = await self._rest(
                node.get("refunds"),
                queries.RETURN_REFUNDS_PAGE,
                {"id": node["id"]},
                ("return", "refunds"),
            )
            lines: list[dict[str, Any]] = []
            for reverse in await self._rest(
                node.get("reverseFulfillmentOrders"),
                queries.REVERSE_FULFILLMENT_ORDERS_PAGE,
                {"id": node["id"]},
                ("return", "reverseFulfillmentOrders"),
            ):
                lines += await self._rest(
                    reverse.get("lineItems"),
                    queries.REVERSE_FULFILLMENT_ORDER_LINES_PAGE,
                    {"id": reverse["id"]},
                    ("reverseFulfillmentOrder", "lineItems"),
                )
            found.append({"refunds": [str(refund["id"]) for refund in refunds], "lines": lines})
        return found

    async def _fulfillments(self, order_id: str) -> list[StoreFulfillment]:
        data = await self.client.query(queries.FULFILLMENTS, {"id": order_id})
        nodes = list((data.get("order") or {}).get("fulfillments") or [])
        if len(nodes) >= queries.FULFILLMENTS_AT_ONCE:
            read = {node.get("id") for node in nodes}
            listed = await self.client.query(queries.FULFILLMENT_IDS, {"id": order_id})
            for listed_node in (listed.get("order") or {}).get("fulfillments") or []:
                if listed_node.get("id") not in read:
                    found = await self.client.query(queries.FULFILLMENT, {"id": listed_node["id"]})
                    if found.get("fulfillment"):
                        nodes.append(found["fulfillment"])
        made = []
        for node in nodes:
            if node.get("status") not in ("SUCCESS", "CANCELLED"):
                continue
            items = await self._rest(
                node.get("fulfillmentLineItems"),
                queries.FULFILLMENT_LINES_PAGE,
                {"id": node["id"]},
                ("fulfillment", "fulfillmentLineItems"),
            )
            tracking = next(iter(node.get("trackingInfo") or []), None) or {}
            made.append(
                StoreFulfillment(
                    id=str(node["id"]),
                    location_id=_id(node.get("location")),
                    lines=_quantities(items, "quantity"),
                    shipped_at=_datetime(node.get("createdAt")),
                    cancelled=node.get("status") == "CANCELLED",
                    tracking_number=tracking.get("number"),
                    tracking_company=tracking.get("company"),
                    tracking_url=tracking.get("url"),
                )
            )
        return made

    async def _fulfillment_orders(self, order_id: str) -> list[dict[str, Any]]:
        """The order's fulfillment orders, each with all its lines, where the
        store granted a permission that reads them; none otherwise."""
        granted = await self.client.granted()
        if not any(_covers(granted, scope) for scope in FULFILLMENT_ORDER_SCOPES):
            return []
        nodes = await self._pages(
            queries.FULFILLMENT_ORDERS, {"id": order_id}, ("order", "fulfillmentOrders")
        )
        found = []
        for node in nodes:
            lines = await self._rest(
                node.get("lineItems"),
                queries.FULFILLMENT_ORDER_LINES_PAGE,
                {"id": node["id"]},
                ("fulfillmentOrder", "lineItems"),
            )
            found.append({**node, "lineItems": lines})
        return found

    async def _due(self, order_id: str) -> list[StoreFulfillment]:
        """The parts of the order still to send, by fulfillment order."""
        due = []
        for node in await self._fulfillment_orders(order_id):
            if node.get("status") not in _OPEN_FULFILLMENT_ORDERS:
                continue
            lines = {
                line_id: quantity
                for line_id, quantity in _quantities(node["lineItems"], "remainingQuantity").items()
                if quantity > 0
            }
            if not lines:
                continue
            # Only a scheduled one waits for its day: one opened early is due now.
            scheduled = node.get("status") == "SCHEDULED"
            fulfill_at = _datetime(node.get("fulfillAt")) if scheduled else None
            due.append(
                StoreFulfillment(
                    id=str(node["id"]),
                    location_id=_id((node.get("assignedLocation") or {}).get("location")),
                    lines=lines,
                    due_on=None if fulfill_at is None else fulfill_at.date(),
                )
            )
        return due

    async def push_fulfillment(self, order_id: str, fulfillment: StoreFulfillment) -> str:
        if not self.push_fulfillments:
            raise ConnectRefused(ConnectError.STORE_SCOPES_MISSING, FULFILL_SCOPE)
        by_order = _allocate(await self._fulfillment_orders(order_id), fulfillment)
        tracking = {
            name: value
            for name, value in (
                ("number", fulfillment.tracking_number),
                ("company", fulfillment.tracking_company),
                ("url", fulfillment.tracking_url),
            )
            if value
        }
        data = await self.client.query(
            queries.FULFILLMENT_CREATE,
            {
                "fulfillment": {
                    "lineItemsByFulfillmentOrder": [
                        {
                            "fulfillmentOrderId": fulfillment_order_id,
                            "fulfillmentOrderLineItems": [
                                {"id": line_id, "quantity": quantity}
                                for line_id, quantity in lines.items()
                            ],
                        }
                        for fulfillment_order_id, lines in by_order.items()
                    ],
                    "notifyCustomer": False,
                    **({"trackingInfo": tracking} if tracking else {}),
                }
            },
        )
        payload = data.get("fulfillmentCreate") or {}
        user_errors(payload)
        return str((payload.get("fulfillment") or {})["id"])

    async def order_of(self, part_id: str) -> str | None:
        data = await self.client.query(queries.FULFILLMENT_ORDER_ORDER, {"id": part_id})
        return _id((data.get("fulfillmentOrder") or {}).get("order"))

    # Draft orders.

    async def draft_orders(self, since: datetime | None = None) -> AsyncIterator[StoreDraft]:
        if not _covers(await self.client.granted(), DRAFT_ORDERS_SCOPE):
            return
        search = (
            "status:open OR status:invoice_sent"
            if since is None
            else f"updated_at:>='{_moment(since)}'"
        )
        after: str | None = None
        while True:
            data = await self.client.query(queries.DRAFTS, {"query": search, "after": after})
            page = data.get("draftOrders") or {}
            for node in page.get("nodes") or []:
                yield await self._draft(node)
            after = _next(page)
            if after is None:
                return

    async def draft_order(self, draft_id: str) -> StoreDraft | None:
        if not _covers(await self.client.granted(), DRAFT_ORDERS_SCOPE):
            return None
        node = (await self.client.query(queries.DRAFT, {"id": draft_id})).get("draftOrder")
        return None if node is None else await self._draft(node)

    async def _draft(self, node: Mapping[str, Any]) -> StoreDraft:
        """A draft order, its lines read on past the first page only where
        it reserves stock."""
        lines = (
            await self._rest(
                node.get("lineItems"),
                queries.DRAFT_LINES_PAGE,
                {"id": node["id"]},
                ("draftOrder", "lineItems"),
            )
            if node.get("reserveInventoryUntil")
            else []
        )
        return _store_draft(node, lines)

    async def completed_drafts(self, draft_ids: Sequence[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        for chunk in _chunks(list(draft_ids)):
            data = await self.client.query(queries.DRAFTS_MADE, {"ids": list(chunk)})
            for node in data.get("nodes") or []:
                order_id = _id(node.get("order")) if isinstance(node, dict) else None
                if order_id is not None and node.get("status") == "COMPLETED":
                    found[str(node["id"])] = order_id
        return found

    # Webhooks and the history import.

    def parse_webhook(self, headers: Mapping[str, str], body: str) -> Nudge | None:
        topic = headers.get("x-shopify-topic", "")
        record = _WEBHOOK_RECORDS.get(topic.split("/", 1)[0])
        if record is None:
            return None
        kind, field, nudge_topic = record
        try:
            payload = json.loads(body)
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        if nudge_topic is NudgeTopic.ORDER_PART:
            payload = next(
                (payload[key] for key in _PART_KEYS if isinstance(payload.get(key), dict)), {}
            )
        external_id = (
            _gid(kind, payload.get("admin_graphql_api_id")) if field == "id" else None
        ) or _gid(kind, payload.get(field))
        # Some of a return's deliveries nest its order rather than number it.
        nested = payload.get("order")
        if external_id is None and kind == "Order" and isinstance(nested, dict):
            external_id = _gid(kind, nested.get("admin_graphql_api_id")) or _gid(
                kind, nested.get("id")
            )
        if external_id is None:
            return None
        return Nudge(nudge_topic, external_id, payload if topic in ORDER_BODY_TOPICS else None)

    def webhook_order(self, body: Mapping[str, Any]) -> StoreOrder | None:
        return _webhook_order(body)

    async def import_history(self) -> AsyncIterator[StoreOrder]:
        start = datetime.now(UTC) - timedelta(days=HISTORY_DAYS)
        search = f"created_at:>='{_moment(start)}'"
        orders, lines = await self._nested(queries.bulk_orders(search))
        for order_id, node in orders.items():
            rows = lines.get(order_id, [])
            # The bulk query reads no fulfillments.
            yield _store_order(node, rows, None, await self._refunds(node, rows))

    async def import_products(self) -> AsyncIterator[StoreProduct]:
        products, children = await self._nested(queries.bulk_products())
        for product_id, node in products.items():
            variants, media, publications = [], [], []
            for row in children.get(product_id, []):
                kind = row.get("__typename")
                if kind == "ProductVariant":
                    variants.append(row)
                elif kind == "ResourcePublicationV2":
                    publications.append(row)
                else:
                    media.append(row)
            yield _store_product(
                {
                    **node,
                    "media": {"nodes": media},
                    "resourcePublicationsV2": {"nodes": publications},
                },
                variants,
            )

    # Fields.

    async def fields(self) -> list[StoreField]:
        found: list[StoreField] = []
        for owner, owner_type in _FIELD_OWNERS.items():
            nodes = await self._pages(
                queries.FIELD_DEFINITIONS, {"ownerType": owner_type}, ("metafieldDefinitions",)
            )
            for node in nodes:
                validations = {
                    str(validation.get("name")): validation.get("value")
                    for validation in node.get("validations") or []
                    if isinstance(validation, dict)
                }
                found.append(
                    StoreField(
                        owner=owner,
                        namespace=str(node.get("namespace") or ""),
                        key=str(node.get("key") or ""),
                        name=str(node.get("name") or node.get("key") or ""),
                        type=str((node.get("type") or {}).get("name") or ""),
                        choices=await self._choices(validations),
                        count=_count(node.get("metafieldsCount")),
                    )
                )
        return found

    async def _choices(self, validations: Mapping[str, Any]) -> dict[str, str]:
        """The entries a field picks from, each one's name by the value the
        store keeps for it; none for a field that picks from no list."""
        listed = validations.get("choices")
        if isinstance(listed, str):
            try:
                values = json.loads(listed)
            except ValueError:
                return {}
            if not isinstance(values, list):
                return {}
            return {value: value for value in values if isinstance(value, str)}
        definition = validations.get("metaobject_definition_id")
        by_type = validations.get("metaobject_definition_type")
        if isinstance(definition, str) and definition:
            await self._require(DEFINITIONS_SCOPE)
            nodes = await self._pages(
                queries.FIELD_ENTRIES, {"id": definition}, ("metaobjectDefinition", "metaobjects")
            )
        elif isinstance(by_type, str) and by_type:
            nodes = await self._pages(
                queries.FIELD_ENTRIES_BY_TYPE, {"type": by_type}, ("metaobjects",)
            )
        else:
            return {}
        return {
            str(node["id"]): str(node.get("displayName") or node["id"])
            for node in nodes
            if node.get("id")
        }

    async def _require(self, scope: str) -> None:
        """Refuse unless the store granted ``scope``, asking for a fresh token
        first in case it was granted since the last one."""
        for fresh in (False, True):
            if _covers(await self.client.granted(fresh=fresh), scope):
                return
        raise ConnectRefused(ConnectError.STORE_SCOPES_MISSING, scope)

    async def field_values(
        self, handles: Mapping[FieldOwner, Sequence[str]], product_ids: Sequence[str] | None
    ) -> FieldValues:
        product_keys = set(handles.get(FieldOwner.PRODUCT, ()))
        variant_keys = set(handles.get(FieldOwner.VARIANT, ()))
        if product_ids is None:
            return await self._bulk_field_values(product_keys, variant_keys)
        keys = sorted(product_keys | variant_keys)
        found: FieldValues = {}
        for product_id in product_ids:
            data = await self.client.query(
                queries.FIELD_VALUES,
                {
                    "id": product_id,
                    "keys": keys,
                    "count": max(len(keys), 1),
                    "variants": FIELD_VARIANTS if variant_keys else 1,
                },
            )
            node = data.get("product")
            if not isinstance(node, dict):
                continue
            found[str(node["id"])] = _field_values(
                (node.get("metafields") or {}).get("nodes"), product_keys
            )
            if variant_keys:
                for variant in (node.get("variants") or {}).get("nodes") or []:
                    found[str(variant["id"])] = _field_values(
                        (variant.get("metafields") or {}).get("nodes"), variant_keys
                    )
        return found

    async def _bulk_field_values(
        self, product_keys: set[str], variant_keys: set[str]
    ) -> FieldValues:
        """Every product's values, and its variants', of the fields named,
        through one bulk query. A row comes after the row it is nested in."""
        found: FieldValues = {}
        kept: dict[str, set[str]] = {}
        async for row in self._bulk(queries.bulk_field_values(bool(variant_keys))):
            parent = row.pop("__parentId", None)
            if parent is None:
                found[str(row["id"])], kept[str(row["id"])] = {}, product_keys
            elif row.get("__typename") == "ProductVariant":
                found[str(row["id"])], kept[str(row["id"])] = {}, variant_keys
            elif str(parent) in found:
                found[str(parent)].update(_field_values([row], kept[str(parent)]))
        return found

    async def set_field_values(self, values: Sequence[FieldValue]) -> list[FieldValue]:
        answered: dict[tuple[str, str], FieldValue] = {}
        kept = [value for value in values if value.value is not None]
        for chunk in _chunks(kept, FIELDS_AT_ONCE):
            data = await self.client.query(
                queries.FIELDS_SET,
                {
                    "metafields": [
                        {
                            "ownerId": value.owner_id,
                            **_handle(value.handle),
                            "type": value.type,
                            "value": value.value,
                        }
                        for value in chunk
                    ]
                },
            )
            payload = data.get("metafieldsSet") or {}
            user_errors(payload)
            for node in payload.get("metafields") or []:
                owner = _id(node.get("owner"))
                handle = f"{node.get('namespace')}.{node.get('key')}"
                if owner is not None and isinstance(node.get("value"), str):
                    answered[(owner, handle)] = FieldValue(
                        owner, handle, str(node.get("type") or ""), node["value"]
                    )
        gone = [value for value in values if value.value is None]
        for chunk in _chunks(gone, FIELDS_AT_ONCE):
            data = await self.client.query(
                queries.FIELDS_DELETE,
                {
                    "metafields": [
                        {"ownerId": value.owner_id, **_handle(value.handle)} for value in chunk
                    ]
                },
            )
            user_errors(data.get("metafieldsDelete"))
        return [answered.get((value.owner_id, value.handle), value) for value in values]

    async def _bulk(self, query: str) -> AsyncIterator[dict[str, Any]]:
        """Each row a bulk query found."""
        try:
            data = await self.client.query(queries.BULK_RUN, {"query": query})
        except ConnectRefused as refused:
            # Starting one is refused as access, not a permission, when the
            # app hasn't had bulk queries turned on.
            if refused.code is not ConnectError.STORE_SCOPES_MISSING:
                raise
            raise ConnectRefused(ConnectError.STORE_BULK_QUERIES_OFF, refused.detail) from refused
        payload = data.get("bulkOperationRunQuery") or {}
        user_errors(payload)
        operation_id = str((payload.get("bulkOperation") or {})["id"])
        url = await self._finished(operation_id)
        if url is None:
            return
        async for line in self.client.lines(url):
            yield json.loads(line)

    async def _nested(
        self, query: str
    ) -> tuple[dict[str, dict[str, Any]], defaultdict[str, list[dict[str, Any]]]]:
        """A bulk query's records by id, and the rows nested in each, by its id."""
        records: dict[str, dict[str, Any]] = {}
        nested: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        async for row in self._bulk(query):
            parent = row.pop("__parentId", None)
            if parent is None:
                records[str(row["id"])] = row
            else:
                nested[str(parent)].append(row)
        return records, nested

    async def _finished(self, operation_id: str) -> str | None:
        """The address of a bulk query's result once it finished; None when
        it found nothing."""
        wait, longest = BULK_POLL_SECONDS
        while True:
            data = await self.client.query(queries.BULK_STATUS, {"id": operation_id})
            operation = data.get("bulkOperation") or {}
            status = operation.get("status")
            if status == "COMPLETED":
                url = operation.get("url")
                return url if isinstance(url, str) and url else None
            if status in ("FAILED", "CANCELED", "CANCELING", "EXPIRED"):
                raise ConnectRefused(
                    ConnectError.STORE_UNREACHABLE,
                    f"bulk query {str(status).lower()}: {operation.get('errorCode')}",
                )
            await self.client.pacer.sleep(wait)
            wait = min(wait * 2, longest)

    # Pages.

    async def _pages(
        self, document: str, variables: Mapping[str, Any], path: Sequence[str]
    ) -> list[dict[str, Any]]:
        """Every node of the connection at ``path``, page by page."""
        nodes: list[dict[str, Any]] = []
        after: str | None = None
        while True:
            page = _dig(await self.client.query(document, {**variables, "after": after}), path)
            nodes.extend(page.get("nodes") or [])
            after = _next(page)
            if after is None:
                return nodes

    async def _rest(
        self,
        first: object,
        document: str,
        variables: Mapping[str, Any],
        path: Sequence[str],
    ) -> list[dict[str, Any]]:
        """A connection's first page, and every page after it."""
        page = first if isinstance(first, dict) else {}
        nodes = list(page.get("nodes") or [])
        after = _next(page)
        while after is not None:
            page = _dig(await self.client.query(document, {**variables, "after": after}), path)
            nodes.extend(page.get("nodes") or [])
            after = _next(page)
        return nodes


def _covers(granted: frozenset[str], scope: str) -> bool:
    """Whether ``granted`` includes ``scope``; writing a resource includes
    reading it."""
    if scope in granted:
        return True
    resource = scope.removeprefix("read_")
    return resource != scope and f"write_{resource}" in granted


def _allocate(
    fulfillment_orders: Sequence[Mapping[str, Any]], fulfillment: StoreFulfillment
) -> dict[str, dict[str, int]]:
    """The fulfillment order lines that send ``fulfillment``'s lines, from the
    open fulfillment orders at its location, by fulfillment order."""
    open_lines = [
        (str(order["id"]), _id((order.get("assignedLocation") or {}).get("location")), line)
        for order in fulfillment_orders
        if order.get("status") in _FULFILLABLE
        for line in order.get("lineItems") or []
    ]
    by_order: dict[str, dict[str, int]] = defaultdict(dict)
    locations = set()
    for line_id, wanted in fulfillment.lines.items():
        left = int(wanted)
        for order_id, location_id, line in open_lines:
            if left <= 0:
                break
            if _id(line.get("lineItem")) != line_id:
                continue
            if fulfillment.location_id is not None and location_id != fulfillment.location_id:
                continue
            taken = min(left, int(line.get("remainingQuantity") or 0))
            if taken <= 0:
                continue
            by_order[order_id][str(line["id"])] = by_order[order_id].get(str(line["id"]), 0) + taken
            locations.add(location_id)
            left -= taken
        if left > 0:
            raise ConnectRefused(
                ConnectError.STORE_UNREACHABLE, f"nothing left to send of line {line_id}"
            )
    if len(locations) > 1:
        raise ConnectRefused(
            ConnectError.STORE_UNREACHABLE, "a fulfillment is sent from one location"
        )
    return dict(by_order)


def _store_product(node: Mapping[str, Any], variants: Sequence[Mapping[str, Any]]) -> StoreProduct:
    status = node.get("status")
    return StoreProduct(
        id=str(node["id"]),
        title=str(node.get("title") or ""),
        description=node.get("descriptionHtml"),
        status=status.lower() if isinstance(status, str) else None,
        options=[str(option.get("name")) for option in node.get("options") or []],
        variants=[
            StoreVariant(
                id=str(variant["id"]),
                title=str(variant.get("title") or ""),
                sku=variant.get("sku") or None,
                price=_decimal(variant.get("price")),
                options={
                    str(option.get("name")): str(option.get("value"))
                    for option in variant.get("selectedOptions") or []
                },
                inventory_item_id=_id(variant.get("inventoryItem")),
                tracked=_tracked(variant.get("inventoryItem")),
            )
            for variant in variants
        ],
        images=[
            StoreImage(
                url=str(media["image"]["url"]),
                alt=media.get("alt") or None,
                id=str(media["id"]),
            )
            for media in (node.get("media") or {}).get("nodes") or []
            if isinstance(media.get("image"), dict) and media["image"].get("url")
        ],
        published_on=[
            str(publication)
            for resource in (node.get("resourcePublicationsV2") or {}).get("nodes") or []
            if (publication := _id(resource.get("publication"))) is not None
        ],
        updated_at=_datetime(node.get("updatedAt")),
        product_type=node.get("productType") or None,
        vendor=node.get("vendor") or None,
        tags=[str(tag) for tag in node.get("tags") or []],
    )


def _product_input(product: StoreProduct) -> dict[str, Any]:
    fields: dict[str, Any] = {"title": product.title}
    if product.description is not None:
        fields["descriptionHtml"] = product.description
    if product.status is not None:
        fields["status"] = product.status.upper()
    return fields


def _media(product: StoreProduct) -> list[dict[str, Any]]:
    """The images not yet in the store, by the address the store copies them from."""
    return [
        {"originalSource": image.url, "alt": image.alt or "", "mediaContentType": "IMAGE"}
        for image in product.images
        if image.id is None
    ]


def _option_values(product: StoreProduct) -> dict[str, list[str]]:
    """Each option's values, in the order the variants name them."""
    values: dict[str, list[str]] = {name: [] for name in product.options}
    for variant in product.variants:
        for name in product.options:
            value = variant.options.get(name)
            if value is not None and value not in values[name]:
                values[name].append(value)
    return values


def _variant_input(product: StoreProduct, variant: StoreVariant) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if variant.price is not None:
        fields["price"] = str(variant.price)
    if variant.sku is not None:
        fields["inventoryItem"] = {"sku": variant.sku}
    option_values = [
        {"optionName": name, "name": variant.options[name]}
        for name in product.options
        if name in variant.options
    ]
    if option_values:
        fields["optionValues"] = option_values
    return fields


def _tracked(item: object) -> bool | None:
    """Whether the store counts an inventory item's stock, where it said."""
    tracked = item.get("tracked") if isinstance(item, dict) else None
    return tracked if isinstance(tracked, bool) else None


#: The words of an order's tags that subscription apps making their own
#: orders mark a later delivery's with, matched whole, ignoring case.
#: The tags subscription apps put on the free order they make for each
#: delivery of a plan paid for up front, compared whole and in any case, so
#: that a merchant's own tag merely holding such a word marks nothing.
_DELIVERY_TAGS = frozenset(
    {"subscription recurring order", "subscriptions recurring order", "subscriptions prepaid order"}
)


def _prepaid_delivery(subtotal: object, tags: object, on_plan: bool) -> bool:
    """Whether an order looks like one delivery of a subscription paid for on
    an earlier order: what its goods came to after discounts, ``subtotal`` in
    either shape, is nothing, and the store marks it a subscription's, with a
    line on a selling plan (``on_plan``), as every order made from a
    subscription has, or a tag subscription apps put on such an order
    (:data:`_DELIVERY_TAGS`). An order
    whose subtotal wasn't given is taken as charged; a free order marked by
    neither, such as a replacement or a gift, is an ordinary order."""
    money = (
        (subtotal.get("shopMoney") or subtotal.get("shop_money"))
        if isinstance(subtotal, dict)
        else None
    )
    amount = _decimal(money.get("amount") if isinstance(money, dict) else None)
    if amount is None or amount > 0:
        return False
    named = tags.split(",") if isinstance(tags, str) else tags if isinstance(tags, list) else []
    return on_plan or any(str(tag).strip().lower() in _DELIVERY_TAGS for tag in named)


def _sent_lines(fulfillments: Iterable[StoreFulfillment]) -> dict[str, Decimal]:
    """How many of each line the fulfillments sent and did not cancel."""
    sent: dict[str, Decimal] = defaultdict(Decimal)
    for fulfillment in fulfillments:
        if fulfillment.shipped_at is not None and not fulfillment.cancelled:
            for line_id, quantity in fulfillment.lines.items():
                sent[line_id] += quantity
    return sent


def _refunded_sent(
    refunded: Mapping[str, Decimal], sent: Decimal | None, counted: Decimal | None
) -> Decimal:
    """How many of a line's refunded units the store had sent already, given
    ``refunded`` by each refund line's restock type, and, where each was
    read, how many of the line were ``sent`` and the store's ``counted``
    units taken off the line that it had not marked as never to be sent. A
    refund line that took a unit back into stock (``RETURN``) refunded a sent
    one, and one that cancelled it (``CANCEL``) an unsent one; one that
    restocked nothing may be either, so the store's count settles it, between
    those bounds. Without that count, all those it may be are taken as sent,
    which keeps their stock committed rather than letting the store sell it
    twice."""
    most = sum(refunded.values(), Decimal(0)) - refunded.get("CANCEL", 0)
    most = max(most if sent is None else min(sent, most), 0)
    least = min(refunded.get("RETURN", Decimal(0)), most)
    if counted is None:
        return Decimal(most)
    return Decimal(max(least, min(counted, most)))


def _store_order(
    node: Mapping[str, Any],
    lines: Sequence[Mapping[str, Any]],
    fulfillments: Sequence[StoreFulfillment] | None,
    refunds: Sequence[Mapping[str, Any]],
    *,
    schedule_read: bool = False,
    parts_read_at: datetime | None = None,
    returns: Sequence[Mapping[str, Any]] = (),
) -> StoreOrder:
    customer = _id(node.get("customer"))
    refunded = _quantities(refunds, "quantity")
    by_restock: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for item in refunds:
        line_id = _id(item.get("lineItem"))
        if line_id is not None:
            by_restock[line_id][str(item.get("restockType"))] += _count(item.get("quantity"))
    sent = None if fulfillments is None else _sent_lines(fulfillments)
    # Shopify restocks what comes back through a return by the return's
    # dispositions alone: a refund made through a return takes no restock,
    # yet its lines may still say RETURN, even for units not restocked. So
    # the restocks of the refunds made through the returns read are left
    # out, and no unit is counted twice.
    through_returns = {str(refund) for found in returns for refund in found.get("refunds") or []}
    restocked = _restocks(
        (_id(item.get("lineItem")), _id(item.get("location")), item.get("quantity"))
        for item in refunds
        if item.get("restockType") == "RETURN" and item.get("refund") not in through_returns
    )
    dispositions = [
        (_id((item.get("fulfillmentLineItem") or {}).get("lineItem")), disposition)
        for found in returns
        for item in found.get("lines") or []
        for disposition in item.get("dispositions") or []
    ]
    returned = _restocks(
        (line_id, _id(disposition.get("location")), disposition.get("quantity"))
        for line_id, disposition in dispositions
        if disposition.get("type") == "RESTOCKED"
    )
    # A unit missing never came back, and one still to process waits for its
    # fate to be decided: neither moves stock.
    unsellable: dict[str, Decimal] = defaultdict(Decimal)
    for line_id, disposition in dispositions:
        if line_id is not None and disposition.get("type") == "NOT_RESTOCKED":
            unsellable[line_id] += _count(disposition.get("quantity"))
    retail_location = _id(node.get("retailLocation"))
    return StoreOrder(
        id=str(node["id"]),
        number=str(node.get("name") or ""),
        ordered_at=_datetime(node.get("processedAt")) or datetime.now(UTC),
        lines=[
            StoreLine(
                id=str(line["id"]),
                title=str(line.get("name") or ""),
                quantity=Decimal(_count(line.get("quantity"))),
                price=_money(line.get("originalUnitPriceSet")),
                product_id=_id(line.get("product")),
                variant_id=_id(line.get("variant")),
                sku=line.get("sku") or None,
                bundle_id=_id(line.get("lineItemGroup")),
                selling_plan=(line.get("sellingPlan") or {}).get("sellingPlanId"),
                current_quantity=Decimal(_count(line.get("currentQuantity"))),
                refunded_quantity=refunded.get(str(line["id"]), Decimal(0)),
                refunded_sent=_refunded_sent(
                    by_restock[str(line["id"])],
                    None if sent is None else sent.get(str(line["id"]), Decimal(0)),
                    None
                    if line.get("nonFulfillableQuantity") is None
                    else Decimal(
                        _count(line.get("quantity"))
                        - _count(line.get("currentQuantity"))
                        - _count(line.get("nonFulfillableQuantity"))
                    ),
                ),
                restocked=restocked.get(str(line["id"]), {}),
                returned_restocked=returned.get(str(line["id"]), {}),
                returned_not_restocked=unsellable.get(str(line["id"]), Decimal(0)),
            )
            for line in lines
        ],
        paid=bool(node.get("fullyPaid")),
        cancelled=node.get("cancelledAt") is not None,
        fulfilled=node.get("displayFulfillmentStatus") == "FULFILLED",
        currency=node.get("currencyCode"),
        shipping=_money(node.get("totalShippingPriceSet")),
        tax=_money(node.get("totalTaxSet")),
        discount=_money(node.get("totalDiscountsSet")),
        refunded=_money(node.get("totalRefundedSet")),
        # The number at the end of the customer's id.
        customer=None if customer is None else customer.rsplit("/", 1)[-1],
        company=(node.get("purchasingEntity") or {}).get("__typename") == "PurchasingCompany",
        in_person=node.get("sourceName") == POS_SOURCE or retail_location is not None,
        retail_location=retail_location,
        prepaid_delivery=_prepaid_delivery(
            node.get("subtotalPriceSet"),
            node.get("tags"),
            any((line.get("sellingPlan") or {}).get("sellingPlanId") for line in lines),
        ),
        fulfillments=list(fulfillments or []),
        schedule_read=schedule_read,
        parts_read_at=parts_read_at,
        updated_at=_datetime(node.get("updatedAt")),
        from_draft=node.get("sourceName") == DRAFT_SOURCE,
    )


#: A webhook's fulfillment statuses that Hoard copies.
_SENT = frozenset({"success", "cancelled"})


def _webhook_order(body: Mapping[str, Any]) -> StoreOrder | None:
    """An order as a webhook's body describes it, in the store's REST shape:
    its ids as numbers, which become Admin API ids."""
    order_id = _gid("Order", body.get("admin_graphql_api_id")) or _gid("Order", body.get("id"))
    if order_id is None:
        return None
    refunded_lines: dict[str, Decimal] = defaultdict(Decimal)
    by_restock: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    returned: list[tuple[str | None, str | None, object]] = []
    refunded = Decimal(0)
    for refund in _list(body.get("refunds")):
        for item in _list(refund.get("refund_line_items")):
            line_id = _gid("LineItem", item.get("line_item_id"))
            if line_id is not None:
                refunded_lines[line_id] += _count(item.get("quantity"))
                restock = str(item.get("restock_type")).upper()
                by_restock[line_id][restock] += _count(item.get("quantity"))
            # A refund made through a return names it, and may say ``return``
            # of units not restocked, as in ``_store_order``. The body carries
            # no dispositions, so what its return put back comes in only while
            # the order can be read.
            if item.get("restock_type") == "return" and not refund.get("return"):
                returned.append(
                    (line_id, _gid("Location", item.get("location_id")), item.get("quantity"))
                )
        for transaction in _list(refund.get("transactions")):
            if transaction.get("kind") == "refund" and transaction.get("status") == "success":
                refunded += _decimal(transaction.get("amount")) or Decimal(0)
    restocked = _restocks(returned)
    fulfillments = []
    for sent in _list(body.get("fulfillments")):
        fulfillment_id = _gid("Fulfillment", sent.get("admin_graphql_api_id")) or _gid(
            "Fulfillment", sent.get("id")
        )
        if fulfillment_id is None or sent.get("status") not in _SENT:
            continue
        sent_lines: dict[str, Decimal] = defaultdict(Decimal)
        for item in _list(sent.get("line_items")):
            line_id = _gid("LineItem", item.get("admin_graphql_api_id")) or _gid(
                "LineItem", item.get("id")
            )
            if line_id is not None:
                sent_lines[line_id] += _count(item.get("quantity"))
        fulfillments.append(
            StoreFulfillment(
                id=fulfillment_id,
                location_id=_gid("Location", sent.get("location_id")),
                lines=dict(sent_lines),
                shipped_at=_datetime(sent.get("created_at")),
                cancelled=sent.get("status") == "cancelled",
                tracking_number=sent.get("tracking_number") or None,
                tracking_company=sent.get("tracking_company") or None,
                tracking_url=sent.get("tracking_url") or None,
            )
        )
    sent_of = _sent_lines(fulfillments)
    lines = []
    for item in _list(body.get("line_items")):
        line_id = _gid("LineItem", item.get("admin_graphql_api_id")) or _gid(
            "LineItem", item.get("id")
        )
        if line_id is None:
            continue
        current = item.get("current_quantity")
        lines.append(
            StoreLine(
                id=line_id,
                title=str(item.get("name") or ""),
                quantity=Decimal(_count(item.get("quantity"))),
                price=_decimal(item.get("price")) or Decimal(0),
                product_id=_gid("Product", item.get("product_id")),
                variant_id=_gid("ProductVariant", item.get("variant_id")),
                sku=item.get("sku") or None,
                bundle_id=_gid("LineItemGroup", item.get("sales_line_item_group_id")),
                selling_plan=_gid("SellingPlan", item.get("selling_plan_id")),
                current_quantity=None if current is None else Decimal(_count(current)),
                refunded_quantity=refunded_lines.get(line_id, Decimal(0)),
                # The body carries no count of units never to be sent.
                refunded_sent=_refunded_sent(
                    by_restock[line_id], sent_of.get(line_id, Decimal(0)), None
                ),
                restocked=restocked.get(line_id, {}),
            )
        )
    customer = body.get("customer")
    # Of the customer, only their number.
    number = customer.get("id") if isinstance(customer, dict) else None
    in_person = body.get("source_name") == POS_SOURCE
    return StoreOrder(
        id=order_id,
        number=str(body.get("name") or ""),
        ordered_at=_datetime(body.get("processed_at")) or datetime.now(UTC),
        lines=lines,
        paid=body.get("financial_status") in ("paid", "partially_refunded", "refunded"),
        cancelled=body.get("cancelled_at") is not None,
        fulfilled=body.get("fulfillment_status") == "fulfilled",
        currency=body.get("currency"),
        shipping=_money(body.get("total_shipping_price_set")),
        tax=_money(body.get("total_tax_set")),
        discount=_money(body.get("total_discounts_set")),
        refunded=refunded,
        customer=str(number) if _count(number) else None,
        # The REST order's purchasing company: null when none bought it.
        company=isinstance(body.get("company"), dict),
        in_person=in_person,
        # The REST order's location is where it was rung up, sold in person.
        retail_location=_gid("Location", body.get("location_id")) if in_person else None,
        prepaid_delivery=_prepaid_delivery(
            body.get("subtotal_price_set"),
            body.get("tags"),
            any(line.selling_plan for line in lines),
        ),
        fulfillments=fulfillments,
        updated_at=_datetime(body.get("updated_at")),
        from_draft=body.get("source_name") == DRAFT_SOURCE,
    )


def _restocks(
    returned: Iterable[tuple[str | None, str | None, object]],
) -> dict[str, dict[str, Decimal]]:
    """How many of each order line went back into stock at each of the
    store's locations, from each restock's line, location and quantity. A
    restock naming no location went back nowhere Hoard can tell."""
    totals: dict[str, dict[str, Decimal]] = {}
    for line_id, location_id, quantity in returned:
        if line_id is not None and location_id is not None and _count(quantity) > 0:
            at = totals.setdefault(line_id, {})
            at[location_id] = at.get(location_id, Decimal(0)) + _count(quantity)
    return totals


def _store_draft(node: Mapping[str, Any], lines: Sequence[Mapping[str, Any]]) -> StoreDraft:
    return StoreDraft(
        id=str(node["id"]),
        lines=[
            StoreLine(
                id=str(line["id"]),
                title=str(line.get("name") or ""),
                quantity=Decimal(_count(line.get("quantity"))),
                # A draft sells nothing yet.
                price=Decimal(0),
                product_id=_id(line.get("product")),
                variant_id=_id(line.get("variant")),
                sku=line.get("sku") or None,
            )
            for line in lines
        ],
        reserved_until=_datetime(node.get("reserveInventoryUntil")),
        open=node.get("status") != "COMPLETED",
        order_id=_id(node.get("order")),
        updated_at=_datetime(node.get("updatedAt")),
    )


def _quantities(items: Iterable[Mapping[str, Any]], field: str) -> dict[str, Decimal]:
    """How many of each order line, summed across ``items``."""
    totals: dict[str, Decimal] = {}
    for item in items:
        line_id = _id(item.get("lineItem"))
        if line_id is not None:
            totals[line_id] = totals.get(line_id, Decimal(0)) + Decimal(int(item.get(field) or 0))
    return totals


def _chunks(items: Sequence[Any], size: int = INPUT_LIMIT) -> list[Sequence[Any]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


def _handle(handle: str) -> dict[str, str]:
    """A field's ``namespace.key`` as the store's inputs take it."""
    namespace, _, key = handle.rpartition(".")
    return {"namespace": namespace, "key": key}


def _field_values(nodes: object, keys: set[str]) -> dict[str, str]:
    """The values among metafield ``nodes`` of the fields ``keys`` names."""
    found: dict[str, str] = {}
    for node in nodes if isinstance(nodes, list) else []:
        handle = f"{node.get('namespace')}.{node.get('key')}"
        if handle in keys and isinstance(node.get("value"), str):
            found[handle] = node["value"]
    return found


def _dig(data: Mapping[str, Any], path: Sequence[str]) -> Mapping[str, Any]:
    for name in path:
        found = data.get(name)
        data = found if isinstance(found, dict) else {}
    return data


def _next(page: Mapping[str, Any]) -> str | None:
    info = page.get("pageInfo") or {}
    cursor = info.get("endCursor")
    return cursor if info.get("hasNextPage") and isinstance(cursor, str) else None


def _id(node: object) -> str | None:
    if isinstance(node, dict) and node.get("id") is not None:
        return str(node["id"])
    return None


def _money(bag: object) -> Decimal:
    """An amount in the store's currency, in the Admin API's shape or the
    REST one."""
    money = (bag.get("shopMoney") or bag.get("shop_money")) if isinstance(bag, dict) else None
    return _decimal(money.get("amount") if isinstance(money, dict) else None) or Decimal(0)


def _gid(kind: str, value: object) -> str | None:
    """The Admin API id of the store's ``kind`` of record, from that id or the
    record's number; None for neither."""
    if isinstance(value, bool) or not isinstance(value, int | str) or not str(value):
        return None
    prefix = f"gid://shopify/{kind}/"
    if isinstance(value, str) and value.startswith("gid://"):
        return value if value.startswith(prefix) else None
    return f"{prefix}{value}"


def _list(value: object) -> list[dict[str, Any]]:
    """The objects of a list in a webhook's body."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _count(value: object) -> int:
    """A whole quantity the store gave, or none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _moment(value: datetime) -> str:
    """A moment as the store's search reads it, in UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
