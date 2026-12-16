"""Hoard's web app: its API under ``/api/v1``, the plug-in platform's routes,
and its built pages, all from one origin."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from initiative_plugin_sdk.server import plugin_document

from hoard import (
    backups,
    calendar_changes,
    plugin_manifest,
    push,
    store_fields,
    store_sync,
    sync,
    tracking,
)
from hoard.api import emails, export
from hoard.api import router as api_router
from hoard.channels import hooks as store_hooks
from hoard.core.config import BACKEND_ROOT, Settings, get_settings
from hoard.endpoints import ENDPOINTS
from hoard.imports import IMPORTERS
from hoard.mcp import build_mcp_server
from seneschal_core import imports, jobs, mcp, metrics, parts, runners
from seneschal_core.api import Plugin, install
from seneschal_core.csrf import SameOriginOnly
from seneschal_core.db import Database
from seneschal_core.initiative import Initiative
from seneschal_core.initiative_api import InitiativeApi
from seneschal_core.native import native_router
from seneschal_core.platform import ORGANIZATION_HOOKS, platform_router
from seneschal_core.sessions import Sessions
from seneschal_core.sign_in import SignIn, phone_app_origins

#: The first path segments that are never a page.
_NOT_PAGES = frozenset({"api", "v1", ".well-known"})

#: Initiative's phone apps, which frame Hoard's pages from origins of their own,
#: the same in every deployment.
_PHONE_APP_ORIGINS = (
    "https://studio.beyonders.initiative",
    "capacitor://studio.beyonders.initiative",
    "capacitor://localhost",
)


def frame_ancestors(parent: str | None) -> str | None:
    """The policy naming who may frame Hoard's pages, or None to leave framing open."""
    if parent is None:
        return None
    return "frame-ancestors " + " ".join(dict.fromkeys([parent.rstrip("/"), *_PHONE_APP_ORIGINS]))


#: Hoard's own phone app, and the URL scheme the system browser hands it its
#: sign-in by.
PHONE_APP_ID = "studio.beyonders.hoard"
PHONE_APP_SCHEME = "hoard"

#: The prefix of every series Hoard's metrics report.
METRICS_PREFIX = "hoard"

#: The handler of each kind of job Hoard runs, by kind.
JOB_HANDLERS: dict[str, jobs.Handler] = {
    export.EXPORT_JOB: export.export,
    imports.IMPORT_JOB: imports.handler(IMPORTERS),
    store_sync.STORE_SYNC_JOB: store_sync.run,
    store_fields.STORE_FIELDS_JOB: store_sync.run_fields,
    sync.RECONCILE_JOB: sync.run_reconcile,
    **parts.handlers(backups.PART),
}


def plugin_for(settings: Settings) -> Plugin:
    return Plugin(
        database=Database(settings.database_url_app),
        initiative=Initiative(
            api_url=settings.initiative_api_url,
            public_id=plugin_manifest.PUBLIC_ID,
            listing_uid=plugin_manifest.UID,
            statement_key_pem=settings.entitlement_issuer_key_pem,
        ),
        api=InitiativeApi(
            api_url=settings.initiative_api_url,
            public_id=plugin_manifest.PUBLIC_ID,
            key_pem=settings.plugin_private_key_pem,
            public_api_url=settings.public_api_url,
        ),
        sessions=Sessions(
            app="hoard",
            private_key_pem=settings.session_private_key_pem,
            cookie_secure=settings.cookie_secure,
        ),
        sign_in=sign_in_for(settings),
    )


def sign_in_for(settings: Settings) -> SignIn | None:
    """Sign in with Initiative at Hoard's own address, when Hoard has a key to
    seal its renewals with."""
    if settings.sealing_key is None:
        return None
    return SignIn(
        app="hoard",
        issuer=settings.initiative_origin,
        app_origin=settings.app_origin,
        sealing_key=settings.sealing_key,
        cookie_secure=settings.cookie_secure,
        device_scheme=PHONE_APP_SCHEME,
    )


def _version() -> str:
    version = BACKEND_ROOT.parent / "VERSION"
    return version.read_text().strip() if version.is_file() else "0.0.0"


def _operation_id(route: APIRoute) -> str:
    """The route's function name, which names the generated client's call."""
    return route.name


def create_app(settings: Settings | None = None, plugin: Plugin | None = None) -> FastAPI:
    settings = settings or get_settings()
    plugin = plugin or plugin_for(settings)
    version = _version()
    measured = metrics.Metrics(METRICS_PREFIX, version=version)
    measured.watch_pool("app", plugin.database.engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await plugin.start()
        # Until the app stops: the events the outbox holds are sent, stock
        # is pushed to stores, what stores' webhooks say is worked, and
        # queued jobs are run, each reported as it comes round.
        loops = {
            tracking.RUNNER: tracking.deliver_forever(plugin),
            push.RUNNER: push.push_forever(plugin),
            sync.RUNNER: sync.work_forever(plugin),
            jobs.RUNNER: jobs.work_forever(plugin, JOB_HANDLERS),
        }
        workers = [runners.start(runner, loop) for runner, loop in loops.items()]
        try:
            async with AsyncExitStack() as stack:
                # The MCP server, when Hoard serves one, runs while Hoard does.
                if served_mcp is not None:
                    await stack.enter_async_context(served_mcp.lifespan(served_mcp))
                yield
        finally:
            for worker in workers:
                worker.cancel()
            for worker in workers:
                with suppress(asyncio.CancelledError):
                    await worker
            runners.forget(*loops)
            await plugin.stop()

    app = FastAPI(
        title="Hoard",
        version=version,
        lifespan=lifespan,
        # The schema is exported at build time (scripts/export_openapi.py) and
        # not served.
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        generate_unique_id_function=_operation_id,
        # In place of FastAPI's own answer, which ``install`` replaces.
        responses={422: {"description": "REQUEST_INVALID"}},
    )
    install(app, plugin)
    # A change that carries Hoard's cookies comes from Hoard's own pages.
    app.add_middleware(
        SameOriginOnly,
        cookie_names=[
            plugin.sessions.cookie_name,
            *([plugin.sign_in.renewal_cookie] if plugin.sign_in else []),
        ],
        origins=[settings.app_origin],
    )
    # Hoard's phone app calls the API from its own origin, with its session
    # as a Bearer token and never a cookie.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=phone_app_origins(PHONE_APP_ID),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
        allow_credentials=False,
        max_age=600,
    )
    webhook_address = store_hooks.webhook_address(settings.public_api_url)
    # The address a store's sync subscribes its webhooks to.
    app.state.webhook_address = webhook_address

    framing = frame_ancestors(settings.embed_parent_origin)
    if framing is not None:

        @app.middleware("http")
        async def only_initiative_frames(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            response = await call_next(request)
            response.headers["Content-Security-Policy"] = framing
            return response

    # Outside the middleware above, so it sees each request's whole life, and
    # inside the MCP mount's, which hands a bare path on in a copy of the
    # request whose route this would not see from outside it.
    app.add_middleware(metrics.RequestMetrics, metrics=measured)
    app.state.metrics = measured

    app.include_router(api_router)
    # A scrape presenting the deployment's token; no session.
    app.include_router(metrics.router(measured, settings.metrics_token), prefix="/api/v1")
    app.include_router(native_router(settings.ota_dir, version), prefix="/api/v1")
    app.include_router(imports.router(IMPORTERS), prefix="/api/v1")
    app.include_router(
        platform_router(
            hooks={
                **ORGANIZATION_HOOKS,
                **parts.hooks(backups.PART),
                **store_hooks.hooks(webhook_address),
                "email": emails.keep,
            },
            endpoints=ENDPOINTS,
            public=plugin_manifest.PUBLIC_ENDPOINTS,
            # The release this build is, which Initiative holds it to.
            document=plugin_document(
                plugin_manifest.definition(),
                version=version,
                uid=plugin_manifest.UID,
                name=plugin_manifest.NAME,
            ),
        )
    )
    # Initiative's deliveries of the calendar changes Hoard subscribes to.
    app.include_router(calendar_changes.router)

    # An assistant signed in as a person reaches Hoard's MCP server, where
    # people may sign in at Hoard's own address.
    served_mcp = (
        mcp.mount(app, plugin, build_mcp_server(app)) if plugin.sign_in is not None else None
    )
    app.state.mcp = served_mcp

    static = settings.static_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> FileResponse:
        """A built file, or the pages' entry for any other path."""
        if path.split("/", 1)[0] in _NOT_PAGES:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        asset = (static / path).resolve()
        if not asset.is_relative_to(static):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        if asset.is_file():
            return FileResponse(asset)
        index = static / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
