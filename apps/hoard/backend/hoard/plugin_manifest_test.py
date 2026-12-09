"""Hoard's manifest: each endpoint it declares is answered, its widgets and
dashboard draw only its own reads, and its fields, parts, actions and events
name only what it declares, as the plug-in contract asks."""

from __future__ import annotations

import re

from hoard import events, plugin_manifest
from hoard.channels import BORROWED
from hoard.endpoints import ENDPOINTS
from hoard.records import Channel
from seneschal_core.sign_in import API_PREFIX, RETURN_PATH

#: The plug-in contract's identifiers and metadata keys.
IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
METADATA_KEY = re.compile(r"^[a-z][a-z0-9_.]*$")


def test_every_endpoint_it_declares_is_answered():
    endpoints = plugin_manifest.definition()["endpoints"]
    called = [endpoint for endpoint in endpoints if endpoint["direction"] != "emit"]

    assert {endpoint["id"] for endpoint in called} == set(ENDPOINTS)
    assert {endpoint["id"]: endpoint["permission"] for endpoint in called} == {
        **{endpoint_id: "use" for endpoint_id in ENDPOINTS},
        plugin_manifest.VALUATION: plugin_manifest.SEE_COSTS,
        plugin_manifest.COST_TO_MAKE: plugin_manifest.SEE_COSTS,
    }


def test_its_widgets_and_dashboards_draw_its_own_reads():
    definition = plugin_manifest.definition()
    reads = {e["id"]: e for e in definition["endpoints"] if e["direction"] == "read"}
    widgets = {widget["id"]: widget for widget in definition["widgets"]}

    for widget in widgets.values():
        assert "function render(" in widget["module_source"], widget["id"]
        assert set(widget["endpoints"]) <= set(reads), widget["id"]
        assert set(widget["sample_data"]) == set(widget["endpoints"]), widget["id"]
        for endpoint, sample in widget["sample_data"].items():
            # Every list a read answers, and only what it declares: a single
            # value, such as ``off``, is answered only when it says something.
            returns = reads[endpoint]["returns"]
            listed = {r["key"] for r in returns if r.get("list")}
            assert listed <= set(sample) <= {r["key"] for r in returns}, widget["id"]
    for dashboard in definition["dashboards"]:
        for tile in dashboard["widgets"]:
            assert tile["binding"]["endpoint_id"] in widgets[tile["type"]]["endpoints"]
    # Each dashboard is a catalog listing of its own.
    uids = [plugin_manifest.UID, *(d["uid"] for d in definition["dashboards"])]
    public_ids = [plugin_manifest.PUBLIC_ID, *(d["public_id"] for d in definition["dashboards"])]
    assert len(set(uids)) == len(uids) and len(set(public_ids)) == len(public_ids)


def test_its_endpoints_are_its_own_and_only_link_task_is_public():
    endpoints = plugin_manifest.definition()["endpoints"]
    prefix = f"plugin.{plugin_manifest.PUBLIC_ID}."

    for endpoint in endpoints:
        assert endpoint["id"].startswith(prefix), endpoint["id"]
        assert IDENTIFIER.match(endpoint["id"].removeprefix(prefix)), endpoint["id"]
        returns = {r["key"]: r for r in endpoint.get("returns", [])}
        assert len(returns) == len(endpoint.get("returns", [])) <= 24, endpoint["id"]
        if "identity" in endpoint:
            assert endpoint["direction"] in ("write", "emit"), endpoint["id"]
            for key in endpoint["identity"]["key"]:
                assert not returns[key].get("list"), endpoint["id"]
        if endpoint["direction"] == "emit":
            assert {"params", "actors", "permission", "public"}.isdisjoint(endpoint)
    assert plugin_manifest.PUBLIC_ENDPOINTS == {plugin_manifest.LINK_TASK}


def test_each_event_is_emitted_as_hoard_records_it():
    emitted = {
        e["id"]: e for e in plugin_manifest.definition()["endpoints"] if e["direction"] == "emit"
    }

    assert set(emitted) == {plugin_manifest.event_id(name) for name in events.EventName}
    for name in events.EventName:
        emission = emitted[plugin_manifest.event_id(name)]
        assert [r["key"] for r in emission["returns"]] == [r.key for r in events.RETURNS[name]]
        assert emission["identity"]["kind"] == events.IDENTITIES[name].kind


def test_its_fields_parts_and_actions_name_only_what_it_declares():
    definition = plugin_manifest.definition()
    writes = {e["id"]: e for e in definition["endpoints"] if e["direction"] == "write"}
    fields = {field["key"]: field for field in definition["fields"]}
    actions = {action["id"]: action for action in definition["actions"]}

    assert len(fields) == len(definition["fields"])
    for key, field in fields.items():
        assert METADATA_KEY.match(key) and key.startswith("hoard."), key
        assert ("options" in field) == (field["kind"] in ("select", "multi_select")), key
    for action in actions.values():
        endpoint = writes[action["endpoint"]]
        params = {param["key"] for param in endpoint.get("params", [])}
        required = {p["key"] for p in endpoint.get("params", []) if p.get("required")}
        assert required <= set(action.get("params", [])) <= params, action["id"]

    def nodes(node: dict) -> list[dict]:
        return [node, *(found for child in node.get("children", []) for found in nodes(child))]

    for part in definition["parts"]:
        assert IDENTIFIER.match(part["id"])
        for node in nodes(part["tree"]):
            props = node.get("props", {})
            if node["type"] in ("field", "value"):
                assert set(part["on"]) <= set(fields[props["field"]]["on"]), part["id"]
            if node["type"] == "button":
                assert set(part["on"]) <= set(actions[props["action"]]["on"]), part["id"]
    blocks = {"actions", "dashboards", "endpoints", "fields", "pages", "parts", "widgets"}
    assert set(definition["features"]) == blocks & set(definition)


def test_its_store_connections_route_and_check_their_webhooks():
    definition = plugin_manifest.definition()
    connections = {connection["id"]: connection for connection in definition["connections"]}
    route, verify = definition["webhooks"]["route"], definition["webhooks"]["verify"]

    reads = {e["id"]: e for e in definition["endpoints"] if e["direction"] == "read"}

    borrowed = BORROWED[Channel.SHOPIFY]
    assert set(connections) == {Channel.SHOPIFY.value, borrowed.connection}
    for connection in connections.values():
        assert connection["scope"] == "static" and connection["after_connect"] is True
        # Initiative walks an admin through the sync, and draws its summary:
        # a read it makes as the installation, with nothing to ask.
        assert connection["setup"]["label"]["en"]
        summary = reads[connection["summary"]]
        assert summary["actors"] == ["installation"] and "params" not in summary
        fields = {field["key"]: field for field in connection["fields"]}
        assert len(fields) == len(connection["fields"])
        for key, field in fields.items():
            assert IDENTIFIER.match(key) and field["type"] in ("string", "secret"), key
    managed = {
        field["key"]: field
        for field in connections[route["connection"]]["fields"]
        if field.get("managed")
    }
    # The route and the signing secret are values Hoard's after_connect answers.
    assert route["field"] in managed and managed[route["field"]]["type"] == "string"
    assert verify["secret"] == "{signing_secret}"
    assert managed["signing_secret"]["type"] == "secret"
    assert {"header"} == set(route) - {"connection", "field"}
    # The borrowed connection holds only what after_connect answers, with the
    # community's leave to call the plug-in it borrows from.
    lent = connections[borrowed.connection]
    assert lent["borrow"] == {"plugin": borrowed.plugin, "connection": borrowed.lent}
    assert all(field.get("managed") for field in lent["fields"])
    assert f"plugins:{borrowed.plugin}" in definition["service"]["scopes"]
    for schedule in definition["schedules"]:
        assert IDENTIFIER.match(schedule["id"]) and re.fullmatch(r"[0-9]+[mh]", schedule["every"])
    assert len({schedule["id"] for schedule in definition["schedules"]}) == 2


def test_its_sign_in_lands_on_one_of_its_pages_and_returns_to_the_core_route():
    sign_in = plugin_manifest.definition()["sign_in"]

    assert sign_in["page"] in {page for page, *_ in plugin_manifest.PAGES}
    assert sign_in["return_path"] == f"{API_PREFIX}{RETURN_PATH}"
