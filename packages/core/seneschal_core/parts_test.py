"""An app's own part of a backup is uploaded by a job once the hook answers
202, and written back by one when a restore hands it over, reported once,
however often the job is tried; Initiative is reached only at the part's own
addresses."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text, update
from sqlmodel import col, select

from seneschal_core import jobs, organizations
from seneschal_core.api import Plugin
from seneschal_core.jobs import Job, JobState
from seneschal_core.parts import IdMap, PartInvalid
from seneschal_core.testing import InitiativeStandIn


async def _hook(client, initiative_stand_in, community_ref: str, body: dict[str, Any]):
    hook = next(iter(body))
    token = initiative_stand_in.lifecycle(hook, community_ref=community_ref)
    return await client.post(
        f"/v1/hooks/{hook}", json=body, headers={"Authorization": f"Bearer {token}"}
    )


@pytest.fixture
async def organization_id(plugin: Plugin, community_ref: str) -> int:
    async with plugin.database.session() as db:
        organization_id = await organizations.organization_for(
            db, community_ref=community_ref, plugin_install_id=1
        )
        await db.commit()
    return organization_id


async def _widgets(plugin: Plugin, organization_id: int, *names: str) -> list[str]:
    """Add widgets named ``names``, and answer every widget's name."""
    async with plugin.database.write_session(organization_id, actor=None) as db:
        for name in names:
            await db.execute(
                text("INSERT INTO widgets (organization_id, name) VALUES (:org, :name)"),
                {"org": organization_id, "name": name},
            )
        held = list((await db.execute(text("SELECT name FROM widgets ORDER BY id"))).scalars())
        await db.commit()
    return held


async def _jobs(plugin: Plugin, organization_id: int) -> list[Job]:
    async with plugin.database.organization_session(organization_id) as db:
        return list((await db.exec(select(Job).order_by(col(Job.id)))).all())


async def _work(plugin: Plugin, organization_id: int, handlers) -> list[Job]:
    """Run every job due now, including those waiting to be tried again."""
    async with plugin.database.write_session(organization_id, actor=None) as db:
        await db.execute(
            update(Job)
            .where(col(Job.state) == JobState.QUEUED)
            .values(next_attempt_at=datetime.now(UTC))
        )
        await db.commit()
    await jobs.work(plugin, organization_id, handlers)
    return await _jobs(plugin, organization_id)


async def test_a_backup_hook_answers_202_and_its_job_uploads_the_part(
    client,
    plugin,
    job_handlers,
    initiative_stand_in: InitiativeStandIn,
    community_ref,
    organization_id,
):
    await _widgets(plugin, organization_id, "sprocket", "flange")
    body = initiative_stand_in.backup_hook()

    answer = await _hook(client, initiative_stand_in, community_ref, body)

    assert (answer.status_code, answer.content) == (202, b"")
    [job] = await _work(plugin, organization_id, job_handlers)
    assert (job.kind, job.state, job.started_by) == ("backup_part", JobState.DONE, None)
    # The job names the part; what Initiative handed over stays out of it.
    assert set(job.args) == {"part"}
    part = initiative_stand_in.parts[body["backup"]["part_id"]]
    assert (part.data, part.format, part.schema_version) == (b"sprocket\nflange", "widgets", 1)


@pytest.mark.parametrize("initiative_id", [None, 3])
async def test_a_backup_of_a_scope_holding_nothing_answers_204(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id, initiative_id
):
    if initiative_id is not None:
        # The community's widgets belong to no initiative.
        await _widgets(plugin, organization_id, "sprocket")

    answer = await _hook(
        client,
        initiative_stand_in,
        community_ref,
        initiative_stand_in.backup_hook(initiative_id=initiative_id),
    )

    assert answer.status_code == 204
    assert await _jobs(plugin, organization_id) == []


@pytest.mark.parametrize(
    "url",
    [
        "http://elsewhere.test/api/v1/c/5/plugin-parts/{part}",
        "http://initiative.test.elsewhere.test/api/v1/c/5/plugin-parts/{part}",
        "http://initiative.test@elsewhere.test/api/v1/c/5/plugin-parts/{part}",
        "https://initiative.test/api/v1/c/5/plugin-parts/{part}",
        "http://initiative.test/api/v1/c/5/plugin-parts/1-other",
        "http://initiative.test/api/v1/c/5/plugin-parts/{part}/../../../users/search",
        "http://initiative.test/api/v1/c/5/plugin-parts/{part}?then=elsewhere",
        "http://initiative.test/api/v2/c/5/plugin-parts/{part}",
        "http://initiative.test/api/v1/c/x5/plugin-parts/{part}",
        None,
    ],
)
async def test_a_hook_naming_an_address_other_than_its_parts_is_refused(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id, url
):
    await _widgets(plugin, organization_id, "sprocket")
    body = initiative_stand_in.backup_hook()
    asked = body["backup"]
    asked["upload"]["url"] = url if url is None else url.format(part=asked["part_id"])

    answer = await _hook(client, initiative_stand_in, community_ref, body)

    assert (answer.status_code, answer.json()) == (400, {"detail": "REQUEST_INVALID"})
    assert await _jobs(plugin, organization_id) == []


async def test_a_restore_hook_names_its_part_only_by_its_own_addresses(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id
):
    body = initiative_stand_in.restore_hook(b"sprocket", format="widgets", schema_version=1)
    body["restore"]["report"]["url"] = "http://elsewhere.test/report"

    answer = await _hook(client, initiative_stand_in, community_ref, body)

    assert (answer.status_code, answer.json()) == (400, {"detail": "REQUEST_INVALID"})
    assert await _jobs(plugin, organization_id) == []


@pytest.mark.parametrize(
    ("status", "state", "error"),
    [
        (409, JobState.DONE, None),
        (413, JobState.FAILED, "PART_TOO_LARGE"),
        (404, JobState.FAILED, "PART_NOT_FOUND"),
        (503, JobState.QUEUED, "INITIATIVE_UNAVAILABLE"),
    ],
)
async def test_how_initiative_answers_an_upload_decides_whether_it_is_tried_again(
    client,
    plugin,
    job_handlers,
    initiative_stand_in,
    community_ref,
    organization_id,
    status,
    state,
    error,
):
    """Already uploaded is done; too large and gone are final."""
    await _widgets(plugin, organization_id, "sprocket")
    body = initiative_stand_in.backup_hook()
    part = initiative_stand_in.parts[body["backup"]["part_id"]]
    part.answers[""] = [status]
    await _hook(client, initiative_stand_in, community_ref, body)

    await jobs.work(plugin, organization_id, job_handlers)

    [job] = await _jobs(plugin, organization_id)
    assert (job.state, job.error, job.attempts) == (state, error, 1)
    assert part.calls == [("PUT", "")]


async def test_a_backup_is_not_tried_again_past_its_deadline(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id
):
    await _widgets(plugin, organization_id, "sprocket")
    body = initiative_stand_in.backup_hook(deadline=datetime.now(UTC) + timedelta(seconds=1))
    part = initiative_stand_in.parts[body["backup"]["part_id"]]
    part.answers[""] = [503]
    await _hook(client, initiative_stand_in, community_ref, body)
    await jobs.work(plugin, organization_id, job_handlers)
    async with plugin.database.write_session(organization_id, actor=None) as db:
        await db.execute(text("UPDATE backup_parts SET deadline = now() - interval '1 second'"))
        await db.commit()

    [job] = await _work(plugin, organization_id, job_handlers)

    assert (job.state, job.error, job.attempts) == (JobState.FAILED, "PART_DEADLINE", 2)
    assert part.calls == [("PUT", "")]


async def test_a_restore_writes_the_part_and_reports_what_it_skipped(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id
):
    body = initiative_stand_in.restore_hook(
        b"sprocket\nmember:ref-ada\nmember:ref-gone",
        format="widgets",
        schema_version=1,
        id_map={"members": {"ref-ada": "ref-ada-here", "ref-gone": None}},
    )

    answer = await _hook(client, initiative_stand_in, community_ref, body)

    assert (answer.status_code, answer.content) == (202, b"")
    [job] = await _work(plugin, organization_id, job_handlers)
    assert (job.kind, job.state) == ("restore_part", JobState.DONE)
    assert await _widgets(plugin, organization_id) == ["sprocket", "member:ref-ada-here"]
    part = initiative_stand_in.parts[body["restore"]["part_id"]]
    assert part.report == {"status": "done", "detail": "skipped:widgets=1"}
    assert part.calls == [("GET", "data"), ("GET", "id-map"), ("POST", "report")]


async def test_a_restore_tried_again_after_writing_writes_nothing_twice(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id
):
    body = initiative_stand_in.restore_hook(b"sprocket", format="widgets", schema_version=1)
    part = initiative_stand_in.parts[body["restore"]["part_id"]]
    await _hook(client, initiative_stand_in, community_ref, body)
    # The rows are written; then the report finds Initiative unavailable.
    part.answers["report"] = [503]

    [job] = await _work(plugin, organization_id, job_handlers)
    assert (job.state, job.error) == (JobState.QUEUED, "INITIATIVE_UNAVAILABLE")
    # Initiative sends the hook again, and the job is tried again.
    await _hook(client, initiative_stand_in, community_ref, body)
    [job] = await _work(plugin, organization_id, job_handlers)

    assert (job.state, job.attempts) == (JobState.DONE, 2)
    assert await _widgets(plugin, organization_id) == ["sprocket"]
    assert part.report == {"status": "done", "detail": None}
    assert part.calls == [
        ("GET", "data"),
        ("GET", "id-map"),
        ("POST", "report"),
        ("POST", "report"),
    ]


@pytest.mark.parametrize(
    ("data", "format", "schema_version", "error"),
    [
        (b"sprocket", "gadgets", 1, "PART_FORMAT_UNKNOWN"),
        (b"sprocket", "widgets", 2, "PART_FORMAT_UNKNOWN"),
        (b"sprocket\n!flange", "widgets", 1, "PART_INVALID"),
    ],
)
async def test_a_part_the_app_cannot_take_is_reported_failed(
    client,
    plugin,
    job_handlers,
    initiative_stand_in,
    community_ref,
    organization_id,
    data,
    format,
    schema_version,
    error,
):
    body = initiative_stand_in.restore_hook(data, format=format, schema_version=schema_version)
    await _hook(client, initiative_stand_in, community_ref, body)

    [job] = await _work(plugin, organization_id, job_handlers)

    assert (job.state, job.error, job.attempts) == (JobState.FAILED, error, 1)
    assert await _widgets(plugin, organization_id) == []
    assert initiative_stand_in.parts[body["restore"]["part_id"]].report == {
        "status": "failed",
        "detail": error,
    }


async def test_a_restore_whose_part_initiative_no_longer_has_ends_unreported(
    client, plugin, job_handlers, initiative_stand_in, community_ref, organization_id
):
    body = initiative_stand_in.restore_hook(b"sprocket", format="widgets", schema_version=1)
    part = initiative_stand_in.parts[body["restore"]["part_id"]]
    part.answers["data"] = [404]
    await _hook(client, initiative_stand_in, community_ref, body)

    [job] = await _work(plugin, organization_id, job_handlers)

    assert (job.state, job.error) == (JobState.FAILED, "PART_NOT_FOUND")
    assert (part.report, part.calls) == (None, [("GET", "data")])


def test_an_id_map_reads_each_kind_of_id():
    ids = IdMap.read(
        {
            "initiatives": {"3": 30},
            "members": {"ref-a": "ref-b", "ref-c": None},
            "items": {"task": {"7": 70}, "file": {}},
        }
    )

    assert (ids.initiative(3), ids.initiative(4)) == (30, None)
    assert (ids.member("ref-a"), ids.member("ref-c"), ids.member("ref-x")) == ("ref-b", None, None)
    assert (ids.item("task", 7), ids.item("file", 7), ids.item("contact", 7)) == (70, None, None)
    for wrong in (
        [],
        {"initiatives": {"three": 30}},
        {"initiatives": {"3": True}},
        {"members": {"ref-a": 4}},
        {"items": {"task": []}},
    ):
        with pytest.raises(PartInvalid):
            IdMap.read(wrong)
