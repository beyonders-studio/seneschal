"""An app's MCP server: behind its gate, admitting only an MCP client's
session, with each tool going through the app's own route as the person who
signed the client in."""

from __future__ import annotations

import json

import pytest
from httpx2 import AsyncClient

from seneschal_core.testing import (
    InitiativeStandIn,
    McpClientStandIn,
    at_place,
    call_mcp,
    places,
)

pytestmark = pytest.mark.usefixtures("mcp_served")


async def _access_token(
    client: AsyncClient, initiative: InitiativeStandIn, community_ref: str
) -> str:
    tokens = await McpClientStandIn().sign_in(client, initiative, community_ref=community_ref)
    return tokens["access_token"]


async def test_a_call_without_a_session_is_told_where_to_sign_in(client: AsyncClient):
    for path in ("/api/v1/mcp", "/api/v1/mcp/"):
        answer = await client.post(path, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

        assert answer.status_code == 401
        assert answer.headers["www-authenticate"] == (
            'Bearer resource_metadata="http://test/.well-known/oauth-protected-resource/api/v1/mcp"'
        )


async def test_a_session_made_for_anything_but_an_mcp_client_is_refused(
    client: AsyncClient, initiative_stand_in: InitiativeStandIn, community_ref: str
):
    handoff = initiative_stand_in.handoff(community_ref=community_ref)
    await client.post("/api/v1/auth/handoff/exchange", json={"handoff_token": handoff})
    framed = client.cookies["core_session"]
    client.cookies.clear()

    answer = await call_mcp(client, framed, "tools/list")

    assert answer.status_code == 401
    assert 'error="invalid_token"' in answer.headers["www-authenticate"]


async def test_a_tool_calls_the_route_as_the_person_who_signed_the_client_in(
    client: AsyncClient, initiative_stand_in: InitiativeStandIn, community_ref: str
):
    token = await _access_token(client, initiative_stand_in, community_ref)

    listed = await call_mcp(client, token, "tools/list")
    assert listed.status_code == 200, listed.text
    tools = {tool["name"]: tool for tool in listed.json()["result"]["tools"]}
    assert tools.keys() == {"read_me", "list_places"}
    assert "outputSchema" not in tools["read_me"]
    # Every tool but one that acts in no place names the place it acts in.
    assert "organization_id" in tools["read_me"]["inputSchema"]["required"]
    assert "organization_id" not in tools["list_places"]["inputSchema"].get("properties", {})

    async def call(name: str, **arguments: object) -> dict:
        called = await call_mcp(client, token, "tools/call", name=name, arguments=arguments)
        assert called.status_code == 200, called.text
        result = called.json()["result"]
        assert result.get("isError") is not True, result
        return json.loads(result["content"][0]["text"])

    # A list comes back under ``result``, as MCP carries one.
    [place] = (await call("list_places"))["result"]
    me = await call("read_me", organization_id=place["organization_id"], initiative_id=1)

    assert (me["community_ref"], me["member_ref"]) == (community_ref, "member-ref")


async def test_the_server_is_reached_without_its_trailing_slash(
    client: AsyncClient, initiative_stand_in: InitiativeStandIn, community_ref: str
):
    token = await _access_token(client, initiative_stand_in, community_ref)

    answer = await client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        },
    )

    assert answer.status_code == 200, answer.text


async def test_an_mcp_clients_session_reaches_only_the_apps_tools(
    client: AsyncClient, initiative_stand_in: InitiativeStandIn, community_ref: str
):
    token = await _access_token(client, initiative_stand_in, community_ref)
    [place] = await places(client, token)
    there = at_place(token, place["organization_id"], place["initiative_id"])

    tool = await client.get("/api/v1/auth/me", headers=there)
    other = await client.get("/api/v1/jobs", headers=there)

    assert tool.status_code == 200
    assert (other.status_code, other.json()) == (401, {"detail": "NOT_AUTHENTICATED"})
