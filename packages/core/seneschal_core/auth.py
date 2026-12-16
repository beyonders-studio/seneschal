"""A page's sign-in: Initiative's handoff, exchanged once for the app's session.

1. The page, framed by Initiative, posts that it is ready; Initiative answers
   with a one-minute handoff token, the reader's theme and their locale.
2. The page sends them to ``POST /auth/handoff/exchange``. The app checks the
   token, trades the community's reference for its organization, spends the
   token's ``jti`` so it is taken once, and answers with who is signed in and
   a session cookie.
3. Later calls carry the cookie. ``GET /auth/me`` answers the same as the
   exchange did, with where the organization stands now. When the session has
   ended (401), the page asks Initiative for a fresh handoff.

``GET /auth/places`` answers every place a session may act in, naming none:
an MCP client's every place, which each of its other calls names one of.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, delete
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Field as ModelField
from sqlmodel import SQLModel, col
from sqlmodel.ext.asyncio.session import AsyncSession

from seneschal_core import organizations
from seneschal_core.api import (
    ErrorCode,
    ItemList,
    OrganizationDep,
    PlacesDep,
    Plugin,
    PluginDep,
    SessionDep,
    refuse,
)
from seneschal_core.db import REGISTRY_TABLE
from seneschal_core.initiative import HandoffClaims, TokenRefused
from seneschal_core.organizations import Organization
from seneschal_core.sessions import SessionClaims, SessionPlace, Theme

#: How long a spent ``jti`` is kept past its token's expiry, for clocks that
#: disagree a little. Past it, the token's own expiry refuses it.
JTI_GRACE = timedelta(minutes=5)


class HandoffRedemption(SQLModel, table=True):
    """A page handoff already exchanged, by its ``jti``."""

    __tablename__ = "handoff_redemptions"

    jti: str = ModelField(primary_key=True)
    organization_id: int = ModelField(
        sa_column=Column(
            BigInteger,
            ForeignKey(f"{REGISTRY_TABLE}.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    expires_at: datetime = ModelField(sa_type=DateTime(timezone=True))


class HandoffExchange(BaseModel):
    """What the page sends: the handoff token and how Initiative is drawn."""

    handoff_token: str = Field(min_length=1, max_length=8192)
    theme: Theme | None = None
    locale: str | None = Field(default=None, min_length=1, max_length=35)

    @field_validator("locale")
    @classmethod
    def _locale_tag(cls, value: str | None) -> str | None:
        if value is not None and not all(
            ch.isascii() and (ch.isalnum() or ch == "-") for ch in value
        ):
            raise ValueError("a locale is a language tag")
        return value


class Me(BaseModel):
    """Who is signed in, where the page was opened, and where the
    organization stands."""

    #: The member, by this app's reference for them in the community.
    member_ref: str
    #: The community, by this app's reference for it.
    community_ref: str
    #: The initiative the page was opened in; null for a community-level page.
    initiative_id: int | None
    #: The page that was opened.
    page: str
    #: Whether the member administers the community.
    admin: bool
    #: The app's permissions the member holds where the page was opened.
    permissions: list[str]
    theme: Theme | None
    locale: str | None
    #: Whether the organization reads but changes nothing for now.
    read_only: bool
    #: The plan billing says the community holds; null before any statement.
    plan: str | None


class Place(BaseModel):
    """A place the person may act in: a community as a whole, or an
    initiative in it."""

    #: The app's own id for the community.
    organization_id: int
    #: Known for a place a sign-in reaches; null inside Initiative's frame.
    community_name: str | None
    #: The initiative; null for the community as a whole.
    initiative_id: int | None
    initiative_name: str | None


def place_read(place: SessionPlace) -> Place:
    return Place(
        organization_id=place.organization_id,
        community_name=place.community_name,
        initiative_id=place.initiative_id,
        initiative_name=place.initiative_name,
    )


def me_for(session: SessionClaims, organization: Organization) -> Me:
    return Me(
        member_ref=session.member_ref,
        community_ref=session.community_ref,
        initiative_id=session.initiative_id,
        page=session.page,
        admin=session.admin,
        permissions=list(session.permissions),
        theme=session.theme,
        locale=session.locale,
        read_only=organization.read_only,
        plan=organization.plan,
    )


async def spend_jti(
    db: AsyncSession, jti: str, *, organization_id: int, expires_at: datetime
) -> bool:
    """Record a handoff's ``jti``: true the first time, false after."""
    await db.execute(
        delete(HandoffRedemption).where(
            col(HandoffRedemption.expires_at) < datetime.now(UTC) - JTI_GRACE
        )
    )
    spent = await db.execute(
        insert(HandoffRedemption)
        .values(jti=jti, organization_id=organization_id, expires_at=expires_at)
        .on_conflict_do_nothing(index_elements=["jti"])
        .returning(col(HandoffRedemption.jti))
    )
    return spent.first() is not None


async def admit(plugin: Plugin, claims: HandoffClaims) -> Organization:
    """The organization a person may open the app in, for what Initiative's
    handoff says about them and the place they opened it, spending its
    ``jti`` so it is taken once. Refuses a community-level page to anyone but
    its admins, and a community that reaches nothing."""
    # A community-level page reaches every initiative the app is placed in.
    if claims.initiative_id is None and not claims.admin:
        raise refuse(status.HTTP_403_FORBIDDEN, ErrorCode.COMMUNITY_PAGE_ADMIN_ONLY)
    async with plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db, community_ref=claims.community_ref, plugin_install_id=claims.plugin_install_id
        )
        await db.commit()
    async with plugin.database.organization_session(organization_id) as db:
        if not await spend_jti(
            db, claims.jti, organization_id=organization_id, expires_at=claims.expires_at
        ):
            raise refuse(status.HTTP_409_CONFLICT, ErrorCode.HANDOFF_ALREADY_REDEEMED)
        await organizations.set_status(db, organization_id, claims.community_status)
        await db.commit()
        organization = await organizations.get(db, organization_id)
    if organization is None or not organization.available:
        raise refuse(status.HTTP_403_FORBIDDEN, ErrorCode.COMMUNITY_UNAVAILABLE)
    return organization


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/handoff/exchange",
    responses={
        401: {"description": "INVALID_HANDOFF_TOKEN"},
        403: {"description": "COMMUNITY_PAGE_ADMIN_ONLY or COMMUNITY_UNAVAILABLE"},
        409: {"description": "HANDOFF_ALREADY_REDEEMED"},
    },
)
async def exchange_handoff(body: HandoffExchange, response: Response, plugin: PluginDep) -> Me:
    """Exchange Initiative's page handoff for this app's session cookie."""
    try:
        claims = await plugin.initiative.verify_handoff(body.handoff_token)
    except TokenRefused:
        raise refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.INVALID_HANDOFF_TOKEN) from None
    organization = await admit(plugin, claims)
    place = SessionPlace(
        organization_id=organization.id,
        community_ref=claims.community_ref,
        member_ref=claims.member_ref,
        page=claims.page,
        initiative_id=claims.initiative_id,
        admin=claims.admin,
        permissions=claims.permissions,
    )
    token = plugin.sessions.mint(place, theme=body.theme, locale=body.locale)
    plugin.sessions.set_cookie(response, token, framed=True)
    return me_for(plugin.sessions.verify(token), organization)


@router.get("/me", responses={401: {"description": "NOT_AUTHENTICATED"}})
async def read_me(session: SessionDep, organization: OrganizationDep) -> Me:
    """Who is signed in, for a page that already holds a session."""
    return me_for(session, organization)


@router.get("/places", responses={401: {"description": "NOT_AUTHENTICATED"}})
async def list_places(places: PlacesDep) -> ItemList[Place]:
    """Every place you may act in: a community as a whole, or an initiative in
    it. Each of the other tools acts in one of them, named by its
    organization_id and, inside an initiative, its initiative_id."""
    return ItemList(items=[place_read(place) for place in places])
