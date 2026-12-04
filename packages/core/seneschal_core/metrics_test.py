"""What an app measures: each request by the route that answered it, the
pool, the build and the runners, read only by a scrape presenting the token."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.responses import StreamingResponse
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy.pool import NullPool
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from seneschal_core import runners
from seneschal_core.db import create_async_engine
from seneschal_core.metrics import Metrics, RequestMetrics, router
from seneschal_core.runners import Runner

TOKEN = "s3cret-token"
METRICS = "/api/v1/metrics"
URL = "postgresql+asyncpg://app:app@localhost:5432/app"


def _app(measured: Metrics, token: str | None = TOKEN) -> FastAPI:
    """An app laid out as an app's is: its API under ``/api/v1``, a router
    included in a router, a mounted app, and the metrics route."""
    things = APIRouter(prefix="/things")

    @things.get("/{thing_id}")
    async def read_thing(thing_id: int) -> dict[str, int]:
        return {"id": thing_id}

    @things.get("/{thing_id}/broken")
    async def break_thing(thing_id: int) -> None:
        raise RuntimeError("broken")

    @things.get("/{thing_id}/stream")
    async def stream_thing(thing_id: int) -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            for chunk in (b"one,", b"two,", b"three"):
                yield chunk

        return StreamingResponse(chunks(), media_type="text/plain")

    api = APIRouter(prefix="/api/v1")
    api.include_router(things)
    app = FastAPI()
    app.include_router(api)
    app.include_router(router(measured, token), prefix="/api/v1")
    mounted = Starlette(routes=[Route("/", lambda _: PlainTextResponse("ok"))])
    app.mount("/api/v1/mounted", mounted)
    app.mount("/api/v1/shelves/{shelf}", mounted)
    app.add_middleware(RequestMetrics, metrics=measured)
    return app


@pytest.fixture
def measured() -> Metrics:
    return Metrics("app", version="1.2.3")


@pytest.fixture
async def client(measured: Metrics) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=_app(measured), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _requests(measured: Metrics, method: str, route: str, status: str) -> float | None:
    return measured.registry.get_sample_value(
        "app_http_requests_total", {"method": method, "route": route, "status": status}
    )


# Requests.


async def test_a_request_is_counted_by_its_route_as_written(client, measured: Metrics):
    for thing_id in (1, 2, 3):
        assert (await client.get(f"/api/v1/things/{thing_id}")).status_code == 200

    assert _requests(measured, "GET", "/api/v1/things/{thing_id}", "200") == 3
    assert (
        measured.registry.get_sample_value(
            "app_http_request_duration_seconds_count",
            {"method": "GET", "route": "/api/v1/things/{thing_id}"},
        )
        == 3
    )
    in_progress = measured.registry.get_sample_value(
        "app_http_requests_in_progress", {"method": "GET"}
    )
    assert in_progress == 0
    assert "/api/v1/things/2" not in measured.exposition().decode()


async def test_a_request_no_route_answered_is_unmatched(client, measured: Metrics):
    assert (await client.get("/someone/typed/this")).status_code == 404

    assert _requests(measured, "GET", "unmatched", "404") == 1
    assert "/someone/typed/this" not in measured.exposition().decode()


async def test_a_request_the_app_raised_on_is_a_500(client, measured: Metrics):
    assert (await client.get("/api/v1/things/1/broken")).status_code == 500

    assert _requests(measured, "GET", "/api/v1/things/{thing_id}/broken", "500") == 1


async def test_a_route_of_a_mounted_app_is_counted_under_the_mount(client, measured: Metrics):
    assert (await client.get("/api/v1/mounted/")).status_code == 200

    assert _requests(measured, "GET", "/api/v1/mounted/", "200") == 1


async def test_a_mount_whose_path_holds_a_value_is_unmatched(client, measured: Metrics):
    assert (await client.get("/api/v1/shelves/pantry/")).status_code == 200

    assert _requests(measured, "GET", "unmatched", "200") == 1
    assert "pantry" not in measured.exposition().decode()


async def test_a_method_outside_the_standard_ones_is_other(client, measured: Metrics):
    await client.request("BREW", "/api/v1/things/1")

    assert _requests(measured, "other", "/api/v1/things/{thing_id}", "405") == 1
    assert "BREW" not in measured.exposition().decode()


async def test_a_streamed_answer_arrives_whole(client, measured: Metrics):
    answer = await client.get("/api/v1/things/1/stream")

    assert (answer.status_code, answer.content) == (200, b"one,two,three")
    assert _requests(measured, "GET", "/api/v1/things/{thing_id}/stream", "200") == 1


async def test_each_message_of_a_stream_passes_through_as_it_was_sent(measured: Metrics):
    sent: list[Message] = [
        {"type": "http.response.start", "status": 200, "headers": []},
        {"type": "http.response.body", "body": b"one", "more_body": True},
        {"type": "http.response.body", "body": b"two", "more_body": False},
    ]
    passed: list[Message] = []
    in_progress: list[float | None] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        for message in sent:
            await send(message)
            in_progress.append(
                measured.registry.get_sample_value(
                    "app_http_requests_in_progress", {"method": "GET"}
                )
            )

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        passed.append(message)

    scope: Scope = {"type": "http", "method": "GET", "path": "/stream", "headers": []}
    await RequestMetrics(app, metrics=measured)(scope, receive, send)

    assert passed == sent
    assert all(message is original for message, original in zip(passed, sent, strict=True))
    assert in_progress == [1, 1, 1]
    assert _requests(measured, "GET", "unmatched", "200") == 1


async def test_another_kind_of_connection_passes_untouched(measured: Metrics):
    reached: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope["type"])

    async def receive() -> Message:
        return {}

    async def send(message: Message) -> None:
        pass

    await RequestMetrics(app, metrics=measured)({"type": "lifespan"}, receive, send)

    assert reached == ["lifespan"]
    assert "app_http_requests_total{" not in measured.exposition().decode()


# The scrape-time series.


def test_the_build_is_reported(measured: Metrics):
    assert measured.registry.get_sample_value("app_build_info", {"version": "1.2.3"}) == 1


def test_no_created_series_are_reported(measured: Metrics):
    measured.http_requests.labels("GET", "/", "200").inc()

    assert "_created" not in measured.exposition().decode()


async def test_a_queue_pool_is_reported_and_any_other_pool_is_not(measured: Metrics):
    pooled = create_async_engine(URL, pool_size=3)
    unpooled = create_async_engine(URL, poolclass=NullPool)
    try:
        measured.watch_pool("app", pooled)
        measured.watch_pool("other", unpooled)

        reported = {
            state: measured.registry.get_sample_value(
                "app_db_pool_connections", {"engine": "app", "state": state}
            )
            for state in ("checked_out", "idle", "overflow")
        }
        assert reported == {"checked_out": 0, "idle": 0, "overflow": 0}
        assert 'engine="other"' not in measured.exposition().decode()
    finally:
        await pooled.dispose()
        await unpooled.dispose()


@pytest.fixture
def watched() -> Iterator[Runner]:
    runner = Runner("sweeper", stale_after=180.0)
    yield runner
    runners.forget(runner)


async def test_each_started_runner_reports_since_its_pass_and_its_bound(
    measured: Metrics, watched: Runner
):
    stop = asyncio.Event()
    task = runners.start(watched, stop.wait())  # ty: ignore[invalid-argument-type]
    try:
        since = measured.registry.get_sample_value(
            "app_runner_seconds_since_pass", {"runner": "sweeper"}
        )
        bound = measured.registry.get_sample_value(
            "app_runner_stale_after_seconds", {"runner": "sweeper"}
        )
        assert since is not None and 0 <= since < 5
        assert bound == 180
    finally:
        stop.set()
        await task

    runners.forget(watched)
    assert 'runner="sweeper"' not in measured.exposition().decode()


# The route.


async def test_the_route_is_not_there_until_a_token_is_set(measured: Metrics):
    for token in (None, "", "  "):
        app = _app(measured, token)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            answer = await client.get(METRICS, headers={"Authorization": "Bearer anything"})

        assert (answer.status_code, answer.content) == (404, b""), token


async def test_a_scrape_without_the_token_is_refused(client):
    for authorization in (None, "Bearer wrong", "Basic c2NyYXBlOnM=", TOKEN, "Bearer"):
        headers = {"Authorization": authorization} if authorization else {}

        answer = await client.get(METRICS, headers=headers)

        assert answer.status_code == 401, authorization
        assert answer.headers["www-authenticate"] == "Bearer"
        assert answer.content == b""


async def test_a_scrape_presenting_the_token_reads_every_series(client):
    await client.get("/api/v1/things/1")

    for authorization in (f"Bearer {TOKEN}", f"bearer  {TOKEN} "):
        answer = await client.get(METRICS, headers={"Authorization": authorization})

        assert answer.status_code == 200, authorization
        assert answer.headers["content-type"].startswith("text/plain")
        body = answer.text
        assert (
            'app_http_requests_total{method="GET",route="/api/v1/things/{thing_id}",status="200"}'
            in body
        )
        assert 'app_build_info{version="1.2.3"} 1.0' in body
        assert "python_info{" in body
