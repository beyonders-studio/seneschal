"""An app's MCP server: routes of its own API as tools, for an MCP client
signed in as a person through Sign in with Initiative.

The server and the authorization server its clients sign in through are the
plug-in SDK's (``initiative_plugin_sdk.web.mcp`` and ``web.oauth``). Each tool
is **route-backed**: a call goes through the app's real route, in process,
carrying the client's session, so the route's own checks (the session, the
organization and what the member may see and do there) apply by reuse. Which
routes become tools is the app's to say, through a filter
(:func:`build_server`); a route it does not name is not a tool, and an MCP
client's session reaches only the routes that are (``seneschal_core.api``).
"""

from __future__ import annotations

from fastapi import FastAPI
from fastmcp.server.http import StarletteWithLifespan
from initiative_plugin_sdk.web.mcp import McpServer, ToolFilter, build_server
from initiative_plugin_sdk.web.mcp import mount as sdk_mount

from seneschal_core.api import Plugin
from seneschal_core.sign_in import mcp_authorization

__all__ = ["McpServer", "ToolFilter", "build_server", "mount"]


def mount(app: FastAPI, plugin: Plugin, server: McpServer) -> StarletteWithLifespan:
    """Serve ``server`` behind its gate, with the authorization server and the
    metadata an MCP client signs in by, and let an MCP client's session reach
    its tools' routes. Mount it before any catch-all route. Answers the
    server's own app, whose lifespan must run while the app does."""
    if plugin.sign_in is None:
        raise ValueError("an MCP server needs Sign in with Initiative")
    served = sdk_mount(app, server, mcp_authorization(plugin))
    app.state.mcp_tools = server.routes
    return served
