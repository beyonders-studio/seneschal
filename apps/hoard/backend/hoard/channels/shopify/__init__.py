"""Shopify's connector: a store's own app, made by its owner, whose client
ID and secret get Hoard a token by the client credentials grant, or the
connection the Shopify plug-in made to the store, whose token Initiative
lends; the Admin GraphQL API, at a pinned version, for products, locations,
stock, orders and fulfillments; and Shopify's webhooks, which Initiative
checks and forwards."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hoard.channels import Connector
from hoard.channels.tokens import Lent


def connector(values: Mapping[str, Any], lent: Lent | None) -> Connector:
    """The connector for the store the connection's ``values`` name."""
    from hoard.channels.shopify.store import ShopifyConnector

    return ShopifyConnector(values, lent=lent)
