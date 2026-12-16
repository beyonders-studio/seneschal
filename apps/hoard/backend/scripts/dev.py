"""Hoard on your own machine, without Initiative: its settings, an organization
of its own filled with a soap maker's stock, and people to sign in to it as.

    uv run python apps/hoard/backend/scripts/dev.py prepare  # .env, Docker, migrate, seed
    uv run python apps/hoard/backend/scripts/dev.py seed     # migrate, then seed afresh
    uv run python apps/hoard/backend/scripts/dev.py clean    # remove the dev organization
    uv run python apps/hoard/backend/scripts/dev.py people   # who to sign in as, as JSON
    uv run python apps/hoard/backend/scripts/dev.py cookie admin  # a Set-Cookie signing them in

The editor's "Hoard" launch runs ``prepare`` (``.vscode/tasks.json``). In dev,
Vite answers the page's own sign-in with a list of :data:`PEOPLE` and signs
the browser in as the one chosen (``apps/hoard/frontend/vite.config.ts``).

The seed writes as an admin's pages do, through Hoard's own API in process:
the soap setup in the words its picker sends in English, then materials,
purchases, recipes, runs and orders, each through its route. So the data is
only ever what the app itself can make, and ``dev_test.py`` runs it in CI: a
change to the API that the data no longer fits fails there.

Seeding replaces the dev organization whole, so a seed cut short is cleared
by the next. Nothing reaches Initiative, so its contacts and members go
unnamed.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from alembic import command
from fastapi import FastAPI, Response
from httpx2 import ASGITransport, AsyncClient
from initiative_plugin_sdk import keys as sdk_keys
from initiative_plugin_sdk.web import sessions as sdk_sessions

from hoard import plugin_manifest
from hoard.app import create_app, plugin_for
from hoard.core.config import BACKEND_ROOT, Settings
from hoard.db import alembic_config
from seneschal_core import organizations
from seneschal_core.sessions import load_private_key

REPOSITORY = BACKEND_ROOT.parents[2]
ENV = REPOSITORY / ".env"
ENV_EXAMPLE = REPOSITORY / ".env.example"
SETUP_WORDS = BACKEND_ROOT.parent / "frontend" / "public" / "locales" / "en" / "setups.json"

#: Docker Desktop on Windows, as WSL reaches it.
DOCKER_DESKTOP = Path("/mnt/c/Program Files/Docker/Docker/Docker Desktop.exe")

#: The dev organization's community, which no Initiative knows.
COMMUNITY = "dev-community"
#: How long the browser stays signed in: a working day, since there is no
#: Initiative to renew the session from.
SIGNED_IN_FOR = 12 * 60 * 60


@dataclass(frozen=True)
class Person:
    """Someone to sign in as: who they are in the community, and where they
    opened Hoard."""

    #: How the sign-in page lists them.
    name: str
    member_ref: str
    admin: bool = False
    sees_costs: bool = False
    #: The initiative they opened Hoard in; none for the community's settings.
    initiative_id: int | None = 1
    page: str = "stock"


#: The people to sign in as, by key: each kind of member Hoard tells apart.
#: The seed writes as the admin.
PEOPLE = {
    "admin": Person(
        "Admin: runs the community, sees costs", "dev-admin", admin=True, sees_costs=True
    ),
    "settings": Person(
        "Admin, in the community's settings",
        "dev-admin",
        admin=True,
        sees_costs=True,
        initiative_id=None,
        page="settings",
    ),
    "maker": Person("Maker: makes things, sees costs", "dev-maker", sees_costs=True),
    "packer": Person("Packer: ships orders, sees no costs", "dev-packer"),
}

#: The setup the dev organization starts from (``hoard/setups``).
SETUP = "cosmetics_soap"


def write_env() -> None:
    """Write the repository's ``.env`` from ``.env.example`` when there is
    none, and give it a session key when it has none. A key it holds stays."""
    held = ENV.read_text() if ENV.exists() else ENV_EXAMPLE.read_text()
    blank = "HOARD_SESSION_PRIVATE_KEY_PEM=\n"
    if blank in held:
        from seneschal_core.testing import new_key_pem

        key = new_key_pem().replace("\n", r"\n")
        held = held.replace(blank, f"HOARD_SESSION_PRIVATE_KEY_PEM={key}\n")
    if not ENV.exists() or ENV.read_text() != held:
        ENV.write_text(held)
        print(f"Wrote {ENV}")


def _docker_running() -> bool:
    return (
        shutil.which("docker") is not None
        and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    )


def start_database() -> None:
    """The compose database, starting Docker Desktop first when Docker isn't
    running and Docker Desktop is here to start."""
    if not _docker_running():
        if DOCKER_DESKTOP.exists():
            subprocess.Popen(
                [DOCKER_DESKTOP],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        elif sys.platform == "darwin":
            subprocess.run(["open", "-a", "Docker"], check=True)
        else:
            raise SystemExit("Docker isn't running: start it, then launch Hoard again.")
        print("Starting Docker...")
        deadline = time.monotonic() + 180
        while not _docker_running():
            if time.monotonic() > deadline:
                raise SystemExit("Docker didn't start in 3 minutes: start it, then launch again.")
            time.sleep(2)
    subprocess.run(["docker", "compose", "up", "-d", "--wait", "db"], cwd=REPOSITORY, check=True)


def migrate() -> None:
    command.upgrade(alembic_config(), "head")


def _sessions(settings: Settings) -> sdk_sessions.Sessions:
    """Hoard's sessions, signed with its own key, lasting :data:`SIGNED_IN_FOR`."""
    key = load_private_key(settings.session_private_key_pem)
    return sdk_sessions.Sessions(
        app="hoard",
        key=sdk_keys.SigningKey(key, sdk_keys.thumbprint(key.public_key())),
        cookie_secure=settings.cookie_secure,
        lifetime=SIGNED_IN_FOR,
    )


def session_for(settings: Settings, organization_id: int, person: Person) -> str:
    """A browser session for ``person`` in the organization."""
    place = sdk_sessions.SessionPlace(
        organization_id=organization_id,
        community_ref=COMMUNITY,
        member_ref=person.member_ref,
        page=person.page,
        initiative_id=person.initiative_id,
        admin=person.admin,
        permissions=("use", *([plugin_manifest.SEE_COSTS] if person.sees_costs else [])),
    )
    return _sessions(settings).mint(place, via="browser")


def set_cookie(settings: Settings, organization_id: int, person: Person) -> str:
    """The ``Set-Cookie`` value that signs a browser in to the organization
    as ``person``, with the attributes Hoard gives its own session cookie."""
    response = Response()
    token = session_for(settings, organization_id, person)
    _sessions(settings).set_cookie(response, token, framed=False)
    return response.headers["set-cookie"]


def _word(words: Any, key: str) -> str:
    """The word at ``key`` in a locale's words, its parts split by dots as
    i18next reads them."""
    for part in key.split("."):
        words = words[part]
    return words


def _on(days: int) -> str:
    """The date ``days`` from today, so expiry and cure dates stay as near
    as they were seeded, whenever it is seeded."""
    return (date.today() + timedelta(days=days)).isoformat()


async def _call(client: AsyncClient, method: str, path: str, body: Any = None) -> Any:
    answer = await client.request(method, f"/api/v1{path}", json=body)
    if answer.is_error:
        raise RuntimeError(f"{method} {path} answered {answer.status_code}: {answer.text}")
    return answer.json() if answer.content else None


async def fill(client: AsyncClient) -> dict[str, int]:
    """Fill the organization ``client`` is signed in to, as its admin would, and
    answer how much of each thing it made."""
    # The setup in the words its picker sends, from the English locale.
    offered = await _call(client, "GET", "/setups")
    [setup] = [each for each in offered["items"] if each["key"] == SETUP]
    locale = json.loads(SETUP_WORDS.read_text())["setups"][SETUP]
    words = {key: _word(locale, key) for key in setup["words"]}
    await _call(client, "POST", f"/setups/{SETUP}/add", {"words": words})

    units = {
        unit["standard"]: unit["id"]
        for unit in (await _call(client, "GET", "/settings/units"))["items"]
    }
    categories = {
        category["name"]: category["id"]
        for category in (await _call(client, "GET", "/settings/categories"))["items"]
    }

    def category(key: str) -> int:
        return categories[words[f"categories.{key}"]]

    # Materials: what goes into the soap, and what it is packed in.
    materials: dict[str, int] = {}
    for name, kind, unit, low in [
        ("Olive oil", "oil_butter", "gram", "4000"),
        ("Coconut oil", "oil_butter", "gram", None),
        ("Shea butter", "oil_butter", "gram", None),
        ("Sodium hydroxide", "lye", "gram", "500"),
        ("Lavender essential oil", "essential_oil_fragrance", "gram", None),
        ("Activated charcoal", "colorant_additive", "gram", None),
        ("Beeswax", "wax", "gram", None),
        ("Soap box", "packaging", "each", "50"),
    ]:
        made = await _call(
            client,
            "POST",
            "/materials",
            {
                "name": name,
                "tracking_unit_id": units[unit],
                "category_id": category(kind),
                "low_stock_limit": low,
            },
        )
        materials[name] = made["id"]

    # Products: two soaps that cure, a balm that doesn't, and a dish bought in.
    products: dict[str, int] = {}
    for name, kind, price, cure_days in [
        ("Lavender soap bar", "soap", "9.00", 28),
        ("Charcoal soap bar", "soap", "9.00", 28),
        ("Beeswax lip balm", "skin_hair_care", "5.00", None),
        ("Wooden soap dish", "accessory", "12.00", None),
    ]:
        made = await _call(
            client,
            "POST",
            "/products",
            {
                "name": name,
                "category_id": category(kind),
                "default_price": price,
                "cure_days": cure_days,
            },
        )
        products[name] = made["variations"][0]["id"]

    # A purchase received a month ago, the lavender oil in it expiring soon.
    bought = await _call(
        client,
        "POST",
        "/purchases",
        {
            "dated_on": _on(-30),
            "paid": True,
            "lines": [
                {"item_id": materials[name], "purchase_quantity": quantity, "unit_cost": cost}
                for name, quantity, cost in [
                    ("Olive oil", "5000", "0.012"),
                    ("Coconut oil", "3000", "0.010"),
                    ("Shea butter", "2000", "0.020"),
                    ("Sodium hydroxide", "1000", "0.008"),
                    ("Lavender essential oil", "250", "0.300"),
                    ("Activated charcoal", "200", "0.050"),
                    ("Beeswax", "1000", "0.025"),
                    ("Soap box", "200", "0.350"),
                ]
            ]
            + [
                {
                    "item_id": products["Wooden soap dish"],
                    "purchase_quantity": "12",
                    "unit_cost": "4.50",
                }
            ],
        },
    )
    expiring = {"Lavender essential oil": _on(20), "Olive oil": _on(365), "Coconut oil": _on(365)}
    for number, line in enumerate(bought["lines"], start=1):
        await _call(
            client,
            "POST",
            f"/purchases/{bought['id']}/lines/{line['id']}/receive",
            {
                "received_on": _on(-28),
                "number": f"L{_on(-28).replace('-', '')}-{number:02}",
                "expires_on": expiring.get(line["item"]["name"]),
            },
        )
    # And another on order, not yet in.
    await _call(
        client,
        "POST",
        "/purchases",
        {
            "dated_on": _on(-3),
            "expected_on": _on(7),
            "lines": [
                {
                    "item_id": materials["Olive oil"],
                    "purchase_quantity": "5000",
                    "unit_cost": "0.012",
                },
                {
                    "item_id": materials["Sodium hydroxide"],
                    "purchase_quantity": "1000",
                    "unit_cost": "0.008",
                },
            ],
        },
    )

    # Recipes, each written in its materials' own units.
    soap = {
        "Olive oil": "450",
        "Coconut oil": "300",
        "Shea butter": "150",
        "Sodium hydroxide": "130",
        "Soap box": "10",
    }
    for product, batch, lines in [
        ("Lavender soap bar", "10", soap | {"Lavender essential oil": "30"}),
        ("Charcoal soap bar", "10", soap | {"Activated charcoal": "20"}),
        ("Beeswax lip balm", "20", {"Beeswax": "80", "Shea butter": "80", "Olive oil": "40"}),
    ]:
        await _call(
            client,
            "POST",
            "/recipes",
            {
                "variation_id": products[product],
                "batch_quantity": batch,
                "lines": [
                    {"item_id": materials[name], "written": amount}
                    for name, amount in lines.items()
                ],
            },
        )

    # Runs: lavender made three weeks ago and still curing, balm made and
    # ready to sell, charcoal in progress, and more lavender planned.
    for product, batches, started, completed, made in [
        ("Lavender soap bar", "2", -22, -21, "20"),
        ("Beeswax lip balm", "1", -11, -10, "20"),
        ("Charcoal soap bar", "2", -1, None, None),
        ("Lavender soap bar", "1", None, None, None),
    ]:
        run = await _call(
            client, "POST", "/runs", {"item_id": products[product], "planned_batches": batches}
        )
        if started is not None:
            await _call(client, "POST", f"/runs/{run['id']}/start", {"started_on": _on(started)})
        if completed is not None:
            await _call(
                client,
                "POST",
                f"/runs/{run['id']}/complete",
                {"actual_quantity": made, "completed_on": _on(completed)},
            )

    # Orders: one shipped last week, one open and due soon.
    shipped = await _call(
        client,
        "POST",
        "/orders",
        {
            "customer_contact_id": 1,
            "ordered_on": _on(-8),
            "paid": True,
            "lines": [
                {"item_id": products["Beeswax lip balm"], "quantity": "4"},
                {"item_id": products["Wooden soap dish"], "quantity": "2"},
            ],
        },
    )
    shipment = await _call(client, "POST", "/shipments", {"order_id": shipped["id"]})
    await _call(
        client, "POST", f"/shipments/{shipment['shipments'][0]['id']}/ship", {"shipped_on": _on(-7)}
    )
    await _call(
        client,
        "POST",
        "/orders",
        {
            "customer_contact_id": 2,
            "due_on": _on(5),
            "lines": [
                {"item_id": products["Beeswax lip balm"], "quantity": "3"},
                {"item_id": products["Lavender soap bar"], "quantity": "6"},
            ],
        },
    )
    return {
        "materials": len(materials),
        "products": len(products),
        "purchases": 2,
        "runs": 4,
        "orders": 2,
    }


def client_for(app: FastAPI, settings: Settings, organization_id: int) -> AsyncClient:
    """A client calling ``app`` in process as the admin's browser does: from
    Hoard's origin, with the session in its cookie."""
    client = AsyncClient(
        transport=ASGITransport(app=app),
        base_url=settings.app_origin,
        headers={"Origin": settings.app_origin},
    )
    token = session_for(settings, organization_id, PEOPLE["admin"])
    client.cookies.set(_sessions(settings).cookie_name, token)
    return client


async def _dev_organization(settings: Settings, *, fresh: bool) -> int:
    """The dev organization's id, made on first sight; with ``fresh``, made
    anew, the one before it erased with every row naming it."""
    plugin = plugin_for(settings)
    try:
        async with plugin.database.session() as db:
            if fresh:
                await organizations.erase(db, COMMUNITY)
            organization_id = await organizations.organization_for(
                db, community_ref=COMMUNITY, plugin_install_id=1
            )
            await db.commit()
        return organization_id
    finally:
        await plugin.stop()


async def seed(settings: Settings) -> None:
    organization_id = await _dev_organization(settings, fresh=True)
    plugin = plugin_for(settings)
    # Refuses a serving login the organization policy doesn't bind, as serving does.
    await plugin.start()
    try:
        async with client_for(create_app(settings, plugin), settings, organization_id) as client:
            made = await fill(client)
    finally:
        await plugin.stop()
    print(
        f"Seeded {COMMUNITY} (organization {organization_id}): "
        + ", ".join(f"{count} {what}" for what, count in made.items())
    )


async def clean(settings: Settings) -> None:
    plugin = plugin_for(settings)
    try:
        async with plugin.database.session() as db:
            erased = await organizations.erase(db, COMMUNITY)
            await db.commit()
    finally:
        await plugin.stop()
    print(f"Removed {COMMUNITY}" if erased else f"No {COMMUNITY} to remove")


def main(task: str = "", *arguments: str) -> None:
    if task == "people":
        print(json.dumps([{"key": key, "name": person.name} for key, person in PEOPLE.items()]))
        return
    if task == "prepare":
        write_env()
        start_database()
    settings = Settings()
    if task in ("prepare", "seed"):
        migrate()
        asyncio.run(seed(settings))
    elif task == "clean":
        asyncio.run(clean(settings))
    elif task == "cookie" and len(arguments) == 1 and arguments[0] in PEOPLE:
        organization_id = asyncio.run(_dev_organization(settings, fresh=False))
        print(set_cookie(settings, organization_id, PEOPLE[arguments[0]]))
    else:
        raise SystemExit(
            "usage: dev.py prepare|seed|clean|people|cookie <" + "|".join(PEOPLE) + ">"
        )


if __name__ == "__main__":
    main(*sys.argv[1:])
