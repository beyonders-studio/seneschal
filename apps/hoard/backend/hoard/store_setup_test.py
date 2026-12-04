"""A store's setup: the questions asked of its locations and fields, held to
what Initiative takes, and the sync's choices read back from the answers."""

from __future__ import annotations

import pytest
from initiative_plugin_sdk.server import setup_answer_problems

from hoard.channels import StoreField
from hoard.records import (
    FieldOwner,
    FieldTarget,
    Location,
    PropertyDefinition,
    PropertyType,
    RecordKind,
)
from hoard.store_fields import FieldChoice
from hoard.store_setup import (
    MAIN,
    NEW,
    NOT_ALLERGEN,
    NOWHERE,
    OUT,
    QUESTIONS,
    SetupChanged,
    chosen,
    setup,
    steps,
)
from hoard.store_sync import LocationChoice

MAIN_ID = 1
BACK_ROOM = Location(id=2, organization_id=1, name="Back room")
ORIGIN = PropertyDefinition(
    id=7, organization_id=1, kind=RecordKind.PRODUCT, name="Origin", type=PropertyType.TEXT
)
ALLERGENS = StoreField(
    FieldOwner.PRODUCT,
    "custom",
    "allergens",
    "Allergens",
    "list.metaobject_reference",
    choices={"gid-milk": "Milk", "gid-celery": "Celery", "gid-glitter": "Glitter"},
    count=3,
)
ORIGIN_FIELD = StoreField(
    FieldOwner.PRODUCT, "custom", "origin", "Origin", "single_line_text_field", count=2
)
UNUSED = StoreField(FieldOwner.VARIANT, "custom", "grade", "Grade", "single_line_text_field")


def _suggested(asked) -> dict[str, str]:
    return {
        question["key"]: question["value"]
        for step in steps(asked)["steps"]
        for question in step.get("questions", [])
    }


def test_each_store_location_is_asked_where_its_stock_goes():
    asked = setup({"loc-1": "Shop", "loc-2": "Warehouse"}, [], [BACK_ROOM], [])

    answer = steps(asked)

    assert setup_answer_problems(answer, answered=False) == []
    assert [step["title"]["en"] for step in answer["steps"]] == [
        "What syncing does",
        "Where each store location's stock goes",
        "After the sync",
    ]
    [shop, warehouse] = answer["steps"][1]["questions"]
    assert [option["label"]["en"] for option in shop["options"]] == [
        "Main location",
        "Back room",
        "A new location: Shop",
        "Nothing",
    ]
    assert (shop["value"], warehouse["value"]) == (MAIN, NEW)
    assert answer["submit"] == {"en": "Sync now"}

    answers = {shop["key"]: MAIN, warehouse["key"]: "2"}
    assert chosen(asked, answers, MAIN_ID) == (
        [LocationChoice("loc-1", location_id=MAIN_ID), LocationChoice("loc-2", location_id=2)],
        [],
    )
    answers = {shop["key"]: NOWHERE, warehouse["key"]: NEW}
    assert chosen(asked, answers, MAIN_ID) == ([LocationChoice("loc-2", new=True)], [])


def test_each_field_in_use_is_asked_what_it_fills_and_its_allergens_paired():
    asked = setup({}, [UNUSED, ORIGIN_FIELD, ALLERGENS], [], [ORIGIN])
    answer = steps(asked)

    assert setup_answer_problems(answer, answered=False) == []
    [_, fields, pairs, _] = answer["steps"]
    # A field nothing fills and Hoard has no suggestion for isn't asked.
    assert [question["label"]["en"] for question in fields["questions"]] == [
        "Allergens",
        "Origin",
    ]
    [allergens, origin] = fields["questions"]
    assert allergens["value"] == FieldTarget.ALLERGENS.value
    assert [option["value"] for option in origin["options"]] == [
        FieldTarget.ALLERGENS.value,
        FieldTarget.INGREDIENTS.value,
        "property:7",
        NEW,
        OUT,
    ]
    assert origin["value"] == "property:7"
    assert [(q["label"]["en"], q["value"]) for q in pairs["questions"]] == [
        ("Allergens: Milk", "milk"),
        ("Allergens: Celery", "celery"),
        ("Allergens: Glitter", NOT_ALLERGEN),
    ]

    answers = _suggested(asked) | {pairs["questions"][2]["key"]: "sesame"}
    assert chosen(asked, answers, MAIN_ID)[1] == [
        FieldChoice(
            FieldOwner.PRODUCT,
            "custom.allergens",
            FieldTarget.ALLERGENS,
            None,
            {"gid-milk": "milk", "gid-celery": "celery", "gid-glitter": "sesame"},
        ),
        FieldChoice(FieldOwner.PRODUCT, "custom.origin", FieldTarget.PROPERTY, 7, {}),
    ]
    answers |= {allergens["key"]: OUT, origin["key"]: NEW}
    assert chosen(asked, answers, MAIN_ID)[1] == [
        FieldChoice(FieldOwner.PRODUCT, "custom.origin", FieldTarget.PROPERTY, None, {}),
    ]


def test_a_setup_asks_no_more_than_initiative_takes():
    store_locations = {f"gid://shopify/Location/{'9' * 80}{n}": f"Shop {n}" for n in range(4)}
    found = [
        StoreField(FieldOwner.PRODUCT, "custom", f"f{n}", f"Field {n}", "boolean", count=1)
        for n in range(QUESTIONS)
    ]

    asked = setup(store_locations, [ALLERGENS, *found], [], [])
    answer = steps(asked)

    assert setup_answer_problems(answer, answered=False) == []
    assert (len(asked.locations), len(asked.fields), asked.pairs) == (4, QUESTIONS - 4, {})
    assert asked.unasked == 5
    assert "5 more fields holding values aren't asked here" in answer["steps"][2]["text"]["en"]
    # A field chosen as allergens without its pairs asked pairs them by name.
    answers = _suggested(asked)
    [allergens, *_] = chosen(asked, answers, MAIN_ID)[1]
    assert allergens.pairs == {"gid-milk": "milk", "gid-celery": "celery", "gid-glitter": None}


@pytest.mark.parametrize("change", ["missing", "unknown key", "not an option"])
def test_answers_to_other_questions_are_refused(change: str):
    asked = setup({"loc-1": "Shop"}, [ORIGIN_FIELD], [], [ORIGIN])
    answers = _suggested(asked)
    [location, *_] = answers
    if change == "missing":
        del answers[location]
    elif change == "unknown key":
        answers["location.0000"] = NEW
    else:
        answers[location] = "2"

    with pytest.raises(SetupChanged):
        chosen(asked, answers, MAIN_ID)
