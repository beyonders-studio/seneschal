"""Uses: what was used up at a location on a day, by kit and count and
extras, and what that drew from stock (``hoard.kits``).

Recording a use draws at once: each kit's lines times its count, and each
extra, from the lot named for its item or from lots Hoard assumes. A
preview (``POST /uses/preview``) answers what a use would draw without
recording it, each line with the lots it may be named from instead, so a page
shows it before it is recorded. Each drawn lot says whether it expires soon,
or had expired, on the use's day (``hoard.expiry``).

Changing a use draws it again from the start; deleting it puts back what it
drew. To a member who sees costs, a use says what it drew cost, at each
item's average on its day.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import col, select

from hoard import expiry, kits, recipes
from hoard.api import items
from hoard.api.adjustments import AdjustmentItem, describe_items, known, location_or_main
from hoard.api.deps import HoardError, SeesCostsDep
from hoard.api.runs import Member
from hoard.api.settings import found, require_references
from hoard.api.shapes import Page, PageDep
from hoard.expiry import Expiry
from hoard.holds import held_lots
from hoard.kits import Counted, Draw, KitError, KitRefused
from hoard.records import (
    PLACES,
    Adjustment,
    CategoryKind,
    Kit,
    Location,
    Lot,
    Use,
    UseKit,
    UseLine,
)
from hoard.units import UnitError, tracking_units
from seneschal_core.api import OrganizationSessionDep, SessionDep, WriteSessionDep, refuse
from seneschal_core.db import OrganizationSession

router = APIRouter(prefix="/uses", tags=["uses"])

#: The most kits, extras or named lots one use holds.
MAX_LINES = 200

_READ: dict[int | str, dict[str, Any]] = {
    401: {"description": "NOT_AUTHENTICATED"},
    404: {"description": "NOT_FOUND"},
}
_PLAN: dict[int | str, dict[str, Any]] = {
    **_READ,
    409: {"description": "LOT_ON_HOLD, LOT_REQUIRED"},
    422: {
        "description": "USE_EMPTY, USE_KIT_REPEATED, USE_LOT_MISMATCH, RECIPE_LINE_KIND, "
        "UNIT_NOT_CONVERTIBLE, UNIT_UNKNOWN, AMOUNT_TOO_SMALL, REQUEST_INVALID"
    },
}
_CHANGE: dict[int | str, dict[str, Any]] = {
    **_PLAN,
    403: {"description": "READ_ONLY"},
    409: {"description": "LOT_ON_HOLD, LOT_REQUIRED, KITS_OFF"},
}

#: How many of a kit one use takes, at most.
Count = Annotated[int, Field(ge=1, le=100_000)]


class UseKitWrite(BaseModel):
    kit_id: int
    count: Count


class UseExtraWrite(BaseModel):
    """More of an item than usual, or a one-off."""

    item_id: int
    quantity: items.Positive
    #: Its item's tracking unit when not given.
    unit_id: int | None = None


class UseLotWrite(BaseModel):
    """The lot all of an item a use draws comes from."""

    item_id: int
    lot_id: int


class UseDraws(BaseModel):
    """What a use draws."""

    kits: list[UseKitWrite] = Field(default_factory=list, max_length=MAX_LINES)
    extras: list[UseExtraWrite] = Field(default_factory=list, max_length=MAX_LINES)
    #: Lots named for items, which every other is assumed for.
    lots: list[UseLotWrite] = Field(default_factory=list, max_length=MAX_LINES)


class UsePlan(UseDraws):
    #: Today when not given.
    dated_on: date | None = None
    #: The main location when not given.
    location_id: int | None = None


class UseNotes(BaseModel):
    #: Who did them.
    member_ref: Member | None = None
    notes: str | None = None


class UseWrite(UsePlan, UseNotes):
    """A use to record."""


class UseReplace(UseDraws, UseNotes):
    """A whole use: a change replaces every field, and draws it again."""

    dated_on: date
    location_id: int


class UseLot(BaseModel):
    id: int
    number: str
    expires_on: date | None
    opened_on: date | None
    #: What it holds now.
    balance: Decimal
    #: Whether it expires soon, or had expired, on the use's day.
    expiry: Expiry | None


class UseLineRead(BaseModel):
    item: AdjustmentItem
    #: The kit it was drawn for; none for an extra.
    kit_id: int | None
    #: In its item's tracking unit.
    quantity: Decimal
    tracking_unit_id: int | None
    #: The lot it draws on; none for a draw past what the lots hold.
    lot: UseLot | None
    #: Whether Hoard assumed the lot, rather than it being named.
    assumed: bool


class UsePreviewLine(UseLineRead):
    #: The item's lots at the location it may be named from instead: holding
    #: stock and not on hold.
    lots: list[UseLot]


class UseKitRead(BaseModel):
    kit_id: int
    name: str
    count: int


class UsePreview(BaseModel):
    dated_on: date
    location_id: int
    lines: list[UsePreviewLine]


class UseSummary(BaseModel):
    id: int
    dated_on: date
    location_id: int
    member_ref: str | None
    notes: str | None
    kits: list[UseKitRead]
    #: How many lines it drew.
    drawn: int


class UseRead(UseSummary):
    initiative_id: int | None
    lines: list[UseLineRead]
    #: What it drew cost, at each item's average on its day; null without ``costs``.
    cost: Decimal | None


def _refused(refused: KitRefused) -> Exception:
    invalid = {
        KitError.USE_EMPTY,
        KitError.USE_KIT_REPEATED,
        KitError.USE_LOT_MISMATCH,
        recipes.RecipeError.RECIPE_LINE_KIND,
        *UnitError,
    }
    code = status.HTTP_422_UNPROCESSABLE_CONTENT if refused.code in invalid else 409
    return refuse(code, refused.code)


async def _check(db: OrganizationSession, body: UseDraws) -> None:
    """Refuse a kit or a unit the organization does not have."""
    for each in body.kits:
        await known(db, Kit, each.kit_id)
    await require_references(
        db, kind=CategoryKind.MATERIAL, units=[extra.unit_id for extra in body.extras]
    )


def _named(body: UseDraws) -> dict[int, int]:
    return {named.item_id: named.lot_id for named in body.lots}


async def _planned(
    db: OrganizationSession, body: UsePlan, location_id: int, dated_on: date
) -> list[Draw]:
    await _check(db, body)
    try:
        return await kits.plan(
            db,
            location_id,
            dated_on,
            _counted(body),
            _extras(body),
            _named(body),
        )
    except KitRefused as refused:
        raise _refused(refused) from None


def _counted(body: UseDraws) -> list[Counted]:
    return [Counted(each.kit_id, each.count) for each in body.kits]


def _extras(body: UseDraws) -> list[recipes.Line]:
    return [recipes.Line(extra.item_id, extra.quantity, extra.unit_id) for extra in body.extras]


class _Lots:
    """The lots lines name, and their items' warning days, read once."""

    def __init__(self, lots: dict[int, Lot], days: dict[int, int], dated_on: date) -> None:
        self.lots, self.days, self.dated_on = lots, days, dated_on

    def of(self, lot_id: int | None) -> UseLot | None:
        lot = None if lot_id is None else self.lots.get(lot_id)
        if lot is None:
            return None
        return UseLot(
            id=lot.id,
            number=lot.number,
            expires_on=lot.expires_on,
            opened_on=lot.opened_on,
            balance=lot.balance,
            expiry=expiry.expiry(lot.expires_on, self.days.get(lot.item_id, 0), self.dated_on),
        )


async def _lots(
    db: OrganizationSession, lot_ids: set[int], item_ids: set[int], dated_on: date
) -> _Lots:
    found_lots = await db.exec(select(Lot).where(col(Lot.id).in_(lot_ids)))
    return _Lots(
        {lot.id: lot for lot in found_lots.all()},
        await expiry.warn_days(db, item_ids),
        dated_on,
    )


@router.post("/preview", responses=_PLAN)
async def preview_use(body: UsePlan, db: OrganizationSessionDep) -> UsePreview:
    """What recording a use would draw, without recording it."""
    location_id = (
        (await known(db, Location, body.location_id)).id
        if body.location_id is not None
        else await _main(db)
    )
    dated_on = body.dated_on or date.today()
    draws = await _planned(db, body, location_id, dated_on)
    item_ids = {draw.item_id for draw in draws}
    choices: dict[int, list[Lot]] = defaultdict(list)
    held = await db.exec(
        select(Lot)
        .where(
            col(Lot.item_id).in_(item_ids),
            Lot.location_id == location_id,
            Lot.balance > 0,
            col(Lot.id).not_in(held_lots()),
        )
        .order_by(col(Lot.expires_on).nulls_last(), col(Lot.dated_on), col(Lot.id))
    )
    for lot in held.all():
        choices[lot.item_id].append(lot)
    lot_ids = {draw.lot_id for draw in draws if draw.lot_id is not None}
    lot_ids |= {lot.id for lots in choices.values() for lot in lots}
    lots = await _lots(db, lot_ids, item_ids, dated_on)
    described = await describe_items(db, item_ids)
    tracked = await tracking_units(db, item_ids)
    kit_ids = [each.kit_id for each in body.kits]
    return UsePreview(
        dated_on=dated_on,
        location_id=location_id,
        lines=[
            UsePreviewLine(
                item=described[draw.item_id],
                kit_id=None if draw.kit is None else kit_ids[draw.kit],
                quantity=draw.quantity,
                tracking_unit_id=tracked.get(draw.item_id),
                lot=lots.of(draw.lot_id),
                assumed=draw.assumed,
                lots=[one for lot in choices[draw.item_id] if (one := lots.of(lot.id)) is not None],
            )
            for draw in draws
        ],
    )


async def _main(db: OrganizationSession) -> int:
    """The main location's id, which a preview reads without making it: 404
    before the organization has one."""
    main = (await db.exec(select(Location.id).where(col(Location.main)))).first()
    if main is None:
        raise refuse(status.HTTP_404_NOT_FOUND, HoardError.NOT_FOUND)
    return main


async def _summaries(db: OrganizationSession, found_uses: Sequence[Use]) -> list[UseSummary]:
    ids = [use.id for use in found_uses]
    counted: dict[int, list[UseKitRead]] = defaultdict(list)
    rows = await db.exec(
        select(UseKit.use_id, UseKit.kit_id, Kit.name, UseKit.count)
        .join(Kit, col(Kit.id) == col(UseKit.kit_id))
        .where(col(UseKit.use_id).in_(ids))
        .order_by(col(UseKit.id))
    )
    for use_id, kit_id, name, count in rows.all():
        counted[use_id].append(UseKitRead(kit_id=kit_id, name=name, count=count))
    drawn = dict(
        (
            await db.exec(
                select(UseLine.use_id, func.count())
                .where(col(UseLine.use_id).in_(ids))
                .group_by(col(UseLine.use_id))
            )
        ).all()
    )
    return [
        UseSummary(
            id=use.id,
            dated_on=use.dated_on,
            location_id=use.location_id,
            member_ref=use.member_ref,
            notes=use.notes,
            kits=counted[use.id],
            drawn=drawn.get(use.id, 0),
        )
        for use in found_uses
    ]


async def _read(db: OrganizationSession, use: Use, sees_costs: bool) -> UseRead:
    (summary,) = await _summaries(db, [use])
    found_lines = await db.exec(
        select(UseLine, col(UseKit.kit_id), col(Adjustment.unit_cost))
        .outerjoin(UseKit, col(UseKit.id) == col(UseLine.use_kit_id))
        .join(Adjustment, col(Adjustment.use_line_id) == col(UseLine.id))
        .where(UseLine.use_id == use.id)
        .order_by(col(UseLine.id))
    )
    rows = list(found_lines.all())
    item_ids = {line.item_id for line, _, _ in rows}
    lots = await _lots(
        db, {line.lot_id for line, _, _ in rows if line.lot_id is not None}, item_ids, use.dated_on
    )
    described = await describe_items(db, item_ids)
    tracked = await tracking_units(db, item_ids)
    cost = sum((line.quantity * unit_cost for line, _, unit_cost in rows), Decimal(0))
    return UseRead(
        **summary.model_dump(),
        initiative_id=use.initiative_id,
        lines=[
            UseLineRead(
                item=described[line.item_id],
                kit_id=kit_id,
                quantity=line.quantity,
                tracking_unit_id=tracked.get(line.item_id),
                lot=lots.of(line.lot_id),
                assumed=line.assumed,
            )
            for line, kit_id, _ in rows
        ],
        cost=cost.quantize(PLACES) if sees_costs else None,
    )


@router.get("", responses={401: {"description": "NOT_AUTHENTICATED"}})
async def list_uses(
    db: OrganizationSessionDep,
    page: PageDep,
    start: Annotated[date | None, Query()] = None,
    end: Annotated[date | None, Query()] = None,
    kit_id: Annotated[int | None, Query()] = None,
    location_id: Annotated[int | None, Query()] = None,
) -> Page[UseSummary]:
    """Uses, the latest first: from ``start`` to ``end``, of one kit, or at
    one location, when asked."""
    conditions: list[Any] = []
    if start is not None:
        conditions.append(Use.dated_on >= start)
    if end is not None:
        conditions.append(Use.dated_on <= end)
    if location_id is not None:
        conditions.append(Use.location_id == location_id)
    if kit_id is not None:
        conditions.append(col(Use.id).in_(select(UseKit.use_id).where(UseKit.kit_id == kit_id)))
    found_uses = await db.exec(
        select(Use)
        .where(*conditions)
        .order_by(col(Use.dated_on).desc(), col(Use.id).desc())
        .offset(page.offset)
        .limit(page.limit)
    )
    counted = select(func.count()).select_from(Use).where(*conditions)
    return Page(
        items=await _summaries(db, list(found_uses.all())),
        total=(await db.exec(counted)).one(),
    )


@router.get("/{use_id}", responses=_READ)
async def read_use(use_id: int, db: OrganizationSessionDep, sees_costs: SeesCostsDep) -> UseRead:
    """A use, the kits it used, and what it drew, from which lots."""
    return await _read(db, await found(db, Use, use_id), sees_costs)


@router.post("", status_code=status.HTTP_201_CREATED, responses=_CHANGE)
async def record_use(
    body: UseWrite, db: WriteSessionDep, session: SessionDep, sees_costs: SeesCostsDep
) -> UseRead:
    """Record what was used up, in the page's initiative, drawing it
    from stock at once."""
    location_id = await location_or_main(db, body.location_id)
    use = Use(
        organization_id=db.organization_id,
        dated_on=body.dated_on or date.today(),
        location_id=location_id,
        member_ref=body.member_ref,
        initiative_id=session.initiative_id,
        notes=body.notes or None,
    )
    await _check(db, body)
    try:
        await kits.record(db, use, _counted(body), _extras(body), _named(body))
    except KitRefused as refused:
        raise _refused(refused) from None
    await db.commit()
    return await _read(db, use, sees_costs)


@router.put("/{use_id}", responses=_CHANGE)
async def update_use(
    use_id: int, body: UseReplace, db: WriteSessionDep, sees_costs: SeesCostsDep
) -> UseRead:
    """Change a use: what it drew goes back, and it draws again as changed."""
    use = await found(db, Use, use_id)
    await _check(db, body)
    use.dated_on = body.dated_on
    use.location_id = await location_or_main(db, body.location_id)
    use.member_ref = body.member_ref
    use.notes = body.notes or None
    try:
        await kits.rewrite(db, use, _counted(body), _extras(body), _named(body))
    except KitRefused as refused:
        raise _refused(refused) from None
    await db.commit()
    return await _read(db, use, sees_costs)


@router.delete(
    "/{use_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_READ, 403: {"description": "READ_ONLY"}, 409: {"description": "KITS_OFF"}},
)
async def delete_use(use_id: int, db: WriteSessionDep) -> None:
    """Delete a use, putting back what it drew."""
    await kits.remove(db, await found(db, Use, use_id))
    await db.commit()
