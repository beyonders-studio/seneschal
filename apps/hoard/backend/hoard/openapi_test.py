"""The API schema the frontend generates its client from, and what every
route's entry in it keeps to."""

from __future__ import annotations

from collections import Counter

from hoard.openapi import openapi_schema


def test_each_call_is_named_once_after_its_function():
    schema = openapi_schema()

    names = Counter(
        operation["operationId"]
        for methods in schema["paths"].values()
        for operation in methods.values()
    )
    assert [name for name, count in names.items() if count > 1] == []
    assert schema["paths"]["/api/v1/auth/me"]["get"]["operationId"] == "read_me"


def test_every_route_keeps_the_api_conventions():
    """No path ends in a slash, a list is under ``items``, and an error is
    named by its code alone, as a problem document."""
    faults = [
        f"{method.upper()} {path} {status}"
        for path, methods in openapi_schema()["paths"].items()
        for method, operation in methods.items()
        for status, response in operation["responses"].items()
        for shape in [response.get("content", {}).get("application/json", {}).get("schema", {})]
        if path.endswith("/") or shape.get("type") == "array" or (int(status) >= 400 and shape)
    ]
    assert faults == []
