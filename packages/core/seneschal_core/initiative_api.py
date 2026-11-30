"""Calling Initiative's plug-in API as a community's install.

The app authenticates with its own Ed25519 key (``private_key_jwt``, RFC 7523
§2.2) at ``POST <api>/plugin-platform/oauth/token`` and is given an
**installation token** for one community (``client_credentials`` with
``installation``, the community's reference): it acts as the community's
install, with the scopes the community granted it. The deployment holds the
key's public half in the app's registration, under the key's RFC 7638
thumbprint, as the plug-in SDK names it.

The assertion is addressed to the token endpoint under the configured API
address, which must be the deployment's public one.

A token may be narrowed to one initiative the app is placed in (``resource``,
RFC 8707), and then reaches only that initiative's items.

A call may instead **act for a member** (``acting_for``, the member's
reference): the app signs an assertion naming the member and the install
(``urn:ietf:params:oauth:grant-type:jwt-bearer``, RFC 7523 §2.1) and is given a
**member token**, which reaches only what that member may. Initiative issues
one only while the member has consented to the app acting for them; until
then the call raises :class:`ConsentRequired`, and the app asks the member
(:meth:`InitiativeApi.ask_consent`), who answers in Initiative.

Community routes are ``<api>/c/{community}/…``. An installation token names its
community, so the segment is always ``0``. The install's own routes, such as
the events it emits and the values it keeps on items, are
``<api>/plugin-platform/installation/…``. Tokens are kept per community and
narrowing until shortly before they expire, and a call answered 401 is sent
once more on a fresh token.

A community backup's **part** (``seneschal_core.parts``) is reached at the
addresses its hook names, ``<api>/c/{community}/plugin-parts/{part}…``, with
the token the hook handed over rather than an installation token. An address
is taken only for its own part under Initiative's public API
(:meth:`InitiativeApi.part_url`), and called under the API address the app
reaches Initiative at.

See Initiative's ``backend/app/services/marketplace/plugin_oauth.py`` for the
token endpoint, and the plug-in SDK's ``src/client.ts`` for a client of it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import httpx2
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from seneschal_core.initiative import ALGORITHM
from seneschal_core.sessions import load_private_key

logger = logging.getLogger(__name__)

#: The token endpoint, under Initiative's API.
TOKEN_PATH = "/plugin-platform/oauth/token"
#: Where a community's routes start, under Initiative's API.
COMMUNITY_PREFIX = "/c/0"
#: Where the install's own routes start, under Initiative's API.
INSTALLATION_PREFIX = "/plugin-platform/installation"
#: Where the install asks a member to let it act for them, under Initiative's API.
CONSENT_REQUESTS_PATH = "/plugin-platform/consent-requests"
#: Where a community's backup parts are, under one of its routes.
PARTS_PATH = "plugin-parts"
#: The longest part id and part token Initiative hands over.
PART_ID_MAX_LENGTH = 64
PART_TOKEN_MAX_LENGTH = 256
#: How much of a part is read or sent at once.
PART_CHUNK_BYTES = 1024 * 1024
#: How long Initiative may take to answer a part's upload once it is sent,
#: as it stores the part, or to send the next chunk of one.
PART_READ_SECONDS = 300.0
#: How a token request names the initiative it narrows the token to.
INITIATIVE_RESOURCE_PREFIX = "urn:initiative:initiative:"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
#: The grant a member token is asked for with.
MEMBER_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
#: How long a client assertion is valid for.
ASSERTION_LIFETIME_SECONDS = 60
#: How long before a token expires it is replaced.
TOKEN_EXPIRY_SKEW_SECONDS = 30
#: The most member references one lookup names.
PEOPLE_PER_LOOKUP = 100
#: The most members one search answers with.
PEOPLE_PER_SEARCH = 20
_TIMEOUT_SECONDS = 10.0
_PART_TIMEOUT = httpx2.Timeout(_TIMEOUT_SECONDS, read=PART_READ_SECONDS)


class InitiativeUnavailable(Exception):
    """Initiative could not be asked: the app has no key, Initiative did not
    answer, or it gave no token."""


class GrantRefused(Exception):
    """Initiative's token endpoint refused a grant. ``error`` is the protocol's
    own code: ``invalid_grant`` for a code or refresh token it no longer
    honours, so the person signs in again."""

    def __init__(self, error: str, description: str | None = None) -> None:
        super().__init__(f"{error}: {description}" if description else error)
        self.error = error
        self.description = description


class ConsentRequired(Exception):
    """The member a call would act for has not consented to the app acting
    for them, or no longer does."""


class PartAddressRefused(ValueError):
    """An address a hook named that is not its part's own route on
    Initiative's public API."""


def part_id_valid(part_id: object) -> bool:
    """Whether ``part_id`` is a part id as Initiative makes one: letters,
    digits and dashes."""
    return (
        isinstance(part_id, str)
        and 0 < len(part_id) <= PART_ID_MAX_LENGTH
        and part_id.isascii()
        and all(character.isalnum() or character == "-" for character in part_id)
    )


def part_token_valid(token: object) -> bool:
    """Whether ``token`` is a part token as Initiative makes one: printable
    and without spaces."""
    return (
        isinstance(token, str)
        and 0 < len(token) <= PART_TOKEN_MAX_LENGTH
        and token.isascii()
        and token.isprintable()
        and " " not in token
    )


class InitiativeRefused(Exception):
    """Initiative's API answered a call with an error status, and its
    ``detail`` when the body carried one."""

    def __init__(self, status_code: int, detail: object) -> None:
        super().__init__(f"Initiative answered {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class Person:
    """A member, as the install's reference names them."""

    member_ref: str
    #: The name they set in the community, else their handle.
    name: str


def key_id(key: ed25519.Ed25519PrivateKey) -> str:
    """The key's RFC 7638 thumbprint: the ``kid`` it is registered under."""
    x = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    members = {"crv": "Ed25519", "kty": "OKP", "x": _b64(x)}
    canonical = json.dumps(members, separators=(",", ":"), sort_keys=True).encode()
    return _b64(hashlib.sha256(canonical).digest())


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


#: A community's reference, the initiative a token for it is narrowed to, and
#: the member it acts for.
_Narrowing = tuple[str, int | None, str | None]


@dataclass(frozen=True)
class _Token:
    value: str
    #: On the monotonic clock.
    expires_at: float


class InitiativeApi:
    """Initiative's plug-in API, as each community's install calls it."""

    def __init__(
        self,
        *,
        api_url: str,
        public_id: str,
        key_pem: str | None,
        public_api_url: str | None = None,
        http: httpx2.AsyncClient | None = None,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        #: Initiative's API at its public address, which the addresses it hands
        #: over are under.
        self.public_api_url = (public_api_url or api_url).rstrip("/")
        # Initiative holds an assertion's ``aud`` to its own public token URL,
        # while the calls may go to an address only the deployment reaches.
        self.token_audience = f"{self.public_api_url}{TOKEN_PATH}"
        self.public_id = public_id
        self._key = load_private_key(key_pem) if key_pem else None
        self._kid = key_id(self._key) if self._key else None
        self._http = http or httpx2.AsyncClient(timeout=_TIMEOUT_SECONDS)
        self._tokens: dict[_Narrowing, _Token] = {}
        self._locks: defaultdict[_Narrowing, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def call(
        self,
        community_ref: str,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: object = None,
        narrowed_to: int | None = None,
        acting_for: str | None = None,
    ) -> Any:
        """Call ``path`` among the community's routes (``/contacts/``, say) as
        its install, or as the member ``acting_for`` names, with ``body`` as
        JSON, and answer the response's body read as JSON (None when empty).
        ``narrowed_to`` narrows the token to that initiative. Raises
        :class:`ConsentRequired` when the member has not consented,
        :class:`InitiativeRefused` for an error status and
        :class:`InitiativeUnavailable` when there is no answer."""
        return await self._request(
            (community_ref, narrowed_to, acting_for),
            method,
            f"{COMMUNITY_PREFIX}{path}",
            params,
            body,
        )

    def part_url(self, url: object, part_id: str, leaf: str = "") -> str:
        """Where the app calls the route of the part ``part_id`` that Initiative
        named as ``url``: ``""`` for the part itself, or its ``/data``,
        ``/id-map`` or ``/report``. ``url`` must be that route, of one
        community, under Initiative's public API; the call goes to the same
        route under the API address the app reaches Initiative at. Raises
        :class:`PartAddressRefused` for any other address."""
        prefix = f"{self.public_api_url}/c/"
        if not isinstance(url, str) or not part_id_valid(part_id) or not url.startswith(prefix):
            raise PartAddressRefused(url)
        community, _, route = url.removeprefix(prefix).partition("/")
        if (
            not (community.isascii() and community.isdigit() and len(community) <= 18)
            or route != f"{PARTS_PATH}/{part_id}{leaf}"
        ):
            raise PartAddressRefused(url)
        return f"{self.api_url}/c/{community}/{route}"

    async def upload_part(
        self, url: str, token: str, *, format: str, schema_version: int, source: Path
    ) -> int:
        """Upload the file at ``source`` as a backup part to ``url`` (from
        :meth:`part_url`), streamed, with its format and schema version, and
        answer Initiative's status. Raises :class:`InitiativeUnavailable` when
        there is no answer."""
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(source.stat().st_size),
            "Initiative-Part-Format": format,
            "Initiative-Part-Schema-Version": str(schema_version),
        }
        try:
            response = await self._http.put(
                url, content=_chunks(source), headers=headers, timeout=_PART_TIMEOUT
            )
        except httpx2.HTTPError as exc:
            logger.warning("could not upload a part to Initiative: %s", exc)
            raise InitiativeUnavailable(str(exc)) from exc
        return response.status_code

    async def download_part(self, url: str, token: str, into: BinaryIO) -> int:
        """Write a restored part's bytes from ``url`` (from :meth:`part_url`)
        into ``into`` as they arrive, and answer Initiative's status; nothing
        is written unless it is 200. Raises :class:`InitiativeUnavailable`
        when there is no answer, or the answer breaks off."""
        try:
            async with self._http.stream(
                "GET", url, headers={"Authorization": f"Bearer {token}"}, timeout=_PART_TIMEOUT
            ) as response:
                if response.status_code == 200:
                    async for chunk in response.aiter_bytes(PART_CHUNK_BYTES):
                        await asyncio.to_thread(into.write, chunk)
                return response.status_code
        except httpx2.HTTPError as exc:
            logger.warning("could not download a part from Initiative: %s", exc)
            raise InitiativeUnavailable(str(exc)) from exc

    async def read_part(self, url: str, token: str) -> tuple[int, Any]:
        """Initiative's status for ``url`` (from :meth:`part_url`), such as a
        restore's id map, and its body read as JSON (None when it is not).
        Raises :class:`InitiativeUnavailable` when there is no answer."""
        try:
            response = await self._http.get(
                url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
            )
        except httpx2.HTTPError as exc:
            logger.warning("could not read a part's route from Initiative: %s", exc)
            raise InitiativeUnavailable(str(exc)) from exc
        return response.status_code, _json(response)

    async def report_part(self, url: str, token: str, status: str, detail: str | None) -> int:
        """Report to ``url`` (from :meth:`part_url`) how writing a restored
        part ended, and answer Initiative's status. Raises
        :class:`InitiativeUnavailable` when there is no answer."""
        try:
            response = await self._http.post(
                url,
                json={"status": status, "detail": detail},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx2.HTTPError as exc:
            logger.warning("could not report a part to Initiative: %s", exc)
            raise InitiativeUnavailable(str(exc)) from exc
        return response.status_code

    async def ask_consent(
        self,
        community_ref: str,
        member_ref: str,
        label: str,
        *,
        write: bool = False,
    ) -> dict[str, Any]:
        """Ask the member ``member_ref`` names to let the app act for them,
        for what ``label`` says in the app's words, reading only unless
        ``write``. Initiative tells the member, who answers there; asking again
        answers the request as it stands, with its ``status``."""
        answer = await self._request(
            (community_ref, None, None),
            "POST",
            CONSENT_REQUESTS_PATH,
            None,
            {"member": member_ref, "label": label, "access": "read_write" if write else "read"},
        )
        return answer if isinstance(answer, dict) else {}

    async def emit_event(
        self,
        community_ref: str,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        initiative_id: int | None = None,
    ) -> None:
        """Emit the event ``event_type`` (an emission the app's manifest
        declares) with ``payload`` in the community, about ``initiative_id``
        when it is about one. Initiative keeps it and delivers it to the
        community's subscriptions."""
        await self._request(
            (community_ref, None, None),
            "POST",
            f"{INSTALLATION_PREFIX}/events",
            None,
            {"event_type": event_type, "payload": dict(payload), "initiative_id": initiative_id},
        )

    async def installation_config(self, community_ref: str) -> dict[str, Any]:
        """The install's configuration in the community, as Initiative hands it
        over: ``connections``, each static connection's values by its id, the
        secrets among them decrypted, beside the community's reference, the
        install, its ``config_state`` and each member's connections. Never a
        flow's tokens."""
        answer = await self._request(
            (community_ref, None, None), "GET", f"{INSTALLATION_PREFIX}/config", None, None
        )
        return answer if isinstance(answer, dict) else {}

    async def write_metadata(
        self,
        community_ref: str,
        entity_type: str,
        entity_id: int | None,
        *,
        values: Mapping[str, Any] | None = None,
        upsert: Mapping[str, Any] | None = None,
        remove: Mapping[str, Any] | None = None,
        narrowed_to: int | None = None,
    ) -> dict[str, Any]:
        """Change the values the install keeps on one item (``entity_type``
        ``task``, say), or on itself (``plugin``, with no ``entity_id``):
        ``values`` sets them by key, a None removing its key; ``upsert`` and
        ``remove`` change a list field's elements by their ``ref``. Answers
        every value it keeps there now."""
        answer = await self._request(
            (community_ref, narrowed_to, None),
            "PUT",
            f"{INSTALLATION_PREFIX}/metadata",
            None,
            {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "values": values,
                "upsert": upsert,
                "remove": remove,
            },
        )
        found = answer.get("values") if isinstance(answer, dict) else None
        return found if isinstance(found, dict) else {}

    async def _request(
        self,
        narrowing: _Narrowing,
        method: str,
        path: str,
        params: Mapping[str, Any] | None,
        body: object,
    ) -> Any:
        url = f"{self.api_url}{path}"
        response = await self._send(narrowing, method, url, params, body)
        if response.status_code == 401:
            self._tokens.pop(narrowing, None)
            response = await self._send(narrowing, method, url, params, body)
        if response.status_code >= 500:
            raise InitiativeUnavailable(f"Initiative answered {response.status_code}")
        answer = _json(response)
        if response.is_error:
            detail = answer.get("detail") if isinstance(answer, dict) else None
            raise InitiativeRefused(response.status_code, detail)
        return answer

    async def grant(self, form: Mapping[str, str]) -> dict[str, Any]:
        """Ask the token endpoint for ``form``'s grant (``authorization_code``
        or ``refresh_token``, for Sign in with Initiative), authenticating as
        the app with its key, and answer the response's body. Raises
        :class:`GrantRefused` when Initiative refuses the grant and
        :class:`InitiativeUnavailable` when there is no answer."""
        if self._key is None:
            raise InitiativeUnavailable("the app has no key to call Initiative with")
        try:
            response = await self._http.post(
                f"{self.api_url}{TOKEN_PATH}",
                data={
                    **form,
                    "client_id": self.public_id,
                    "client_assertion_type": ASSERTION_TYPE,
                    "client_assertion": self._assertion(self._key),
                },
                headers={"Accept": "application/json"},
            )
        except httpx2.HTTPError as exc:
            logger.warning("could not reach Initiative's token endpoint: %s", exc)
            raise InitiativeUnavailable(str(exc)) from exc
        body = _json(response)
        if response.status_code >= 500 or not isinstance(body, dict):
            raise InitiativeUnavailable(f"Initiative answered {response.status_code}")
        if response.is_error:
            error = body.get("error")
            description = body.get("error_description")
            raise GrantRefused(
                error if isinstance(error, str) and error else "invalid_request",
                description if isinstance(description, str) else None,
            )
        return body

    async def people(self, community_ref: str, member_refs: Collection[str]) -> dict[str, Person]:
        """The members ``member_refs`` name, by reference. A reference that no
        longer names a member of the community is left out."""
        wanted = sorted(set(member_refs))
        found: dict[str, Person] = {}
        for start in range(0, len(wanted), PEOPLE_PER_LOOKUP):
            batch = wanted[start : start + PEOPLE_PER_LOOKUP]
            page = await self.call(
                community_ref,
                "GET",
                "/users/search",
                params={"user_id": batch, "page_size": PEOPLE_PER_LOOKUP},
            )
            for person in _people(page):
                if person.member_ref in batch:
                    found[person.member_ref] = person
        return found

    async def search_people(self, community_ref: str, search: str) -> list[Person]:
        """The members whose handle matches ``search``, closest first, or the
        community's first members for no ``search``: at most
        :data:`PEOPLE_PER_SEARCH`."""
        page = await self.call(
            community_ref,
            "GET",
            "/users/search",
            params={"search": search, "page_size": PEOPLE_PER_SEARCH},
        )
        return _people(page)

    async def _send(
        self,
        narrowing: _Narrowing,
        method: str,
        url: str,
        params: Mapping[str, Any] | None,
        body: object,
    ) -> httpx2.Response:
        token = await self._token(narrowing)
        try:
            return await self._http.request(
                method,
                url,
                params=params,
                json=body,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        except httpx2.HTTPError as exc:
            logger.warning("could not reach Initiative at %s: %s", url, exc)
            raise InitiativeUnavailable(str(exc)) from exc

    async def _token(self, narrowing: _Narrowing) -> str:
        """The community's installation token, narrowed as asked, from the
        cache while it is fresh."""
        async with self._locks[narrowing]:
            cached = self._tokens.get(narrowing)
            if cached is not None and time.monotonic() < cached.expires_at:
                return cached.value
            token = await self._issue(narrowing)
            self._tokens[narrowing] = token
            return token.value

    async def _issue(self, narrowing: _Narrowing) -> _Token:
        if self._key is None:
            raise InitiativeUnavailable("the app has no key to call Initiative with")
        community_ref, initiative_id, member_ref = narrowing
        if member_ref is None:
            form = {
                "grant_type": "client_credentials",
                "client_assertion_type": ASSERTION_TYPE,
                "client_assertion": self._assertion(self._key),
                "installation": community_ref,
            }
        else:
            form = {
                "grant_type": MEMBER_GRANT,
                "assertion": self._assertion(
                    self._key, subject=member_ref, installation=community_ref
                ),
            }
        if initiative_id is not None:
            form["resource"] = f"{INITIATIVE_RESOURCE_PREFIX}{initiative_id}"
        requested_at = time.monotonic()
        try:
            response = await self._http.post(
                f"{self.api_url}{TOKEN_PATH}",
                data=form,
                headers={"Accept": "application/json"},
            )
        except httpx2.HTTPError as exc:
            logger.warning("could not reach Initiative's token endpoint: %s", exc)
            raise InitiativeUnavailable(str(exc)) from exc
        body = _json(response)
        token = body.get("access_token") if isinstance(body, dict) else None
        if response.is_error or not isinstance(token, str) or not token:
            error = body.get("error") if isinstance(body, dict) else None
            if member_ref is not None and error == "consent_required":
                raise ConsentRequired(member_ref)
            logger.warning(
                "Initiative gave no installation token (%s, %s)", response.status_code, error
            )
            raise InitiativeUnavailable(f"no installation token: {error or response.status_code}")
        expires_in = body.get("expires_in")
        lifetime = expires_in if isinstance(expires_in, int) and expires_in > 0 else 0
        return _Token(token, requested_at + lifetime - TOKEN_EXPIRY_SKEW_SECONDS)

    def _assertion(
        self,
        key: ed25519.Ed25519PrivateKey,
        *,
        subject: str | None = None,
        installation: str | None = None,
    ) -> str:
        """An assertion addressed to the token endpoint: the client's own, or,
        naming a member as its ``subject`` and the ``installation``, a member
        grant's."""
        issued_at = int(time.time())
        return jwt.encode(
            {
                "iss": self.public_id,
                "sub": subject or self.public_id,
                "aud": self.token_audience,
                "jti": str(uuid.uuid4()),
                "iat": issued_at,
                "exp": issued_at + ASSERTION_LIFETIME_SECONDS,
                **({"installation": installation} if installation else {}),
            },
            key,
            algorithm=ALGORITHM,
            headers={"kid": self._kid, "typ": "JWT"},
        )


async def _chunks(source: Path) -> AsyncIterator[bytes]:
    """The file at ``source``, read a chunk at a time."""
    with source.open("rb") as file:
        while chunk := await asyncio.to_thread(file.read, PART_CHUNK_BYTES):
            yield chunk


def _json(response: httpx2.Response) -> Any:
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _people(page: object) -> list[Person]:
    """The members a page of Initiative's member search names."""
    items = page.get("items", []) if isinstance(page, dict) else []
    return [person for item in items if (person := _person(item)) is not None]


def _person(item: object) -> Person | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return None
    name = item.get("display_name") or item.get("username")
    if not isinstance(name, str) or not name:
        return None
    return Person(member_ref=item["id"], name=name)
