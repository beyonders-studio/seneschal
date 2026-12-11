"""Where Initiative's plug-in platform calls an app, outside ``/api/v1``.

The protocol fixes the paths: ``POST /v1/endpoints`` answers every endpoint the
app declares, named in the body, and ``POST /v1/hooks/{name}`` every hook. Each
call carries a token Initiative signed in ``Authorization``, and that token is
the whole of its authentication: the community is the one the token names,
never one the body does. ``GET /.well-known/initiative-plugin.json`` serves the
app's document, its manifest and the release it is, which Initiative reads to
run only that release's manifest.

Each app mounts :func:`platform_router` with its own handlers, and the ids of
the endpoints it declares public: only those take a call another plug-in made
through Initiative. A handler reads the call's organization through
:func:`organization_session`, and changes it through :func:`write_session`.
A hook it does not handle is answered 404, and Initiative stops sending it. A
handler answering nothing is answered 204; one answering an object, such as
``after_connect``'s managed values, is answered 200 with it; and one answering
a response, such as ``backup``'s 202 for a part it will upload, is answered
with that response. The community's own hooks, which keep the organization
registry, are :data:`ORGANIZATION_HOOKS`:

* ``installed``: the organization, made on first sight;
* ``uninstalled``: nothing changes, and the community may come back to it all;
* ``erase``: the organization is deleted, and every row naming it with it;
* ``community_status``: where the community stands;
* ``plugin_status``: the install's own state, which holds back the app's
  work (:attr:`~seneschal_core.organizations.Organization.working`) and
  deletes nothing;
* ``entitlement``: billing's statement of the plan the community holds,
  ``{"statement": "<jws>"}``, kept once billing's signature verifies.

A connection's ``setup`` hook is handed its ``answers`` (:attr:`HookCall.answers`,
400 when they are not each a key and a value), and its answer is held to what
Initiative takes (the SDK's ``setup_answer_problems``): one it would not take
is logged and answered 500.

The ``email`` hook's sender and message, decoded, are handed to it as
:attr:`HookCall.member` and :attr:`HookCall.message` (400 when the body is not
one), and its body may carry up to :data:`MAX_EMAIL_BODY_BYTES`. What it
writes, it writes for that member.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from initiative_plugin_sdk import server as sdk_server
from initiative_plugin_sdk.tokens import spent_until
from sqlalchemy import text

from seneschal_core import organizations
from seneschal_core.api import ErrorCode, Plugin, PluginDep, refuse
from seneschal_core.db import OrganizationSession, WriteSession
from seneschal_core.initiative import ContextClaims, StatementRefused, TokenRefused
from seneschal_core.organizations import CommunityStatus, PluginStatus

#: The most a call's body may hold. It is read once its token is taken.
MAX_BODY_BYTES = 64 * 1024
#: The most a ``webhook`` call's body may hold: a delivery of up to 1 MiB,
#: which Initiative re-encodes as JSON text, where escaping can triple it.
MAX_WEBHOOK_BODY_BYTES = sdk_server.MAX_BODY_BYTES
#: The most an ``email`` call's body may hold: an email of up to 25 MB, as base64.
MAX_EMAIL_BODY_BYTES = sdk_server.MAX_EMAIL_BODY_BYTES
#: Each hook whose body may hold more than :data:`MAX_BODY_BYTES`, and how much.
_BODY_LIMITS = {"webhook": MAX_WEBHOOK_BODY_BYTES, "email": MAX_EMAIL_BODY_BYTES}


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HookCall:
    plugin: Plugin
    claims: ContextClaims
    body: Mapping[str, Any]
    #: On the ``setup`` hook: each question's key and the option chosen, or
    #: None when Initiative asks what to set up.
    answers: Mapping[str, str] | None = None
    #: On the ``email`` hook: the member who sent it, by the install's reference.
    member: str | None = None
    #: On the ``email`` hook: the email exactly as received, RFC 5322 bytes.
    message: bytes | None = None


@dataclass(frozen=True)
class EndpointCall:
    plugin: Plugin
    claims: ContextClaims
    #: What the caller sent, each value as Initiative checked it against the
    #: endpoint's declaration and wrote it: as text, a whole number included.
    params: Mapping[str, Any]

    def whole(self, key: str) -> int | None:
        """``key``'s value as a whole number, written as one or as its digits;
        None when it isn't one or wasn't sent."""
        value = self.params.get(key)
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value)
        return None


#: What a hook's handler answers: nothing (204), an object (200), or a response.
HookAnswer = Mapping[str, Any] | Response | None
HookHandler = Callable[[HookCall], Awaitable[HookAnswer]]
EndpointHandler = Callable[[EndpointCall], Awaitable[Any]]


class HookBodyInvalid(ValueError):
    """The hook's body is not the call its name says it is."""


async def _body(request: Request, limit: int = MAX_BODY_BYTES) -> dict[str, Any]:
    """The call's body, a JSON object of at most ``limit`` bytes."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise refuse(status.HTTP_413_CONTENT_TOO_LARGE, ErrorCode.REQUEST_TOO_LARGE)
    try:
        call = json.loads(body) if body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        call = None
    if not isinstance(call, dict):
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    return call


async def _spend(plugin: Plugin, claims: ContextClaims) -> None:
    """Take the call's token, once: Initiative signs a fresh one for every call
    and every retry, so one seen before is refused."""
    async with plugin.database.session() as db:
        new = (
            await db.execute(
                text("SELECT spend_token(:jti, to_timestamp(:until))"),
                {"jti": claims.jti, "until": spent_until(int(claims.expires_at.timestamp()))},
            )
        ).scalar_one()
        await db.commit()
    if not new:
        raise refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.INVALID_TOKEN)


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.INVALID_TOKEN)
    return token


async def _organization(call: EndpointCall | HookCall) -> organizations.Organization:
    """The organization of the call's community, made on first sight. An
    unavailable community reads nothing."""
    if call.claims.community_status in organizations.UNAVAILABLE:
        raise refuse(status.HTTP_403_FORBIDDEN, ErrorCode.COMMUNITY_UNAVAILABLE)
    async with call.plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db,
            community_ref=call.claims.community_ref,
            plugin_install_id=call.claims.plugin_install_id,
        )
        await db.commit()
        return await db.get_one(organizations.Organization, organization_id)


@asynccontextmanager
async def organization_session(
    call: EndpointCall | HookCall,
) -> AsyncIterator[OrganizationSession]:
    """A session reading the organization of the call's community."""
    organization = await _organization(call)
    async with call.plugin.database.organization_session(organization.id) as db:
        yield db


@asynccontextmanager
async def write_session(call: EndpointCall | HookCall) -> AsyncIterator[WriteSession]:
    """A session changing the organization of the call's community, for the
    member the call names (:attr:`~seneschal_core.initiative.ContextClaims.member_ref`),
    or who sent an email (:attr:`HookCall.member`). A community that may not
    change is refused."""
    organization = await _organization(call)
    if organization.read_only or call.claims.community_status in organizations.READ_ONLY:
        raise refuse(status.HTTP_403_FORBIDDEN, ErrorCode.READ_ONLY)
    actor = call.member if isinstance(call, HookCall) and call.member else call.claims.member_ref
    async with call.plugin.database.write_session(organization.id, actor=actor) as db:
        yield db


def _setup_answers(body: Mapping[str, Any]) -> Mapping[str, str] | None:
    """A ``setup`` call's answers, None when Initiative asks what to set up;
    refused 400 unless it names its connection and each answer is a key and
    a value."""
    connection, answers = body.get("connection"), body.get("answers")
    if not isinstance(connection, str) or not connection:
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    if answers is None:
        return None
    if not isinstance(answers, dict) or not all(
        isinstance(value, str) for value in answers.values()
    ):
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    return answers


def _email(body: Mapping[str, Any]) -> tuple[str, bytes]:
    """An ``email`` call's member and message, decoded; refused 400 unless it
    names its member and its message is base64."""
    member, message = body.get("member"), body.get("message")
    if not isinstance(member, str) or not member or not isinstance(message, str):
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
    try:
        return member, base64.b64decode(message, validate=True)
    except binascii.Error:
        raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID) from None


def platform_router(
    *,
    hooks: Mapping[str, HookHandler],
    endpoints: Mapping[str, EndpointHandler],
    public: Collection[str] = frozenset(),
    document: Mapping[str, Any] | None = None,
) -> APIRouter:
    """The plug-in platform's routes, answering ``hooks`` by name and
    ``endpoints`` by endpoint id. Another plug-in calls only those in ``public``.
    ``document``, when given (the SDK's ``plugin_document``), is served at its
    path, the same bytes every time."""
    router = APIRouter(include_in_schema=False)

    if document is not None:
        served = JSONResponse(dict(document)).body

        @router.get(sdk_server.MANIFEST_PATH)
        async def plugin_document() -> Response:
            return Response(served, media_type="application/json")

    @router.post("/v1/hooks/{name}", status_code=status.HTTP_204_NO_CONTENT)
    async def call_hook(name: str, request: Request, plugin: PluginDep) -> Response:
        handler = hooks.get(name)
        if handler is None:
            raise refuse(status.HTTP_404_NOT_FOUND, ErrorCode.HOOK_UNKNOWN)
        try:
            claims = await plugin.initiative.verify_lifecycle(_bearer(request), hook=name)
        except TokenRefused:
            raise refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.INVALID_TOKEN) from None
        await _spend(plugin, claims)
        body = await _body(request, _BODY_LIMITS.get(name, MAX_BODY_BYTES))
        answers = _setup_answers(body) if name == "setup" else None
        member, message = _email(body) if name == "email" else (None, None)
        try:
            answer = await handler(
                HookCall(
                    plugin=plugin,
                    claims=claims,
                    body=body,
                    answers=answers,
                    member=member,
                    message=message,
                )
            )
        except HookBodyInvalid:
            raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID) from None
        except StatementRefused as refused:
            raise refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT, ErrorCode.STATEMENT_REFUSED
            ) from refused
        if isinstance(answer, Response):
            return answer
        if name == "setup":
            problems = sdk_server.setup_answer_problems(answer, answered=answers is not None)
            if problems:
                logger.error(
                    "setup for %s answered what Initiative does not take: %s",
                    body.get("connection"),
                    "; ".join(problems),
                )
                raise refuse(status.HTTP_500_INTERNAL_SERVER_ERROR, ErrorCode.HOOK_ANSWER_INVALID)
        if answer is None:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        return JSONResponse(dict(answer))

    @router.post("/v1/endpoints")
    async def call_endpoint(request: Request, plugin: PluginDep) -> dict[str, Any]:
        try:
            claims = await plugin.initiative.verify_context(_bearer(request), public=public)
        except TokenRefused:
            raise refuse(status.HTTP_401_UNAUTHORIZED, ErrorCode.INVALID_TOKEN) from None
        await _spend(plugin, claims)
        body = await _body(request)
        params = body.get("params", {})
        if body.get("endpoint") != claims.endpoint_id or not isinstance(params, dict):
            raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.REQUEST_INVALID)
        handler = endpoints.get(claims.endpoint_id)
        if handler is None:
            raise refuse(status.HTTP_400_BAD_REQUEST, ErrorCode.ENDPOINT_UNKNOWN)
        result = await handler(EndpointCall(plugin=plugin, claims=claims, params=params))
        return {"endpoint": claims.endpoint_id, "actor": "installation", "result": result}

    return router


async def _installed(call: HookCall) -> None:
    async with call.plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db,
            community_ref=call.claims.community_ref,
            plugin_install_id=call.claims.plugin_install_id,
        )
        await organizations.set_status(db, organization_id, call.claims.community_status)
        await db.commit()


async def _uninstalled(call: HookCall) -> None:
    """Everything is kept: the community may install the app again."""


async def _erase(call: HookCall) -> None:
    async with call.plugin.database.session() as db:
        await organizations.erase(db, call.claims.community_ref)
        await db.commit()


async def _community_status(call: HookCall) -> None:
    try:
        community_status = CommunityStatus(call.body.get("status"))
    except ValueError:
        raise HookBodyInvalid("status is not one of Initiative's") from None
    async with call.plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db,
            community_ref=call.claims.community_ref,
            plugin_install_id=call.claims.plugin_install_id,
        )
        await organizations.set_status(db, organization_id, community_status)
        await db.commit()


async def _plugin_status(call: HookCall) -> None:
    try:
        plugin_status = PluginStatus(call.body.get("status"))
    except ValueError:
        raise HookBodyInvalid("status is not one of Initiative's") from None
    async with call.plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db,
            community_ref=call.claims.community_ref,
            plugin_install_id=call.claims.plugin_install_id,
        )
        await organizations.set_plugin_status(db, organization_id, plugin_status)
        await db.commit()


async def _entitlement(call: HookCall) -> None:
    # Only the signed statement, for the community the hook's token names:
    # nothing else in the body is read.
    statement = call.plugin.initiative.verify_statement(
        call.body.get("statement"), community_ref=call.claims.community_ref
    )
    async with call.plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db,
            community_ref=call.claims.community_ref,
            plugin_install_id=call.claims.plugin_install_id,
        )
        await organizations.apply_statement(db, organization_id, statement)
        await db.commit()


ORGANIZATION_HOOKS: Mapping[str, HookHandler] = {
    "installed": _installed,
    "uninstalled": _uninstalled,
    "erase": _erase,
    "community_status": _community_status,
    "plugin_status": _plugin_status,
    "entitlement": _entitlement,
}
