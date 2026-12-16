"""Kits: what is used up together doing one piece of work, and what one uses
(``hoard.kits``).

A kit is read with its recipe's lines as a recipe's are
(``hoard.api.recipes``): each with its amount as written, its quantity in its
item's tracking unit, what is on hand of it, and, to a member who sees costs,
what it costs, and the kit what one of it costs: marked incomplete while a
line's item never had a cost. A kit a use has recorded is archived rather
than deleted.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import col, select

from hoard import kits, recipes
from hoard.api.deps import SeesCostsDep
from hoard.api.recipes import RecipeCost, RecipeLineRead, RecipeLineWrite, read_recipes
from hoard.api.settings import found, require_references
from hoard.kits import KitError, KitRefused
from hoard.records import CategoryKind, ItemStatus, Kit, Recipe
from seneschal_core.api import ItemList, OrganizationSessionDep, WriteSessionDep, refuse
from seneschal_core.db import OrganizationSession

router = APIRouter(prefix="/kits", tags=["kits"])

#: The most lines a kit uses.
MAX_LINES = 200

_READ: dict[int | str, dict[str, Any]] = {
    401: {"description": "NOT_AUTHENTICATED"},
    404: {"description": "NOT_FOUND"},
}
_CHANGE: dict[int | str, dict[str, Any]] = {
    **_READ,
    403: {"description": "READ_ONLY"},
    409: {"description": "KIT_NAME_TAKEN, KITS_OFF"},
    422: {
        "description": "RECIPE_LINE_KIND, RECIPE_LINE_REPEATED, UNIT_NOT_CONVERTIBLE, "
        "UNIT_UNKNOWN, AMOUNT_TOO_SMALL, REQUEST_INVALID"
    },
}

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class KitRead(BaseModel):
    id: int
    name: str
    notes: str | None
    status: ItemStatus
    #: What one uses: its recipe's lines.
    lines: list[RecipeLineRead]
    #: What one costs in what it uses; null without ``costs``.
    cost: RecipeCost | None


class KitWrite(BaseModel):
    """A whole kit: an update replaces every field and line."""

    name: Name
    notes: str | None = None
    status: ItemStatus = ItemStatus.ACTIVE
    #: What one uses, in order, each by its amount for one.
    lines: list[RecipeLineWrite] = Field(default_factory=list, max_length=MAX_LINES)


def _refused(refused: KitRefused) -> Exception:
    conflicts = {KitError.KIT_NAME_TAKEN, KitError.KIT_USED}
    code = status.HTTP_409_CONFLICT if refused.code in conflicts else 422
    return refuse(code, refused.code)


async def describe(
    db: OrganizationSession, found_kits: Sequence[Kit], sees_costs: bool
) -> list[KitRead]:
    """``found_kits`` as they are read, each with its recipe's lines."""
    held = await kits.recipes_of(db, [kit.id for kit in found_kits])
    read = {
        recipe.output_id: recipe
        for recipe in await read_recipes(db, list(held.values()), sees_costs)
    }
    return [
        KitRead(
            id=kit.id,
            name=kit.name,
            notes=read[kit.id].notes if kit.id in read else None,
            status=kit.status,
            lines=read[kit.id].lines if kit.id in read else [],
            cost=read[kit.id].cost if kit.id in read else None,
        )
        for kit in found_kits
    ]


@router.get("", responses={401: {"description": "NOT_AUTHENTICATED"}})
async def list_kits(
    db: OrganizationSessionDep,
    sees_costs: SeesCostsDep,
    include_archived: Annotated[bool, Query()] = False,
) -> ItemList[KitRead]:
    """Every kit, by name, each with what one uses; archived ones only
    when asked."""
    query = select(Kit).order_by(col(Kit.name), col(Kit.id))
    if not include_archived:
        query = query.where(Kit.status == ItemStatus.ACTIVE)
    return ItemList(items=await describe(db, list((await db.exec(query)).all()), sees_costs))


@router.get("/{kit_id}", responses=_READ)
async def read_kit(kit_id: int, db: OrganizationSessionDep, sees_costs: SeesCostsDep) -> KitRead:
    """A kit and what one uses."""
    return (await describe(db, [await found(db, Kit, kit_id)], sees_costs))[0]


async def _save(db: WriteSessionDep, kit: Kit, body: KitWrite) -> None:
    await require_references(
        db, kind=CategoryKind.MATERIAL, units=[line.unit_id for line in body.lines]
    )
    kit.name = body.name
    kit.status = body.status
    recipe = (await kits.recipes_of(db, [kit.id])).get(kit.id) if kit.id else None
    recipe = recipe or Recipe(organization_id=db.organization_id)
    recipe.notes = body.notes or None
    lines = [recipes.Line(line.item_id, line.written, line.unit_id) for line in body.lines]
    try:
        await kits.save_kit(db, kit, recipe, lines)
    except KitRefused as refused:
        raise _refused(refused) from None
    await db.commit()


@router.post("", status_code=status.HTTP_201_CREATED, responses=_CHANGE)
async def create_kit(body: KitWrite, db: WriteSessionDep, sees_costs: SeesCostsDep) -> KitRead:
    """Add a kit and what one uses."""
    kit = Kit(organization_id=db.organization_id, name=body.name)
    await _save(db, kit, body)
    db.expunge_all()
    return (await describe(db, [kit], sees_costs))[0]


@router.put("/{kit_id}", responses=_CHANGE)
async def update_kit(
    kit_id: int, body: KitWrite, db: WriteSessionDep, sees_costs: SeesCostsDep
) -> KitRead:
    """Replace a kit and what one uses. Uses already recorded keep what
    they drew."""
    kit = await found(db, Kit, kit_id)
    await _save(db, kit, body)
    db.expunge_all()
    return (await describe(db, [kit], sees_costs))[0]


@router.delete(
    "/{kit_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_READ, 403: {"description": "READ_ONLY"}, 409: {"description": "KIT_USED"}},
)
async def delete_kit(kit_id: int, db: WriteSessionDep) -> None:
    """Delete a kit no use has recorded; archive one that has."""
    try:
        await kits.remove_kit(db, await found(db, Kit, kit_id))
    except KitRefused as refused:
        raise _refused(refused) from None
    await db.commit()
