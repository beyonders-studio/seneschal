"""Production runs through the API: opening, recording lots, completing and
reopening, costs only for who sees them, nothing while Hoard is read-only,
making as much as one ingredient allows, and what a run shows beside: its
notes, its labour, its lines' items and the orders that shipped what it made."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlmodel import select

from hoard import plugin_manifest, recipes, shipments
from hoard.records import (
    Base,
    Image,
    Lot,
    Material,
    OrderLine,
    OrderLineDelivery,
    OrganizationSettings,
    Product,
    Recipe,
    RecipeLine,
    Unit,
)
from hoard.shipments import Pick
from hoard.stock import add_product, on_hand
from seneschal_core.db import WriteSession

RUNS = "/api/v1/runs"


async def _dough(db: WriteSession, base, material, buy) -> tuple[Material, Base]:
    """Flour, bought 10 at 2, and dough, made of 2 flour a batch of 4."""
    flour = await material("Flour")
    await buy((flour, "10", "2"))
    dough = await base("Dough")
    recipe = Recipe(organization_id=db.organization_id, base_id=dough.id, batch_quantity=Decimal(4))
    db.add(recipe)
    await db.flush()
    db.add(
        RecipeLine(
            organization_id=db.organization_id,
            recipe_id=recipe.id,
            item_id=flour.id,
            quantity=Decimal(2),
            written=Decimal(2),
        )
    )
    await db.commit()
    return flour, dough


async def test_a_run_is_opened_completed_and_reopened(
    client, sign_in, db: WriteSession, base, material, buy
):
    flour, dough = await _dough(db, base, material, buy)
    await sign_in(client, (plugin_manifest.SEE_COSTS,), initiative_id=7)

    opened = await client.post(RUNS, json={"item_id": dough.id, "planned_batches": "2"})
    assert opened.status_code == 201, opened.text
    run = opened.json()
    # The first in its organization.
    assert run["code"] == "R-0001"
    assert (run["status"], run["initiative_id"], run["planned_quantity"]) == (
        "not_started",
        7,
        "8.000000",
    )
    [line] = run["lines"]
    assert (line["item"]["name"], line["quantity"], line["lot"], line["assumed"]) == (
        "Flour",
        "4.000000",
        None,
        False,
    )
    [offered] = line["lots"]
    assert offered["balance"] == "10.000000"
    assert "cost" not in line

    recorded = await client.patch(
        f"{RUNS}/{run['id']}/lines/{line['id']}", json={"lot_id": offered["id"]}
    )
    assert recorded.json()["lines"][0]["lot"]["id"] == offered["id"]

    started = await client.post(f"{RUNS}/{run['id']}/start", json={"started_on": "2026-11-02"})
    assert (started.json()["status"], started.json()["started_on"]) == ("in_progress", "2026-11-02")
    # Started on another day, its moment is unknown, so its timer waits.
    assert (started.json()["timer_since"], started.json()["timer_seconds"]) == (None, 0)
    again = await client.post(f"{RUNS}/{run['id']}/start", json={})
    assert (again.status_code, again.json()["code"]) == (409, "RUN_STARTED")

    flour_lot = await db.get_one(Lot, offered["id"])
    flour_lot.expires_on = date(2026, 12, 1)
    await db.commit()

    completed = await client.post(
        f"{RUNS}/{run['id']}/complete",
        json={"actual_quantity": "8", "completed_on": "2026-11-03"},
    )
    assert completed.status_code == 200, completed.text
    done = completed.json()
    # Given no expiry, what it made takes its flour's.
    assert (done["expires_on"], done["output_lot"]["expires_on"]) == (None, "2026-12-01")
    assert (done["status"], done["output_lot"]["number"], done["output_lot"]["balance"]) == (
        "completed",
        done["code"],
        "8.000000",
    )
    assert (done["cost"], done["unit_cost"], done["uncosted"]) == ("8.000000", "1.000000", False)
    assert (done["lines"][0]["unit_cost"], done["lines"][0]["cost"]) == ("2.000000", "8.000000")
    assert (await on_hand(db, flour.id), await on_hand(db, dough.id)) == (6, 8)

    changing = await client.patch(f"{RUNS}/{run['id']}", json={"planned_batches": "3"})
    assert (changing.status_code, changing.json()["code"]) == (409, "RUN_COMPLETED")
    renamed = await client.patch(f"{RUNS}/{run['id']}", json={"code": "DOUGH-1"})
    assert renamed.json()["output_lot"]["number"] == "DOUGH-1"
    # Another change leaves the expiry it took; one given, then cleared, returns to it.
    assert renamed.json()["output_lot"]["expires_on"] == "2026-12-01"
    given = await client.patch(f"{RUNS}/{run['id']}", json={"expires_on": "2027-01-01"})
    assert given.json()["output_lot"]["expires_on"] == "2027-01-01"
    cleared = await client.patch(f"{RUNS}/{run['id']}", json={"expires_on": None})
    assert cleared.json()["output_lot"]["expires_on"] == "2026-12-01"

    listed = await client.get(RUNS, params={"status": "completed"})
    assert [(summary["code"], summary["cost"]) for summary in listed.json()["items"]] == [
        ("DOUGH-1", "8.000000")
    ]

    reopened = await client.post(f"{RUNS}/{run['id']}/reopen")
    assert (reopened.json()["status"], reopened.json()["output_lot"]) == ("in_progress", None)
    assert (await on_hand(db, flour.id), await on_hand(db, dough.id)) == (10, 0)

    deleted = await client.delete(f"{RUNS}/{run['id']}")
    assert deleted.status_code == 204
    assert (await client.get(f"{RUNS}/{run['id']}")).status_code == 404


async def test_a_runs_lines_are_added_split_and_taken_off(
    client, sign_in, db: WriteSession, base, material, buy
):
    flour, dough = await _dough(db, base, material, buy)
    salt = await material("Salt")
    kilo = Unit(organization_id=db.organization_id, name="kg", standard="kilogram")
    db.add(kilo)
    await db.commit()
    await sign_in(client)
    run = (await client.post(RUNS, json={"item_id": dough.id, "planned_batches": "2"})).json()
    lines = f"{RUNS}/{run['id']}/lines"

    added = await client.post(
        lines, json={"item_id": salt.id, "quantity": "0.5", "unit_id": kilo.id}
    )
    assert added.status_code == 201, added.text
    assert [(line["item"]["name"], line["quantity"]) for line in added.json()["lines"]] == [
        ("Flour", "4.000000"),
        ("Salt", "500.000000"),
    ]
    for body, code in [
        ({"item_id": dough.id, "quantity": "1"}, "RUN_LINE_OUTPUT"),
        ({"item_id": salt.id, "quantity": "1", "unit_id": 999_999}, "UNIT_UNKNOWN"),
    ]:
        refused = await client.post(lines, json=body)
        assert (refused.status_code, refused.json()["code"]) == (422, code), body

    flour_line, salt_line = added.json()["lines"]
    [lot] = flour_line["lots"]
    split = await client.post(
        f"{lines}/{flour_line['id']}/split", json={"quantity": "1", "lot_id": lot["id"]}
    )
    assert split.status_code == 201, split.text
    assert [
        (line["item"]["name"], line["quantity"], line["lot"] and line["lot"]["id"])
        for line in split.json()["lines"]
    ] == [
        ("Flour", "3.000000", None),
        ("Salt", "500.000000", None),
        ("Flour", "1.000000", lot["id"]),
    ]
    whole = await client.post(f"{lines}/{flour_line['id']}/split", json={"quantity": "3"})
    assert (whole.status_code, whole.json()["code"]) == (422, "RUN_SPLIT_TOO_MUCH")

    removed = await client.delete(f"{lines}/{salt_line['id']}")
    assert removed.status_code == 200, removed.text
    assert [line["item"]["name"] for line in removed.json()["lines"]] == ["Flour", "Flour"]
    assert (await client.delete(f"{lines}/{salt_line['id']}")).status_code == 404

    await client.post(f"{RUNS}/{run['id']}/complete", json={"actual_quantity": "8"})
    assert await on_hand(db, flour.id) == 6
    late = await client.post(lines, json={"item_id": salt.id, "quantity": "1"})
    assert (late.status_code, late.json()["code"]) == (409, "RUN_COMPLETED")


async def test_costs_are_sent_only_to_who_sees_them(
    client, sign_in, db: WriteSession, base, material, buy
):
    _, dough = await _dough(db, base, material, buy)
    await sign_in(client)
    run = (await client.post(RUNS, json={"item_id": dough.id, "start": True})).json()
    assert run["status"] == "in_progress"
    # Started today, its timer runs from now.
    assert run["timer_since"] is not None
    timer = f"{RUNS}/{run['id']}/timer"
    paused = (await client.post(timer, json={"action": "pause"})).json()
    assert paused["timer_since"] is None
    counted = paused["timer_seconds"]
    resumed = (await client.post(timer, json={"action": "resume"})).json()
    assert (resumed["timer_since"] is not None, resumed["timer_seconds"]) == (True, counted)
    reset = (await client.post(timer, json={"action": "reset"})).json()
    assert (reset["timer_since"] is not None, reset["timer_seconds"]) == (True, 0)

    done = (await client.post(f"{RUNS}/{run['id']}/complete", json={"actual_quantity": "4"})).json()
    assert done["status"] == "completed"
    stopped = await client.post(f"{RUNS}/{run['id']}/timer", json={"action": "pause"})
    assert (stopped.status_code, stopped.json()["code"]) == (409, "RUN_NOT_IN_PROGRESS")
    assert not {"cost", "unit_cost"} & done.keys()
    assert "unit_cost" not in done["lines"][0]
    listed = (await client.get(RUNS)).json()["items"]
    assert "cost" not in listed[0]


async def test_a_run_needs_a_recipe_and_a_free_code(
    client, sign_in, db: WriteSession, base, material, buy
):
    flour, dough = await _dough(db, base, material, buy)
    await sign_in(client)

    no_recipe = await client.post(RUNS, json={"item_id": flour.id})
    assert (no_recipe.status_code, no_recipe.json()["code"]) == (422, "RUN_NO_RECIPE")
    first = await client.post(RUNS, json={"item_id": dough.id, "code": "B-1"})
    assert first.status_code == 201
    taken = await client.post(RUNS, json={"item_id": dough.id, "code": "B-1"})
    assert (taken.status_code, taken.json()["code"]) == (409, "RUN_CODE_TAKEN")


async def test_runs_are_refused_while_hoard_is_read_only(
    client, sign_in, db: WriteSession, base, material, buy, initiative_stand_in, community_ref
):
    _, dough = await _dough(db, base, material, buy)
    await sign_in(client)
    run = (await client.post(RUNS, json={"item_id": dough.id})).json()
    token = initiative_stand_in.lifecycle("community_status", community_ref=community_ref)
    told = await client.post(
        "/v1/hooks/community_status",
        json={"status": "read_only"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert told.status_code == 204

    for refused in (
        await client.post(RUNS, json={"item_id": dough.id}),
        await client.post(f"{RUNS}/{run['id']}/complete", json={"actual_quantity": "4"}),
    ):
        assert (refused.status_code, refused.json()["code"]) == (403, "READ_ONLY")
    assert (await client.get(f"{RUNS}/{run['id']}")).status_code == 200


async def test_a_run_makes_as_much_as_one_ingredient_allows(
    client, sign_in, db: WriteSession, unit, base, material, lot
):
    catnip, chamomile, rose_hip, lychee = [
        await material(name) for name in ("Catnip", "Chamomile", "Rose hip", "Lychee")
    ]
    alyx = await base("Alyx batch")
    await recipes.save(
        db,
        Recipe(
            base_id=alyx.id,
            by_ratio=True,
            total=Decimal(931),
            total_unit_id=unit.id,
            batch_quantity=Decimal(931),
        ),
        [
            recipes.Line(catnip.id, Decimal(2)),
            recipes.Line(chamomile.id, Decimal(1)),
            recipes.Line(rose_hip.id, Decimal(1)),
            recipes.Line(lychee.id, Decimal("0.1")),
        ],
    )
    for item, quantity in ((catnip, "500"), (chamomile, "1000"), (rose_hip, "300"), (lychee, "50")):
        await lot(item.id, f"L-{item.id}", quantity)
    await lot(rose_hip.id, "OLD", "100", expires_on=date(2020, 1, 1))
    await db.commit()
    await sign_in(client)

    preview = (
        await client.post(
            RUNS + "/preview", json={"item_id": alyx.id, "use": {"item_id": rose_hip.id}}
        )
    ).json()

    assert (preview["use"]["amount"], preview["use"]["usable"], preview["use"]["expired"]) == (
        "300.000000",
        "300.000000",
        "100.000000",
    )
    assert [(line["quantity"], line["short"]) for line in preview["lines"]] == [
        ("600.000000", "100.000000"),
        ("300.000000", None),
        ("300.000000", None),
        ("30.000000", None),
    ]
    assert (preview["quantity"], preview["use"]["most"]) == ("1230.000000", "250.000000")
    nothing = (
        await client.post(
            RUNS + "/preview",
            json={"item_id": alyx.id, "use": {"item_id": rose_hip.id, "amount": "0.1"}},
        )
    ).json()
    assert nothing["lines"][0]["short"] is None

    opened = await client.post(
        RUNS, json={"item_id": alyx.id, "use": {"item_id": rose_hip.id, "amount": "300"}}
    )
    assert [line["quantity"] for line in opened.json()["lines"]] == [
        "600.000000",
        "300.000000",
        "300.000000",
        "30.000000",
    ]
    assert opened.json()["lines"][0]["short"] == "100.000000"
    assert opened.json()["recipe_changed"] is False
    recipe_id = opened.json()["recipe_id"]
    written = {
        "batch_quantity": "931",
        "by_ratio": True,
        "total": "931",
        "total_unit_id": unit.id,
        "lines": [
            {"item_id": item.id, "written": parts}
            for item, parts in ((catnip, "2"), (chamomile, "1"), (rose_hip, "1"), (lychee, "0.1"))
        ],
    }
    run_url = f"{RUNS}/{opened.json()['id']}"
    assert (await client.put(f"/api/v1/recipes/{recipe_id}", json=written)).status_code == 200
    assert (await client.get(run_url)).json()["recipe_changed"] is False
    written["lines"][3]["written"] = "0.2"
    assert (await client.put(f"/api/v1/recipes/{recipe_id}", json=written)).status_code == 200
    assert (await client.get(run_url)).json()["recipe_changed"] is True
    missing = await client.post(
        RUNS, json={"item_id": alyx.id, "use": {"item_id": alyx.id, "amount": "1"}}
    )
    assert (missing.status_code, missing.json()["code"]) == (422, "RUN_NOT_IN_RECIPE")


async def test_a_run_shows_its_notes_labour_items_and_the_orders_it_shipped_to(
    client, sign_in, db: WriteSession, main, unit, material, buy, product, sell
):
    flour = await material("Flour", sku="FL-1")
    await buy((flour, "10", "2"))
    db.add(
        Image(
            organization_id=db.organization_id,
            item_id=flour.id,
            content_type="image/png",
            content=b"png",
        )
    )
    db.add(OrganizationSettings(organization_id=db.organization_id, labour_rate=Decimal(30)))
    bread = await product("Bread")
    await recipes.save(
        db,
        Recipe(variation_id=bread.id, batch_quantity=Decimal(4), notes="Knead, then rest."),
        [recipes.Line(flour.id, Decimal(2), unit.id)],
    )
    _, box = await add_product(db, Product(name="Gift box", bundle=True))
    await db.commit()
    await sign_in(client, (plugin_manifest.SEE_COSTS,))

    opened = await client.post(
        RUNS,
        json={"item_id": bread.id, "planned_batches": "2", "notes": "Oven 2"},
    )
    run_id = opened.json()["id"]
    completing = {"actual_quantity": "8", "labour_minutes": 90}
    done = (await client.post(f"{RUNS}/{run_id}/complete", json=completing)).json()
    assert done["labour_minutes"] == 90
    assert (done["notes"], done["recipe_notes"], done["labour_cost"], done["cost"]) == (
        "Oven 2",
        "Knead, then rest.",
        "45.000000",
        "8.000000",
    )
    [line] = done["lines"]
    picture = (await db.exec(select(Image.id).where(Image.item_id == flour.id))).one()
    assert (line["sku"], line["picture_id"], line["unit_id"], line["unit_cost"]) == (
        "FL-1",
        picture,
        unit.id,
        "2.000000",
    )
    assert (done["made_for"], done["shipped"]) == (None, [])

    # One order sells bread on its own line, another holds it in a bundle,
    # whose part carries no price; the first is the one its run was made for.
    made = await db.get_one(Lot, done["output_lot"]["id"])
    alone = await sell((bread.id, "3", "5"), store_customer="C-77")
    boxed = await sell((box.id, "1", "20"))
    box_line = (await db.exec(select(OrderLine).where(OrderLine.order_id == boxed.id))).one()
    part = OrderLine(
        organization_id=db.organization_id,
        order_id=boxed.id,
        item_id=bread.id,
        quantity=Decimal(2),
        price=Decimal(0),
        bundle_line_id=box_line.id,
    )
    db.add(part)
    await db.flush()
    for order, line_id in (
        (alone, (await db.exec(select(OrderLine.id).where(OrderLine.order_id == alone.id))).one()),
        (boxed, part.id),
    ):
        shipment = await shipments.add(db, order, main.id, [Pick(line_id, lot_id=made.id)])
        await shipments.ship(db, shipment, date(2026, 11, 5))
    sold = (await db.exec(select(OrderLine).where(OrderLine.order_id == alone.id))).one()
    sold.production_run_id = run_id
    await db.commit()

    read = (await client.get(f"{RUNS}/{run_id}")).json()
    assert read["made_for"] == {"id": alone.id, "code": alone.code}
    assert [
        (row["order"]["code"], row["store_customer"], row["quantity"], row.get("total"))
        for row in read["shipped"]
    ] == [(alone.code, "C-77", "3.000000", "15.000000"), (boxed.code, None, "2.000000", None)]
    assert read["shipped"][0]["shipped_on"] == "2026-11-05"

    # A run made for a later delivery of a line names the line's order too.
    sold.production_run_id = None
    db.add(
        OrderLineDelivery(
            organization_id=db.organization_id,
            order_line_id=sold.id,
            external_id="gid://shopify/FulfillmentOrder/2",
            due_on=date(2026, 12, 1),
            quantity=Decimal(1),
            production_run_id=run_id,
        )
    )
    await db.commit()
    later = (await client.get(f"{RUNS}/{run_id}")).json()
    assert later["made_for"] == {"id": alone.id, "code": alone.code}

    await sign_in(client)
    unseen = (await client.get(f"{RUNS}/{run_id}")).json()
    assert "labour_cost" not in unseen
    assert all("total" not in row for row in unseen["shipped"])
