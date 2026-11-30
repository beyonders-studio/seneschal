"""What Hoard's routes depend on beside the core's (``seneschal_core.api``):
what the page's member may see and do, and Hoard's own refusals.

* :data:`SeesCostsDep`: whether the member holds Hoard's ``costs`` permission
  where the page was opened. Without it, no cost or price is sent, and none is
  taken.
* :data:`AdminDep`: the session of a member who administers the community, or
  403 ``ADMIN_ONLY``.
* :func:`uses`: a router's guard for what an organization may turn off
  (:class:`Feature`): while it is off, a change is refused (409
  ``MAKING_OFF``, ``SELLING_OFF`` or ``KITS_OFF``), and reads go on, so what was recorded
  stays to be seen.

Codes every area may refuse with are :class:`HoardError`. An area's own codes
are a ``StrEnum`` in its router's module, refused through
:func:`~seneschal_core.api.refuse` the same way; pages translate each one.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, Request, status
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import plugin_manifest
from hoard.records import OrganizationSettings
from seneschal_core.api import OrganizationDep, PluginDep, SessionDep, refuse
from seneschal_core.sessions import SessionClaims


class HoardError(StrEnum):
    """Why Hoard refused a request, in any area."""

    #: Only a member who administers the community may do this.
    ADMIN_ONLY = "ADMIN_ONLY"
    #: No such record in the organization.
    NOT_FOUND = "NOT_FOUND"
    #: Initiative could not be asked, or did not answer.
    INITIATIVE_UNAVAILABLE = "INITIATIVE_UNAVAILABLE"
    #: The organization doesn't make things (:attr:`Feature.MAKING`).
    MAKING_OFF = "MAKING_OFF"
    #: The organization doesn't sell things (:attr:`Feature.SELLING`).
    SELLING_OFF = "SELLING_OFF"
    #: The organization doesn't record use by kit (:attr:`Feature.KITS`).
    KITS_OFF = "KITS_OFF"


def _sees_costs(session: SessionDep) -> bool:
    return plugin_manifest.SEE_COSTS in session.permissions


SeesCostsDep = Annotated[bool, Depends(_sees_costs)]


def _admin(session: SessionDep) -> SessionClaims:
    if not session.admin:
        raise refuse(status.HTTP_403_FORBIDDEN, HoardError.ADMIN_ONLY)
    return session


AdminDep = Annotated[SessionClaims, Depends(_admin)]


class Feature(StrEnum):
    """What an organization may turn off, each a setting of its own
    (:class:`~hoard.records.OrganizationSettings`)."""

    #: Bases, recipes and production runs.
    MAKING = "making"
    #: Products, orders, shipments, stores and their listings.
    SELLING = "selling"
    #: Kits, and the uses that record what was used up.
    KITS = "kits"


#: What a change to a feature that is off is refused with.
_OFF = {
    Feature.MAKING: HoardError.MAKING_OFF,
    Feature.SELLING: HoardError.SELLING_OFF,
    Feature.KITS: HoardError.KITS_OFF,
}

#: The methods that change nothing, which a feature that is off still answers.
_READS = frozenset({"GET", "HEAD", "OPTIONS"})


async def is_on(db: AsyncSession, feature: Feature) -> bool:
    """Whether the organization has ``feature`` on: its default before it
    has any settings."""
    found = (await db.exec(select(col(getattr(OrganizationSettings, feature.value))))).first()
    if found is None:
        return bool(OrganizationSettings.model_fields[feature.value].default)
    return bool(found)


def uses(feature: Feature) -> Callable[..., Awaitable[None]]:
    """A router's guard: refuse a change (409) while the organization has
    ``feature`` off. A read goes on."""

    async def guard(request: Request, plugin: PluginDep, organization: OrganizationDep) -> None:
        if request.method in _READS:
            return
        async with plugin.database.organization_session(organization.id) as db:
            on = await is_on(db, feature)
        if not on:
            raise refuse(status.HTTP_409_CONFLICT, _OFF[feature])

    return guard
