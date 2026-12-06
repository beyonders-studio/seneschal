"""Checking what Initiative and its billing sign before an app acts on it.

Initiative signs three kinds of token for an app, each an EdDSA JWT under a key
from the set it publishes at ``<api>/plugin-platform/jwks.json``, issued by
``initiative`` for the app's own audience, ``initiative-plugin:<public id>``:

* the **page handoff** (header ``typ`` ``initiative-handoff+jwt``), which a page
  receives from Initiative over the frame's message bridge and exchanges once
  for the app's own session. It names the member by the app's reference for
  them, the community, the page, the initiative it was opened in, whether the
  member administers the community and the app's permissions they hold there;
* the **context token** (``typ`` ``initiative-context+jwt``, scope
  ``endpoint``) on a call to one of the app's endpoints, naming the endpoint.
  A call another plug-in made through Initiative names that plug-in
  (``act.sub``), whether it acts as the community or for one of its members,
  and the initiative its token is narrowed to; the app takes one only for an
  endpoint it declares public. A call one of the app's actions made names the
  reader who ran it and the item it was run on;
* the **lifecycle token** (the same ``typ``, scope ``lifecycle``) on a call to
  one of the app's hooks, naming the hook.

Every token names one community and its install, and where the community stands.

For a person who opens the app at its own address, Initiative also signs an
**ID token** (Sign in with Initiative, OpenID Connect), under the same keys but
issued by the deployment's own address to the bare public id, with ``typ``
``JWT``: the sign-in, and every community where the person may open the app,
each with the handoff's claims for each of its places.

Billing signs its statement of what a community holds, and Initiative hands it
on unchanged in the ``entitlement`` hook. It is checked against billing's own
key, which reaches the app from the deployment, never from Initiative.

The checking itself is the plug-in SDK's (``initiative_plugin_sdk.tokens`` and
``.statements``), shared with every other plug-in and held to the SDK's
conformance vectors. What is here is the app's own: the shapes the rest of
core reads, and what an app needs beyond them, an install to trade the
community for and permissions it can trust.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx2
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from initiative_plugin_sdk import statements as sdk_statements
from initiative_plugin_sdk import tokens as sdk_tokens
from initiative_plugin_sdk.tokens import TokenRefused

from seneschal_core.organizations import CommunityStatus, Statement

__all__ = [
    "ALGORITHM",
    "CONTEXT_TYPE",
    "HANDOFF_TYPE",
    "ID_TOKEN_TYPE",
    "ISSUER",
    "JWKS_PATH",
    "STATEMENT_ISSUER",
    "STATEMENT_TYPE",
    "ContextClaims",
    "ContextSubject",
    "HandoffClaims",
    "Initiative",
    "StatementRefused",
    "TokenRefused",
    "audience",
]

#: The one algorithm every token and statement is signed with.
ALGORITHM = "EdDSA"
#: Who issues Initiative's tokens.
ISSUER = sdk_tokens.INITIATIVE_ISSUER
#: The header ``typ`` of a page handoff.
HANDOFF_TYPE = sdk_tokens.HANDOFF_TOKEN_TYPE
#: The header ``typ`` of a context or lifecycle token.
CONTEXT_TYPE = sdk_tokens.CONTEXT_TOKEN_TYPE
#: The header ``typ`` of a Sign in with Initiative ID token.
ID_TOKEN_TYPE = sdk_tokens.ID_TOKEN_TYPE
#: Where Initiative publishes its keys, under its API.
JWKS_PATH = "/plugin-platform/jwks.json"

#: The header ``typ`` of billing's statement.
STATEMENT_TYPE = sdk_statements.ENTITLEMENT_STATEMENT_TYPE
#: Who signs statements.
STATEMENT_ISSUER = sdk_statements.ENTITLEMENT_ISSUER

audience = sdk_tokens.audience_for


class StatementRefused(Exception):
    """A statement billing did not sign for this app. ``reason`` is one of the
    SDK's (``no-key``, ``malformed``, ``alg``, ``typ``, ``signature``, ``iss``,
    ``listing``, ``claims``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class HandoffClaims:
    """A page handoff's claims, verified."""

    jti: str
    #: The member, by the app's reference for them in this community.
    member_ref: str
    community_ref: str
    community_status: CommunityStatus
    plugin_install_id: int
    #: The page that was opened.
    page: str
    #: The initiative it was opened in; ``None`` for a community-level page.
    initiative_id: int | None
    #: Whether the member administers the community.
    admin: bool
    #: The app's permissions the member holds where the page was opened.
    permissions: tuple[str, ...]
    expires_at: datetime


@dataclass(frozen=True)
class ContextSubject:
    """The item an action was run on."""

    #: Initiative's kind of item, such as ``task``.
    type: str
    id: int


@dataclass(frozen=True)
class ContextClaims:
    """A context or lifecycle token's claims, verified."""

    jti: str
    community_ref: str
    community_status: CommunityStatus
    plugin_install_id: int
    #: The endpoint a context token was minted for; ``None`` on a lifecycle token.
    endpoint_id: str | None
    #: The hook a lifecycle token was minted for; ``None`` on a context token.
    hook: str | None
    expires_at: datetime
    #: The plug-in that made the call through Initiative, by its public id;
    #: ``None`` for a call Initiative made itself.
    caller: str | None = None
    #: The member a call from another plug-in acts for, by this app's
    #: reference for them; ``None`` when it acts as the community.
    actor: str | None = None
    #: The reader who ran one of the app's actions, by this app's reference
    #: for them.
    viewer: str | None = None
    #: The item an action was run on.
    subject: ContextSubject | None = None
    #: The initiative the call is narrowed to.
    initiative_id: int | None = None

    @property
    def member_ref(self) -> str | None:
        """Who a change the call makes is recorded as made by: the member a
        caller acts for, or the reader who ran an action; ``None`` for the
        community itself."""
        return self.actor or self.viewer


class Initiative:
    """The app's connection to the Initiative deployment it is installed in:
    its tokens and its billing's statements, checked."""

    def __init__(
        self,
        *,
        api_url: str,
        public_id: str,
        listing_uid: str,
        statement_key_pem: str | None,
        http: httpx2.AsyncClient | None = None,
    ) -> None:
        self.public_id = public_id
        self.listing_uid = listing_uid
        self._http = http or httpx2.AsyncClient()
        api = api_url.rstrip("/")
        self._tokens = sdk_tokens.TokenVerifier(
            public_id=public_id,
            base_url=api,
            jwks=sdk_tokens.JwksCache(self._http, path=f"{urlsplit(api).path}{JWKS_PATH}"),
        )
        _check_statement_key(statement_key_pem)
        self._statements = sdk_statements.EntitlementStatements(
            listing_uid=listing_uid, issuer_key_pem=statement_key_pem or ""
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def verify_handoff(self, token: str) -> HandoffClaims:
        """A page handoff's claims, or :class:`TokenRefused`. Whether it was
        already spent is the caller's to check, by its ``jti``."""
        return _handoff_claims(await self._tokens.handoff(token))

    async def verify_id_token(
        self, token: str, *, issuer: str, nonce: str | None
    ) -> sdk_tokens.IdTokenClaims:
        """A Sign in with Initiative ID token's claims, or :class:`TokenRefused`:
        the sign-in, and each community with its places, every one naming its
        install. It is issued by the deployment's own address (``issuer``) to
        the bare public id, with ``typ`` ``JWT``: never taken for a handoff,
        nor a handoff for it. ``nonce`` is the sign-in's own; a renewed token
        carries none."""
        claims = await self._tokens.id_token(token, issuer=issuer, nonce=nonce)
        if nonce is None and "nonce" in claims.raw:
            raise TokenRefused("a renewal's ID token carries no nonce")
        if any(community.plugin_install_id is None for community in claims.communities):
            raise TokenRefused("plugin_install_id is not a number")
        return claims

    async def verify_context(
        self, token: str, *, public: Collection[str] = frozenset()
    ) -> ContextClaims:
        """A context token's claims (scope ``endpoint``), or :class:`TokenRefused`.
        A call another plug-in made is taken only for an endpoint in ``public``."""
        claims = await self._tokens.context(token)
        if claims.scope != "endpoint":
            raise TokenRefused("not minted for scope endpoint")
        if claims.caller is not None:
            if claims.endpoint_id not in public:
                raise TokenRefused("this endpoint is not offered to another plug-in")
            if claims.actor == "installation" and "member" in claims.raw:
                raise TokenRefused("a member on a call made as the community")
        return _context_claims(claims, endpoint_id=claims.endpoint_id)

    async def verify_lifecycle(self, token: str, *, hook: str) -> ContextClaims:
        """A lifecycle token's claims (scope ``lifecycle``) for ``hook``, or
        :class:`TokenRefused`: a token minted for one hook is not taken for another."""
        return _context_claims(await self._tokens.lifecycle(token, hook=hook), hook=hook)

    def verify_statement(self, statement: object, *, community_ref: str) -> Statement:
        """Billing's statement for this app in the community this app knows as
        ``community_ref``, or :class:`StatementRefused`: a statement billing
        signed for another community is refused (``community``)."""
        try:
            verified = self._statements.verify(statement, community_ref=community_ref)
        except sdk_statements.StatementRefused as refused:
            raise StatementRefused(refused.reason) from None
        return _statement(verified)


def _check_statement_key(pem: str | None) -> None:
    """Billing's key, when the deployment gives one, must be Ed25519: a key of
    another kind is a deployment's mistake to stop at."""
    if not pem:
        return
    key = serialization.load_pem_public_key(pem.encode())
    if not isinstance(key, ed25519.Ed25519PublicKey):
        raise ValueError("the statement key must be an Ed25519 public key")


def _install(claims: sdk_tokens.TokenClaims) -> int:
    if claims.plugin_install_id is None:
        raise TokenRefused("plugin_install_id is not a number")
    return claims.plugin_install_id


def _handoff_claims(claims: sdk_tokens.HandoffClaims) -> HandoffClaims:
    """A handoff's claims."""
    permissions = claims.raw.get("permissions", [])
    if not isinstance(permissions, list) or not all(
        isinstance(permission, str) and permission for permission in permissions
    ):
        raise TokenRefused("permissions is not a list of names")
    return HandoffClaims(
        jti=claims.jti,
        member_ref=claims.member,
        community_ref=claims.community_ref,
        community_status=CommunityStatus(claims.community_status),
        plugin_install_id=_install(claims),
        page=claims.page,
        initiative_id=claims.initiative_id,
        admin=claims.community_admin,
        permissions=tuple(permissions),
        expires_at=datetime.fromtimestamp(claims.exp, tz=UTC),
    )


def _context_claims(
    claims: sdk_tokens.ContextClaims, *, endpoint_id: str | None = None, hook: str | None = None
) -> ContextClaims:
    subject = claims.subject
    return ContextClaims(
        jti=claims.jti,
        community_ref=claims.community_ref,
        community_status=CommunityStatus(claims.community_status),
        plugin_install_id=_install(claims),
        endpoint_id=endpoint_id,
        hook=hook,
        expires_at=datetime.fromtimestamp(claims.exp, tz=UTC),
        caller=claims.caller,
        actor=claims.member,
        viewer=claims.viewer,
        subject=ContextSubject(type=subject.type, id=subject.id) if subject else None,
        initiative_id=claims.initiative_id,
    )


def _statement(verified: sdk_statements.Statement) -> Statement:
    """The plan a statement names: ``values`` holding ``plan``, ``active`` and
    ``paid_through``. A statement that does not say ``active`` counts as active."""
    values: Mapping[str, Any] = verified.values
    plan = values.get("plan")
    active = values.get("active", True)
    if (plan is not None and not isinstance(plan, str)) or not isinstance(active, bool):
        raise StatementRefused("claims")
    paid_through: datetime | None = None
    if values.get("paid_through") is not None:
        try:
            paid_through = datetime.fromisoformat(values["paid_through"])
        except (TypeError, ValueError):
            raise StatementRefused("claims") from None
        if paid_through.tzinfo is None:
            raise StatementRefused("claims")
    return Statement(version=verified.version, plan=plan, active=active, paid_through=paid_through)
