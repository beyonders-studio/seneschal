"""A store kept in memory, for tests: a :class:`~hoard.channels.Connector`
whose products, locations, stock and orders a test sets, and which records
what Hoard asked of it.

Its webhooks name what changed in an ``x-topic`` header (a
:class:`~hoard.channels.NudgeTopic`) and the record's id as the body's ``id``.
An order's webhook (:meth:`FakeConnector.order_webhook`) also says which of
the orders it delivered it describes, as the body's ``delivery``.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from hoard.channels import (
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
    StoreLevel,
    StoreOrder,
    StoreProduct,
    StoreStock,
)

CAPABILITIES = Capabilities(
    multi_location=True,
    compare_and_set=True,
    idempotency=True,
    batch_size=250,
    history_days=60,
    bundles=True,
    scheduled_fulfillments=True,
)


@dataclass
class FakeConnector:
    shop_domain: str = "tea.myshopify.com"
    account_label: str | None = "Tea House"
    signing_secret: str | None = "signing-secret"
    capabilities: Capabilities = CAPABILITIES
    #: Refuse every call with this, once set, and what the store says of it.
    refuse: ConnectError | None = None
    refuse_detail: str | None = None
    #: The addresses webhooks are aimed at.
    subscriptions: set[str] = field(default_factory=set)
    shop_products: dict[str, StoreProduct] = field(default_factory=dict)
    shop_locations: dict[str, str] = field(default_factory=lambda: {"loc-1": "Shop"})
    #: What is available, by inventory item (else variant, else product) and location.
    stock: dict[tuple[str, str | None], int] = field(default_factory=dict)
    #: Inventory items whose stock the store works out itself, refusing any set.
    computed: set[str] = field(default_factory=set)
    #: When what is available last changed, by inventory item and location;
    #: one without a moment counts as changed at any.
    stock_changed: dict[tuple[str, str | None], datetime] = field(default_factory=dict)
    #: The levels the store keeps but doesn't stock, by inventory item and location.
    inactive: set[tuple[str, str]] = field(default_factory=set)
    #: Inventory items whose stock the store doesn't count.
    untracked: set[str] = field(default_factory=set)
    #: Each read of levels: the locations asked for, and since when.
    level_reads: list[tuple[list[str], datetime | None]] = field(default_factory=list)
    #: What one of each inventory item cost, where the store keeps it.
    unit_costs: dict[str, Decimal] = field(default_factory=dict)
    shop_orders: dict[str, StoreOrder] = field(default_factory=dict)
    #: The order each part still to send belongs to, by the part's id.
    part_orders: dict[str, str] = field(default_factory=dict)
    shop_drafts: dict[str, StoreDraft] = field(default_factory=dict)
    #: What :meth:`import_history` reads.
    history: list[StoreOrder] = field(default_factory=list)
    #: Each push asked for, and each fulfillment pushed with its order's id.
    pushes: list[StockSet] = field(default_factory=list)
    fulfillments: list[tuple[str, StoreFulfillment]] = field(default_factory=list)
    #: The orders its order webhooks described, by delivery.
    delivered: list[StoreOrder] = field(default_factory=list)
    #: The fields it defines for products and variants.
    shop_fields: list[StoreField] = field(default_factory=list)
    #: Each product's and variant's field values, by its id and ``namespace.key``.
    field_store: dict[str, dict[str, str]] = field(default_factory=dict)
    #: Each field value written to it.
    field_writes: list[FieldValue] = field(default_factory=list)

    def _checked(self) -> None:
        if self.refuse is not None:
            raise ConnectRefused(self.refuse, self.refuse_detail)

    async def check(self) -> Connected:
        self._checked()
        return Connected(self.shop_domain, self.account_label, self.signing_secret)

    async def subscribe(self, address: str) -> None:
        self._checked()
        self.subscriptions.add(address)

    async def unsubscribe(self, address: str) -> None:
        self._checked()
        self.subscriptions.discard(address)

    async def products(self, since: datetime | None = None) -> AsyncIterator[StoreProduct]:
        self._checked()
        for product in list(self.shop_products.values()):
            if since is None or product.updated_at is None or product.updated_at > since:
                yield product

    async def product(self, product_id: str) -> StoreProduct | None:
        self._checked()
        return self.shop_products.get(product_id)

    async def save_product(self, product: StoreProduct) -> StoreProduct:
        """Keep ``product`` as the store's, changed now."""
        self._checked()
        assert product.id in self.shop_products
        saved = replace(product, updated_at=datetime.now(UTC))
        self.shop_products[product.id] = saved
        return saved

    async def create_product(self, product: StoreProduct) -> StoreProduct:
        self._checked()
        number = len(self.shop_products) + 1
        made = replace(
            product,
            id=f"product-{number}",
            variants=[
                replace(variant, id=f"variant-{number}-{n}", inventory_item_id=f"item-{number}-{n}")
                for n, variant in enumerate(product.variants, 1)
            ],
        )
        self.shop_products[f"product-{number}"] = made
        return made

    async def locations(self) -> dict[str, str]:
        self._checked()
        return dict(self.shop_locations)

    async def stock_levels(self) -> list[StoreStock]:
        self._checked()
        available: dict[str, dict[str, int]] = defaultdict(dict)
        for (item, location), quantity in self.stock.items():
            if location is not None:
                available[item][location] = quantity
        return [
            StoreStock(item, self.unit_costs.get(item), dict(available.get(item, {})))
            for item in sorted(set(available) | set(self.unit_costs))
        ]

    async def levels(
        self, location_ids: Sequence[str], since: datetime | None = None
    ) -> list[StoreLevel]:
        self._checked()
        self.level_reads.append((list(location_ids), since))
        found = []
        for (item, location), quantity in self.stock.items():
            changed = self.stock_changed.get((item, location))
            if (
                location is None
                or location not in location_ids
                or (since is not None and changed is not None and changed < since)
            ):
                continue
            found.append(
                StoreLevel(
                    item,
                    location,
                    quantity,
                    active=(item, location) not in self.inactive,
                    tracked=item not in self.untracked,
                    updated_at=changed,
                )
            )
        return found

    async def push_available(self, sets: Sequence[StockSet]) -> list[PushResult]:
        self._checked()
        results = []
        for stock_set in sets:
            self.pushes.append(stock_set)
            key = (
                stock_set.inventory_item_id or stock_set.variant_id or stock_set.product_id,
                stock_set.location_id,
            )
            if key[0] in self.computed:
                results.append(
                    PushResult(
                        stock_set.idempotency_key,
                        False,
                        error="NON_MUTABLE_INVENTORY_ITEM: computed",
                        final=True,
                    )
                )
                continue
            held = self.stock.get(key, 0)
            if stock_set.compare_quantity is not None and stock_set.compare_quantity != held:
                results.append(PushResult(stock_set.idempotency_key, False, store_quantity=held))
                continue
            self.stock[key] = stock_set.quantity
            self.stock_changed[key] = datetime.now(UTC)
            results.append(PushResult(stock_set.idempotency_key, True))
        return results

    async def orders(self, since: datetime | None = None) -> AsyncIterator[StoreOrder]:
        self._checked()
        for order in list(self.shop_orders.values()):
            if since is None or order.updated_at is None or order.updated_at > since:
                yield order

    async def order(self, order_id: str) -> StoreOrder | None:
        self._checked()
        return self.shop_orders.get(order_id)

    async def push_fulfillment(self, order_id: str, fulfillment: StoreFulfillment) -> str:
        self._checked()
        made = replace(fulfillment, id=f"fulfillment-{len(self.fulfillments) + 1}")
        self.fulfillments.append((order_id, made))
        return str(made.id)

    async def order_of(self, part_id: str) -> str | None:
        self._checked()
        return self.part_orders.get(part_id)

    async def draft_orders(self, since: datetime | None = None) -> AsyncIterator[StoreDraft]:
        self._checked()
        for draft in list(self.shop_drafts.values()):
            if since is None and not draft.open:
                continue
            if since is None or draft.updated_at is None or draft.updated_at > since:
                yield draft

    async def draft_order(self, draft_id: str) -> StoreDraft | None:
        self._checked()
        return self.shop_drafts.get(draft_id)

    async def completed_drafts(self, draft_ids: Sequence[str]) -> dict[str, str]:
        self._checked()
        drafts = [self.shop_drafts.get(draft_id) for draft_id in draft_ids]
        return {draft.id: draft.order_id for draft in drafts if draft and draft.order_id}

    def order_webhook(self, order: StoreOrder) -> tuple[dict[str, str], str]:
        """The headers and body of the webhook the store sends about
        ``order`` as it is now."""
        self.delivered.append(order)
        body = {"id": order.id, "delivery": len(self.delivered) - 1}
        return {"x-topic": NudgeTopic.ORDER.value}, json.dumps(body)

    def parse_webhook(self, headers: Mapping[str, str], body: str) -> Nudge | None:
        try:
            topic = NudgeTopic(headers.get("x-topic", ""))
            payload = json.loads(body)
            record = payload.get("id")
        except (ValueError, AttributeError):
            return None
        if record is None:
            return None
        kept = topic is NudgeTopic.ORDER and "delivery" in payload
        return Nudge(topic, str(record), payload if kept else None)

    def webhook_order(self, body: Mapping[str, Any]) -> StoreOrder | None:
        delivery = body.get("delivery")
        if isinstance(delivery, int) and 0 <= delivery < len(self.delivered):
            return self.delivered[delivery]
        return None

    async def import_history(self) -> AsyncIterator[StoreOrder]:
        self._checked()
        for order in list(self.history):
            yield order

    async def import_products(self) -> AsyncIterator[StoreProduct]:
        self._checked()
        for product in list(self.shop_products.values()):
            yield product

    async def fields(self) -> list[StoreField]:
        self._checked()
        return list(self.shop_fields)

    async def field_values(
        self, handles: Mapping[FieldOwner, Sequence[str]], product_ids: Sequence[str] | None
    ) -> FieldValues:
        self._checked()
        found: FieldValues = {}
        for product_id in self.shop_products if product_ids is None else product_ids:
            product = self.shop_products.get(product_id)
            if product is None:
                continue
            owners = [(product_id, FieldOwner.PRODUCT)]
            owners += [
                (variant.id, FieldOwner.VARIANT)
                for variant in product.variants
                if variant.id is not None and handles.get(FieldOwner.VARIANT)
            ]
            for owner_id, owner in owners:
                held = self.field_store.get(owner_id, {})
                found[owner_id] = {
                    handle: held[handle] for handle in handles.get(owner, ()) if handle in held
                }
        return found

    async def set_field_values(self, values: Sequence[FieldValue]) -> list[FieldValue]:
        self._checked()
        for value in values:
            self.field_writes.append(value)
            held = self.field_store.setdefault(value.owner_id, {})
            if value.value is None:
                held.pop(value.handle, None)
            else:
                held[value.handle] = value.value
        return list(values)
