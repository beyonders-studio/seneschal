"""A store's sync, set up in Initiative: the wizard Initiative draws in its own
dialog over Hoard's connections, from what the connection's ``setup`` hook
(``hoard.channels.hooks``) answers.

While the store is connected, never synced and not syncing, the hook asks:

1. what syncing does;
2. where each store location's stock goes: a Hoard location a store may sell
   from, a new one named as the store names it, or nowhere; the first into
   the main location and every other into a new one, suggested. The main
   location is offered before Hoard has made it, and made as the sync is
   queued;
3. what each of the store's fields fills, offering what
   ``hoard.store_fields`` allows it and suggesting what it suggests. Only a
   field holding a value, or with a suggestion, is asked, as many as the
   contract's caps leave room for; one not asked is left out, to map later
   in Hoard's settings;
4. which allergen each value of a field suggested as allergens means,
   paired by name where Hoard knows it. Another field chosen as allergens is
   paired by name;
5. what happens after.

A question's key is a digest of what it asks about, as a store's ids and
handles may run past the longest key. Answered, the same questions are
worked out again, and every one must be answered with one of its options:
answers to questions not asked now, after the store or Hoard changed, are
refused rather than taken for something nobody chose.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hoard import store_fields
from hoard.channels import StoreField
from hoard.records import (
    Allergen,
    FieldOwner,
    FieldTarget,
    Location,
    PropertyDefinition,
    PropertyType,
    RecordKind,
)
from hoard.store_fields import FieldChoice
from hoard.store_sync import LocationChoice

#: The most questions one setup asks (the plug-in contract's ``setupQuestions``).
QUESTIONS = 64
#: The most options one question offers (``setupOptions``).
OPTIONS = 50
#: The longest label Initiative shows (``textLength``).
LABEL_LENGTH = 120

#: The options' values beside Hoard's ids and targets.
MAIN = "main"
NEW = "new"
NOWHERE = "nowhere"
OUT = "out"
NOT_ALLERGEN = "none"
PROPERTY = "property:"

MAIN_LOCATION = "Main location"

#: A new property's type, as its option names it.
PROPERTY_TYPES = {
    PropertyType.TEXT: "Text",
    PropertyType.NUMBER: "Number",
    PropertyType.CHECKBOX: "Checkbox",
    PropertyType.DATE: "Date",
    PropertyType.DATETIME: "Date and time",
    PropertyType.URL: "Link",
    PropertyType.SELECT: "Select",
    PropertyType.MULTI_SELECT: "Multi-select",
}

ABOUT = """\
Hoard reads the store's products and variants, with their titles, \
descriptions, images, prices and visibility; its locations; how much of each \
item it holds and what each cost; and its orders from the last 60 days, each \
with its customer number. From then on Hoard keeps every order, so its \
history grows past what the store keeps.

Where a Hoard product already matches one in the store (by SKU, then title), \
the store's version replaces Hoard's, and Hoard's stock counts are set to the \
store's.

Nothing is sent to the store. A big store can take a while: you can close \
this, and the sync carries on."""

FIELDS = """\
The store keeps extra data about its products in fields of its own. Pick what \
each one fills in Hoard. A property is kept in step with the store both ways. \
Allergens and ingredient lists are worked out from Hoard's recipes: the sync \
only compares them, and nothing is sent to the store.

Fields no product fills are left out. You can map any field later in Hoard's \
settings, under Stores."""

PAIRS = """\
Each value of an allergens field, beside the allergen it means in Hoard. \
Hoard pairs the ones it knows by name: check them, and pick the rest. They \
count where the field fills Hoard's allergens."""

AFTER = """\
The store keeps syncing. Its orders and product changes come into Hoard as \
they happen, and when Hoard's stock changes (a production run, a purchase, a \
stocktake), Hoard sends the new count to the store.

To stop, disconnect the store here. Everything already in Hoard stays."""

SUBMIT = "Sync now"


class SetupChanged(Exception):
    """The answers are not to the questions asked now."""


def _label(text: str) -> dict[str, str]:
    if len(text) > LABEL_LENGTH:
        text = text[: LABEL_LENGTH - 1] + "…"
    return {"en": text}


def _key(kind: str, *about: str) -> str:
    digest = hashlib.sha256("\n".join(about).encode()).hexdigest()
    return f"{kind}.{digest[:32]}"


@dataclass(frozen=True)
class Question:
    key: str
    label: str
    #: Each option's value and label.
    options: Sequence[tuple[str, str]]
    #: The suggested option's value.
    value: str

    def asked(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": _label(self.label),
            "options": [{"value": value, "label": _label(label)} for value, label in self.options],
            "value": self.value,
        }

    def answer(self, answers: Mapping[str, str]) -> str:
        value = answers.get(self.key)
        if value is None or value not in {offered for offered, _ in self.options}:
            raise SetupChanged
        return value


@dataclass(frozen=True)
class Setup:
    """The questions a store's setup asks now."""

    #: Each store location's id, and where its stock goes.
    locations: Sequence[tuple[str, Question]]
    #: Each field asked about, and what it fills.
    fields: Sequence[tuple[StoreField, Question]]
    #: Each value of a field suggested as allergens, by the field's owner and
    #: handle, and the allergen it means.
    pairs: Mapping[tuple[FieldOwner, str], Sequence[tuple[str, Question]]]
    #: The fields holding a value that the caps left no room to ask about.
    unasked: int


async def held(db: AsyncSession) -> tuple[list[Location], list[PropertyDefinition]]:
    """Hoard's locations a store may sell from, the main one first, and its
    product properties."""
    locations = await db.exec(
        select(Location)
        .where(col(Location.consignee).is_(False))
        .order_by(col(Location.main).desc(), col(Location.name), col(Location.id))
    )
    properties = await db.exec(
        select(PropertyDefinition)
        .where(PropertyDefinition.kind == RecordKind.PRODUCT)
        .order_by(col(PropertyDefinition.id))
    )
    return list(locations.all()), list(properties.all())


def _target_value(choice: FieldChoice) -> str:
    if choice.target is not FieldTarget.PROPERTY:
        return choice.target.value
    return NEW if choice.property_id is None else f"{PROPERTY}{choice.property_id}"


def _field_question(
    store_field: StoreField,
    suggested: FieldChoice | None,
    properties: Sequence[PropertyDefinition],
) -> Question:
    options: list[tuple[str, str]] = []
    if store_fields.allows(store_field, FieldTarget.ALLERGENS):
        options.append((FieldTarget.ALLERGENS.value, "Allergens, from recipes"))
    if store_fields.allows(store_field, FieldTarget.INGREDIENTS):
        options.append((FieldTarget.INGREDIENTS.value, "Ingredient list, from recipes"))
    fitting = [
        (f"{PROPERTY}{definition.id}", f"Property: {definition.name}")
        for definition in properties
        if store_fields.allows(store_field, FieldTarget.PROPERTY, definition)
    ]
    options += fitting[: OPTIONS - len(options) - 2]
    wanted = store_fields.property_type(store_field)
    if wanted is not None and store_fields.allows(store_field, FieldTarget.PROPERTY):
        kind = PROPERTY_TYPES.get(wanted, wanted.value)
        options.append((NEW, f"A new property: {store_field.name} ({kind})"))
    options.append((OUT, "Leave it out"))
    value = OUT if suggested is None else _target_value(suggested)
    if value not in {offered for offered, _ in options}:
        value = OUT
    label = store_field.name
    if store_field.owner is FieldOwner.VARIANT:
        label = f"{label} (variant)"
    return Question(
        _key("field", store_field.owner.value, store_field.handle), label, options, value
    )


_ALLERGENS = [
    *((allergen.value, store_fields.ALLERGEN_NAMES[allergen][0]) for allergen in Allergen),
    (NOT_ALLERGEN, "Not an allergen"),
]


def setup(
    store_locations: Mapping[str, str],
    found_fields: Sequence[StoreField],
    locations: Sequence[Location],
    properties: Sequence[PropertyDefinition],
) -> Setup:
    """The questions to ask of the store's locations and fields, given
    Hoard's locations and product properties (:func:`held`)."""
    room = QUESTIONS
    # The main location is offered whether or not Hoard has made it yet.
    main = next((location for location in locations if location.main), None)
    offered = [
        (MAIN, MAIN_LOCATION if main is None or not main.name else main.name),
        *((str(location.id), location.name or "") for location in locations if not location.main),
    ][: OPTIONS - 2]
    located: list[tuple[str, Question]] = []
    for index, (external_id, name) in enumerate(list(store_locations.items())[:room]):
        name = name or external_id
        options = [*offered, (NEW, f"A new location: {name}"), (NOWHERE, "Nothing")]
        suggested = MAIN if index == 0 else NEW
        located.append(
            (external_id, Question(_key("location", external_id), name, options, suggested))
        )
    room -= len(located)

    # The suggested first, then those most products fill.
    wanted = sorted(
        (
            (store_field, suggested)
            for store_field in found_fields
            if (suggested := store_fields.suggest(store_field, properties)) is not None
            or store_field.count > 0
        ),
        key=lambda each: (each[1] is None, -each[0].count),
    )
    asked = wanted[:room]
    room -= len(asked)
    fields = [
        (store_field, _field_question(store_field, suggested, properties))
        for store_field, suggested in asked
    ]

    pairs: dict[tuple[FieldOwner, str], list[tuple[str, Question]]] = {}
    for store_field, suggested in asked:
        if (
            suggested is None
            or suggested.target is not FieldTarget.ALLERGENS
            or not store_field.choices
            or len(store_field.choices) > room
        ):
            continue
        pairs[(store_field.owner, store_field.handle)] = [
            (
                value,
                Question(
                    _key("pair", store_field.owner.value, store_field.handle, value),
                    f"{store_field.name}: {name}",
                    _ALLERGENS,
                    suggested.pairs.get(value) or NOT_ALLERGEN,
                ),
            )
            for value, name in store_field.choices.items()
        ]
        room -= len(store_field.choices)
    return Setup(located, fields, pairs, unasked=len(wanted) - len(asked))


def _plural(count: int, one: str, other: str) -> str:
    return one.format(count=count) if count == 1 else other.format(count=count)


def steps(asked: Setup) -> dict[str, Any]:
    """What the ``setup`` hook answers: the wizard's steps, and its button."""
    drawn: list[dict[str, Any]] = [{"title": _label("What syncing does"), "text": {"en": ABOUT}}]
    if asked.locations:
        drawn.append(
            {
                "title": _label("Where each store location's stock goes"),
                "questions": [question.asked() for _, question in asked.locations],
            }
        )
    if asked.fields:
        text = FIELDS
        if asked.unasked:
            text += " " + _plural(
                asked.unasked,
                "{count} more field holding values isn't asked here, to keep this short: "
                "it's left out for now.",
                "{count} more fields holding values aren't asked here, to keep this short: "
                "they're left out for now.",
            )
        drawn.append(
            {
                "title": _label("What each of the store's fields fills in Hoard"),
                "text": {"en": text},
                "questions": [question.asked() for _, question in asked.fields],
            }
        )
    if asked.pairs:
        drawn.append(
            {
                "title": _label("Which allergen each value means"),
                "text": {"en": PAIRS},
                "questions": [
                    question.asked() for values in asked.pairs.values() for _, question in values
                ],
            }
        )
    drawn.append({"title": _label("After the sync"), "text": {"en": AFTER}})
    return {"steps": drawn, "submit": _label(SUBMIT)}


def chosen(
    asked: Setup, answers: Mapping[str, str], main_id: int
) -> tuple[list[LocationChoice], list[FieldChoice]]:
    """What the sync takes from ``answers`` to the questions asked now, given
    the main location's id. Raises :class:`SetupChanged` for answers to any
    other questions."""
    keys = {question.key for _, question in asked.locations}
    keys |= {question.key for _, question in asked.fields}
    keys |= {question.key for values in asked.pairs.values() for _, question in values}
    if not set(answers) <= keys:
        raise SetupChanged
    locations = []
    for external_id, question in asked.locations:
        value = question.answer(answers)
        if value == NEW:
            locations.append(LocationChoice(external_id, new=True))
        elif value != NOWHERE:
            location_id = main_id if value == MAIN else int(value)
            locations.append(LocationChoice(external_id, location_id=location_id))
    fields = []
    for store_field, question in asked.fields:
        value = question.answer(answers)
        if value == OUT:
            continue
        property_id = None
        if value == NEW:
            target = FieldTarget.PROPERTY
        elif value.startswith(PROPERTY):
            target, property_id = FieldTarget.PROPERTY, int(value.removeprefix(PROPERTY))
        else:
            target = FieldTarget(value)
        pairs: Mapping[str, str | None] = {}
        if target is FieldTarget.ALLERGENS:
            values = asked.pairs.get((store_field.owner, store_field.handle))
            pairs = (
                store_fields.pair_allergens(store_field.choices)
                if values is None
                else {
                    each: (None if (allergen := pair.answer(answers)) == NOT_ALLERGEN else allergen)
                    for each, pair in values
                }
            )
        fields.append(
            FieldChoice(store_field.owner, store_field.handle, target, property_id, pairs)
        )
    return locations, fields
