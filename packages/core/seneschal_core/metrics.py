"""What an app measures, for a metrics scrape to read at ``GET /api/v1/metrics``.

An app makes one :class:`Metrics` under its own prefix (``hoard``), so that a
scraper reading several services never adds their series together. It adds
:class:`RequestMetrics` as its outermost middleware, reports its serving
engine's pool (:meth:`Metrics.watch_pool`), starts its background loops
through :func:`seneschal_core.runners.start`, and includes :func:`router`
under ``/api/v1``. The series, each under the prefix:

* ``http_requests_total{method,route,status}``,
  ``http_request_duration_seconds{method,route}`` and
  ``http_requests_in_progress{method}``: every request, by the route that
  answered it as the route is written (``unmatched`` when none did), never as
  the path was typed.
* ``db_pool_connections{engine,state}``: each watched engine's connections,
  read at the scrape: ``checked_out``, ``idle``, and ``overflow`` beyond the
  pool's size.
* ``build_info{version}``: the release running.
* ``runner_seconds_since_pass{runner}`` and
  ``runner_stale_after_seconds{runner}``: how long since each background
  runner came round, and how long it may go before it counts as wedged
  (:mod:`seneschal_core.runners`).

Beside them, unprefixed, the process's own: its CPU, memory and open files,
the interpreter's garbage collection and its version.

Labels are methods, route templates, status codes, and engine and runner
names: never an organization, a community or a person. Every series is per
process, so a deployment running several replicas adds theirs up with ``sum``.

The route answers only a scrape presenting the deployment's token as a Bearer
token, compared in constant time, and is not there (404) while no token is set.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator, Mapping
from typing import Any

from fastapi import APIRouter, Request, Response, status
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    Info,
    PlatformCollector,
    ProcessCollector,
    disable_created_metrics,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool
from starlette.routing import Mount
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from seneschal_core import runners

# A counter's ``_created`` series, the time it was made, would double the
# series scraped and says nothing a rate does not.
disable_created_metrics()

#: The route, under ``/api/v1``.
PATH = "/metrics"
#: Seconds, from a cached read to a request nobody should have waited for.
REQUEST_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
#: The route label of a request no route answered. The path itself would be a
#: new series for every path anybody typed.
UNMATCHED_ROUTE = "unmatched"
#: The methods a request is labelled by; anything else is ``other``.
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def method_label(method: str | None) -> str:
    return method if method in METHODS else "other"


class Metrics:
    """One app's series, on a registry of its own."""

    def __init__(self, prefix: str, *, version: str) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        GCCollector(registry=self.registry)
        self.http_requests = Counter(
            f"{prefix}_http_requests",
            "HTTP requests answered, by route template and status.",
            ("method", "route", "status"),
            registry=self.registry,
        )
        self.http_request_duration = Histogram(
            f"{prefix}_http_request_duration_seconds",
            "Time from a request arriving to its response finishing.",
            ("method", "route"),
            buckets=REQUEST_BUCKETS,
            registry=self.registry,
        )
        self.http_requests_in_progress = Gauge(
            f"{prefix}_http_requests_in_progress",
            "HTTP requests being answered right now.",
            ("method",),
            registry=self.registry,
        )
        Info(
            f"{prefix}_build", "The release this process is running.", registry=self.registry
        ).info({"version": version})
        #: The engines whose pools are reported, by the label they are reported under.
        self._engines: dict[str, AsyncEngine] = {}
        self.registry.register(_PoolCollector(prefix, self._engines))
        self.registry.register(_RunnerCollector(prefix))

    def watch_pool(self, label: str, engine: AsyncEngine) -> None:
        """Report ``engine``'s connection pool on every scrape. The engine is
        held rather than its pool, which disposing the engine replaces."""
        self._engines[label] = engine

    def exposition(self) -> bytes:
        """Every series, in the text format a scrape reads."""
        return generate_latest(self.registry)


class _PoolCollector(Collector):
    """Each watched engine's connections, read when the scrape asks."""

    def __init__(self, prefix: str, engines: Mapping[str, AsyncEngine]) -> None:
        self.name = f"{prefix}_db_pool_connections"
        self.engines = engines

    def collect(self) -> Iterator[GaugeMetricFamily]:
        family = GaugeMetricFamily(
            self.name,
            "Connections in each engine's pool: checked out, idle, or beyond the pool's size.",
            labels=("engine", "state"),
        )
        for label, engine in self.engines.items():
            pool = engine.pool
            # Only a queue pool keeps these counts; one that opens a
            # connection per use has nothing to report.
            if not isinstance(pool, QueuePool):
                continue
            family.add_metric((label, "checked_out"), pool.checkedout())
            family.add_metric((label, "idle"), pool.checkedin())
            family.add_metric((label, "overflow"), max(pool.overflow(), 0))
        yield family


class _RunnerCollector(Collector):
    """How long since each started runner came round, and its bound, read
    when the scrape asks."""

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix

    def collect(self) -> Iterator[GaugeMetricFamily]:
        since = GaugeMetricFamily(
            f"{self.prefix}_runner_seconds_since_pass",
            "Seconds since each background runner last came round: started a "
            "pass, or an organization's turn within one.",
            labels=("runner",),
        )
        bound = GaugeMetricFamily(
            f"{self.prefix}_runner_stale_after_seconds",
            "Seconds a background runner may go without coming round before it counts as wedged.",
            labels=("runner",),
        )
        for runner, seconds in runners.seconds_since_pass():
            since.add_metric((runner.name,), seconds)
            bound.add_metric((runner.name,), runner.stale_after)
        yield since
        yield bound


# The request edge.


def route_template(scope: Scope, *, root_path: str = "", app: Any = None) -> str | None:
    """The route that answered, as it is written rather than as it was
    typed; None when no route did. ``root_path`` and ``app`` are the scope's
    when the request arrived.

    An included router's route knows only its path within the router, so the
    whole template is read off FastAPI's effective route context first. A
    route of an app mounted beneath (an MCP server) knows only its path within
    the mount: the mount's path goes before it when it is how one of ``app``'s
    mounts is written, so that it holds no value anybody typed."""
    effective = scope.get("fastapi", {}).get("effective_route_context")
    template = getattr(effective, "path_format", None) or getattr(scope.get("route"), "path", None)
    if not isinstance(template, str):
        return None
    mounted = scope.get("root_path", "").removeprefix(root_path)
    if not mounted:
        return template
    mounts = {
        route.path
        for route in getattr(getattr(app, "router", None), "routes", ())
        if isinstance(route, Mount)
    }
    return mounted + template if mounted in mounts else None


class RequestMetrics:
    """Times and counts every request. Pure ASGI, so a streamed answer passes
    straight through; add it last, so it sees each request's whole life."""

    def __init__(self, app: ASGIApp, *, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        root_path, app = scope.get("root_path", ""), scope.get("app")
        method = method_label(scope.get("method"))
        in_progress = self.metrics.http_requests_in_progress.labels(method=method)
        answered: dict[str, int] = {}

        async def watched_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                answered["status"] = message["status"]
            await send(message)

        in_progress.inc()
        began = time.perf_counter()
        try:
            await self.app(scope, receive, watched_send)
        finally:
            elapsed = time.perf_counter() - began
            in_progress.dec()
            route = route_template(scope, root_path=root_path, app=app) or UNMATCHED_ROUTE
            # No response started: the app raised, and the server answers 500.
            status_code = str(answered.get("status", status.HTTP_500_INTERNAL_SERVER_ERROR))
            self.metrics.http_requests.labels(method, route, status_code).inc()
            self.metrics.http_request_duration.labels(method, route).observe(elapsed)


# The route.


def _bearer(authorization: str | None) -> str | None:
    """The token an ``Authorization`` header carries under the ``Bearer``
    scheme, in any case; None when it carries none."""
    scheme, _, token = (authorization or "").partition(" ")
    return token if scheme.lower() == "bearer" and token else None


def router(metrics: Metrics, token: str | None) -> APIRouter:
    """``GET /metrics``, for an app to include under ``/api/v1``: its series,
    for a scrape presenting ``token`` as a Bearer token, the space around it
    trimmed. Any other is answered 401; while ``token`` is None or blank, the
    route answers 404, as if it were not there. It needs no session."""
    expected = (token or "").strip().encode()
    routes = APIRouter()

    @routes.get(PATH, include_in_schema=False)
    async def read_metrics(request: Request) -> Response:
        if not expected:
            return Response(status_code=status.HTTP_404_NOT_FOUND)
        presented = _bearer(request.headers.get("authorization"))
        if presented is None or not secrets.compare_digest(presented.strip().encode(), expected):
            return Response(
                status_code=status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"}
            )
        return Response(metrics.exposition(), media_type=CONTENT_TYPE_LATEST)

    return routes
