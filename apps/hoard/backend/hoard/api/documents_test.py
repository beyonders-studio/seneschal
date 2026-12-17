"""Files linked to records, named as the member viewing them may see them,
and the backup period the organization's rules ask for."""

from __future__ import annotations

import httpx2

from hoard import documents
from hoard.records import OrganizationSettings, ProductionRun
from seneschal_core.db import WriteSession
from seneschal_core.testing import InitiativeStandIn


def _files(initiative_stand_in: InitiativeStandIn, names: dict[int, str]) -> list[str | None]:
    """Answer each file ``names`` names, to its reader; returns who read them."""
    readers: list[str | None] = []

    def read(request: httpx2.Request) -> httpx2.Response:
        readers.append(initiative_stand_in.member_of(request))
        assert request.url.params["include_content"] == "false"
        file_id = int(request.url.path.rsplit("/", 1)[1])
        if file_id not in names:
            return httpx2.Response(404, json={"code": "FILE_NOT_FOUND"})
        return httpx2.Response(
            200, json={"id": file_id, "name": names[file_id], "file_type": "lexical"}
        )

    for file_id in (*names, 66):
        initiative_stand_in.routes[("GET", f"/files/{file_id}")] = read
    return readers


async def test_a_lot_lists_its_files_by_the_names_the_member_may_see(
    client, sign_in, db: WriteSession, material, lot, initiative_stand_in, community_ref
):
    flour = await material("Flour")
    sack = await lot(flour.id, "F-1", "3")
    await documents.link(db, 31, lot_id=sack.id)
    await documents.link(db, 66, lot_id=sack.id)
    await documents.link(db, 12, material_id=flour.id)
    await db.commit()
    readers = _files(initiative_stand_in, {31: "Complaint, 3 Nov", 12: "Certificate"})
    initiative_stand_in.consents.add((community_ref, "member-ref"))
    await sign_in(client)

    listed = (await client.get("/api/v1/documents", params={"lot_id": sack.id})).json()["items"]
    neither = await client.get("/api/v1/documents")
    both = await client.get("/api/v1/documents", params={"lot_id": sack.id, "base_id": 1})

    assert [(each["file_id"], each["name"]) for each in listed] == [
        (31, "Complaint, 3 Nov"),
        (66, None),
    ]
    assert listed[0]["created_by"] == "member-ref"
    assert set(readers) == {"member-ref"}
    for refused in (neither, both):
        assert (refused.status_code, refused.json()["code"]) == (422, "ONE_RECORD_REQUIRED")


async def test_a_member_links_a_file_they_may_open_and_unlinks_it(
    client, sign_in, db: WriteSession, main, base, initiative_stand_in, community_ref
):
    batter = await base("Batter")
    run = ProductionRun(
        organization_id=db.organization_id, code="R-1", item_id=batter.id, location_id=main.id
    )
    db.add(run)
    await db.commit()
    _files(initiative_stand_in, {40: "Traceability plan"})
    initiative_stand_in.consents.add((community_ref, "member-ref"))
    await sign_in(client)

    linked = await client.post("/api/v1/documents", json={"file_id": 40, "base_id": batter.id})
    again = await client.post("/api/v1/documents", json={"file_id": 40, "base_id": batter.id})
    hidden = await client.post("/api/v1/documents", json={"file_id": 66, "base_id": batter.id})
    nowhere = await client.post("/api/v1/documents", json={"file_id": 40, "lot_id": 999999})
    unnamed = await client.post("/api/v1/documents", json={"file_id": 40})

    assert linked.status_code == 201
    assert (linked.json()["name"], again.json()["id"]) == ("Traceability plan", linked.json()["id"])
    assert (hidden.status_code, hidden.json()["code"]) == (404, "FILE_NOT_FOUND")
    assert (nowhere.status_code, nowhere.json()["code"]) == (404, "NOT_FOUND")
    assert (unnamed.status_code, unnamed.json()["code"]) == (422, "ONE_RECORD_REQUIRED")
    # A production run takes files as the other records do.
    to_run = await client.post("/api/v1/documents", json={"file_id": 40, "run_id": run.id})
    assert to_run.status_code == 201
    assert [
        each["name"]
        for each in (await client.get("/api/v1/documents", params={"run_id": run.id})).json()[
            "items"
        ]
    ] == ["Traceability plan"]

    unlinked = await client.delete(f"/api/v1/documents/{linked.json()['id']}")
    gone = await client.delete(f"/api/v1/documents/{linked.json()['id']}")

    assert (unlinked.status_code, gone.status_code) == (204, 404)
    assert (await client.get("/api/v1/documents", params={"base_id": batter.id})).json()[
        "items"
    ] == []


async def test_documents_wait_for_the_member_to_consent(
    client, sign_in, db: WriteSession, material, lot, initiative_stand_in
):
    flour = await material("Flour")
    sack = await lot(flour.id, "F-1", "3")
    await documents.link(db, 31, lot_id=sack.id)
    await db.commit()
    _files(initiative_stand_in, {31: "Complaint"})
    await sign_in(client)

    listed = await client.get("/api/v1/documents", params={"lot_id": sack.id})
    linked = await client.post("/api/v1/documents", json={"file_id": 31, "lot_id": sack.id})

    for refused in (listed, linked):
        assert (refused.status_code, refused.json()["code"]) == (403, "FILES_CONSENT_REQUIRED")


async def test_the_backup_period_is_the_longest_the_ticked_rules_ask(
    client, sign_in, db: WriteSession
):
    await sign_in(client)
    none = (await client.get("/api/v1/documents/backup-period")).json()
    db.add(
        OrganizationSettings(
            organization_id=db.organization_id, regimes=["us_one_up_one_back", "eu_food"]
        )
    )
    await db.commit()

    ticked = (await client.get("/api/v1/documents/backup-period")).json()

    assert (none, ticked) == ({"months": None}, {"months": 60})


async def test_a_material_links_its_safety_data_sheet_with_the_date_it_was_revised(
    client, sign_in, db: WriteSession, material, lot, initiative_stand_in, community_ref
):
    acetone = await material("Acetone")
    held = await lot(acetone.id, "A-1", "1")
    await db.commit()
    _files(initiative_stand_in, {50: "Acetone SDS", 51: "Invoice"})
    initiative_stand_in.consents.add((community_ref, "member-ref"))
    await sign_in(client)

    sheet = await client.post(
        "/api/v1/documents",
        json={
            "file_id": 50,
            "material_id": acetone.id,
            "role": "sds",
            "revised_on": "2025-04-01",
        },
    )
    on_lot = await client.post(
        "/api/v1/documents", json={"file_id": 50, "lot_id": held.id, "role": "sds"}
    )
    plain = (
        await client.post("/api/v1/documents", json={"file_id": 51, "material_id": acetone.id})
    ).json()

    assert sheet.status_code == 201
    assert (sheet.json()["role"], sheet.json()["revised_on"]) == ("sds", "2025-04-01")
    assert (on_lot.status_code, on_lot.json()["code"]) == (422, "SDS_MATERIAL_ONLY")
    assert (plain["role"], plain["revised_on"]) == (None, None)

    path = f"/api/v1/documents/{sheet.json()['id']}"
    revised = (await client.patch(path, json={"revised_on": "2026-01-15"})).json()
    assert (revised["role"], revised["revised_on"], revised["name"]) == (
        "sds",
        "2026-01-15",
        "Acetone SDS",
    )
    marked = (await client.patch(f"/api/v1/documents/{plain['id']}", json={"role": "sds"})).json()
    assert marked["role"] == "sds"
    page = (await client.get(f"/api/v1/materials/{acetone.id}")).json()
    assert (page["sds_needed"], page["sds_missing"]) == (False, False)
