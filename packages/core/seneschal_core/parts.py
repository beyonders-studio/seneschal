"""An app's own part of a community's backup, and the part handed back to
restore.

Initiative asks the apps this project publishes for their part of a
community's backup, since what they keep lives in their own database, and
hands the part back when the backup is restored. Each is a lifecycle hook
answered at once, its work done by a job (``seneschal_core.jobs``):

* **``backup``** names the part, its scope (the community's, or one
  initiative's by its id), a deadline 30 minutes away, and where to upload it.
  The hook answers 204 when the organization holds nothing in that scope
  (:attr:`PartFormat.holds`), and otherwise 202, queuing a job that writes the
  part to a file (:attr:`PartFormat.dump`, in one snapshot of the database)
  and uploads it, streamed, with its format's name and schema version.
  Initiative answers the upload 204 once it is stored and 409 once it was,
  and both end the job; 413 (past what is left of the backup's upload limit)
  and 404 (the part is gone, or its deadline passed) end it failed. Nothing
  is tried again past the deadline.
* **``restore``** comes once the restore has installed the app in the
  community it restored into, naming the part's format and schema version, its
  scope, a deadline 24 hours away, and where to download it, read the id map
  (:class:`IdMap`) and report. The hook answers 202, queuing a job that
  downloads the part, reads the id map, writes the part into the organization
  in one transaction (:attr:`PartFormat.restore`), and reports ``done``, with
  what was skipped, or ``failed`` with a code (:class:`PartError`): a part in
  a format or schema version the app does not take among them.

Each part a hook names is kept as a :class:`BackupPart`, its token with it,
and its job names only the row. A hook sent again for the same part replaces
what was kept of it, and the job reads the part afresh before it calls
Initiative. A restore marks its part restored in the transaction that writes
its rows, so a job tried again after that only reports; one whose report
cannot be sent is tried again until its deadline, and a restore that fails
on its last try reports that it failed.

Every address a hook names is taken only as its part's own route under
Initiative's public API, and called under the address the app reaches
Initiative at (:meth:`~seneschal_core.initiative_api.InitiativeApi.part_url`);
a hook naming any other is refused.

An app mounts :func:`hooks` among its platform hooks and :func:`handlers`
among its jobs' handlers, prunes the parts past their deadline with
:func:`prune`, and makes the table from a migration with :func:`create_table`.
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO

import sqlalchemy as sa
from alembic import op
from fastapi import Response, status
from sqlalchemy import BigInteger, DateTime, UniqueConstraint, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlmodel import Field, col

from seneschal_core import jobs, organizations
from seneschal_core.db import OrganizationSession, WriteSession
from seneschal_core.initiative_api import (
    InitiativeUnavailable,
    PartAddressRefused,
    part_id_valid,
    part_token_valid,
)
from seneschal_core.jobs import JobContext, JobError, JobLost
from seneschal_core.migrations import isolate
from seneschal_core.models import OrganizationRow, enum_column, identity
from seneschal_core.platform import (
    HookBodyInvalid,
    HookCall,
    HookHandler,
    organization_session,
)

logger = logging.getLogger(__name__)

BACKUP_HOOK = "backup"
RESTORE_HOOK = "restore"
#: The kinds of job the hooks queue.
BACKUP_JOB = "backup_part"
RESTORE_JOB = "restore_part"
#: The longest format name a part is uploaded with.
FORMAT_MAX_LENGTH = 64
#: The longest detail a restore's report carries.
DETAIL_MAX_LENGTH = 500
#: How long a part is kept once its deadline passed.
KEEP_PAST_DEADLINE = timedelta(days=1)


class PartError(StrEnum):
    """Why a part's job failed, and what a restore reports it failed with."""

    #: The part's deadline passed.
    PART_DEADLINE = "PART_DEADLINE"
    #: The upload is past what is left of the backup's upload limit.
    PART_TOO_LARGE = "PART_TOO_LARGE"
    #: Initiative no longer has the part for its token.
    PART_NOT_FOUND = "PART_NOT_FOUND"
    #: Initiative refused a call for the part otherwise.
    PART_REFUSED = "PART_REFUSED"
    #: The part is in a format, or a schema version, the app does not take.
    PART_FORMAT_UNKNOWN = "PART_FORMAT_UNKNOWN"
    #: The part does not read as its format.
    PART_INVALID = "PART_INVALID"
    #: The id map does not read as one.
    ID_MAP_INVALID = "ID_MAP_INVALID"
    #: The organization changes nothing now.
    READ_ONLY = "READ_ONLY"
    #: Writing the part into the organization failed.
    RESTORE_FAILED = "RESTORE_FAILED"
    #: Initiative did not answer.
    INITIATIVE_UNAVAILABLE = "INITIATIVE_UNAVAILABLE"


class PartDirection(StrEnum):
    BACKUP = "backup"
    RESTORE = "restore"


class BackupPart(OrganizationRow, table=True):
    """A part a hook named: a backup's to upload, or a restore's to write.

    ``url`` is where a backup's part is uploaded to, or a restore's
    downloaded from, as Initiative named it, and ``token`` what each call to
    the part carries. ``restored_at`` says a restore's rows are written, set
    in the transaction that wrote them, and ``detail`` is what its report says."""

    __tablename__ = "backup_parts"
    __table_args__ = (UniqueConstraint("organization_id", "part_id", name="uq_backup_parts_part"),)

    id: int = identity()
    #: Initiative's id for the part.
    part_id: str
    direction: PartDirection = Field(sa_column=enum_column(PartDirection, "part_direction"))
    #: The initiative the part holds; None for the community's.
    initiative_id: int | None = Field(default=None, sa_type=BigInteger)
    deadline: datetime = Field(sa_type=DateTime(timezone=True))
    token: str
    url: str
    id_map_url: str | None = None
    report_url: str | None = None
    #: The format and schema version a restore's part was uploaded with.
    format: str | None = None
    schema_version: int | None = None
    restored_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    detail: str | None = None


def create_table() -> None:
    """Make the ``backup_parts`` table, an organization's table, for :class:`BackupPart`."""
    postgresql.ENUM(*(each.value for each in PartDirection), name="part_direction").create(
        op.get_bind()
    )
    moment = DateTime(timezone=True)
    op.create_table(
        "backup_parts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("part_id", sa.Text(), nullable=False),
        sa.Column(
            "direction",
            postgresql.ENUM(name="part_direction", create_type=False),
            nullable=False,
        ),
        sa.Column("initiative_id", sa.BigInteger(), nullable=True),
        sa.Column("deadline", moment, nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("id_map_url", sa.Text(), nullable=True),
        sa.Column("report_url", sa.Text(), nullable=True),
        sa.Column("format", sa.Text(), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=True),
        sa.Column("restored_at", moment, nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
    )
    isolate("backup_parts")
    op.create_unique_constraint(
        "uq_backup_parts_part", "backup_parts", ["organization_id", "part_id"]
    )


def drop_table() -> None:
    """Undo :func:`create_table`."""
    op.drop_table("backup_parts")
    op.execute("DROP TYPE part_direction")


class PartInvalid(ValueError):
    """A part, or its id map, does not read as it should."""


def _whole(value: object) -> int:
    """``value`` as a whole number, written as one or, for a JSON key, as its digits."""
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 18:
        return int(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise PartInvalid("not a whole number")


def _object(value: object) -> dict[Any, Any]:
    if not isinstance(value, dict):
        raise PartInvalid("not an object")
    return value


@dataclass(frozen=True)
class IdMap:
    """A restore's map from the ids its backup named to those it wrote:
    initiatives, the app's references for members (None for someone the
    restore did not bring across), and items of each of Initiative's kinds
    (``task``, ``file``, ``contact``…). An id it does not name maps to None."""

    initiatives: Mapping[int, int]
    members: Mapping[str, str | None]
    items: Mapping[str, Mapping[int, int]]

    def initiative(self, old: int) -> int | None:
        return self.initiatives.get(old)

    def member(self, old: str) -> str | None:
        return self.members.get(old)

    def item(self, kind: str, old: int) -> int | None:
        return self.items.get(kind, {}).get(old)

    @classmethod
    def read(cls, raw: object) -> IdMap:
        """The map Initiative answered, as JSON reads it; :class:`PartInvalid`
        when it is not one."""
        held = _object(raw)
        members: dict[str, str | None] = {}
        for old, new in _object(held.get("members", {})).items():
            if not isinstance(old, str) or not (new is None or isinstance(new, str)):
                raise PartInvalid("a member is not a reference")
            members[old] = new
        items = {
            kind: {_whole(old): _whole(new) for old, new in _object(ids).items()}
            for kind, ids in _object(held.get("items", {})).items()
        }
        initiatives = {
            _whole(old): _whole(new) for old, new in _object(held.get("initiatives", {})).items()
        }
        return cls(initiatives=initiatives, members=members, items=items)


@dataclass(frozen=True)
class Restoring:
    """What a restore writes its part with."""

    #: The initiative the part holds, by the id its backup named; None for the
    #: community's.
    initiative_id: int | None
    ids: IdMap


@dataclass(frozen=True)
class PartFormat:
    """An app's own part of a backup: its format's name and schema version,
    and how the app reads and writes it."""

    #: Printable ASCII, of at most :data:`FORMAT_MAX_LENGTH` characters.
    name: str
    #: The only schema version a restore takes.
    schema_version: int
    #: Whether the organization holds anything in a scope: the community's
    #: (None), or an initiative's by its id. Answered within the hook's call.
    holds: Callable[[OrganizationSession, int | None], Awaitable[bool]]
    #: Write the organization's part for a scope to a file.
    dump: Callable[[OrganizationSession, int | None, BinaryIO], Awaitable[None]]
    #: Write the part a file holds into the organization, in the session's
    #: transaction, and answer how many rows of each table it skipped. Raises
    #: :class:`PartInvalid` for a part that does not read as the format.
    restore: Callable[[WriteSession, BinaryIO, Restoring], Awaitable[Mapping[str, int]]]


# The hooks.


def _section(body: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = body.get(name)
    if not isinstance(section, dict):
        raise HookBodyInvalid(f"{name} is not an object")
    return section


def _part_id(asked: Mapping[str, Any]) -> str:
    part_id = asked.get("part_id")
    if not part_id_valid(part_id):
        raise HookBodyInvalid("part_id is not a part's id")
    return str(part_id)


def _scope(asked: Mapping[str, Any]) -> int | None:
    initiative_id = _section(asked, "scope").get("initiative_id")
    if initiative_id is None:
        return None
    if isinstance(initiative_id, bool) or not isinstance(initiative_id, int):
        raise HookBodyInvalid("scope.initiative_id is not an id")
    return initiative_id


def _deadline(asked: Mapping[str, Any]) -> datetime:
    deadline = asked.get("deadline")
    try:
        moment = datetime.fromisoformat(deadline) if isinstance(deadline, str) else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise HookBodyInvalid("deadline is not a moment")
    return moment


def _token(section: Mapping[str, Any]) -> str:
    token = section.get("token")
    if not part_token_valid(token):
        raise HookBodyInvalid("token is not a part's token")
    return str(token)


def _address(call: HookCall, section: Mapping[str, Any], part_id: str, leaf: str = "") -> str:
    """The address ``section`` names, taken only as the part's own route."""
    url = section.get("url")
    try:
        call.plugin.api.part_url(url, part_id, leaf)
    except PartAddressRefused:
        raise HookBodyInvalid("url is not the part's own") from None
    return str(url)


def _format(value: object) -> str:
    if not (
        isinstance(value, str)
        and 0 < len(value) <= FORMAT_MAX_LENGTH
        and value.isascii()
        and value.isprintable()
    ):
        raise HookBodyInvalid("format is not a format's name")
    return value


def _schema_version(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise HookBodyInvalid("schema_version is not a schema version")
    return value


async def _queue(db: OrganizationSession, part: BackupPart, kind: str) -> None:
    """Keep ``part`` in place of what was kept of it, and queue its job of ``kind``."""
    values = part.model_dump(exclude={"id", "organization_id", "restored_at", "detail"})
    kept = await db.execute(
        insert(BackupPart)
        .values(organization_id=db.organization_id, **values)
        .on_conflict_do_update(constraint="uq_backup_parts_part", set_=values)
        .returning(col(BackupPart.id))
    )
    await jobs.enqueue(
        db, kind, {"part": kept.scalar_one()}, started_by=None, unique_key=part.part_id
    )
    await db.commit()


def hooks(part_format: PartFormat) -> dict[str, HookHandler]:
    """The ``backup`` and ``restore`` hooks, for the app's part in ``part_format``."""

    async def backup(call: HookCall) -> Response:
        asked = _section(call.body, "backup")
        part_id = _part_id(asked)
        upload = _section(asked, "upload")
        part = BackupPart(
            part_id=part_id,
            direction=PartDirection.BACKUP,
            initiative_id=_scope(asked),
            deadline=_deadline(asked),
            token=_token(upload),
            url=_address(call, upload, part_id),
        )
        async with organization_session(call) as db:
            if not await part_format.holds(db, part.initiative_id):
                return Response(status_code=status.HTTP_204_NO_CONTENT)
            await _queue(db, part, BACKUP_JOB)
        return Response(status_code=status.HTTP_202_ACCEPTED)

    async def restore(call: HookCall) -> Response:
        asked = _section(call.body, "restore")
        part_id = _part_id(asked)
        download = _section(asked, "download")
        part = BackupPart(
            part_id=part_id,
            direction=PartDirection.RESTORE,
            initiative_id=_scope(asked),
            deadline=_deadline(asked),
            token=_token(download),
            url=_address(call, download, part_id, "/data"),
            id_map_url=_address(call, _section(asked, "id_map"), part_id, "/id-map"),
            report_url=_address(call, _section(asked, "report"), part_id, "/report"),
            format=_format(asked.get("format")),
            schema_version=_schema_version(asked.get("schema_version")),
        )
        async with organization_session(call) as db:
            await _queue(db, part, RESTORE_JOB)
        return Response(status_code=status.HTTP_202_ACCEPTED)

    return {BACKUP_HOOK: backup, RESTORE_HOOK: restore}


# The jobs.


@contextmanager
def _spooled() -> Iterator[Path]:
    """Where a part is written on disk, removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="part-") as directory:
        yield Path(directory) / "part"


async def _held(job: JobContext) -> BackupPart:
    """The job's part as it is kept now. A part gone, or past its deadline,
    ends the job."""
    key = job.args.get("part")
    async with job.plugin.database.organization_session(job.organization_id) as db:
        part = await db.get(BackupPart, key) if isinstance(key, int) else None
    if part is None:
        raise JobError(PartError.PART_NOT_FOUND, retry=False)
    if part.deadline <= datetime.now(UTC):
        raise JobError(PartError.PART_DEADLINE, retry=False)
    return part


def _url(job: JobContext, part: BackupPart, address: str | None, leaf: str = "") -> str:
    try:
        return job.plugin.api.part_url(address, part.part_id, leaf)
    except PartAddressRefused:
        raise JobError(PartError.PART_REFUSED, retry=False) from None


async def _answered[T](call: Awaitable[T]) -> T:
    """What Initiative answered ``call``; a call it did not answer is tried again."""
    try:
        return await call
    except InitiativeUnavailable:
        raise JobError(PartError.INITIATIVE_UNAVAILABLE) from None


async def _refusal(job: JobContext, part: BackupPart, answered: int) -> JobError:
    """Why Initiative's answer ``answered`` ends the job's try. A 404 for a
    token a hook sent again has since replaced is tried again, with the new one."""
    if answered >= 500:
        return JobError(PartError.INITIATIVE_UNAVAILABLE)
    if answered == 404:
        return JobError(PartError.PART_NOT_FOUND, retry=(await _held(job)).token != part.token)
    if answered == 413:
        return JobError(PartError.PART_TOO_LARGE, retry=False)
    return JobError(PartError.PART_REFUSED, retry=False)


async def _back_up(part_format: PartFormat, job: JobContext) -> None:
    part = await _held(job)
    url = _url(job, part, part.url)
    with _spooled() as path:
        await job.progress("dumping")
        async with job.plugin.database.organization_session(job.organization_id) as db:
            # One snapshot, so the part's rows agree with each other.
            await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            with path.open("wb") as into:
                await part_format.dump(db, part.initiative_id, into)
        await job.progress("uploading")
        answered = await _answered(
            job.plugin.api.upload_part(
                url,
                part.token,
                format=part_format.name,
                schema_version=part_format.schema_version,
                source=path,
            )
        )
    # 409: the part was uploaded already.
    if answered not in (status.HTTP_204_NO_CONTENT, status.HTTP_409_CONFLICT):
        raise await _refusal(job, part, answered)


def _detail(skipped: Mapping[str, int]) -> str | None:
    """What a done restore reports: how many rows of each table it skipped,
    as many tables as fit."""
    detail = ""
    for table, count in sorted(skipped.items()):
        if not count:
            continue
        entry = f"{',' if detail else 'skipped:'}{table}={count}"
        if len(detail) + len(entry) > DETAIL_MAX_LENGTH - 4:
            return f"{detail},..."
        detail += entry
    return detail or None


#: What ends a restore's job without a report.
_UNREPORTED = frozenset({PartError.PART_NOT_FOUND, PartError.PART_DEADLINE})


class _Failed(Exception):
    """A restore that ends in a report that it failed, with ``code``."""

    def __init__(self, code: PartError) -> None:
        super().__init__(code)
        self.code = code


async def _write(part_format: PartFormat, job: JobContext, part: BackupPart) -> None:
    """Download the part and its id map, and write the part into the
    organization, marking it restored in the same transaction."""
    async with job.plugin.database.session() as db:
        organization = await organizations.get(db, job.organization_id)
    if organization is None or organization.read_only:
        raise _Failed(PartError.READ_ONLY)
    if (part.format, part.schema_version) != (part_format.name, part_format.schema_version):
        raise _Failed(PartError.PART_FORMAT_UNKNOWN)
    with _spooled() as path:
        await job.progress("downloading")
        with path.open("wb") as into:
            answered = await _answered(
                job.plugin.api.download_part(_url(job, part, part.url, "/data"), part.token, into)
            )
        if answered != status.HTTP_200_OK:
            raise await _refusal(job, part, answered)
        answered, raw = await _answered(
            job.plugin.api.read_part(_url(job, part, part.id_map_url, "/id-map"), part.token)
        )
        if answered != status.HTTP_200_OK:
            raise await _refusal(job, part, answered)
        try:
            ids = IdMap.read(raw)
        except PartInvalid:
            raise _Failed(PartError.ID_MAP_INVALID) from None
        await job.progress("restoring")
        try:
            async with job.plugin.database.write_session(job.organization_id, actor=None) as db:
                with path.open("rb") as source:
                    skipped = await part_format.restore(
                        db, source, Restoring(initiative_id=part.initiative_id, ids=ids)
                    )
                restored = await db.execute(
                    update(BackupPart)
                    .where(col(BackupPart.id) == part.id, col(BackupPart.restored_at).is_(None))
                    .values(restored_at=datetime.now(UTC), detail=_detail(skipped))
                    .returning(col(BackupPart.id))
                )
                if restored.first() is None:
                    # Another try restored it meanwhile.
                    await db.rollback()
                    return
                await db.commit()
        except PartInvalid:
            raise _Failed(PartError.PART_INVALID) from None
        except (IntegrityError, DataError):
            logger.warning("restoring part %s failed", part.part_id, exc_info=True)
            raise _Failed(PartError.RESTORE_FAILED) from None


async def _report(job: JobContext, outcome: str, detail: str | None) -> None:
    part = await _held(job)
    answered = await _answered(
        job.plugin.api.report_part(
            _url(job, part, part.report_url, "/report"), part.token, outcome, detail
        )
    )
    # 409: the part was reported already.
    if answered not in (status.HTTP_204_NO_CONTENT, status.HTTP_409_CONFLICT):
        raise await _refusal(job, part, answered)


async def _restore(part_format: PartFormat, job: JobContext) -> None:
    part = await _held(job)
    failed = job.checkpoint.get("failed") if isinstance(job.checkpoint, dict) else None
    if part.restored_at is None and failed is None:
        tries_left = job.attempts < jobs.MOST_ATTEMPTS
        try:
            await _write(part_format, job, part)
        except _Failed as failure:
            failed = failure.code.value
        except JobError as error:
            # A part Initiative no longer has for its token, or past its
            # deadline, takes no report.
            unreported = not error.retry and error.code in _UNREPORTED
            if unreported or (error.retry and tries_left):
                raise
            failed = str(error.code)
        except JobLost:
            raise
        except Exception:
            if tries_left:
                raise
            logger.exception("restoring part %s failed", part.part_id)
            failed = PartError.RESTORE_FAILED.value
        if failed is not None:
            await job.save_checkpoint({"failed": failed})
    if failed is None:
        await _report(job, "done", (await _held(job)).detail)
        return
    await _report(job, "failed", failed)
    raise JobError(failed, retry=False)


def handlers(part_format: PartFormat) -> dict[str, jobs.Handler]:
    """The jobs the hooks queue, for the app's part in ``part_format``."""

    async def back_up(job: JobContext) -> None:
        await _back_up(part_format, job)

    async def restore(job: JobContext) -> None:
        await _restore(part_format, job)

    return {BACKUP_JOB: back_up, RESTORE_JOB: restore}


async def prune(db: WriteSession, now: datetime | None = None) -> None:
    """Remove the parts whose deadline passed more than :data:`KEEP_PAST_DEADLINE` ago."""
    await db.execute(
        sa.delete(BackupPart).where(
            col(BackupPart.deadline) < (now or datetime.now(UTC)) - KEEP_PAST_DEADLINE
        )
    )
