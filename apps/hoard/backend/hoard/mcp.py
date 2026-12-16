"""Hoard's MCP server: which of Hoard's routes an assistant may call, as the
person who signed it in (``seneschal_core.mcp``).

The surface is chosen, and a new route is not a tool until it is named here:

* **Reads:** every ``GET`` of the areas in :data:`READ_TAGS`, the records and
  reports a question about stock or production is answered from, and the
  settings that name their ids, less :data:`NOT_READ`.
* **Writes:** :data:`WRITES` exactly. Make and edit the catalogue, kits,
  purchases, runs and orders, and record what happened to stock: a purchase
  line received, a run started or completed, what was used up, an adjustment, a
  transfer, a lot opened, a stocktake counted. Nothing that deletes, reopens, cancels, unreceives or ships; nothing
  that changes settings, a store's sync or a hold; no import or export. Those
  are done in Hoard's pages.

Every tool but :data:`PLACE_FREE` acts in the place its call names, one of
those the person may open Hoard in, and may see and do there only what the
person may.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastmcp.utilities.openapi.models import HTTPRoute

from seneschal_core.mcp import McpServer, build_server

#: The areas whose reads are tools.
READ_TAGS = frozenset(
    {
        "adjustments",
        "bases",
        "contacts",
        "declarations",
        "documents",
        "holds",
        "listings",
        "lots",
        "materials",
        "members",
        "orders",
        "products",
        "properties",
        "purchases",
        "recipes",
        "reports",
        "runs",
        "sds",
        "search",
        "kits",
        "settings",
        "stocktakes",
        "trace",
        "uses",
    }
)

#: Reads in those areas that are not tools: a picture's or an export's bytes,
#: which a tool's answer cannot carry, and the search box's suggestions, which
#: answer for a text field rather than a question.
NOT_READ = frozenset(
    {
        "read_product_image",
        "list_product_images",
        "export_recall",
        "suggest_records",
    }
)

#: The tools that act in no place: where the assistant may act.
PLACE_FREE = frozenset({"list_places"})

#: The writes that are tools.
WRITES = frozenset(
    {
        # The catalogue.
        "create_material",
        "update_material",
        "create_base",
        "update_base",
        "create_product",
        "update_product",
        "create_product_variation",
        "update_product_variation",
        "create_recipe",
        "update_recipe",
        "preview_recipe",
        "create_contact",
        "create_kit",
        "update_kit",
        # Buying.
        "create_purchase",
        "update_purchase",
        "create_purchase_line",
        "update_purchase_line",
        "receive_purchase_line",
        # Making.
        "preview_run",
        "create_run",
        "update_run",
        "create_run_line",
        "update_run_line",
        "split_run_line",
        "start_run",
        "time_run",
        "complete_production_run",
        # What was used up.
        "preview_use",
        "record_use",
        "update_use",
        # Stock.
        "create_adjustment",
        "create_transfer",
        "open_lot",
        "create_stocktake",
        "confirm_stocktake_row",
        # Selling.
        "create_order",
        "update_order",
        "create_order_line",
        "update_order_line",
    }
)

INSTRUCTIONS = """\
Hoard keeps a small maker's inventory and production: materials bought from
suppliers, bases and products made from them by recipes in production runs,
the lots each makes, and orders that sell them. A business that uses
supplies up as it works, such as a studio doing facials, lists what each
piece of work uses as a kit, and records what was used up, which draws it
from stock. Stock is counted per item, per
location and per lot.

You act as the person who signed you in, in each place where they may open
Hoard: a community as a whole, or an initiative in it. Call list_places first:
it lists them. Every other tool names the one it acts in, by its
organization_id and, inside an initiative, its initiative_id, and sees and
changes only what the person may there. Costs and prices are left out for a
person who may not see them.

Find a record by name or code with search_records, then read it by id. The
settings' lists (units, types, categories, locations, reasons) give the ids
records refer to. An update_ tool changes only what you send, but for a
recipe, a kit and a use, which it replaces: read one first and send it back
whole with your change. Preview a recipe, a run or a use before you make one.
"""


def is_tool(route: HTTPRoute, name: str) -> bool:
    """Whether a route of Hoard's API, answered by the function ``name``, is a tool."""
    if name in PLACE_FREE:
        return True
    if route.method == "GET":
        return name not in NOT_READ and not READ_TAGS.isdisjoint(route.tags)
    return name in WRITES


def build_mcp_server(app: FastAPI) -> McpServer:
    """Hoard's MCP server, from Hoard's app once its routers are included."""
    return build_server(
        app, name="Hoard", instructions=INSTRUCTIONS, tools=is_tool, place_free=PLACE_FREE
    )
