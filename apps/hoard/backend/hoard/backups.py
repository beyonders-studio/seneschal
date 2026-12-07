"""How long the organization's backups are kept, and Hoard's own part of a
community's backup (``seneschal_core.parts``).

**How long backups are kept** (:func:`period`): the longest period any of the
rules the organization keeps records for sets. Keeping them is the
infrastructure's; Hoard shows the period in its settings.

**The part** (:data:`PART`) is the organization's rows, in the format
``hoard-rows``, schema version 1: JSON lines, gzipped. Each table comes in the
order its references need (:data:`KEPT`), as a line naming it and its columns,
``{"table": "units", "columns": ["id", "name", …]}``, then a line per row,
oldest first: its values in the columns' order, with exact decimals, dates and
moments as text and bytes as base64. Every column is there but
``organization_id``. What Hoard works out again, or keeps only while it works,
is left out (:data:`LEFT_OUT`): stock levels, which the database keeps from
adjustments, the search index, jobs, outboxes, sign-ins and the subscription
kept in Initiative, which the restored organization's next reconcile makes.

**Its scope.** The community's part holds every row. An initiative's holds:

* the organization's setup and catalogue whole (each table :class:`Kept`
  ``shared``): settings, units, categories, types, locations, reasons,
  properties and layouts; stores and what Hoard copied from them; items,
  recipes, kits, pictures and bins;
* the purchases, orders, production runs and uses made from the initiative,
  and every row belonging to one of them (:attr:`Kept.owners`): their lines,
  scheduled deliveries and routes, shipments and returns, the adjustments
  they made, their holds, task links, documents, emails and property values;
* the selling events on the initiative's calendars;
* the lots those rows name, and the rows belonging to those lots.

Nothing made from another initiative is held, nor what the organization did
apart from initiatives: stocktakes, transfers and adjustments by hand.

**Restoring it** writes each row as a new row of the restoring organization,
each of its references to another of the part's rows following that row to
its new id:

* A row the organization holds already by a natural key (:attr:`Kept.keys`),
  such as its main location or a unit of the same name, is that row, kept as
  the organization has it, and the rows belonging to it are left as the
  organization has them too. A code the organization holds already is given
  anew.
* Initiative's ids go through the restore's id map: the initiative a row was
  made from, the contacts, files and tasks it names, and the members who made,
  changed, ran or signed it. One the map does not name is not written: an
  optional one is cleared, and a row that needs it is skipped, with the rows
  belonging to it, and counted in the report. In an initiative's part, a row
  needs its initiative.
* A row naming a later row of its own table, such as a delivery's order line
  the line of a plan copied in after it, names it once the table is written;
  one naming a row the part doesn't hold names none.
* A store comes back unconnected, its connection to be made again, and a lot
  comes back holding nothing until its adjustments are written.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import gzip
import json
import zlib
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, BinaryIO

import sqlalchemy as sa
from sqlalchemy import Column, Select, Table

from hoard.models import metadata
from hoard.records import PropertyType, Regime
from seneschal_core.db import OrganizationSession, WriteSession
from seneschal_core.parts import PartFormat, PartInvalid, Restoring

# How long backups are kept.

#: The months each rule asks for records to be kept, the longest where it
#: sets a range: one up, one back asks 6 months to 2 years by shelf life, and
#: the EU's cosmetics information file is kept 10 years after a product's last
#: batch.
MONTHS: dict[Regime, int] = {
    Regime.US_ONE_UP_ONE_BACK: 24,
    Regime.US_FOOD_TRACEABILITY: 24,
    Regime.US_ORGANIC: 60,
    Regime.US_COSMETICS: 72,
    Regime.EU_FOOD: 60,
    Regime.EU_COSMETICS: 120,
    Regime.CANADA_FOOD: 24,
}


def period(regimes: Iterable[Regime]) -> int | None:
    """The months backups are kept for under ``regimes``: the longest any of
    them sets, or None for none."""
    return max((MONTHS[regime] for regime in regimes), default=None)


# Hoard's part.

FORMAT = "hoard-rows"
SCHEMA_VERSION = 1

#: What an id of Initiative's names: an initiative, a member by Hoard's
#: reference for them, or an item of one of Initiative's kinds.
INITIATIVE = "initiative"
MEMBER = "member"
CONTACT = "contact"
FILE = "file"
TASK = "task"
CALENDAR_EVENT = "calendar_event"

#: The columns every record names who made it and last changed it in.
STAMPS = ("created_by", "updated_by")


@dataclass(frozen=True)
class Kept:
    """How a table's rows are kept in the part, and written back."""

    #: Part of the setup and catalogue, held whole in an initiative's part.
    shared: bool = False
    #: Its natural keys, in order: a row the organization holds already by
    #: one is that row. A key holding a null, or a flag that is off, matches
    #: nothing, as the table's unique keys have it, unless ``nulls_match``.
    keys: tuple[tuple[str, ...], ...] = ()
    nulls_match: bool = False
    #: Its columns naming the row it belongs to: it goes with that row.
    owners: tuple[str, ...] = ()
    #: Its columns holding Initiative's ids, besides who made and changed it,
    #: and what each names.
    initiative_ids: Mapping[str, str] = field(default_factory=dict)
    #: The prefix of its code, given anew when the organization holds it.
    code: str | None = None


#: Every table the part holds, and how, in the order they are written: each
#: after every table it names, and properties before the layouts naming them.
KEPT: dict[str, Kept] = {
    "settings": Kept(shared=True, keys=((),)),
    "units": Kept(shared=True, keys=(("standard",), ("name",))),
    "item_types": Kept(shared=True, keys=(("kind", "is_default"), ("kind", "name"))),
    "categories": Kept(shared=True, keys=(("kind", "name"),)),
    "locations": Kept(
        shared=True, keys=(("main",), ("name",)), initiative_ids={"contact_id": CONTACT}
    ),
    "adjustment_reasons": Kept(shared=True, keys=(("key",), ("name",))),
    "hold_reasons": Kept(shared=True, keys=(("key",), ("name",))),
    "property_definitions": Kept(shared=True, keys=(("kind", "key"), ("kind", "name"))),
    "layouts": Kept(
        shared=True, keys=(("kind", "view", "type_id"),), nulls_match=True, owners=("type_id",)
    ),
    "kits": Kept(shared=True, keys=(("name",),)),
    "stores": Kept(shared=True, keys=(("channel",),)),
    "store_locations": Kept(shared=True, keys=(("store_id", "external_id"),), owners=("store_id",)),
    "store_products": Kept(shared=True, keys=(("store_id", "product_id"),), owners=("store_id",)),
    "store_fields": Kept(
        shared=True, keys=(("store_id", "owner", "handle"),), owners=("store_id",)
    ),
    "store_field_values": Kept(shared=True, keys=(("field_id", "owner_id"),), owners=("field_id",)),
    "items": Kept(shared=True),
    "materials": Kept(shared=True, initiative_ids={"supplier_contact_id": CONTACT}),
    "bases": Kept(shared=True),
    "products": Kept(shared=True),
    "variations": Kept(shared=True, initiative_ids={"supplier_contact_id": CONTACT}),
    "listings": Kept(
        shared=True, keys=(("store_id", "product_id", "variant_id"),), owners=("store_id",)
    ),
    "reservations": Kept(
        shared=True, keys=(("store_id", "external_id", "item_id"),), owners=("store_id",)
    ),
    "recipes": Kept(
        shared=True, keys=(("variation_id",), ("base_id",), ("product_id",), ("kit_id",))
    ),
    "recipe_lines": Kept(shared=True, owners=("recipe_id",)),
    "images": Kept(shared=True),
    "bins": Kept(shared=True),
    "purchases": Kept(
        code="P", initiative_ids={"supplier_contact_id": CONTACT, "initiative_id": INITIATIVE}
    ),
    "purchase_lines": Kept(owners=("purchase_id",)),
    "emails": Kept(keys=(("digest",),), owners=("purchase_id",)),
    "lots": Kept(),
    "production_runs": Kept(
        code="R", initiative_ids={"assignee_ref": MEMBER, "initiative_id": INITIATIVE}
    ),
    "production_run_lines": Kept(owners=("run_id",)),
    "orders": Kept(
        keys=(("store_id", "external_id"),),
        code="O",
        initiative_ids={"customer_contact_id": CONTACT, "initiative_id": INITIATIVE},
    ),
    "order_lines": Kept(owners=("order_id",)),
    "order_line_deliveries": Kept(owners=("order_line_id",)),
    "order_line_routes": Kept(owners=("order_line_id",)),
    "shipments": Kept(
        keys=(("order_id", "external_id"),),
        owners=("order_id",),
        initiative_ids={"carrier_contact_id": CONTACT},
    ),
    "shipment_lines": Kept(owners=("shipment_id", "order_line_id")),
    "return_lines": Kept(owners=("shipment_line_id",)),
    "transfers": Kept(),
    "stocktakes": Kept(),
    "stocktake_rows": Kept(owners=("stocktake_id",)),
    "uses": Kept(initiative_ids={"member_ref": MEMBER, "initiative_id": INITIATIVE}),
    "use_kits": Kept(owners=("use_id",)),
    "use_lines": Kept(owners=("use_id", "use_kit_id")),
    "holds": Kept(owners=("run_id", "order_id")),
    "task_links": Kept(owners=("run_id", "purchase_id"), initiative_ids={"task_id": TASK}),
    "selling_events": Kept(
        initiative_ids={"event_id": CALENDAR_EVENT, "initiative_id": INITIATIVE}
    ),
    "document_links": Kept(
        owners=("lot_id", "product_id", "material_id", "base_id", "run_id"),
        initiative_ids={"file_id": FILE},
    ),
    "property_values": Kept(owners=("material_id", "product_id", "lot_id", "base_id", "run_id")),
    "adjustments": Kept(
        owners=(
            "purchase_line_id",
            "stocktake_row_id",
            "production_run_id",
            "production_run_line_id",
            "shipment_line_id",
            "return_line_id",
            "hold_id",
            "transfer_id",
            "use_line_id",
        )
    ),
}

#: The organization's tables the part leaves out: what Hoard works out again
#: from what the part holds, and what it keeps only while it works.
LEFT_OUT = frozenset(
    {
        "stock_levels",
        "search_entries",
        "jobs",
        "backup_parts",
        "event_outbox",
        "stock_pushes",
        "store_nudges",
        "handoff_redemptions",
        "sign_ins",
        "initiative_subscriptions",
    }
)

#: The tables the part holds, in :data:`KEPT`'s order.
TABLES: list[Table] = [metadata.tables[name] for name in KEPT]
_ORDER = {table.name: index for index, table in enumerate(TABLES)}

#: The longest line a part holds: an email of 25 MB, as base64, and its row.
_LINE_MAX = 40 * 1024 * 1024
#: How many lines are read, or rows read or inserted, at once, while they hold
#: less than :data:`_BATCH_BYTES`.
_BATCH = 500
_BATCH_BYTES = 32 * 1024 * 1024
#: How much is gathered before it is written to the part.
_WRITE_BYTES = 1024 * 1024
#: How a layout names one of the organization's properties.
_PROPERTY = "property:"


def references(table: Table) -> dict[str, str]:
    """Each of ``table``'s columns naming another of the organization's rows,
    and that row's table."""
    return {
        key.parent.name: key.column.table.name
        for key in table.foreign_keys
        if key.parent.name != "organization_id" and key.column.name == "id"
    }


def _columns(table: Table) -> list[Column[Any]]:
    return [column for column in table.columns if column.name != "organization_id"]


def _among(column: Column[Any], ids: Iterable[int]) -> Any:
    """``column`` is one of ``ids``."""
    return column == sa.any_(sa.bindparam(None, list(ids), type_=sa.ARRAY(sa.BigInteger)))


# The scope.


async def holds(db: OrganizationSession, initiative_id: int | None) -> bool:
    """Whether the organization holds anything in a scope: any row for the
    community's, and anything made from the initiative for one's."""
    checks = [
        sa.exists(
            sa.select(sa.literal(1))
            .select_from(table)
            .where(*([] if initiative_id is None else [table.c.initiative_id == initiative_id]))
        )
        for table in TABLES
        if initiative_id is None or ("initiative_id" in table.c and not KEPT[table.name].shared)
    ]
    return bool(await db.scalar(sa.select(sa.or_(*checks))))


async def _scope(db: OrganizationSession, initiative_id: int) -> dict[str, set[int]]:
    """The rows of each table not shared that an initiative's part holds:
    those made from it, those belonging to a row held, and the free rows,
    naming no initiative and belonging to no row, that a row held names."""
    records = [table for table in TABLES if not KEPT[table.name].shared]
    held: dict[str, set[int]] = {table.name: set() for table in records}
    for table in records:
        if "initiative_id" in table.c:
            made = await db.scalars(
                sa.select(table.c.id).where(table.c.initiative_id == initiative_id)
            )
            held[table.name] |= set(made)
    named_by: dict[str, list[tuple[Table, str]]] = defaultdict(list)
    for table in records:
        for column, target in references(table).items():
            if target in held and column not in KEPT[table.name].owners:
                named_by[target].append((table, column))
    grown = True
    while grown:
        grown = False
        for table in records:
            kept, refs = KEPT[table.name], references(table)
            joining = [
                table.c[owner].is_not(None)
                if KEPT[refs[owner]].shared
                else _among(table.c[owner], held[refs[owner]])
                for owner in kept.owners
                if KEPT[refs[owner]].shared or held[refs[owner]]
            ]
            named: set[int] = set()
            if "initiative_id" not in table.c:
                for source, column in named_by[table.name]:
                    if held[source.name]:
                        named |= set(
                            await db.scalars(
                                sa.select(source.c[column]).where(
                                    _among(source.c.id, held[source.name]),
                                    source.c[column].is_not(None),
                                )
                            )
                        )
            if named:
                free = [table.c[owner].is_(None) for owner in kept.owners]
                joining.append(sa.and_(*free, _among(table.c.id, named)))
            if not joining:
                continue
            found = set(
                await db.scalars(
                    sa.select(table.c.id).where(
                        sa.or_(*joining), sa.not_(_among(table.c.id, held[table.name]))
                    )
                )
            )
            if found:
                held[table.name] |= found
                grown = True
    return held


# Writing the part.


def _encoded(value: Any) -> Any:
    """A column's value as the part holds it."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes | memoryview):
        return base64.b64encode(bytes(value)).decode()
    return value


def _line(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


async def dump(db: OrganizationSession, initiative_id: int | None, into: BinaryIO) -> None:
    """Write the organization's part for a scope to ``into``."""
    held = None if initiative_id is None else await _scope(db, initiative_id)
    with gzip.GzipFile(fileobj=into, mode="wb") as zipped:
        gathered = bytearray()
        for table in TABLES:
            columns = _columns(table)
            gathered += _line({"table": table.name, "columns": [c.name for c in columns]})
            query = sa.select(*columns).order_by(table.c.id)
            if held is not None and table.name in held:
                if not held[table.name]:
                    continue
                query = query.where(_among(table.c.id, held[table.name]))
            async for batch in _batches(db, query, table):
                for row in batch:
                    gathered += _line([_encoded(value) for value in row])
                    if len(gathered) >= _WRITE_BYTES:
                        await asyncio.to_thread(zipped.write, bytes(gathered))
                        gathered.clear()
        await asyncio.to_thread(zipped.write, bytes(gathered))


async def _batches(
    db: OrganizationSession, query: Select[*tuple[Any, ...]], table: Table
) -> AsyncIterator[Any]:
    """``query``'s rows, a batch at a time: a table holding bytes, such as an
    email or a picture, a row at a time, each read on its own."""
    if not any(isinstance(column.type, sa.LargeBinary) for column in table.c):
        async for batch in (await db.stream(query)).partitions(_BATCH):
            yield batch
        return
    after = 0
    while row := (await db.execute(query.where(table.c.id > after).limit(1))).first():
        yield [row]
        after = row.id


# Writing it back.


def _decoder(column: Column[Any]) -> Callable[[Any], Any]:
    """How a value the part holds is read back as ``column``'s."""
    kind = column.type
    if isinstance(kind, sa.Enum) and kind.enum_class is not None:
        return kind.enum_class
    if isinstance(kind, sa.Numeric):
        return lambda value: Decimal(str(value))
    if isinstance(kind, sa.DateTime):
        return datetime.fromisoformat
    if isinstance(kind, sa.Date):
        return date.fromisoformat
    if isinstance(kind, sa.LargeBinary):
        return lambda value: base64.b64decode(value, validate=True)
    return lambda value: value


def _lines(zipped: gzip.GzipFile) -> list[bytes]:
    """The part's next lines, up to a batch of them."""
    lines: list[bytes] = []
    size = 0
    try:
        while (
            len(lines) < _BATCH and size < _BATCH_BYTES and (line := zipped.readline(_LINE_MAX + 1))
        ):
            if len(line) > _LINE_MAX or not line.endswith(b"\n"):
                raise PartInvalid("a line is too long, or cut short")
            lines.append(line)
            size += len(line)
    except (OSError, EOFError, zlib.error):
        raise PartInvalid("the part is not gzipped whole") from None
    return lines


def _read(line: bytes) -> Any:
    try:
        return json.loads(line)
    except ValueError:
        raise PartInvalid("a line is not JSON") from None


def _header(read: Any, after: Table | None) -> tuple[Table, list[str]]:
    """The table a header line names, after the one before it, and its columns."""
    if not isinstance(read, dict) or set(read) != {"table", "columns"}:
        raise PartInvalid("a line is neither a row nor a table")
    name, columns = read["table"], read["columns"]
    if name not in _ORDER or (after is not None and _ORDER[name] <= _ORDER[after.name]):
        raise PartInvalid("a table Hoard does not keep, or out of order")
    table = TABLES[_ORDER[name]]
    if (
        not isinstance(columns, list)
        or "id" not in columns
        or len(set(columns)) != len(columns)
        or not set(columns) <= {column.name for column in _columns(table)}
    ):
        raise PartInvalid("a table's columns are not its own")
    return table, columns


#: A part of a layout naming a property that did not come back.
_GONE = object()


def _layout(value: Any, properties: Mapping[int, int]) -> Any:
    """A layout's definition, or a part of it, naming each property by its new
    id. What names a property that did not come back is left out: the part of
    a page or the column, and a table's way of drawing it."""
    if isinstance(value, str) and value.startswith(_PROPERTY):
        old = value.removeprefix(_PROPERTY)
        new = properties.get(int(old)) if old.isascii() and old.isdigit() else None
        return _GONE if new is None else f"{_PROPERTY}{new}"
    if isinstance(value, list):
        return [kept for each in value if (kept := _layout(each, properties)) is not _GONE]
    if isinstance(value, dict):
        rewritten: dict[str, Any] = {}
        for key, each in value.items():
            named, kept = _layout(key, properties), _layout(each, properties)
            if kept is _GONE:
                return _GONE
            if named is not _GONE:
                rewritten[named] = kept
        return rewritten
    return value


def _store(row: dict[str, Any]) -> bool:
    """A store's connection is made again, and the store synced again."""
    for column in ("connected", "last_check_error", "imported_at"):
        if column in row:
            row[column] = False if column == "connected" else None
    return True


def _lot(row: dict[str, Any]) -> bool:
    """A lot holds nothing until its adjustments are written, and is opened
    only from a lot that came back too."""
    if "balance" in row:
        row["balance"] = Decimal(0)
    if "opened_on" in row and row.get("opened_from_id") is None:
        row["opened_on"] = None
    return True


def _location(row: dict[str, Any]) -> bool:
    """A consignee's location without its contact is an ordinary location."""
    if "consignee" in row and row.get("contact_id") is None:
        row["consignee"] = False
    return True


def _listing(row: dict[str, Any]) -> bool:
    """A listing whose item did not come back is matched to nothing."""
    if "matched_by" in row and row.get("item_id") is None:
        row["matched_by"] = None
    return True


def _order(row: dict[str, Any]) -> bool:
    """An order needs its store or its customer."""
    return row.get("store_id") is not None or row.get("customer_contact_id") is not None


#: What a table's row is given as it is written; False skips it.
_FIXES: dict[str, Callable[[dict[str, Any]], bool]] = {
    "stores": _store,
    "lots": _lot,
    "locations": _location,
    "listings": _listing,
    "orders": _order,
}


class _Restore:
    """What a restore has written so far."""

    def __init__(self, db: WriteSession, restoring: Restoring) -> None:
        self.db = db
        self.ids = restoring.ids
        self.scoped = restoring.initiative_id is not None
        #: Each row's new id, by table and its id in the part: written, or the
        #: organization's own it is.
        self.mapped: defaultdict[str, dict[int, int]] = defaultdict(dict)
        #: The rows the organization holds already, or that belong to one it
        #: does, by table: none is written.
        self.kept: defaultdict[str, set[int]] = defaultdict(set)
        self.skipped: Counter[str] = Counter()
        #: Each property's type, by its id in the part.
        self.property_types: dict[int, PropertyType] = {}


class _Writer:
    """One table's rows, written into the organization as they are read."""

    def __init__(self, restore: _Restore, table: Table, columns: list[str]) -> None:
        self.restore = restore
        self.table = table
        self.columns = columns
        self.kept = KEPT[table.name]
        self.refs = {
            column: target for column, target in references(table).items() if column in columns
        }
        self.decoders = {name: _decoder(table.c[name]) for name in columns}
        self.identity = table.c.id.identity is not None
        #: The organization's own rows by each natural key, and its codes.
        self.held: list[dict[tuple[Any, ...], int]] = []
        self.codes: set[str] = set()
        #: The rows waiting to be inserted, by their ids in the part, and the
        #: bytes they hold.
        self.waiting: dict[int, dict[str, Any]] = {}
        self.waiting_bytes = 0
        #: Each row naming a row of its own table not yet read, by their ids
        #: in the part, and the column: named once the table is written.
        self.forward: list[tuple[int, str, int]] = []

    @classmethod
    async def start(cls, restore: _Restore, table: Table, columns: list[str]) -> _Writer:
        writer = cls(restore, table, columns)
        for key in writer.kept.keys:
            found = await restore.db.execute(sa.select(table.c.id, *(table.c[c] for c in key)))
            writer.held.append({tuple(row[1:]): row[0] for row in found})
        if writer.kept.code is not None:
            writer.codes = set(await restore.db.scalars(sa.select(table.c.code)))
        return writer

    async def row(self, values: Any) -> None:
        """Write the row ``values`` holds, or keep it as the organization has
        it, or skip it."""
        restore, table, kept = self.restore, self.table, self.kept
        if not isinstance(values, list) or len(values) != len(self.columns):
            raise PartInvalid("a row does not hold its table's columns")
        try:
            row: dict[str, Any] = {
                name: None if value is None else self.decoders[name](value)
                for name, value in zip(self.columns, values, strict=True)
            }
        except (ValueError, TypeError, InvalidOperation, binascii.Error):
            raise PartInvalid("a value does not read as its column's") from None
        old = row["id"]
        if not isinstance(old, int) or isinstance(old, bool):
            raise PartInvalid("a row's id is not a whole number")
        if isinstance(row.get("type"), PropertyType):
            restore.property_types[old] = row["type"]
        if table.name == "property_values" and not self._property_value(row):
            return
        if table.name == "layouts" and "definition" in row:
            laid_out = _layout(row["definition"], restore.mapped["property_definitions"])
            row["definition"] = {} if laid_out is _GONE else laid_out
        for column, names in kept.initiative_ids.items():
            if row.get(column) is None:
                continue
            row[column] = self._initiative_id(names, row[column])
            needed = not table.c[column].nullable or (names == INITIATIVE and restore.scoped)
            if row[column] is None and needed:
                restore.skipped[table.name] += 1
                return
        for column in STAMPS:
            if row.get(column) is not None:
                row[column] = restore.ids.member(row[column])
        belongs_to_kept = False
        for column, target in self.refs.items():
            named = row.get(column)
            if named is None:
                continue
            if target == table.name and named in self.waiting:
                await self.flush()
            row[column] = restore.mapped[target].get(named)
            if column in kept.owners and named in restore.kept[target]:
                belongs_to_kept = True
            elif row[column] is None and (column in kept.owners or not table.c[column].nullable):
                # A row it needs, or belongs to, was skipped.
                restore.skipped[table.name] += 1
                return
            elif row[column] is None and target == table.name:
                self.forward.append((old, column, named))
        matched = self._match(row)
        if matched is not None or belongs_to_kept:
            if matched is not None:
                restore.mapped[table.name][old] = matched
            restore.kept[table.name].add(old)
            return
        fix = _FIXES.get(table.name)
        if fix is not None and not fix(row):
            restore.skipped[table.name] += 1
            return
        if kept.code is not None and isinstance(row.get("code"), str):
            row["code"] = self._code(row["code"])
        row["organization_id"] = restore.db.organization_id
        if self.identity:
            del row["id"]
        else:
            restore.mapped[table.name][old] = row["id"]
        self.waiting[old] = row
        self.waiting_bytes += sum(len(value) for value in row.values() if isinstance(value, bytes))
        if len(self.waiting) >= _BATCH or self.waiting_bytes >= _BATCH_BYTES:
            await self.flush()

    def _initiative_id(self, names: str, value: Any) -> Any:
        ids = self.restore.ids
        if names == INITIATIVE:
            return ids.initiative(value)
        if names == MEMBER:
            return ids.member(value)
        return ids.item(names, value)

    def _property_value(self, row: dict[str, Any]) -> bool:
        """Name the member or file a property's value holds by the restore's
        ids; False when it holds nothing then."""
        kind = self.restore.property_types.get(row.get("definition_id") or 0)
        value, ids = row.get("value"), self.restore.ids
        if kind is PropertyType.FILE:
            row["value"] = ids.item(FILE, value) if isinstance(value, int) else None
        elif kind is PropertyType.USER_REFERENCE:
            row["value"] = ids.member(value) if isinstance(value, str) else None
        elif kind is PropertyType.SIGNATURE and isinstance(value, dict):
            signer = value.get("user")
            ref = signer.get("id") if isinstance(signer, dict) else None
            member = ids.member(ref) if isinstance(ref, str) else None
            row["value"] = {**value, "user": None if member is None else {"id": member}}
        return row.get("value") is not None

    def _match(self, row: dict[str, Any]) -> int | None:
        """The organization's own row that ``row`` is, by a natural key."""
        for key, held in zip(self.kept.keys, self.held, strict=True):
            values = tuple(row.get(column) for column in key)
            if any(value is False for value in values) or (
                not self.kept.nulls_match and any(value is None for value in values)
            ):
                continue
            if values in held:
                return held[values]
        return None

    def _code(self, code: str) -> str:
        """``code``, or the next of its kind when the organization holds it."""
        prefix = f"{self.kept.code}-"
        if code in self.codes:
            numbers = [
                int(number)
                for held in self.codes
                if (number := held.removeprefix(prefix)) != held
                and number.isascii()
                and number.isdigit()
            ]
            code = f"{prefix}{max(numbers, default=0) + 1:04d}"
        self.codes.add(code)
        return code

    async def flush(self) -> None:
        """Insert the rows waiting, and note each one's new id."""
        if not self.waiting:
            return
        waiting, self.waiting, self.waiting_bytes = self.waiting, {}, 0
        insert = sa.insert(self.table)
        if not self.identity:
            await self.restore.db.execute(insert, list(waiting.values()))
            return
        written = await self.restore.db.execute(
            insert.returning(self.table.c.id, sort_by_parameter_order=True),
            list(waiting.values()),
        )
        mapped = self.restore.mapped[self.table.name]
        for old, new in zip(waiting, written.scalars(), strict=True):
            mapped[old] = new

    async def finish(self) -> None:
        """Insert the rows waiting, then name in each row written the later
        rows of its own table it names."""
        await self.flush()
        mapped, kept = self.restore.mapped[self.table.name], self.restore.kept[self.table.name]
        named: defaultdict[str, list[dict[str, int]]] = defaultdict(list)
        for old, column, target in self.forward:
            if old in mapped and old not in kept and target in mapped:
                named[column].append({"forward_row": mapped[old], "forward_to": mapped[target]})
        for column, pairs in named.items():
            await self.restore.db.execute(
                sa.update(self.table)
                .where(self.table.c.id == sa.bindparam("forward_row"))
                .values({column: sa.bindparam("forward_to")}),
                pairs,
            )


async def restore(db: WriteSession, source: BinaryIO, restoring: Restoring) -> Mapping[str, int]:
    """Write the part ``source`` holds into the organization, and answer how
    many rows of each table were skipped."""
    restored = _Restore(db, restoring)
    writer: _Writer | None = None
    with gzip.GzipFile(fileobj=source, mode="rb") as zipped:
        while lines := await asyncio.to_thread(_lines, zipped):
            for line in lines:
                read = _read(line)
                if isinstance(read, list) and writer is not None:
                    await writer.row(read)
                    continue
                if writer is not None:
                    await writer.finish()
                table, columns = _header(read, None if writer is None else writer.table)
                writer = await _Writer.start(restored, table, columns)
    if writer is not None:
        await writer.finish()
    return dict(restored.skipped)


#: Hoard's own part of a community's backup.
PART = PartFormat(
    name=FORMAT, schema_version=SCHEMA_VERSION, holds=holds, dump=dump, restore=restore
)
