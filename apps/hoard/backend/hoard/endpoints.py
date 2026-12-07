"""The endpoints Hoard declares to Initiative's plug-in platform, by endpoint
id: Initiative calls each at ``POST /v1/endpoints`` with a context token, for a
widget or another plug-in. Each answers with the returns its declaration in
``hoard.plugin_manifest`` names, from the organization of the community the
token names.

Initiative holds a reader to the permission an endpoint declares before it
calls: what stock is worth, and what making costs, are read only by a member
who sees costs. Another plug-in calls only ``link-task``, which is public.

The reports are ``hoard.reports``'s, the holds ready to check
``hoard.holds``'s, the production planning reads ``hoard.planning``'s, and the
tracking writes ``hoard.tracking``'s, the selling events'
``hoard.selling_events``'s. The Shopify store's sync is the
summary Initiative draws under its connection.

A read of something the organization turned off (``hoard.api.deps.Feature``)
answers no rows and says which is off (``off``), so its widget says so rather
than drawing nothing. Where one widget draws several reads, each says which
it is (``view``), even with no rows."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlmodel import select

from hoard import (
    holds,
    planning,
    plugin_manifest,
    reports,
    sds,
    selling_events,
    store_sync,
    tracking,
)
from hoard.api.deps import Feature, is_on
from hoard.records import Channel, ItemStatus, Store
from seneschal_core.platform import EndpointCall, EndpointHandler, organization_session


async def _reorder(call: EndpointCall) -> dict[str, Any]:
    async with organization_session(call) as db:
        shortfalls = await reports.reorder(db)
    return {
        "kind": [shortfall.kind.value for shortfall in shortfalls],
        "name": [shortfall.name for shortfall in shortfalls],
        "unit": [shortfall.unit for shortfall in shortfalls],
        "on_hand": [str(shortfall.on_hand) for shortfall in shortfalls],
        "low_stock_limit": [str(shortfall.low_stock_limit) for shortfall in shortfalls],
    }


async def _valuation(call: EndpointCall) -> dict[str, Any]:
    async with organization_session(call) as db:
        valuation = await reports.valuation(db)
    return {"total": str(valuation.total), "currency": valuation.currency}


async def _shopify_sync(call: EndpointCall) -> dict[str, Any]:
    async with organization_session(call) as db:
        found = await db.exec(select(Store).where(Store.channel == Channel.SHOPIFY))
        store = found.first()
        job = None if store is None else await store_sync.sync_job(db, store)
    synced_at = None if store is None else store.imported_at
    return {
        "synced": synced_at is not None,
        "syncing": store_sync.syncing(job),
        "synced_at": None if synced_at is None else synced_at.isoformat(),
    }


async def _sds_missing(call: EndpointCall) -> dict[str, Any]:
    """The active materials that need a safety data sheet and have none, or
    whose newest sheet is due for review (``hoard.sds``), as the binder flags
    them: missing first, then by name."""
    today = date.today()
    async with organization_session(call) as db:
        entries = await sds.binder(db)
        years = await sds.review_years(db)
    flagged = sorted(
        (
            (not entry.missing, entry.material.name.casefold(), entry)
            for entry in entries
            if entry.material.status is ItemStatus.ACTIVE
            and (entry.missing or entry.old(years, today))
        ),
        key=lambda each: each[:2],
    )
    return {
        "material": [entry.material.name for *_, entry in flagged],
        "problem": ["missing" if entry.missing else "due" for *_, entry in flagged],
        "revised_on": [
            None
            if not entry.sheets or entry.sheets[0].revised_on is None
            else entry.sheets[0].revised_on.isoformat()
            for *_, entry in flagged
        ],
    }


def _listed(endpoint_id: str) -> list[str]:
    """The keys of an endpoint's returns that hold several values."""
    declared = next(each for each in plugin_manifest.ENDPOINTS if each["id"] == endpoint_id)
    return [entry["key"] for entry in declared["returns"] if entry.get("list")]


def _while(feature: Feature, endpoint_id: str, handler: EndpointHandler) -> EndpointHandler:
    """``handler``, but answering no rows and ``off`` while the organization
    has ``feature`` off."""
    listed = _listed(endpoint_id)

    async def answer(call: EndpointCall) -> Any:
        async with organization_session(call) as db:
            on = await is_on(db, feature)
        if not on:
            return {**{key: [] for key in listed}, "off": feature.value}
        return await handler(call)

    return answer


def _viewed(view: str, handler: EndpointHandler) -> EndpointHandler:
    """``handler``, its answer saying it is ``view`` of its widget's reads."""

    async def answer(call: EndpointCall) -> Any:
        return {**await handler(call), "view": view}

    return answer


def _making(endpoint_id: str, handler: EndpointHandler) -> EndpointHandler:
    return _while(Feature.MAKING, endpoint_id, handler)


ENDPOINTS: dict[str, EndpointHandler] = {
    plugin_manifest.REORDER: _reorder,
    plugin_manifest.VALUATION: _valuation,
    plugin_manifest.WASTE: reports.waste,
    plugin_manifest.YIELD: _making(plugin_manifest.YIELD, reports.planned_against_actual),
    plugin_manifest.ALLERGEN_MATRIX: _while(
        Feature.SELLING, plugin_manifest.ALLERGEN_MATRIX, reports.allergen_matrix
    ),
    plugin_manifest.HOLDS_READY: holds.ready,
    plugin_manifest.MAKE_NEXT: _making(plugin_manifest.MAKE_NEXT, planning.make_next),
    plugin_manifest.MATERIALS_TO_ORDER: _making(
        plugin_manifest.MATERIALS_TO_ORDER, planning.materials_to_order
    ),
    plugin_manifest.HOURS_AHEAD: _making(plugin_manifest.HOURS_AHEAD, planning.hours_ahead),
    plugin_manifest.COST_TO_MAKE: _making(plugin_manifest.COST_TO_MAKE, planning.cost_to_make),
    plugin_manifest.EXPIRING_SOON: _viewed("expiring", planning.expiring_soon),
    plugin_manifest.SDS_MISSING: _viewed("sds", _sds_missing),
    plugin_manifest.SALES_BY_WEEK: _while(
        Feature.SELLING, plugin_manifest.SALES_BY_WEEK, planning.sales_by_week
    ),
    plugin_manifest.LINK_TASK: tracking.link_task,
    plugin_manifest.COMPLETE_RUN: tracking.complete_run,
    plugin_manifest.RECEIVE_PURCHASE: tracking.receive_purchase,
    plugin_manifest.SHOPIFY_SYNC: _shopify_sync,
    plugin_manifest.SELLING_PLACES: selling_events.selling_places,
    plugin_manifest.SELLING_DETAILS: selling_events.selling_details,
}
