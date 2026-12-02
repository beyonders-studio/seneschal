"""Hoard's app: its API, the plug-in platform's routes and its pages."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx2 import URL, ASGITransport, AsyncClient

from hoard import plugin_manifest
from hoard.app import create_app, frame_ancestors, sign_in_for
from hoard.core.config import Settings
from seneschal_core.db import ServingLoginRefused


async def test_it_answers_that_it_is_up_and_ready(client):
    for path in ("/api/v1/healthz", "/api/v1/readyz"):
        answer = await client.get(path)

        assert (answer.status_code, answer.json()) == (200, {"status": "ok"})


def test_only_initiative_and_its_phone_apps_may_frame_its_pages():
    assert frame_ancestors(None) is None
    assert frame_ancestors("https://initiative.example/") == (
        "frame-ancestors https://initiative.example https://studio.beyonders.initiative "
        "capacitor://studio.beyonders.initiative capacitor://localhost"
    )


async def test_it_starts_on_the_serving_login_and_refuses_the_owner(settings: Settings):
    async with create_app(settings).router.lifespan_context(FastAPI()):
        pass

    owner = settings.model_copy(update={"database_url_app": settings.database_url})
    with pytest.raises(ServingLoginRefused, match="owns tables"):
        async with create_app(owner).router.lifespan_context(FastAPI()):
            pass


async def test_a_page_signs_in_with_its_handoff(client, initiative_stand_in, community_ref):
    token = initiative_stand_in.handoff(
        community_ref=community_ref, member_ref="member-1", page="stock", initiative_id=4
    )

    exchanged = await client.post(
        "/api/v1/auth/handoff/exchange",
        json={"handoff_token": token, "theme": "light", "locale": "en"},
    )

    assert exchanged.status_code == 200
    assert exchanged.headers["set-cookie"].startswith("hoard_session=")
    assert (await client.get("/api/v1/auth/me")).json() == {
        "member_ref": "member-1",
        "community_ref": community_ref,
        "initiative_id": 4,
        "page": "stock",
        "admin": False,
        "permissions": ["use"],
        "theme": "light",
        "locale": "en",
        "read_only": False,
        "plan": None,
    }


async def test_initiative_reaches_hoards_hooks(client, initiative_stand_in, community_ref):
    async def call(hook: str, body: dict):
        token = initiative_stand_in.lifecycle(hook, community_ref=community_ref)
        return await client.post(
            f"/v1/hooks/{hook}", json=body, headers={"Authorization": f"Bearer {token}"}
        )

    statement = initiative_stand_in.statement(
        1,
        {"plan": "workshop", "active": True, "paid_through": "2026-12-11T00:00:00+00:00"},
        community_ref=community_ref,
    )
    for hook, body in (
        ("installed", {}),
        ("community_status", {"status": "active"}),
        ("plugin_status", {"status": "active"}),
        ("entitlement", {"statement": statement}),
        ("uninstalled", {}),
        ("erase", {}),
    ):
        assert (await call(hook, body)).status_code == 204, hook
    assert (await call("schedule", {"schedule": "nightly", "since": None})).status_code == 400
    assert (await call("nothing", {})).status_code == 404


async def test_each_page_opens_the_built_pages(client):
    for _, path, _, _ in plugin_manifest.PAGES:
        answer = await client.get(path)
        assert answer.status_code == 200, path
        assert answer.text.startswith("<!doctype html>")
        assert answer.headers["cache-control"] == "no-cache"

    asset = await client.get("/assets/app.js")
    assert (asset.status_code, asset.text) == (200, "console.log('hoard')")


async def test_only_pages_fall_back_to_the_built_pages(client):
    for path in ("/api/v1/nothing", "/v1/hooks/installed", "/.well-known/jwks.json"):
        assert (await client.get(path)).status_code == 404, path


async def test_nothing_outside_the_built_pages_is_served(client):
    answer = await client.get("/%2e%2e/beside.txt")

    assert "not a page" not in answer.text


async def test_its_answers_carry_the_framing_policy(app: FastAPI, settings: Settings):
    framed = settings.model_copy(update={"embed_parent_origin": "https://initiative.example"})
    hoard = create_app(framed, app.state.plugin)
    async with AsyncClient(transport=ASGITransport(app=hoard), base_url="http://test") as client:
        answer = await client.get("/api/v1/healthz")

    assert answer.headers["content-security-policy"] == frame_ancestors(
        "https://initiative.example"
    )


async def test_a_person_may_sign_in_at_hoards_own_address(client, settings: Settings):
    started = await client.get("/api/v1/auth/sign-in/start")

    location = URL(started.headers["location"])
    assert (started.status_code, str(location.copy_with(query=None))) == (
        303,
        "http://initiative.test/oauth/authorize",
    )
    assert location.params["client_id"] == plugin_manifest.PUBLIC_ID
    assert location.params["redirect_uri"] == (
        f"{settings.app_origin}{plugin_manifest.SIGN_IN_RETURN_PATH}"
    )


async def test_without_a_sealing_key_hoard_opens_only_inside_initiative(settings: Settings):
    assert sign_in_for(settings.model_copy(update={"sealing_key": None})) is None


async def test_a_change_carrying_hoards_cookie_from_another_site_is_refused(client):
    client.cookies.set("hoard_session", "anything")

    refused = await client.post(
        "/api/v1/auth/refresh", headers={"Origin": "https://elsewhere.example"}
    )

    assert (refused.status_code, refused.json()) == (403, {"detail": "CROSS_SITE_REQUEST"})


async def test_hoards_phone_app_may_call_its_api_from_its_own_origin(client):
    asked = await client.options(
        "/api/v1/auth/me",
        headers={
            "Origin": "https://studio.beyonders.hoard",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    elsewhere = await client.options(
        "/api/v1/auth/me",
        headers={"Origin": "https://elsewhere.example", "Access-Control-Request-Method": "GET"},
    )

    assert asked.headers["access-control-allow-origin"] == "https://studio.beyonders.hoard"
    assert "access-control-allow-credentials" not in asked.headers
    assert "access-control-allow-origin" not in elsewhere.headers


async def test_hoard_serves_its_phone_apps_bundle_from_its_image(
    app: FastAPI, settings: Settings, tmp_path
):
    (tmp_path / "bundle.zip").write_bytes(b"PK zip")
    hoard = create_app(settings.model_copy(update={"ota_dir": tmp_path}), app.state.plugin)
    async with AsyncClient(transport=ASGITransport(app=hoard), base_url="http://test") as client:
        manifest = await client.get("/api/v1/native/bundle/manifest")

    assert (manifest.status_code, manifest.json()["url"]) == (
        200,
        "/api/v1/native/bundle/download",
    )
