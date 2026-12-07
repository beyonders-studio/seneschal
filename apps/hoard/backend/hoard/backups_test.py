"""The backup period the ticked rules ask for, and Hoard's own part of a
backup: every organization table kept or left out, a community's part and an
initiative's restored into another organization with new ids and Initiative's
ids mapped, cleared or skipped, and a restore tried again writing nothing twice."""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from typing import Any

from fastapi import FastAPI
from sqlalchemy import text, update
from sqlmodel import col, select

from hoard import backups
from hoard.app import JOB_HANDLERS
from hoard.backups import KEPT, LEFT_OUT, TABLES, references
from hoard.records import (
    DocumentLink,
    Email,
    Layout,
    LayoutView,
    OrderLine,
    ProductionRun,
    PropertyDefinition,
    PropertyType,
    PropertyValue,
    RecordKind,
    Regime,
    TaskLink,
)
from seneschal_core import jobs, organizations
from seneschal_core.db import Database, WriteSession, create_async_engine
from seneschal_core.jobs import Job, JobState
from seneschal_core.parts import IdMap, Restoring
from seneschal_core.testing import AppDatabase, InitiativeStandIn


def test_every_rule_sets_a_period():
    assert set(backups.MONTHS) == set(Regime)


def test_the_longest_rule_sets_the_period():
    assert backups.period([]) is None
    assert backups.period([Regime.CANADA_FOOD]) == 24
    assert backups.period([Regime.US_ONE_UP_ONE_BACK, Regime.EU_FOOD]) == 60
    assert backups.period([Regime.US_COSMETICS, Regime.EU_COSMETICS, Regime.US_ORGANIC]) == 120


async def test_every_organization_table_is_kept_or_left_out(database: AppDatabase):
    engine = create_async_engine(database.owner_url)
    try:
        async with engine.connect() as connection:
            tables = await connection.scalars(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name = 'organization_id'"
                )
            )
            found = set(tables)
    finally:
        await engine.dispose()

    assert found == set(KEPT) | LEFT_OUT
    assert not set(KEPT) & LEFT_OUT


def test_each_table_is_written_after_what_it_names():
    order = [table.name for table in TABLES]
    for index, table in enumerate(TABLES):
        named = references(table)
        for target in named.values():
            assert target == table.name or order.index(target) < index, (table.name, target)
        assert set(KEPT[table.name].owners) <= set(named), table.name
    assert order.index("property_definitions") < order.index("layouts")


def test_every_column_holding_initiatives_ids_says_what_it_names():
    for table in TABLES:
        for column in table.columns:
            name = column.name
            holds = name in ("initiative_id", "file_id", "task_id", "event_id") or name.endswith(
                ("contact_id", "_ref")
            )
            assert holds == (name in KEPT[table.name].initiative_ids), (table.name, name)


async def _hook(client, stand_in: InitiativeStandIn, community_ref: str, body: dict[str, Any]):
    hook = next(iter(body))
    token = stand_in.lifecycle(hook, community_ref=community_ref)
    return await client.post(
        f"/v1/hooks/{hook}", json=body, headers={"Authorization": f"Bearer {token}"}
    )


async def _organization(served: Database, community_ref: str) -> int:
    async with served.session() as db:
        organization_id = await organizations.organization_for(
            db, community_ref=community_ref, plugin_install_id=1
        )
        await db.commit()
    return organization_id


async def _work(app: FastAPI, organization_id: int) -> list[tuple[str, JobState, str | None]]:
    """Run the organization's jobs, those waiting to be tried again among them."""
    plugin = app.state.plugin
    async with plugin.database.write_session(organization_id, actor=None) as db:
        await db.execute(
            update(Job)
            .where(col(Job.state) == JobState.QUEUED)
            .values(next_attempt_at=datetime.now(UTC))
        )
        await db.commit()
    await jobs.work(plugin, organization_id, JOB_HANDLERS)
    async with plugin.database.organization_session(organization_id) as db:
        found = await db.execute(text("SELECT kind, state, error FROM jobs ORDER BY id"))
        return [(kind, JobState(state), error) for kind, state, error in found]


async def _rows(served: Database, organization_id: int, sql: str) -> list[tuple[Any, ...]]:
    async with served.organization_session(organization_id) as db:
        return [tuple(row) for row in await db.execute(text(sql))]


async def _backed_up(client, app, stand_in, community_ref, organization_id, **scope) -> bytes:
    """The organization's part, as a backup asks for it and the job uploads it."""
    body = stand_in.backup_hook(**scope)
    answer = await _hook(client, stand_in, community_ref, body)
    assert (answer.status_code, answer.content) == (202, b"")
    assert await _work(app, organization_id) == [("backup_part", JobState.DONE, None)]
    part = stand_in.parts[body["backup"]["part_id"]]
    assert (part.format, part.schema_version) == ("hoard-rows", 1)
    assert part.data is not None
    return part.data


async def _restore(client, stand_in, community_ref, data: bytes, id_map, **scope):
    """Hand ``data`` back to the community, and answer the part Initiative keeps."""
    body = stand_in.restore_hook(
        data, format="hoard-rows", schema_version=1, id_map=id_map, **scope
    )
    answer = await _hook(client, stand_in, community_ref, body)
    assert (answer.status_code, answer.content) == (202, b"")
    return stand_in.parts[body["restore"]["part_id"]]


async def test_a_community_comes_back_in_another_with_new_ids_and_initiatives_mapped(
    client,
    app,
    initiative_stand_in,
    community_ref,
    organization_id,
    serving_database,
    db: WriteSession,
    main,
    material,
    product,
    buy,
    sell,
):
    flour = await material("Flour", supplier_contact_id=7)
    loaf = await product("Loaf")
    # A supplier and an assignee who do not come across.
    bought = await buy((flour, "4", "2.5"), supplier_contact_id=9, initiative_id=1)
    run = ProductionRun(
        organization_id=organization_id,
        code="R-0001",
        item_id=loaf.id,
        location_id=main.id,
        initiative_id=1,
        assignee_ref="member-gone",
    )
    who = PropertyDefinition(
        organization_id=organization_id,
        kind=RecordKind.MATERIAL,
        name="Checked by",
        type=PropertyType.USER_REFERENCE,
    )
    sheet = PropertyDefinition(
        organization_id=organization_id,
        kind=RecordKind.MATERIAL,
        name="Sheet",
        type=PropertyType.FILE,
    )
    db.add_all([run, who, sheet])
    await db.flush()
    db.add_all(
        [
            TaskLink(organization_id=organization_id, task_id=21, run_id=run.id),
            # An email about the purchase, and one waiting for its purchase.
            *(
                Email(
                    organization_id=organization_id,
                    purchase_id=purchase_id,
                    digest=subject.encode().ljust(32, b"-"),
                    subject=subject,
                    attachments=[],
                    message=f"Subject: {subject}\r\n\r\n".encode() + bytes(range(256)),
                )
                for subject, purchase_id in (("Invoice", bought.id), ("Which order?", None))
            ),
            # The run's file comes across; the material's does not.
            DocumentLink(organization_id=organization_id, file_id=12, run_id=run.id),
            DocumentLink(organization_id=organization_id, file_id=11, material_id=flour.id),
            PropertyValue(
                organization_id=organization_id,
                definition_id=who.id,
                material_id=flour.id,
                value=db.actor,
            ),
            PropertyValue(
                organization_id=organization_id,
                definition_id=sheet.id,
                material_id=flour.id,
                value=12,
            ),
            Layout(
                organization_id=organization_id,
                kind=RecordKind.MATERIAL,
                view=LayoutView.TABLE,
                definition={
                    "columns": ["name", f"property:{who.id}", "property:999999"],
                    "displays": {f"property:{sheet.id}": "number", "property:999999": "bar"},
                },
            ),
        ]
    )
    # A customer who does not come across, whom the order needs.
    await sell((loaf.id, "1", "5"), customer_contact_id=8)
    await db.commit()
    data = await _backed_up(client, app, initiative_stand_in, community_ref, organization_id)

    restored_ref = f"{community_ref}-restored"
    part = await _restore(
        client,
        initiative_stand_in,
        restored_ref,
        data,
        {
            "initiatives": {"1": 101},
            "members": {db.actor: "member-here", "member-gone": None},
            "items": {"contact": {"7": 70}, "file": {"12": 112}, "task": {"21": 121}},
        },
    )
    # The rows are written, and then Initiative does not take the report.
    part.answers["report"] = [503]
    restored = await _organization(serving_database, restored_ref)
    assert await _work(app, restored) == [
        ("restore_part", JobState.QUEUED, "INITIATIVE_UNAVAILABLE")
    ]
    assert await _work(app, restored) == [("restore_part", JobState.DONE, None)]

    assert part.report == {
        "status": "done",
        "detail": "skipped:document_links=1,order_lines=1,orders=1",
    }
    assert [call for call in part.calls if call[1] == "report"] == [("POST", "report")] * 2

    def rows(sql: str) -> Any:
        return _rows(serving_database, restored, sql)

    [(flour_here, name, supplier, maker)] = await rows(
        "SELECT id, name, supplier_contact_id, created_by FROM materials"
    )
    assert flour_here != flour.id
    assert (name, supplier, maker) == ("Flour", 70, "member-here")
    assert await rows(
        "SELECT p.initiative_id, p.supplier_contact_id, l.item_id, l.balance "
        "FROM purchases p JOIN purchase_lines pl ON pl.purchase_id = p.id "
        "JOIN lots l ON l.purchase_line_id = pl.id"
    ) == [(101, None, flour_here, 4)]
    assert await rows("SELECT item_id, quantity FROM stock_levels") == [(flour_here, 4)]
    assert await rows(
        "SELECT e.subject, p.initiative_id, e.created_by, e.message FROM emails e "
        "LEFT JOIN purchases p ON p.id = e.purchase_id ORDER BY e.subject"
    ) == [
        (
            subject,
            initiative_id,
            "member-here",
            f"Subject: {subject}\r\n\r\n".encode() + bytes(range(256)),
        )
        for subject, initiative_id in (("Invoice", 101), ("Which order?", None))
    ]
    assert await rows(
        "SELECT r.code, r.initiative_id, r.assignee_ref, t.task_id, d.file_id "
        "FROM production_runs r JOIN task_links t ON t.run_id = r.id "
        "JOIN document_links d ON d.run_id = r.id"
    ) == [("R-0001", 101, None, 121, 112)]
    assert await rows("SELECT count(*) FROM document_links") == [(1,)]
    assert await rows("SELECT count(*) FROM orders") == [(0,)]
    values = await rows(
        "SELECT d.id, d.name, v.value FROM property_values v "
        "JOIN property_definitions d ON d.id = v.definition_id ORDER BY d.name"
    )
    assert [(name, value) for _, name, value in values] == [
        ("Checked by", "member-here"),
        ("Sheet", 112),
    ]
    (who_here, *_), (sheet_here, *_) = values
    assert await rows("SELECT definition FROM layouts") == [
        (
            {
                "columns": ["name", f"property:{who_here}"],
                "displays": {f"property:{sheet_here}": "number"},
            },
        )
    ]


async def test_an_initiatives_part_holds_what_was_made_from_it_and_what_that_needs(
    client,
    app,
    initiative_stand_in,
    community_ref,
    organization_id,
    serving_database,
    db: WriteSession,
    material,
    buy,
):
    flour, sugar = await material("Flour"), await material("Sugar")
    await buy((flour, "4", "2.5"), initiative_id=1)
    await buy((sugar, "3", "1"), initiative_id=2)
    await db.commit()

    nothing = await _hook(
        client, initiative_stand_in, community_ref, initiative_stand_in.backup_hook(initiative_id=3)
    )
    assert nothing.status_code == 204
    data = await _backed_up(
        client, app, initiative_stand_in, community_ref, organization_id, initiative_id=1
    )

    copies = {}
    for suffix, initiatives in (("copy", {"1": 101}), ("unmapped", {})):
        copy_ref = f"{community_ref}-{suffix}"
        part = await _restore(
            client,
            initiative_stand_in,
            copy_ref,
            data,
            {"initiatives": initiatives},
            initiative_id=1,
        )
        copies[suffix] = await _organization(serving_database, copy_ref)
        assert await _work(app, copies[suffix]) == [("restore_part", JobState.DONE, None)]
        copies[f"{suffix} report"] = part.report

    async def rows(suffix: str, sql: str) -> Any:
        return await _rows(serving_database, copies[suffix], sql)

    # The catalogue comes whole; only what was made from the initiative comes with it.
    for suffix in ("copy", "unmapped"):
        assert await rows(suffix, "SELECT name FROM materials ORDER BY name") == [
            ("Flour",),
            ("Sugar",),
        ]
    assert copies["copy report"] == {"status": "done", "detail": None}
    assert await rows(
        "copy",
        "SELECT p.initiative_id, m.name, l.balance FROM purchases p "
        "JOIN purchase_lines pl ON pl.purchase_id = p.id JOIN lots l ON l.purchase_line_id = pl.id "
        "JOIN materials m ON m.id = l.item_id",
    ) == [(101, "Flour", 4)]
    # Without its initiative, the purchase and what belongs to it are skipped.
    assert copies["unmapped report"] == {
        "status": "done",
        "detail": "skipped:adjustments=1,purchase_lines=1,purchases=1",
    }
    assert await rows("unmapped", "SELECT count(*) FROM purchases") == [(0,)]
    assert await rows(
        "unmapped",
        "SELECT m.name, l.purchase_line_id, l.balance FROM lots l "
        "JOIN materials m ON m.id = l.item_id",
    ) == [("Flour", None, 0)]


async def test_a_line_naming_a_later_line_names_it_once_both_are_written(
    community_ref, serving_database, db: WriteSession, product, sell
):
    tea = await product("Tea")
    # A delivery copied in before the plan it delivers part of.
    delivery, plan = await sell((tea.id, "1", "0")), await sell((tea.id, "3", "4"))
    lines = {}
    for order in (delivery, plan):
        found = await db.exec(select(OrderLine).where(OrderLine.order_id == order.id))
        lines[order.id] = found.one()
    lines[delivery.id].delivers_line_id = lines[plan.id].id
    await db.commit()
    part = BytesIO()
    await backups.dump(db, None, part)

    copy = await _organization(serving_database, f"{community_ref}-copy")
    async with serving_database.write_session(copy, actor=None) as there:
        # Each order's customer comes across.
        restoring = Restoring(initiative_id=None, ids=IdMap({}, {}, {"contact": {1: 10}}))
        assert await backups.restore(there, BytesIO(part.getvalue()), restoring) == {}
        await there.commit()

    assert await _rows(
        serving_database,
        copy,
        "SELECT d.quantity, p.quantity FROM order_lines d "
        "JOIN order_lines p ON p.id = d.delivers_line_id",
    ) == [(1, 3)]
