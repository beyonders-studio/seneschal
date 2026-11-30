"""Starting setups: what a kind of business starts Hoard with, kept as data in
``setups/<key>.json``. The first time Hoard is opened, an admin is asked which
kind of business this is: the answer adds its setup, or, for a business Hoard
has none for, starts blank. Either way it is asked once.

A setup brings units of its own (Hoard's standard units every organization
has already, ``hoard.units``), types of material, base and product (each for
one kind, in one of its shapes), categories (its kinds of item, each for the
kinds of record it sorts, with the rule for which of its lots goes first and,
by key, the type a record made in it takes), properties of records, each with
its key, adjustment reasons for waste, hold reasons, each with its key, and
the words for a base, a recipe and a kit. A setup that leaves out
``types`` brings none. A setup may say what the business is for
(``features``): whether it makes things and sells things, each on unless the
setup turns it off, and whether it records what is used up by kit, off
unless the setup turns it on; the kits it starts with, by name only, each
using nothing until the business lists what one uses (``hoard.kits``); how
many days before each category's lots expire they are flagged
(``warn_days``, ``hoard.expiry``); and whether its materials need a safety
data sheet (``needs_sds``, ``hoard.sds``).

**Questions.** A setup may ask questions, yes or no, before it is added
(:class:`SetupQuestion`): *Do you sell retail?* Each answer adds a part of a
setup's file to the setup, which turns a switch on or off and brings what
that answer needs, such as retail categories. A question may follow
another, asked only when that one was answered yes. Setups for different
industries ask the same questions by the same keys, which the page words.

Adding one adds what the organization does not have and changes nothing
it does, so adding it again changes nothing: a word the organization has
named already stays. Only an organization that has not yet begun adds one
(:func:`started`): a setup is chosen once, never added later.

Everything a setup adds is named in the words of the member who adds it: the
page sends the words for each of the setup's keys (:meth:`Setup.words`),
which its locale holds, and people rename them as they like afterwards. A
property and a hold reason keep their keys, so adding the setup again finds
them however they were renamed; a unit, a type, a category or an adjustment
reason is found by its name. A hold reason that is one of the defaults keeps
the name the setup gives it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard.records import (
    SHAPES,
    AdjustmentReason,
    Category,
    CategoryKind,
    HoldReason,
    Item,
    ItemType,
    Kit,
    OrganizationSettings,
    Picking,
    PropertyDefinition,
    PropertyType,
    Recipe,
    RecordKind,
    TypeShape,
    Unit,
)
from seneschal_core.db import WriteSession

SETUPS_DIR = Path(__file__).parent / "setups"

#: The word every setup that keeps it leaves alone: pages say the translated
#: word for a base until someone names it.
BASE = "base"
#: The same for a recipe.
RECIPE = "recipe"
#: The same for a kit.
KIT = "kit"

#: The settings a setup may name a word for, each with the word a setup that
#: keeps it gives.
WORDS = {"base_word": BASE, "recipe_word": RECIPE, "kit_word": KIT}


class SetupError(StrEnum):
    #: The words sent leave out one of the setup's keys.
    WORDS_MISSING = "WORDS_MISSING"
    #: The organization has begun already, with a setup or blank.
    SETUP_STARTED = "SETUP_STARTED"


class SetupRefused(Exception):
    def __init__(self, code: SetupError) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True)
class SetupType:
    key: str
    kind: CategoryKind
    #: One of its kind's shapes.
    shape: TypeShape

    def __post_init__(self) -> None:
        if self.shape not in SHAPES[self.kind]:
            raise ValueError(f"{self.key}: {self.shape} is not a shape of {self.kind}")


@dataclass(frozen=True)
class SetupCategory:
    key: str
    kinds: tuple[CategoryKind, ...]
    #: Which of its items' lots goes first.
    picking: Picking
    #: The key of the setup's type a record made in it takes, for the one of
    #: its kinds that type is for.
    type: str | None = None
    #: How many days before its items' lots expire they are flagged; None
    #: takes the organization's.
    warn_days: int | None = None
    #: Whether its materials need a safety data sheet (``hoard.sds``).
    needs_sds: bool = False


@dataclass(frozen=True)
class SetupQuestion:
    """A question a setup asks before it is added, and what each answer adds
    to it: a part of a setup's file (:func:`_merged`)."""

    key: str
    #: The answer the page offers first.
    default: bool
    #: The question whose yes it follows: asked only then, and otherwise
    #: answered no.
    after: str | None
    yes: dict[str, Any] = field(default_factory=dict, compare=False)
    no: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class SetupProperty:
    key: str
    kind: RecordKind
    type: PropertyType
    #: A select's options, by value.
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Setup:
    key: str
    #: What it calls a base: :data:`BASE`, or a word of its own.
    base_word: str
    #: What it calls a recipe: :data:`RECIPE`, or a word of its own.
    recipe_word: str
    units: tuple[str, ...]
    types: tuple[SetupType, ...]
    categories: tuple[SetupCategory, ...]
    properties: tuple[SetupProperty, ...]
    #: Why stock is thrown away.
    reasons: tuple[str, ...]
    #: Why a lot is put on hold, by key.
    hold_reasons: tuple[str, ...]
    #: Whether the business makes things, and sells things.
    making: bool = True
    selling: bool = True
    #: Whether it records what is used up, by kit (``features.kits``).
    kits_on: bool = False
    #: What it calls a kit: :data:`KIT`, or a word of its own.
    kit_word: str = KIT
    #: The kits it starts with, by key.
    kits: tuple[str, ...] = ()
    #: What it asks before it is added (:meth:`answered`).
    questions: tuple[SetupQuestion, ...] = ()
    #: Its file as read, which answers add to.
    data: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def answered(self, answers: dict[str, bool]) -> Setup:
        """The setup as ``answers`` leave it: each question's answer, or its
        default when not given, adds its part, in the order it asks them."""
        merged = {name: value for name, value in self.data.items() if name != "questions"}
        said: dict[str, bool] = {}
        for question in self.questions:
            asked = question.after is None or said.get(question.after, False)
            said[question.key] = asked and answers.get(question.key, question.default)
            merged = _merged(merged, question.yes if said[question.key] else question.no)
        return _parsed(self.key, merged)

    def offered(self) -> Setup:
        """Everything any answers could add to it: what a page sends words for."""
        merged = {name: value for name, value in self.data.items() if name != "questions"}
        for question in self.questions:
            merged = _merged(_merged(merged, question.yes), question.no)
        return _parsed(self.key, merged)

    def words(self) -> list[str]:
        """The keys whose words the member adding it sends."""
        return [
            *(word for word, kept in WORDS.items() if getattr(self, word) != kept),
            *(f"units.{unit}" for unit in self.units),
            *(f"types.{each.key}" for each in self.types),
            *(f"categories.{category.key}" for category in self.categories),
            *(
                word
                for each in self.properties
                for word in (
                    f"properties.{each.key}",
                    *(f"options.{each.key}.{option}" for option in each.options),
                )
            ),
            *(f"reasons.{reason}" for reason in self.reasons),
            *(f"hold_reasons.{reason}" for reason in self.hold_reasons),
            *(f"kits.{kit}" for kit in self.kits),
        ]


#: The lists of a setup's file an answer adds to, each entry a key or an
#: object with one.
_LISTS = ("units", "types", "categories", "properties", "reasons", "hold_reasons", "kits")


def _key_of(entry: Any) -> str:
    return entry["key"] if isinstance(entry, dict) else entry


def _merged(data: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
    """A setup's file with ``part`` added: its lists' entries after the file's,
    but for keys the file has already; its features over the file's; and its
    words in place of the file's."""
    merged = dict(data)
    for name, value in part.items():
        if name in _LISTS:
            held = list(merged.get(name, ()))
            keys = {_key_of(entry) for entry in held}
            merged[name] = held + [entry for entry in value if _key_of(entry) not in keys]
        elif name == "features":
            merged[name] = {**merged.get(name, {}), **value}
        elif name in WORDS:
            merged[name] = value
        else:
            raise ValueError(f"an answer can't add {name}")
    return merged


def _setup(path: Path) -> Setup:
    return _parsed(path.stem, json.loads(path.read_text(encoding="utf-8")))


def _parsed(key: str, data: dict[str, Any]) -> Setup:
    features = data.get("features", {})
    return Setup(
        key=key,
        base_word=data["base_word"],
        recipe_word=data["recipe_word"],
        units=tuple(data["units"]),
        types=tuple(
            SetupType(
                key=each["key"], kind=CategoryKind(each["kind"]), shape=TypeShape(each["shape"])
            )
            for each in data.get("types", ())
        ),
        categories=tuple(
            SetupCategory(
                key=each["key"],
                kinds=tuple(CategoryKind(kind) for kind in each["kinds"]),
                picking=Picking(each["picking"]),
                type=each.get("type"),
                warn_days=each.get("warn_days"),
                needs_sds=each.get("needs_sds", False),
            )
            for each in data["categories"]
        ),
        properties=tuple(
            SetupProperty(
                key=each["key"],
                kind=RecordKind(each["kind"]),
                type=PropertyType(each["type"]),
                options=tuple(each.get("options", ())),
            )
            for each in data["properties"]
        ),
        reasons=tuple(data["reasons"]),
        hold_reasons=tuple(data["hold_reasons"]),
        making=features.get("making", True),
        selling=features.get("selling", True),
        kits_on=features.get("kits", False),
        kit_word=data.get("kit_word", KIT),
        kits=tuple(data.get("kits", ())),
        questions=tuple(
            SetupQuestion(
                key=each["key"],
                default=each.get("default", False),
                after=each.get("after"),
                yes=each.get("yes", {}),
                no=each.get("no", {}),
            )
            for each in data.get("questions", ())
        ),
        data=data,
    )


@cache
def setups() -> dict[str, Setup]:
    """Every setup Hoard offers, by key."""
    return {path.stem: _setup(path) for path in sorted(SETUPS_DIR.glob("*.json"))}


async def added(db: AsyncSession, setup: Setup) -> bool:
    """Whether the organization has added ``setup``: it holds one of its properties."""
    found = select(func.count()).where(
        col(PropertyDefinition.key).in_([each.key for each in setup.properties])
    )
    return (await db.exec(found)).one() > 0


async def started(db: AsyncSession) -> bool:
    """Whether the organization has begun on its own: an admin chose to start
    blank, or it has a category, an item or a unit of its own. Hoard's
    standard units, which every organization is given, don't count."""
    if (await db.exec(select(OrganizationSettings.started_blank))).first():
        return True
    for held in (
        select(Category.id),
        select(Item.id),
        select(Unit.id).where(col(Unit.standard).is_(None)),
    ):
        if (await db.exec(held.limit(1))).first() is not None:
            return True
    return False


async def start_blank(db: WriteSession) -> None:
    """Record that an admin chose to start without a setup."""
    settings = (await db.exec(select(OrganizationSettings))).first() or OrganizationSettings(
        organization_id=db.organization_id
    )
    settings.started_blank = True
    db.add(settings)
    await db.flush()


async def add(db: WriteSession, setup: Setup, words: Mapping[str, str]) -> None:
    """Add what ``setup`` brings that the organization lacks, named by ``words``."""
    if missing := set(setup.words()) - words.keys():
        raise SetupRefused(SetupError.WORDS_MISSING) from KeyError(sorted(missing))
    organization = {"organization_id": db.organization_id}
    if setup.types:
        await db.execute(
            insert(ItemType)
            .values(
                [
                    {
                        **organization,
                        "kind": each.kind,
                        "name": words[f"types.{each.key}"],
                        "shape": each.shape,
                    }
                    for each in setup.types
                ]
            )
            .on_conflict_do_nothing()
        )
    named = {
        (kind, name): type_id
        for type_id, kind, name in await db.exec(select(ItemType.id, ItemType.kind, ItemType.name))
    }
    types = {
        (each.kind, each.key): named.get((each.kind, words[f"types.{each.key}"]))
        for each in setup.types
    }
    rows = [
        (Unit, [{"name": words[f"units.{unit}"]} for unit in setup.units]),
        (
            Category,
            [
                {
                    "kind": kind,
                    "name": words[f"categories.{category.key}"],
                    "picking": category.picking,
                    "default_type_id": types.get((kind, category.type)),
                    "warn_days": category.warn_days,
                    "needs_sds": category.needs_sds,
                }
                for category in setup.categories
                for kind in category.kinds
            ],
        ),
        (
            PropertyDefinition,
            [
                {
                    "kind": each.kind,
                    "key": each.key,
                    "name": words[f"properties.{each.key}"],
                    "type": each.type,
                    "options": [
                        {"value": option, "label": words[f"options.{each.key}.{option}"]}
                        for option in each.options
                    ]
                    or None,
                }
                for each in setup.properties
            ],
        ),
        (AdjustmentReason, [{"name": words[f"reasons.{reason}"]} for reason in setup.reasons]),
        (
            HoldReason,
            [
                {"key": reason, "name": words[f"hold_reasons.{reason}"]}
                for reason in setup.hold_reasons
            ],
        ),
        (Kit, [{"name": words[f"kits.{kit}"]} for kit in setup.kits]),
    ]
    for model, values in rows:
        if values:
            await db.execute(
                insert(model)
                .values([{**organization, **row} for row in values])
                .on_conflict_do_nothing()
            )
    if setup.kits:
        # Every kit has its recipe: empty, until the business fills it in.
        kitted = select(Recipe.kit_id).where(col(Recipe.kit_id).is_not(None))
        bare = await db.exec(select(Kit.id).where(col(Kit.id).not_in(kitted)))
        db.add_all(
            Recipe(organization_id=db.organization_id, kit_id=kit_id) for kit_id in bare.all()
        )
        await db.flush()
    named = {word: words[word] for word, kept in WORDS.items() if getattr(setup, word) != kept}
    if named or not (setup.making and setup.selling) or setup.kits_on:
        settings = (await db.exec(select(OrganizationSettings))).first()
        if settings is None:
            settings = OrganizationSettings(organization_id=db.organization_id)
        for word, said in named.items():
            if getattr(settings, word) is None:
                setattr(settings, word, said)
        settings.making = settings.making and setup.making
        settings.selling = settings.selling and setup.selling
        settings.kits = settings.kits or setup.kits_on
        db.add(settings)
        await db.flush()
