"""Hoard's API under ``/api/v1``: whether it is up, a page's sign-in, the
jobs it runs in the background, search across its records, and one router per
area, each in its own module of this package. The areas of making, of
selling and of kits refuse a change while the organization has that
turned off (``hoard.api.deps.uses``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from hoard.api import (
    adjustments,
    bases,
    contacts,
    declarations,
    documents,
    emails,
    export,
    files,
    health,
    holds,
    items,
    kits,
    layouts,
    listings,
    lots,
    materials,
    members,
    orders,
    products,
    properties,
    purchases,
    recipes,
    reports,
    runs,
    scans,
    sds,
    settings,
    setups,
    shipments,
    stocktakes,
    stores,
    trace,
    tracking,
    uses,
)
from hoard.api.deps import Feature
from hoard.api.deps import uses as feature_guard
from seneschal_core import jobs, search
from seneschal_core.auth import router as auth_router
from seneschal_core.sign_in import router as sign_in_router

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(auth_router)
router.include_router(sign_in_router)
router.include_router(jobs.router)
router.include_router(search.router)
for area in (
    settings,
    materials,
    items,
    purchases,
    emails,
    adjustments,
    stocktakes,
    contacts,
    reports,
    export,
    members,
    properties,
    layouts,
    tracking,
    declarations,
    setups,
    lots,
    trace,
    holds,
    documents,
    files,
    scans,
    sds,
):
    router.include_router(area.router)
# What an organization may turn off refuses a change while it is off.
for feature, areas in (
    (Feature.MAKING, (bases, recipes, runs)),
    (Feature.SELLING, (products, orders, shipments, stores, listings)),
    (Feature.KITS, (kits, uses)),
):
    for area in areas:
        router.include_router(area.router, dependencies=[Depends(feature_guard(feature))])
# Working out a draft recipe changes nothing: a kit's is worked out too.
router.include_router(recipes.previews)
