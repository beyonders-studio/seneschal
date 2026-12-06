"""The app's own session, which a page gets for its handoff.

A page runs in Initiative's frame at the app's own origin. Once it has
exchanged Initiative's one-minute handoff, the app sends it a session of its
own: an EdDSA JWT signed with the app's session key, in an HttpOnly cookie
scoped to the app's origin, which the page's later calls carry. It holds what
the handoff said about the member and where the page was opened, and the
organization the community's reference was traded for. The page's theme and
locale ride with it; they come from the message that carried the handoff, and
say how the page looks rather than what it may reach.

A session is for one place (:class:`SessionPlace`): a community as a whole, or
an initiative in it. An MCP client's holds every place its sign-in reaches,
and each of its requests names the one it acts in.

Minting, checking and carrying sessions is the plug-in SDK's
(``initiative_plugin_sdk.web.sessions``): each is taken only the way it was
made to travel, an MCP client's only on the routes the app names as its tools,
and only in a place it holds. What is here is the app's own: its claims'
shape, with the theme and locale.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastapi import Response
from initiative_plugin_sdk import keys as sdk_keys
from initiative_plugin_sdk.web import sessions as sdk_sessions
from initiative_plugin_sdk.web.sessions import (
    BEARER_VIAS,
    PlaceRefused,
    SessionPlace,
    SessionRefused,
)
from starlette.requests import HTTPConnection

__all__ = [
    "BEARER_VIAS",
    "SESSION_LIFETIME",
    "PlaceRefused",
    "SessionClaims",
    "SessionPlace",
    "SessionRefused",
    "Sessions",
    "Theme",
    "Via",
    "load_private_key",
]

#: How long a session lasts. A page whose session ended asks Initiative for a
#: fresh handoff and exchanges it again.
SESSION_LIFETIME = sdk_sessions.SESSION_LIFETIME_SECONDS

Theme = Literal["light", "dark"]

#: How a session was made, which says how it may be presented: ``frame`` (a
#: handoff in Initiative's frame) and ``browser`` (a sign-in at the app's own
#: address) travel in the cookie; ``device`` (a sign-in in the app's phone
#: app) and ``mcp`` (an MCP client's sign-in, :mod:`seneschal_core.mcp`)
#: travel as a Bearer token, and never in the cookie.
Via = sdk_sessions.Via


@dataclass(frozen=True)
class SessionClaims:
    organization_id: int
    community_ref: str
    member_ref: str
    page: str
    initiative_id: int | None
    admin: bool
    permissions: tuple[str, ...]
    theme: Theme | None
    locale: str | None
    via: Via = "frame"


def load_private_key(pem: str) -> ed25519.Ed25519PrivateKey:
    """An Ed25519 private key from a PKCS#8 PEM, which may be written on one
    line with literal ``\\n`` between its lines."""
    key = serialization.load_pem_private_key(pem.replace("\\n", "\n").encode(), password=None)
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        raise ValueError("the session key must be an Ed25519 private key")
    return key


class Sessions:
    """Signs and checks the app's sessions, under the app's own name."""

    def __init__(self, *, app: str, private_key_pem: str, cookie_secure: bool) -> None:
        #: The app's own name (``hoard``).
        self.app = app
        key = load_private_key(private_key_pem)
        #: The plug-in SDK's sessions these are: what the authorization server
        #: for MCP clients mints with (:mod:`seneschal_core.mcp`).
        self.sdk = sdk_sessions.Sessions(
            app=app,
            key=sdk_keys.SigningKey(key, sdk_keys.thumbprint(key.public_key())),
            cookie_secure=cookie_secure,
        )
        self.cookie_name = self.sdk.cookie_name
        self.cookie_secure = cookie_secure

    def mint(
        self,
        place: SessionPlace,
        *,
        theme: Theme | None,
        locale: str | None,
        not_after: int | None = None,
        via: Via = "frame",
    ) -> str:
        """A session for ``place``, for :data:`SESSION_LIFETIME` or until
        ``not_after`` (seconds since the epoch), whichever comes first: a
        session made from a sign-in never outlives the ID token it was made
        from."""
        return self.sdk.mint(
            place, via=via, not_after=not_after, extra={"theme": theme, "locale": locale}
        )

    def set_cookie(self, response: Response, token: str, *, framed: bool) -> None:
        """Send the session in its cookie, kept as long as the session lasts.
        A page Initiative frames is on another site in production, where only
        a secure cookie marked ``None`` is sent. A page opened at the app's own
        address is the top-level site, and its cookie is ``Lax``: it goes with
        the page's own calls and never with another site's."""
        self.sdk.set_cookie(response, token, framed=framed)

    def clear_cookie(self, response: Response, *, framed: bool) -> None:
        """Clear the session's cookie with the attributes :meth:`set_cookie`
        gave it, which a browser needs to match before it lets the cookie go."""
        self.sdk.clear_cookie(response, framed=framed)

    def verify(self, token: str) -> SessionClaims:
        return _claims(self.sdk.verify(token))

    def from_request(
        self,
        connection: HTTPConnection,
        *,
        route: str | None = None,
        mcp_routes: Collection[str] | None = None,
    ) -> SessionClaims:
        """The request's session, taken only the way it was made to travel,
        and an MCP client's only on a route in ``mcp_routes``, in the place
        the request names (:class:`PlaceRefused` for one it does not hold)."""
        return _claims(self.sdk.from_request(connection, route=route, mcp_routes=mcp_routes))

    def places_from_request(
        self,
        connection: HTTPConnection,
        *,
        route: str | None = None,
        mcp_routes: Collection[str] | None = None,
    ) -> tuple[SessionPlace, ...]:
        """Every place the request's session may act in, taken as
        :meth:`from_request` takes it but needing none named: an MCP
        client's every place, any other session's one."""
        return self.sdk.places_from_request(connection, route=route, mcp_routes=mcp_routes).places


def _claims(session: sdk_sessions.SessionClaims) -> SessionClaims:
    theme = session.extra.get("theme")
    locale = session.extra.get("locale")
    return SessionClaims(
        organization_id=session.organization_id,
        community_ref=session.community_ref,
        member_ref=session.member_ref,
        page=session.page,
        initiative_id=session.initiative_id,
        admin=session.admin,
        permissions=session.permissions,
        theme=theme if theme in ("light", "dark") else None,
        locale=locale if isinstance(locale, str) else None,
        via=session.via,
    )
