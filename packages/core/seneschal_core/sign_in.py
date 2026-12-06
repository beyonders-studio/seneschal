"""Sign in with Initiative: a person opens the app at its own address.

Inside Initiative a page is framed and handed off (:mod:`seneschal_core.auth`).
At the app's own address nobody frames it, so the app signs the person in with
their Initiative account through OpenID Connect's authorization code flow, with
Initiative as the provider and the app's server as the client:

1. ``GET /auth/sign-in/start`` keeps a ``state``, a ``nonce`` and a PKCE
   verifier in a short sealed cookie and sends the person to Initiative's
   authorize page.
2. They sign in to Initiative, once for their whole account.
3. Initiative sends them back to ``GET /auth/sign-in/return`` with a code. The
   app spends it with its own key and checks the ID token, which names every
   community where they may open the app, each with its **places**: the
   community as a whole, and each initiative they may open it in. A community
   as a whole is a place only for its admins, as a handoff's page is.
4. They get a **renewal**, and the app's session in their one place, lasting
   no longer than the ID token. With several places they pick one in the app
   (``POST /auth/place``), and may switch to another the same way.

**A renewal is spent once.** It is a random secret, sealed with the
organization its chain lives in and the place it keeps open, and kept only as
its SHA-256 in ``sign_ins``, with Initiative's refresh token sealed beside it.
``sign_ins`` is an organization's table like every other: a chain lives in the
organization it was opened in, the first place's, whatever the sign-in reaches
later, and is spent in a session for that organization. Erasing it ends the
chain. ``POST /auth/refresh`` spends it: the
row is claimed in one statement, Initiative is asked again, and a new row takes
its place in the sign-in's chain. A renewal presented again after it was
renewed ends the whole chain. The chain is the plug-in SDK's
(``initiative_plugin_sdk.web.renewals``): the claim is committed before
Initiative is asked and given back when it does not answer, and a chain ended
while a renewal asks writes no renewal after it.
Every renewal answers every place the person may open the app in as it stands
then, and a session opens only in one of those: a place the client picks is
opened only when that answer holds it. Leaving a community or an initiative, a
changed role and an uninstall each close that place; signing out of
Initiative, Initiative's own longest sign-in and reaching no place at all end
the app's sign-in. A renewal not used for :data:`BROWSER_IDLE` ends on its own.

``POST /auth/sign-out`` ends the chain and clears the cookies. It signs the
person out of the app, not out of Initiative.

**A phone app signs in the same way, through the system browser.** It starts
the sign-in with ``client=device``, its own PKCE challenge, its own ``state``
and its install's id. Once the person is admitted, the app opens a device
sign-in for that install (ending the install's earlier one), and sends the
browser back to the app (``<scheme>://sign-in/callback``) with a code: sealed,
good for :data:`DEVICE_CODE_LIFETIME`, spent at the first attempt. The app
spends it at ``POST /auth/device/token`` with its verifier and install, and
gets a session it sends as a Bearer token and a renewal it keeps itself, which
``POST /auth/device/refresh`` spends as the browser's is spent, and
``POST /auth/device/place`` spends to switch place. A device's renewal is bound
to its install: presented from another, or at the browser's route, it ends the
sign-in.

**An MCP client signs in the same way too**, as an OAuth client of the app,
whose authorization server is the plug-in SDK's (:func:`mcp_authorization`):
its authorize request starts the sign-in with ``client=mcp``, and once the
person is admitted the browser goes back to the client's own redirect URI with
a code the client spends at the app's token endpoint. Its renewal is its
refresh token, bound to the client it was made for, and its session holds
every place; each of its calls names the one it acts in.

The renewal travels in an HttpOnly cookie sent only to ``/api/v1/auth``, so no
other call carries it. Every answer here is ``no-store``. A renewal that is
refused clears both cookies and says only ``SIGN_IN_ENDED``.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlencode

import jwt
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from initiative_plugin_sdk.tokens import IdTokenClaims
from initiative_plugin_sdk.web import oauth as sdk_oauth
from initiative_plugin_sdk.web import renewals as sdk_renewals
from initiative_plugin_sdk.web import sealing as sdk_sealing
from initiative_plugin_sdk.web.sealing import Unsealable
from pydantic import BaseModel
from pydantic import Field as BodyField

from seneschal_core import organizations
from seneschal_core.api import ErrorCode, Plugin, PluginDep, refuse
from seneschal_core.auth import Me, Place, me_for, place_read
from seneschal_core.initiative import TokenRefused
from seneschal_core.initiative_api import GrantRefused, InitiativeUnavailable
from seneschal_core.migrations import isolate
from seneschal_core.organizations import CommunityStatus, Organization
from seneschal_core.sessions import SessionPlace, Via

logger = logging.getLogger(__name__)

#: Where every app serves its API.
API_PREFIX = "/api/v1"
#: The routes, under :data:`API_PREFIX`.
START_PATH = "/auth/sign-in/start"
RETURN_PATH = "/auth/sign-in/return"
#: Initiative's authorize page, on the deployment's own address.
AUTHORIZE_PATH = "/oauth/authorize"
#: How long a person has to sign in to Initiative and come back.
PENDING_LIFETIME = timedelta(minutes=10)
#: How long a renewal from a browser stays good unused.
BROWSER_IDLE = timedelta(days=30)
#: How long a renewal from a phone app stays good unused.
DEVICE_IDLE = timedelta(days=90)
#: How long a phone app has to spend the code the browser brings it back with.
DEVICE_CODE_LIFETIME = timedelta(minutes=2)
#: Where the system browser hands a phone app its code, under its own scheme.
DEVICE_CALLBACK = "sign-in/callback"
#: The kinds of client a sign-in is made for: a browser at the app's own
#: address, a phone app, and an MCP client.
CLIENTS = ("browser", "device", "mcp")
#: A PKCE challenge (S256, base64url) and the verifier that answers it.
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
#: An install's id and a phone app's own state.
_INSTALL = re.compile(r"^[A-Za-z0-9-]{8,64}$")
_STATE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
#: How long an ended chain's rows are kept before they are deleted.
KEEP_ENDED = timedelta(days=30)
#: The longest user agent kept beside a sign-in.
USER_AGENT_LIMIT = 512

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def issuer_for(public_api_url: str) -> str:
    """The deployment's own address, which issues its ID tokens, from its
    public API address (``https://initiative.example.com/api/v1``)."""
    return public_api_url.rstrip("/").removesuffix(API_PREFIX)


# --- sealing -----------------------------------------------------------------


class Sealer:
    """Seals what the app hands out and must read back unchanged: AES-256-GCM,
    under a key derived for each use from the app's sealing secret, so a value
    sealed for one use is never read as another's (the plug-in SDK's)."""

    def __init__(self, secret: str) -> None:
        #: The plug-in SDK's sealer this is.
        self.sdk = sdk_sealing.Sealer(secret, namespace="seneschal")

    def seal(self, use: str, payload: Mapping[str, Any]) -> str:
        return self.sdk.seal(use, payload)

    def unseal(self, use: str, sealed: str, *, max_age: timedelta | None = None) -> dict[str, Any]:
        return self.sdk.unseal(
            use, sealed, max_age=max_age.total_seconds() if max_age is not None else None
        )


# --- the chain of renewals -----------------------------------------------------


_CLIENT_CHECK = "client IN (" + ", ".join(f"'{client}'" for client in CLIENTS) + ")"


def create_table() -> None:
    """Make the ``sign_ins`` table, an organization's table, as it first was."""
    moment = sa.DateTime(timezone=True)
    op.create_table(
        "sign_ins",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("initiative_refresh", sa.Text(), nullable=False),
        sa.Column("member_ref", sa.Text(), nullable=False),
        sa.Column("client", sa.Text(), nullable=False),
        sa.Column("install_id", sa.Text(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("started_at", moment, nullable=False),
        sa.Column("created_at", moment, nullable=False),
        sa.Column("expires_at", moment, nullable=False),
        sa.Column("revoked_at", moment, nullable=True),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_sign_ins_parent"),
        sa.CheckConstraint(_CLIENT_CHECK, name="ck_sign_ins_client"),
    )
    isolate("sign_ins")
    op.create_index("ix_sign_ins_parent_id", "sign_ins", ["parent_id"])


def allow_clients() -> None:
    """Let ``sign_ins`` hold a sign-in for each of :data:`CLIENTS`, in a table
    an earlier :func:`create_table` made for fewer."""
    op.drop_constraint("ck_sign_ins_client", "sign_ins", type_="check")
    op.create_check_constraint("ck_sign_ins_client", "sign_ins", _CLIENT_CHECK)


def drop_table() -> None:
    op.drop_table("sign_ins")


def adopt_renewal_chains() -> None:
    """Give ``sign_ins`` the columns the plug-in SDK's renewal chains kept for
    one community: the member as ``subject``, the install or fingerprint as
    ``client_key``, and the initiative the sign-in opened the app in."""
    op.alter_column("sign_ins", "member_ref", new_column_name="subject")
    op.alter_column("sign_ins", "install_id", new_column_name="client_key")
    op.add_column("sign_ins", sa.Column("initiative_id", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        "ck_sign_ins_revoked_together",
        "sign_ins",
        "(revoked_at IS NULL) = (revoked_reason IS NULL)",
    )


def drop_renewal_chains() -> None:
    """Undo :func:`adopt_renewal_chains`."""
    op.drop_constraint("ck_sign_ins_revoked_together", "sign_ins", type_="check")
    op.drop_column("sign_ins", "initiative_id")
    op.alter_column("sign_ins", "client_key", new_column_name="install_id")
    op.alter_column("sign_ins", "subject", new_column_name="member_ref")


#: Every sign-in's chain of renewals, in ``sign_ins``, each in the
#: organization it was opened in.
CHAINS = sdk_renewals.RenewalChains(
    table="sign_ins", tenant="organization_id", idle=BROWSER_IDLE, keep_ended=KEEP_ENDED
)


def create_chains() -> None:
    """Make ``sign_ins`` the plug-in SDK's table of renewal chains, one for
    every sign-in to a whole account, as an organization's table: a chain
    lives in the organization it was opened in."""
    moment = sa.DateTime(timezone=True)
    op.create_table(
        "sign_ins",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("initiative_refresh", sa.Text(), nullable=False),
        sa.Column("sign_in", sa.Text(), nullable=False),
        sa.Column("client", sa.Text(), nullable=False),
        sa.Column("client_key", sa.Text(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("started_at", moment, nullable=False),
        sa.Column("created_at", moment, nullable=False),
        sa.Column("expires_at", moment, nullable=False),
        sa.Column("revoked_at", moment, nullable=True),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_sign_ins_parent"),
        sa.CheckConstraint(_CLIENT_CHECK, name="ck_sign_ins_client"),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)", name="ck_sign_ins_revoked_together"
        ),
    )
    isolate("sign_ins")
    op.create_index("ix_sign_ins_parent_id", "sign_ins", ["parent_id"])
    op.create_index(
        "ix_sign_ins_client",
        "sign_ins",
        ["client", "client_key"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class SignInEnded(Exception):
    """The renewal is spent, ended or not the app's: the person signs in again."""


#: A place by the app's ids for it: its organization, and its initiative or
#: None for the community as a whole.
type Where = tuple[int, int | None]


@dataclass(frozen=True)
class Reach:
    """Every place a sign-in may open the app in now, as Initiative answered,
    and the organizations they are in."""

    admitted: sdk_oauth.Admitted
    organizations: Mapping[int, Organization]

    def place(self, where: Where | None) -> SessionPlace | None:
        """The place ``where`` names, when the sign-in reaches it; failing
        that, its only place, when it has just one."""
        places = self.admitted.places
        found = next(
            (place for place in places if (place.organization_id, place.initiative_id) == where),
            None,
        )
        return found or (places[0] if len(places) == 1 else None)

    def places(self) -> list[Place]:
        return [place_read(place) for place in self.admitted.places]


@dataclass(frozen=True)
class Renewed:
    reach: Reach
    #: The organization the chain lives in.
    home: int
    #: The place the spent renewal kept open, if it kept one.
    named: Where | None
    #: The new renewal's secret, which :func:`seal_renewal` seals with its place.
    secret: str


# --- the client of Initiative ------------------------------------------------


class SignIn:
    """The app's Sign in with Initiative: where it sends people, where they
    come back, and how it seals what it hands them."""

    def __init__(
        self,
        *,
        app: str,
        issuer: str,
        app_origin: str,
        sealing_key: str,
        cookie_secure: bool,
        device_scheme: str | None = None,
    ) -> None:
        #: The deployment's own address, which issues the ID tokens.
        self.issuer = issuer.rstrip("/")
        #: Where people's browsers reach the app, which issues what it hands
        #: an MCP client.
        self.app_origin = app_origin.rstrip("/")
        #: The manifest's ``return_path`` on the app's origin, exactly.
        self.redirect_uri = f"{self.app_origin}{API_PREFIX}{RETURN_PATH}"
        self.sealer = Sealer(sealing_key)
        self.cookie_secure = cookie_secure
        self.pending_cookie = f"{app}_sign_in"
        self.renewal_cookie = f"{app}_renew"
        #: The phone app's URL scheme (``hoard``), where the system browser
        #: hands it its code; None when the app has no phone app.
        self.device_scheme = device_scheme

    def device_callback(self, params: Mapping[str, str]) -> str:
        return f"{self.device_scheme}://{DEVICE_CALLBACK}?{urlencode(params)}"

    def authorize_url(
        self, *, client_id: str, state: str, nonce: str, verifier: str, extra: Mapping[str, str]
    ) -> str:
        query = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": self.redirect_uri,
                "scope": "openid",
                "state": state,
                "nonce": nonce,
                "code_challenge": _s256(verifier),
                "code_challenge_method": "S256",
                **extra,
            }
        )
        return f"{self.issuer}{AUTHORIZE_PATH}?{query}"

    def set_renewal(self, response: Response, renewal: str) -> None:
        response.set_cookie(
            self.renewal_cookie,
            renewal,
            max_age=int(BROWSER_IDLE.total_seconds()),
            httponly=True,
            secure=self.cookie_secure,
            samesite="lax",
            path=f"{API_PREFIX}/auth",
        )

    def clear_renewal(self, response: Response) -> None:
        response.delete_cookie(
            self.renewal_cookie, httponly=True, secure=self.cookie_secure, path=f"{API_PREFIX}/auth"
        )

    def set_pending(self, response: Response, pending: str) -> None:
        response.set_cookie(
            self.pending_cookie,
            pending,
            max_age=int(PENDING_LIFETIME.total_seconds()),
            httponly=True,
            secure=self.cookie_secure,
            # Initiative sends the person back by a top-level navigation,
            # which carries a Lax cookie.
            samesite="lax",
            path=f"{API_PREFIX}/auth/sign-in",
        )

    def clear_pending(self, response: Response) -> None:
        response.delete_cookie(
            self.pending_cookie,
            httponly=True,
            secure=self.cookie_secure,
            path=f"{API_PREFIX}/auth/sign-in",
        )


def _offered(plugin: Plugin) -> SignIn:
    if plugin.sign_in is None:
        raise refuse(status.HTTP_404_NOT_FOUND, ErrorCode.SIGN_IN_NOT_OFFERED)
    return plugin.sign_in


def _local(path: str | None) -> str:
    """``path`` when it is one of the app's own pages, else the app's front."""
    if (
        not path
        or len(path) > 2048
        or not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or any(ord(ch) < 0x20 for ch in path)
        or path.startswith(f"{API_PREFIX}/")
    ):
        return "/"
    return path


def _user_agent(request: Request) -> str | None:
    agent = request.headers.get("user-agent")
    return agent[:USER_AGENT_LIMIT] if agent else None


async def _verified(plugin: Plugin, answer: Mapping[str, Any], nonce: str | None) -> IdTokenClaims:
    id_token = answer.get("id_token")
    if not isinstance(id_token, str) or not isinstance(answer.get("refresh_token"), str):
        raise TokenRefused("the answer carries no ID token or refresh token")
    return await plugin.initiative.verify_id_token(
        id_token, issuer=_offered(plugin).issuer, nonce=nonce
    )


async def _reach(plugin: Plugin, claims: IdTokenClaims) -> Reach:
    """Every place an ID token lets the person open the app in: each community
    traded for its organization and its status recorded, leaving out one that
    reaches nothing, and a community as a whole for anyone but its admins."""
    found: dict[str, Organization] = {}
    async with plugin.database.session() as db:
        for community in claims.communities:
            if community.plugin_install_id is None:
                continue
            organization_id = await organizations.organization_for(
                db,
                community_ref=community.community_ref,
                plugin_install_id=community.plugin_install_id,
            )
            await organizations.set_status(
                db, organization_id, CommunityStatus(community.community_status)
            )
            organization = await organizations.get(db, organization_id)
            if organization is not None and organization.available:
                found[community.community_ref] = organization
        await db.commit()
    admitted = sdk_oauth.Admitted.of(
        claims, organizations={ref: org.id for ref, org in found.items()}, renewal=""
    )
    # A community-level page reaches every initiative the app is placed in.
    places = tuple(
        place for place in admitted.places if place.initiative_id is not None or place.admin
    )
    return Reach(
        admitted=replace(admitted, places=places),
        organizations={organization.id: organization for organization in found.values()},
    )


def seal_renewal(sign_in: SignIn, home: int, secret: str, place: SessionPlace | None) -> str:
    """A renewal to hand out, of a chain living in the organization ``home``,
    keeping ``place`` open, or none until one is picked."""
    where = None if place is None else [place.organization_id, place.initiative_id]
    return sign_in.sealer.seal("renewal", {"o": home, "t": secret, "p": where})


def _unseal_renewal(sign_in: SignIn, renewal: str) -> tuple[int, str, Where | None]:
    """The organization a renewal's chain lives in, its secret, and the place
    it keeps open; :class:`SignInEnded` for one that is not the app's."""
    try:
        sealed = sign_in.sealer.unseal("renewal", renewal)
        where = sealed["p"]
        named = (
            None if where is None else (int(where[0]), None if where[1] is None else int(where[1]))
        )
        return int(sealed["o"]), str(sealed["t"]), named
    except (Unsealable, KeyError, IndexError, TypeError, ValueError):
        raise SignInEnded from None


async def _spend(plugin: Plugin, key: str, until: datetime) -> bool:
    """Record ``key`` as spent until ``until``: true the first time, false
    after. Kept in the record of spent tokens, which names no organization:
    a pending sign-in or a code is spent before anything it carries is read."""
    async with plugin.database.session() as db:
        first = (
            await db.execute(
                sa.text("SELECT spend_token(:jti, :until)"), {"jti": key, "until": until}
            )
        ).scalar_one()
        await db.commit()
    return bool(first)


async def open_chain(
    plugin: Plugin,
    home: int,
    sign_in_id: str,
    initiative_refresh: str,
    *,
    client: str,
    user_agent: str | None,
    client_key: str | None = None,
) -> str:
    """Start the chain of the sign-in ``sign_in_id`` (the ID token's) in the
    organization ``home``, and answer its first renewal's secret. A phone
    app's install signing in anew there ends its earlier sign-in
    (``replaced``)."""
    sign_in = _offered(plugin)
    async with plugin.database.organization_session(home) as db:
        if client == "device" and client_key is not None:
            await CHAINS.replace(db, client=client, client_key=client_key)
        secret = await CHAINS.open(
            db,
            tenant_id=home,
            sign_in=sign_in_id,
            initiative_refresh=sign_in.sealer.seal("initiative-refresh", {"t": initiative_refresh}),
            client=client,
            client_key=client_key,
            user_agent=user_agent,
            idle=DEVICE_IDLE if client == "device" else BROWSER_IDLE,
        )
        await db.commit()
    return secret


async def renew(
    plugin: Plugin,
    renewal: str,
    *,
    user_agent: str | None,
    client: str = "browser",
    client_key: str | None = None,
) -> Renewed:
    """Spend ``renewal``, made for ``client`` (a device's for its install,
    an MCP client's for its fingerprint, as ``client_key``): ask Initiative
    again, and answer every place the sign-in reaches now. A renewal presented
    by another kind of client, or from another, ends its sign-in. Raises
    :class:`SignInEnded` when the person must sign in again, among them one
    who reaches no place, and
    :class:`~seneschal_core.initiative_api.InitiativeUnavailable` when
    Initiative did not answer, or another presentation of the renewal is still
    being renewed, leaving the renewal as it was."""
    sign_in = _offered(plugin)
    home, secret, named = _unseal_renewal(sign_in, renewal)

    async def ask(claimed: sdk_renewals.Claimed) -> tuple[str, str, Reach]:
        # Initiative not answering raises InitiativeUnavailable, which gives
        # the renewal back; anything that is the sign-in's end ends its chain.
        try:
            initiative_refresh = sign_in.sealer.unseal(
                "initiative-refresh", claimed.initiative_refresh
            )["t"]
            answer = await plugin.api.grant(
                {"grant_type": "refresh_token", "refresh_token": initiative_refresh}
            )
            claims = await _verified(plugin, answer, nonce=None)
        except (GrantRefused, TokenRefused, Unsealable, KeyError) as exc:
            logger.info("a sign-in ended at renewal: %s", type(exc).__name__)
            raise sdk_renewals.SignInEnded("ended") from None
        reach = await _reach(plugin, claims)
        if not reach.admitted.places:
            logger.info("a sign-in ended at renewal: it reaches no place")
            raise sdk_renewals.SignInEnded("ended")
        refresh = sign_in.sealer.seal("initiative-refresh", {"t": answer["refresh_token"]})
        return refresh, claims.sign_in, reach

    try:
        renewed = await CHAINS.renew(
            lambda: plugin.database.organization_session(home),
            secret,
            client=client,
            client_key=client_key,
            ask=ask,
            user_agent=user_agent,
            idle=DEVICE_IDLE if client == "device" else BROWSER_IDLE,
        )
    except sdk_renewals.RenewalUnavailable:
        # Another presentation of the same renewal is still asking Initiative:
        # the renewal stands, to be presented again once that one finishes.
        raise InitiativeUnavailable("the renewal is being renewed") from None
    except sdk_renewals.SignInEnded:
        raise SignInEnded from None
    return Renewed(reach=renewed.answer, home=home, named=named, secret=renewed.renewal)


async def end(
    plugin: Plugin, renewal: str, *, reason: sdk_renewals.EndReason = "signed_out"
) -> None:
    """End the sign-in ``renewal`` belongs to, wherever its chain has got to:
    the person signed out, or (``misused``) a code for it was presented wrongly."""
    try:
        home, secret, _ = _unseal_renewal(_offered(plugin), renewal)
    except SignInEnded:
        return
    async with plugin.database.organization_session(home) as db:
        if await CHAINS.end(db, secret, reason=reason):
            await db.commit()


def _mint(plugin: Plugin, reach: Reach, place: SessionPlace, via: Via) -> tuple[str, Me]:
    """A session in ``place``, lasting no longer than Initiative's ID token,
    and who it is for."""
    token = plugin.sessions.mint(
        place, theme=None, locale=None, not_after=reach.admitted.expires_at, via=via
    )
    organization = reach.organizations[place.organization_id]
    return token, me_for(plugin.sessions.verify(token), organization)


# --- MCP clients -----------------------------------------------------------------


class _McpSignIns:
    """The app's sign-in as the plug-in SDK's authorization server for MCP
    clients takes it: the same start, return, renewals and end as everyone's."""

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin

    def start(self, request: Request, pending: Mapping[str, Any]) -> RedirectResponse:
        return send_to_initiative(self.plugin, {**pending, "next": "/"})

    async def renew(
        self, renewal: str, *, client_key: str, user_agent: str | None
    ) -> sdk_oauth.Admitted:
        try:
            renewed = await renew(
                self.plugin, renewal, user_agent=user_agent, client="mcp", client_key=client_key
            )
        except SignInEnded:
            raise sdk_oauth.SignInEnded("ended") from None
        except InitiativeUnavailable:
            raise sdk_oauth.RenewalUnavailable from None
        return replace(
            renewed.reach.admitted,
            renewal=seal_renewal(_offered(self.plugin), renewed.home, renewed.secret, None),
        )

    async def end(self, renewal: str, *, misused: bool) -> None:
        await end(self.plugin, renewal, reason="misused" if misused else "signed_out")

    async def spend(self, key: str, *, until: int) -> bool:
        return await _spend(self.plugin, key, datetime.fromtimestamp(until, UTC))


def mcp_authorization(plugin: Plugin) -> sdk_oauth.McpAuthorization:
    """The app as the authorization server its MCP clients sign in through,
    minting their sessions with the app's session key."""
    sign_in = _offered(plugin)
    return sdk_oauth.McpAuthorization(
        origin=sign_in.app_origin,
        sessions=plugin.sessions.sdk,
        sealer=sign_in.sealer.sdk,
        sign_ins=_McpSignIns(plugin),
        mcp_path=f"{API_PREFIX}/mcp",
        oauth_path=f"{API_PREFIX}/auth/oauth",
    )


# --- routes ------------------------------------------------------------------

router = APIRouter(prefix="/auth", tags=["auth"])


def _back(sign_in: SignIn, path: str, error: str | None = None) -> RedirectResponse:
    """Send the person to ``path`` on the app, or to its front saying why
    they could not sign in, and forget the sign-in that was pending."""
    target = path if error is None else f"/?{urlencode({'sign_in_error': error})}"
    response = RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER, headers=_NO_STORE)
    sign_in.clear_pending(response)
    return response


def _back_to_device(sign_in: SignIn, params: Mapping[str, str]) -> RedirectResponse:
    """Send the system browser back to the phone app with ``params``: its
    code and state, or why it could not sign in."""
    response = RedirectResponse(
        sign_in.device_callback(params), status_code=status.HTTP_303_SEE_OTHER, headers=_NO_STORE
    )
    sign_in.clear_pending(response)
    return response


class SignInOffer(BaseModel):
    """Which sign-ins the app offers at its own address. A phone app reads it
    to know a server is the app it is for before it signs in there."""

    app: str
    browser: bool
    device: bool


@router.get("/sign-in")
async def read_sign_in_offer(plugin: PluginDep) -> SignInOffer:
    """The app, and whether people may sign in to it in a browser and from
    its phone app."""
    sign_in = plugin.sign_in
    return SignInOffer(
        app=plugin.sessions.app,
        browser=sign_in is not None,
        device=sign_in is not None and sign_in.device_scheme is not None,
    )


@router.get(
    "/sign-in/start",
    include_in_schema=False,
    responses={404: {"description": "SIGN_IN_NOT_OFFERED"}},
)
async def start_sign_in(
    plugin: PluginDep,
    next: Annotated[str | None, Query(max_length=2048)] = None,
    client: Annotated[str, Query(pattern="^(browser|device)$")] = "browser",
    challenge: Annotated[str | None, Query(max_length=43)] = None,
    state: Annotated[str | None, Query(max_length=128)] = None,
    install: Annotated[str | None, Query(max_length=64)] = None,
) -> RedirectResponse:
    """Send the person to Initiative to sign in, and back to ``next`` after;
    or, for the phone app (``client=device``), back to the app with a code
    its ``challenge`` binds, for its ``install``, carrying its ``state``."""
    sign_in = _offered(plugin)
    pending: dict[str, Any] = {"next": _local(next), "client": client}
    if client == "device":
        if (
            sign_in.device_scheme is None
            or not _CHALLENGE.fullmatch(challenge or "")
            or not _STATE.fullmatch(state or "")
            or not _INSTALL.fullmatch(install or "")
        ):
            raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
        pending |= {"challenge": challenge, "device_state": state, "install": install}
    return send_to_initiative(plugin, pending)


def send_to_initiative(plugin: Plugin, pending: Mapping[str, Any]) -> RedirectResponse:
    """Send the person to Initiative's authorize page, keeping ``pending``
    (where to go after, and for which client) for their return. An MCP
    client's name and host go with it, for Initiative's consent page."""
    sign_in = _offered(plugin)
    oidc_state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    response = RedirectResponse(
        sign_in.authorize_url(
            client_id=plugin.initiative.public_id,
            state=oidc_state,
            nonce=nonce,
            verifier=verifier,
            extra=sdk_oauth.McpAuthorization.consent_params(pending),
        ),
        status_code=status.HTTP_303_SEE_OTHER,
        headers=_NO_STORE,
    )
    sign_in.set_pending(
        response,
        sign_in.sealer.seal(
            "pending", {**pending, "state": oidc_state, "nonce": nonce, "verifier": verifier}
        ),
    )
    return response


@router.get("/sign-in/return", include_in_schema=False)
async def finish_sign_in(request: Request, plugin: PluginDep) -> RedirectResponse:
    """Where Initiative sends the person back: spend the code, admit them,
    and give them a renewal, and a session when they have one place; or, for
    the phone app or an MCP client, send the browser back to it with a code
    for them."""
    sign_in = _offered(plugin)
    params = request.query_params
    try:
        pending = sign_in.sealer.unseal(
            "pending", request.cookies.get(sign_in.pending_cookie, ""), max_age=PENDING_LIFETIME
        )
    except Unsealable:
        return _back(sign_in, "/", ErrorCode.SIGN_IN_EXPIRED)
    next_path = _local(pending.get("next"))
    device = pending.get("client") == "device" and sign_in.device_scheme is not None
    mcp = sdk_oauth.McpAuthorization.is_for_mcp_client(pending)
    client = "device" if device else "mcp" if mcp else "browser"

    def fail(code: str) -> RedirectResponse:
        if device:
            return _back_to_device(
                sign_in, {"error": code, "state": str(pending.get("device_state", ""))}
            )
        if mcp:
            response = mcp_authorization(plugin).refused(
                pending,
                "temporarily_unavailable"
                if code == ErrorCode.INITIATIVE_UNAVAILABLE
                else "access_denied",
                code,
            )
            sign_in.clear_pending(response)
            return response
        return _back(sign_in, next_path, code)

    # RFC 9207: Initiative names itself on every answer, refusals too, so an
    # answer naming nobody is not Initiative's.
    if params.get("iss") != sign_in.issuer or not secrets.compare_digest(
        params.get("state", ""), str(pending.get("state", ""))
    ):
        return fail(ErrorCode.SIGN_IN_FAILED)
    # A pending sign-in comes back once: Initiative is asked only the first time.
    if not await _spend(
        plugin, f"sign-in:{pending['state']}", datetime.now(UTC) + PENDING_LIFETIME
    ):
        return fail(ErrorCode.SIGN_IN_EXPIRED)
    if params.get("error") is not None:
        cancelled = params.get("error") == "access_denied"
        return fail(ErrorCode.SIGN_IN_CANCELLED if cancelled else ErrorCode.SIGN_IN_FAILED)
    code = params.get("code")
    if not code:
        return fail(ErrorCode.SIGN_IN_FAILED)
    try:
        answer = await plugin.api.grant(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": sign_in.redirect_uri,
                "code_verifier": str(pending.get("verifier", "")),
            }
        )
        claims = await _verified(plugin, answer, nonce=str(pending.get("nonce", "")))
    except InitiativeUnavailable:
        return fail(ErrorCode.INITIATIVE_UNAVAILABLE)
    except (GrantRefused, TokenRefused):
        return fail(ErrorCode.SIGN_IN_FAILED)
    reach = await _reach(plugin, claims)
    if not reach.admitted.places:
        return fail(ErrorCode.NO_PLACE)
    # The client a device's or an MCP client's sign-in is bound to.
    client_key: str | None = None
    if device:
        client_key = str(pending["install"])
    elif mcp:
        client_key = str(pending["client_key"])
    # The chain lives in the first place's organization.
    home = reach.admitted.places[0].organization_id
    secret = await open_chain(
        plugin,
        home,
        claims.sign_in,
        str(answer["refresh_token"]),
        client=client,
        user_agent=_user_agent(request),
        client_key=client_key,
    )
    if device:
        device_code = sign_in.sealer.seal(
            "device-code",
            {
                "jti": secrets.token_urlsafe(16),
                "renewal": seal_renewal(sign_in, home, secret, None),
                "challenge": pending["challenge"],
                "install": pending["install"],
            },
        )
        return _back_to_device(
            sign_in, {"code": device_code, "state": str(pending["device_state"])}
        )
    if mcp:
        response = mcp_authorization(plugin).signed_in(
            pending, renewal=seal_renewal(sign_in, home, secret, None)
        )
        sign_in.clear_pending(response)
        return response
    response = _back(sign_in, next_path)
    place = reach.place(None)
    if place is not None:
        token, _ = _mint(plugin, reach, place, "browser")
        plugin.sessions.set_cookie(response, token, framed=False)
    sign_in.set_renewal(response, seal_renewal(sign_in, home, secret, place))
    return response


class SignedIn(BaseModel):
    """Where a person signed in at the app's own address stands: their session
    in the place it is open in (``me``), none until they pick one, and every
    place they may open the app in."""

    me: Me | None
    places: list[Place]


class PlacePick(BaseModel):
    """A place to open the app in: its organization, and its initiative, or
    null for the community as a whole."""

    organization_id: int
    initiative_id: int | None = None


def _ended(plugin: Plugin, sign_in: SignIn) -> JSONResponse:
    """A refused renewal, answered rather than raised so its cookies are cleared."""
    response = JSONResponse(
        {"detail": ErrorCode.SIGN_IN_ENDED},
        status_code=status.HTTP_401_UNAUTHORIZED,
        headers=_NO_STORE,
    )
    plugin.sessions.clear_cookie(response, framed=False)
    sign_in.clear_renewal(response)
    return response


async def _renew_browser(
    request: Request, response: Response, plugin: Plugin, pick: Where | None
) -> SignedIn | JSONResponse:
    """Spend the browser's renewal, and open its session in ``pick`` when the
    sign-in reaches it, else in the place the renewal kept open, or in its
    only place."""
    sign_in = _offered(plugin)
    response.headers.update(_NO_STORE)
    renewal = request.cookies.get(sign_in.renewal_cookie)
    if not renewal:
        return _ended(plugin, sign_in)
    try:
        renewed = await renew(plugin, renewal, user_agent=_user_agent(request))
    except SignInEnded:
        return _ended(plugin, sign_in)
    except InitiativeUnavailable:
        raise refuse(
            status.HTTP_503_SERVICE_UNAVAILABLE, ErrorCode.INITIATIVE_UNAVAILABLE
        ) from None
    reach = renewed.reach
    place = reach.place(pick or renewed.named)
    me = None
    if place is None:
        plugin.sessions.clear_cookie(response, framed=False)
    else:
        token, me = _mint(plugin, reach, place, "browser")
        plugin.sessions.set_cookie(response, token, framed=False)
    sign_in.set_renewal(response, seal_renewal(sign_in, renewed.home, renewed.secret, place))
    return SignedIn(me=me, places=reach.places())


_RENEWAL_REFUSALS: dict[int | str, dict[str, Any]] = {
    401: {"description": "SIGN_IN_ENDED"},
    404: {"description": "SIGN_IN_NOT_OFFERED"},
    503: {"description": "INITIATIVE_UNAVAILABLE"},
}


@router.post("/refresh", response_model=SignedIn, responses=_RENEWAL_REFUSALS)
async def refresh_session(
    request: Request, response: Response, plugin: PluginDep
) -> SignedIn | JSONResponse:
    """Renew the session of a person who signed in at the app's own address,
    in the place it is open in, and answer every place they may open it in."""
    return await _renew_browser(request, response, plugin, None)


@router.post("/place", response_model=SignedIn, responses=_RENEWAL_REFUSALS)
async def open_place(
    body: PlacePick, request: Request, response: Response, plugin: PluginDep
) -> SignedIn | JSONResponse:
    """Open the session of a person who signed in at the app's own address in
    another place, when Initiative answers that they may open the app there."""
    return await _renew_browser(
        request, response, plugin, (body.organization_id, body.initiative_id)
    )


@router.post("/sign-out", status_code=status.HTTP_204_NO_CONTENT)
async def sign_out(request: Request, plugin: PluginDep) -> Response:
    """End the sign-in at the app's own address, and forget its cookies. The
    person stays signed in to Initiative."""
    sign_in = _offered(plugin)
    renewal = request.cookies.get(sign_in.renewal_cookie)
    if renewal:
        await end(plugin, renewal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers=_NO_STORE)
    plugin.sessions.clear_cookie(response, framed=False)
    sign_in.clear_renewal(response)
    return response


# --- the phone app -----------------------------------------------------------


class DeviceCode(BaseModel):
    """What the phone app sends for the code the browser brought it back with."""

    code: str = BodyField(min_length=1, max_length=4096)
    verifier: str = BodyField(min_length=43, max_length=128)
    install: str = BodyField(min_length=8, max_length=64)


class DeviceRenewal(BaseModel):
    """A phone app's renewal, from its install."""

    renewal: str = BodyField(min_length=1, max_length=1024)
    install: str = BodyField(min_length=8, max_length=64)


class DevicePick(DeviceRenewal, PlacePick):
    """A phone app's renewal, from its install, and the place to open it in."""


class DeviceSession(SignedIn):
    """A phone app's session in the place it is open in, sent as a Bearer
    token until it expires (none until a place is picked), and the renewal
    that renews it, which the app keeps and spends once."""

    session: str | None
    session_expires_at: datetime | None
    renewal: str


async def _renew_device(
    plugin: Plugin, renewal: str, install: str, request: Request, pick: Where | None = None
) -> DeviceSession:
    sign_in = _offered(plugin)
    try:
        renewed = await renew(
            plugin, renewal, user_agent=_user_agent(request), client="device", client_key=install
        )
    except SignInEnded:
        raise refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.SIGN_IN_ENDED) from None
    except InitiativeUnavailable:
        raise refuse(
            status.HTTP_503_SERVICE_UNAVAILABLE, ErrorCode.INITIATIVE_UNAVAILABLE
        ) from None
    reach = renewed.reach
    place = reach.place(pick or renewed.named)
    token = me = expires_at = None
    if place is not None:
        token, me = _mint(plugin, reach, place, "device")
        expires = jwt.decode(token, options={"verify_signature": False})["exp"]
        expires_at = datetime.fromtimestamp(expires, tz=UTC)
    return DeviceSession(
        me=me,
        places=reach.places(),
        session=token,
        session_expires_at=expires_at,
        renewal=seal_renewal(sign_in, renewed.home, renewed.secret, place),
    )


@router.post(
    "/device/token",
    responses={
        400: {"description": "REQUEST_INVALID"},
        401: {"description": "SIGN_IN_FAILED, SIGN_IN_ENDED"},
        404: {"description": "SIGN_IN_NOT_OFFERED"},
        503: {"description": "INITIATIVE_UNAVAILABLE"},
    },
)
async def exchange_device_code(
    body: DeviceCode, request: Request, response: Response, plugin: PluginDep
) -> DeviceSession:
    """Spend the code the system browser brought the phone app back with, and
    answer its session and renewal. Any attempt spends the code: one that does
    not answer its challenge, or comes from another install, also ends the
    sign-in it was for."""
    sign_in = _offered(plugin)
    response.headers.update(_NO_STORE)
    failed = refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.SIGN_IN_FAILED)
    if not _VERIFIER.fullmatch(body.verifier) or not _INSTALL.fullmatch(body.install):
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    try:
        sealed = sign_in.sealer.unseal("device-code", body.code, max_age=DEVICE_CODE_LIFETIME)
        jti, renewal = str(sealed["jti"]), str(sealed["renewal"])
        challenge, install = str(sealed["challenge"]), str(sealed["install"])
    except (Unsealable, KeyError, TypeError, ValueError):
        raise failed from None
    if not await _spend(plugin, f"device-code:{jti}", datetime.now(UTC) + DEVICE_CODE_LIFETIME):
        raise failed
    if not secrets.compare_digest(_s256(body.verifier), challenge) or not secrets.compare_digest(
        body.install, install
    ):
        await end(plugin, renewal)
        raise failed
    return await _renew_device(plugin, renewal, install, request)


@router.post("/device/refresh", responses=_RENEWAL_REFUSALS)
async def refresh_device_session(
    body: DeviceRenewal, request: Request, response: Response, plugin: PluginDep
) -> DeviceSession:
    """Renew a phone app's session in the place it is open in: spend its
    renewal, from its install, and answer every place it may open in."""
    _offered(plugin)
    response.headers.update(_NO_STORE)
    return await _renew_device(plugin, body.renewal, body.install, request)


@router.post("/device/place", responses=_RENEWAL_REFUSALS)
async def open_device_place(
    body: DevicePick, request: Request, response: Response, plugin: PluginDep
) -> DeviceSession:
    """Open a phone app's session in another place, when Initiative answers
    that the person may open the app there."""
    _offered(plugin)
    response.headers.update(_NO_STORE)
    return await _renew_device(
        plugin, body.renewal, body.install, request, (body.organization_id, body.initiative_id)
    )


@router.post("/device/sign-out", status_code=status.HTTP_204_NO_CONTENT)
async def sign_out_device(body: DeviceRenewal, plugin: PluginDep) -> Response:
    """End a phone app's sign-in. The person stays signed in to Initiative."""
    _offered(plugin)
    await end(plugin, body.renewal)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=_NO_STORE)


def phone_app_origins(app_id: str) -> list[str]:
    """The origins a phone app's pages run at, for its release and its dev
    build (``<app_id>.dev``): where its calls to the app's API come from."""
    return [
        f"{scheme}://{app}"
        for app in (app_id, f"{app_id}.dev")
        for scheme in ("https", "capacitor")
    ]
