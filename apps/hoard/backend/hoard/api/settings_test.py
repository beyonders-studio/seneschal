"""The organization's settings."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlmodel import select

from hoard import units
from hoard.records import (
    AdjustmentReason,
    Channel,
    DefaultReason,
    Item,
    ItemType,
    Location,
    OrganizationSettings,
    ProductionRun,
    RunStatus,
    Store,
    Unit,
)
from seneschal_core.db import WriteSession


async def test_settings_read_as_their_defaults_until_changed(client, sign_in, db: WriteSession):
    await sign_in(client)
    assert (await client.get("/api/v1/settings")).json() == {
        "currency": "USD",
        "base_word": None,
        "recipe_word": None,
        "kit_word": None,
        "auto_manufacture": "off",
        "regimes": [],
        "labour_rate": None,
        "overhead": None,
        "purchase_tax_in_cost": False,
        "warn_days": 30,
        "making": True,
        "selling": True,
        "kits": False,
        "sds_review_years": None,
    }

    db.add(OrganizationSettings(organization_id=db.organization_id, currency="EUR"))
    await db.commit()
    assert (await client.get("/api/v1/settings")).json()["currency"] == "EUR"

    # A change leaves what it does not send as it is.
    await sign_in(client, admin=True)
    changed = await client.patch("/api/v1/settings", json={"auto_manufacture": "out_of_stock"})
    assert changed.json() == {
        "currency": "EUR",
        "base_word": None,
        "recipe_word": None,
        "kit_word": None,
        "auto_manufacture": "out_of_stock",
        "regimes": [],
        "labour_rate": None,
        "overhead": None,
        "purchase_tax_in_cost": False,
        "warn_days": 30,
        "making": True,
        "selling": True,
        "kits": False,
        "sds_review_years": None,
    }
    # Regimes are kept once each, in their own order.
    ticked = await client.patch(
        "/api/v1/settings", json={"regimes": ["eu_cosmetics", "us_cosmetics", "eu_cosmetics"]}
    )
    assert ticked.json()["regimes"] == ["us_cosmetics", "eu_cosmetics"]
    unknown = await client.patch("/api/v1/settings", json={"regimes": ["moon_food"]})
    assert (unknown.status_code, unknown.json()["code"]) == (422, "REQUEST_INVALID")
    # A refused value is never said back.
    assert "moon_food" not in unknown.text


async def test_an_admin_names_bases_and_recipes(client, sign_in):
    await sign_in(client)
    refused = await client.patch("/api/v1/settings", json={"recipe_word": "formula"})
    assert (refused.status_code, refused.json()["code"]) == (403, "ADMIN_ONLY")

    await sign_in(client, admin=True)
    named = await client.patch(
        "/api/v1/settings", json={"recipe_word": " bill of materials ", "base_word": "blend"}
    )
    assert (named.json()["recipe_word"], named.json()["base_word"]) == (
        "bill of materials",
        "blend",
    )
    blank = await client.patch("/api/v1/settings", json={"recipe_word": " "})
    assert blank.status_code == 422
    # A word is kept until it is cleared, and one cleared reads as unnamed.
    kept = await client.patch("/api/v1/settings", json={"currency": "CAD"})
    assert kept.json()["recipe_word"] == "bill of materials"
    cleared = await client.patch("/api/v1/settings", json={"recipe_word": None})
    assert (cleared.json()["recipe_word"], cleared.json()["base_word"]) == (None, "blend")


@pytest.mark.parametrize("setting", ["labour_rate", "overhead"])
async def test_the_labour_rate_and_overhead_are_costs_an_admin_sets(client, sign_in, setting):
    await sign_in(client, ("costs",))
    refused = await client.patch("/api/v1/settings", json={setting: "20"})
    assert (refused.status_code, refused.json()["code"]) == (403, "ADMIN_ONLY")

    # An admin who doesn't see costs neither sets it nor reads it.
    await sign_in(client, admin=True)
    unseen = await client.patch("/api/v1/settings", json={setting: "20"})
    assert (unseen.status_code, unseen.json()["code"]) == (403, "COSTS_HIDDEN")
    assert (await client.get("/api/v1/settings")).json()[setting] is None

    await sign_in(client, ("costs",), admin=True)
    assert (await client.get("/api/v1/settings")).json()[setting] is None
    rated = await client.patch("/api/v1/settings", json={setting: "22.50"})
    assert rated.json()[setting] == "22.500000"
    negative = await client.patch("/api/v1/settings", json={setting: "-1"})
    assert negative.status_code == 422
    kept = await client.patch("/api/v1/settings", json={"currency": "CAD"})
    assert kept.json()[setting] == "22.500000"

    await sign_in(client, admin=True)
    assert (await client.get("/api/v1/settings")).json()[setting] is None
    await client.patch("/api/v1/settings", json={setting: None})
    await sign_in(client, ("costs",))
    assert (await client.get("/api/v1/settings")).json()[setting] == "22.500000"

    await sign_in(client, ("costs",), admin=True)
    cleared = await client.patch("/api/v1/settings", json={setting: None})
    assert cleared.json()[setting] is None


async def test_counting_purchase_tax_in_cost_re_derives_what_purchases_cost(
    client, sign_in, db: WriteSession, material, buy
):
    flour = await material("Flour")
    await buy((flour, "10", "2"), tax=Decimal(5))
    await db.commit()

    await sign_in(client, ("costs",))
    refused = await client.patch("/api/v1/settings", json={"purchase_tax_in_cost": True})
    assert (refused.status_code, refused.json()["code"]) == (403, "ADMIN_ONLY")
    await sign_in(client, admin=True)
    unseen = await client.patch("/api/v1/settings", json={"purchase_tax_in_cost": True})
    assert (unseen.status_code, unseen.json()["code"]) == (403, "COSTS_HIDDEN")

    async def average() -> Decimal:
        item = await db.get_one(Item, flour.id, populate_existing=True)
        return item.average_cost

    await sign_in(client, ("costs",), admin=True)
    counted = await client.patch("/api/v1/settings", json={"purchase_tax_in_cost": True})
    assert counted.json()["purchase_tax_in_cost"] is True
    assert await average() == Decimal("2.5")
    kept = await client.patch("/api/v1/settings", json={"currency": "CAD"})
    assert kept.json()["purchase_tax_in_cost"] is True
    assert (await client.get("/api/v1/settings")).json()["purchase_tax_in_cost"] is True

    left_out = await client.patch("/api/v1/settings", json={"purchase_tax_in_cost": False})
    assert left_out.json()["purchase_tax_in_cost"] is False
    assert await average() == 2


#: A change to each kind of setting, as a method, path and body.
CHANGES = [
    ("PATCH", "/api/v1/settings", {"currency": "EUR"}),
    ("POST", "/api/v1/settings/units", {"name": "Jar"}),
    ("POST", "/api/v1/settings/categories", {"kind": "material", "name": "Tea"}),
    ("POST", "/api/v1/settings/types", {"kind": "product", "name": "Bought snacks"}),
    ("POST", "/api/v1/settings/locations", {"name": "Back room"}),
    ("POST", "/api/v1/settings/reasons", {"name": "Spilled"}),
]


@pytest.mark.parametrize(("method", "path", "body"), CHANGES)
async def test_only_an_admin_changes_the_settings(client, sign_in, method, path, body):
    await sign_in(client)
    refused = await client.request(method, path, json=body)
    assert (refused.status_code, refused.json()["code"]) == (403, "ADMIN_ONLY")

    await sign_in(client, admin=True)
    assert (await client.request(method, path, json=body)).status_code in (200, 201)


async def test_an_organization_starts_with_its_main_location_and_reasons_made_by_hoard(
    client, sign_in, db: WriteSession
):
    await sign_in(client)

    locations = (await client.get("/api/v1/settings/locations")).json()["items"]
    assert [(location["name"], location["main"]) for location in locations] == [(None, True)]
    reasons = (await client.get("/api/v1/settings/reasons")).json()["items"]
    assert [(reason["key"], reason["name"]) for reason in reasons] == [
        (key, None) for key in DefaultReason
    ]

    made = (await db.exec(select(AdjustmentReason))).all()
    assert {reason.created_by for reason in made} == {None}

    await sign_in(client, admin=True)
    lost = reasons[3]
    renamed = await client.patch(f"/api/v1/settings/reasons/{lost['id']}", json={"name": "Gone"})
    assert renamed.json() == {"id": lost["id"], "key": "lost", "name": "Gone"}
    reasons = (await client.get("/api/v1/settings/reasons")).json()["items"]
    assert [reason["name"] for reason in reasons[:2]] == ["Gone", None]


async def test_names_stay_unique_and_what_records_name_stays(
    client, sign_in, db: WriteSession, material
):
    await sign_in(client, admin=True)
    jar = (await client.post("/api/v1/settings/units", json={"name": "Jar"})).json()
    await material("Oolong", tracking_unit_id=jar["id"])
    await db.commit()

    taken = await client.post("/api/v1/settings/units", json={"name": "Jar"})
    assert (taken.status_code, taken.json()["code"]) == (409, "NAME_TAKEN")
    in_use = await client.delete(f"/api/v1/settings/units/{jar['id']}")
    assert (in_use.status_code, in_use.json()["code"]) == (409, "IN_USE")

    main = (await client.get("/api/v1/settings/locations")).json()["items"][0]
    kept = await client.delete(f"/api/v1/settings/locations/{main['id']}")
    assert (kept.status_code, kept.json()["code"]) == (409, "MAIN_LOCATION")
    renamed = await client.patch(
        f"/api/v1/settings/locations/{main['id']}", json={"name": "Shop", "contact_id": 4}
    )
    assert renamed.json() == {
        "id": main["id"],
        "name": "Shop",
        "main": True,
        "contact_id": 4,
        "consignee": False,
    }
    # A contact not sent is kept.
    again = await client.patch(f"/api/v1/settings/locations/{main['id']}", json={"name": "Shop"})
    assert again.json()["contact_id"] == 4

    category = await client.post(
        "/api/v1/settings/categories",
        json={"kind": "material", "name": "Packaging", "picking": "first_in"},
    )
    picked = await client.patch(
        f"/api/v1/settings/categories/{category.json()['id']}", json={"picking": "recorded"}
    )
    assert (category.json()["picking"], picked.json()["name"], picked.json()["picking"]) == (
        "first_in",
        "Packaging",
        "recorded",
    )


async def test_a_consignees_location_names_its_contact_and_is_not_the_main_one(client, sign_in):
    await sign_in(client, admin=True)
    main = (await client.get("/api/v1/settings/locations")).json()["items"][0]
    for refused in (
        client.patch(
            f"/api/v1/settings/locations/{main['id']}",
            json={"name": None, "contact_id": 4, "consignee": True},
        ),
        client.post("/api/v1/settings/locations", json={"name": "Corner shop", "consignee": True}),
    ):
        answer = await refused
        assert (answer.status_code, answer.json()["code"]) == (422, "CONSIGNEE_CONTACT")

    shop = await client.post(
        "/api/v1/settings/locations",
        json={"name": "Corner shop", "contact_id": 7, "consignee": True},
    )
    assert (shop.status_code, shop.json()["consignee"]) == (201, True)
    # Its contact stays while it is a consignee's, and it is the organization's own again.
    cleared = await client.patch(
        f"/api/v1/settings/locations/{shop.json()['id']}",
        json={"name": "Corner shop", "contact_id": None},
    )
    assert (cleared.status_code, cleared.json()["code"]) == (422, "CONSIGNEE_CONTACT")
    own = await client.patch(
        f"/api/v1/settings/locations/{shop.json()['id']}",
        json={"name": "Corner shop", "consignee": False},
    )
    assert (own.json()["consignee"], own.json()["contact_id"]) == (False, 7)


TYPES = "/api/v1/settings/types"


async def test_each_kind_starts_with_a_default_type_made_by_hoard(
    client, sign_in, db: WriteSession
):
    await sign_in(client)
    types = (await client.get(TYPES)).json()["items"]
    assert [(each["kind"], each["name"], each["shape"], each["is_default"]) for each in types] == [
        ("material", None, "ingredient", True),
        ("product", None, "made", True),
        ("base", None, "base", True),
    ]
    assert {each.created_by for each in (await db.exec(select(ItemType))).all()} == {None}
    # Read again, a kind keeps its one default.
    assert len((await client.get(TYPES, params={"kind": "base"})).json()["items"]) == 1

    await sign_in(client, admin=True)
    default = types[0]["id"]
    kept = await client.delete(f"{TYPES}/{default}")
    assert (kept.status_code, kept.json()["code"]) == (409, "TYPE_DEFAULT")
    renamed = await client.patch(f"{TYPES}/{default}", json={"name": "Ingredient"})
    assert (renamed.json()["name"], renamed.json()["is_default"]) == ("Ingredient", True)


async def test_a_type_takes_one_of_its_kinds_shapes_and_stays_while_records_have_it(
    client, sign_in, db: WriteSession, material
):
    await sign_in(client, admin=True)
    made = (await client.post(TYPES, json={"kind": "material", "name": "Tins"})).json()
    # Without a shape it takes its kind's first.
    assert (made["shape"], made["is_default"]) == ("ingredient", False)
    shaped = await client.patch(f"{TYPES}/{made['id']}", json={"shape": "packaging"})
    assert shaped.json()["shape"] == "packaging"
    refused = await client.post(TYPES, json={"kind": "material", "name": "Box", "shape": "bought"})
    assert (refused.status_code, refused.json()["code"]) == (422, "SHAPE_UNKNOWN")
    refused = await client.patch(f"{TYPES}/{made['id']}", json={"shape": "base"})
    assert (refused.status_code, refused.json()["code"]) == (422, "SHAPE_UNKNOWN")
    taken = await client.post(TYPES, json={"kind": "material", "name": "Tins"})
    assert (taken.status_code, taken.json()["code"]) == (409, "NAME_TAKEN")
    # Another kind may have a type of the same name.
    assert (await client.post(TYPES, json={"kind": "product", "name": "Tins"})).status_code == 201

    tin = await material("Round tin", type_id=made["id"])
    await db.commit()
    in_use = await client.delete(f"{TYPES}/{made['id']}")
    assert (in_use.status_code, in_use.json()["code"]) == (409, "IN_USE")
    # Moved to another type, it goes.
    tin.type_id = next(
        each["id"]
        for each in (await client.get(TYPES, params={"kind": "material"})).json()["items"]
        if each["is_default"]
    )
    db.add(tin)
    await db.commit()
    assert (await client.delete(f"{TYPES}/{made['id']}")).status_code == 204


async def test_a_category_names_a_default_type_of_its_kind_which_goes_with_the_type(
    client, sign_in
):
    await sign_in(client, admin=True)
    bought = (
        await client.post(TYPES, json={"kind": "product", "name": "Bought", "shape": "bought"})
    ).json()
    tins = (await client.post(TYPES, json={"kind": "material", "name": "Tins"})).json()
    refused = await client.post(
        "/api/v1/settings/categories",
        json={"kind": "product", "name": "Drinkware", "default_type_id": tins["id"]},
    )
    assert (refused.status_code, refused.json()["code"]) == (422, "TYPE_UNKNOWN")
    drinkware = (
        await client.post(
            "/api/v1/settings/categories",
            json={"kind": "product", "name": "Drinkware", "default_type_id": bought["id"]},
        )
    ).json()
    assert drinkware["default_type_id"] == bought["id"]
    path = f"/api/v1/settings/categories/{drinkware['id']}"
    # A change that leaves it out keeps it; null clears it.
    assert (await client.patch(path, json={"picking": "first_in"})).json()["default_type_id"] == (
        bought["id"]
    )
    assert (await client.patch(path, json={"default_type_id": None})).json()[
        "default_type_id"
    ] is None
    await client.patch(path, json={"default_type_id": bought["id"]})

    # A removed type is cleared from the categories naming it.
    assert (await client.delete(f"{TYPES}/{bought['id']}")).status_code == 204
    categories = (await client.get("/api/v1/settings/categories")).json()["items"]
    assert [each["default_type_id"] for each in categories] == [None]


async def test_an_organization_has_the_standard_units_which_stay_as_they_are(
    client, sign_in, db: WriteSession
):
    await sign_in(client)

    listed = (await client.get("/api/v1/settings/units")).json()["items"]
    again = (await client.get("/api/v1/settings/units")).json()["items"]

    assert listed == again
    assert [unit["standard"] for unit in listed] == [unit.key for unit in units.STANDARD_UNITS]
    gram = next(unit for unit in listed if unit["standard"] == "gram")
    assert (gram["name"], gram["measure"]) == ("g", "mass")
    assert {"g", "grams", "gramme"} <= set(gram["aliases"])
    made = (await db.exec(select(Unit))).all()
    assert {unit.created_by for unit in made} == {None}

    await sign_in(client, admin=True)
    for name in ("kg", "Kilos", "fl. oz"):
        spelled = await client.post("/api/v1/settings/units", json={"name": name})
        assert (spelled.status_code, spelled.json()["code"]) == (409, "NAME_TAKEN")
    jar = (await client.post("/api/v1/settings/units", json={"name": "Jar"})).json()
    assert (jar["standard"], jar["measure"], jar["aliases"]) == (None, None, [])
    renamed = await client.patch(f"/api/v1/settings/units/{gram['id']}", json={"name": "Gram"})
    removed = await client.delete(f"/api/v1/settings/units/{gram['id']}")
    for refused in (renamed, removed):
        assert (refused.status_code, refused.json()["code"]) == (409, "UNIT_STANDARD")
    as_kg = await client.patch(f"/api/v1/settings/units/{jar['id']}", json={"name": "kg"})
    assert (as_kg.status_code, as_kg.json()["code"]) == (409, "NAME_TAKEN")

    kilogram = next(unit for unit in listed if unit["standard"] == "kilogram")
    conversions = [
        (
            await client.get(
                "/api/v1/settings/units/conversion",
                params={"from_unit_id": source["id"], "to_unit_id": gram["id"]},
            )
        ).json()
        for source in (kilogram, jar)
    ]
    assert conversions == [{"factor": "1000.000000"}, {"factor": None}]
    # Without a unit to convert to, a variation's: so many of it.
    dozen = next(unit for unit in listed if unit["standard"] == "dozen")
    of_itself = await client.get(
        "/api/v1/settings/units/conversion", params={"from_unit_id": dozen["id"]}
    )
    assert of_itself.json() == {"factor": "12.000000"}


async def test_an_admin_sets_how_many_days_ahead_lots_are_flagged_as_expiring_soon(client, sign_in):
    await sign_in(client, admin=True)
    changed = await client.patch("/api/v1/settings", json={"warn_days": 45})
    assert changed.json()["warn_days"] == 45
    for days in (-1, 3651):
        refused = await client.patch("/api/v1/settings", json={"warn_days": days})
        assert refused.status_code == 422
    kept = await client.patch("/api/v1/settings", json={"currency": "CAD"})
    assert kept.json()["warn_days"] == 45

    peels = (
        await client.post(
            "/api/v1/settings/categories",
            json={"kind": "material", "name": "Peels", "warn_days": 60},
        )
    ).json()
    assert peels["warn_days"] == 60
    path = f"/api/v1/settings/categories/{peels['id']}"
    # A change that leaves it out keeps it; null clears it, taking the organization's.
    assert (await client.patch(path, json={"picking": "first_in"})).json()["warn_days"] == 60
    assert (await client.patch(path, json={"warn_days": None})).json()["warn_days"] is None
    assert (await client.patch(path, json={"warn_days": 3651})).status_code == 422


async def test_an_admin_turns_making_and_selling_off_once_nothing_needs_them(
    client, sign_in, db: WriteSession, main: Location, material
):
    oolong = await material("Oolong")
    run = ProductionRun(
        organization_id=db.organization_id,
        code="R-1",
        item_id=oolong.id,
        location_id=main.id,
        status=RunStatus.IN_PROGRESS,
    )
    store = Store(organization_id=db.organization_id, channel=Channel.SHOPIFY, connected=True)
    db.add_all([run, store])
    await db.commit()
    await sign_in(client, admin=True)

    for setting, code in (("making", "RUN_IN_PROGRESS"), ("selling", "STORE_CONNECTED")):
        refused = await client.patch("/api/v1/settings", json={setting: False})
        assert (refused.status_code, refused.json()["code"]) == (409, code)

    run.status = RunStatus.NOT_STARTED
    store.connected = False
    db.add_all([run, store])
    await db.commit()
    turned = (
        await client.patch("/api/v1/settings", json={"making": False, "selling": False})
    ).json()
    assert (turned["making"], turned["selling"]) == (False, False)
    back = (await client.patch("/api/v1/settings", json={"making": True})).json()
    assert (back["making"], back["selling"]) == (True, False)


async def test_an_admin_says_which_categories_need_safety_data_sheets_and_when_to_review_them(
    client, sign_in
):
    await sign_in(client, admin=True)
    chemicals = (
        await client.post(
            "/api/v1/settings/categories",
            json={"kind": "material", "name": "Chemicals", "needs_sds": True},
        )
    ).json()
    assert chemicals["needs_sds"] is True
    path = f"/api/v1/settings/categories/{chemicals['id']}"
    assert (await client.patch(path, json={"name": "Hazards"})).json()["needs_sds"] is True
    assert (await client.patch(path, json={"needs_sds": False})).json()["needs_sds"] is False

    assert (await client.patch("/api/v1/settings", json={"sds_review_years": 3})).json()[
        "sds_review_years"
    ] == 3
    assert (await client.patch("/api/v1/settings", json={"sds_review_years": 0})).status_code == 422
    kept = await client.patch("/api/v1/settings", json={"currency": "CAD"})
    assert kept.json()["sds_review_years"] == 3
    cleared = await client.patch("/api/v1/settings", json={"sds_review_years": None})
    assert cleared.json()["sds_review_years"] is None
