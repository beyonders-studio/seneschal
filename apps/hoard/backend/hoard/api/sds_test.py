"""The safety data sheet binder, each sheet named as the member may see it."""

from __future__ import annotations

from datetime import date

import httpx2

from hoard.records import (
    Category,
    CategoryKind,
    DocumentLink,
    DocumentRole,
    OrganizationSettings,
)
from seneschal_core.db import WriteSession
from seneschal_core.testing import InitiativeStandIn


def _files(initiative_stand_in: InitiativeStandIn, names: dict[int, str]) -> None:
    def read(request: httpx2.Request) -> httpx2.Response:
        file_id = int(request.url.path.rsplit("/", 1)[1])
        return httpx2.Response(
            200, json={"id": file_id, "name": names[file_id], "file_type": "pdf"}
        )

    for file_id in names:
        initiative_stand_in.routes[("GET", f"/files/{file_id}")] = read


async def _binder(db: WriteSession, material) -> tuple[int, int]:
    chemicals = Category(
        organization_id=db.organization_id,
        kind=CategoryKind.MATERIAL,
        name="Chemicals",
        needs_sds=True,
    )
    db.add(chemicals)
    db.add(OrganizationSettings(organization_id=db.organization_id, sds_review_years=3))
    await db.flush()
    peel = await material("Peel", category_id=chemicals.id)
    acetone = await material("Acetone", category_id=chemicals.id)
    db.add(
        DocumentLink(
            organization_id=db.organization_id,
            file_id=21,
            material_id=acetone.id,
            role=DocumentRole.SDS,
            revised_on=date(2020, 1, 1),
        )
    )
    await db.commit()
    return peel.id, acetone.id


async def test_the_binder_flags_a_missing_sheet_and_one_due_for_review(
    client, sign_in, db: WriteSession, material, initiative_stand_in, community_ref
):
    peel, acetone = await _binder(db, material)
    _files(initiative_stand_in, {21: "Acetone SDS"})
    initiative_stand_in.consents.add((community_ref, "member-ref"))
    await sign_in(client)

    binder = (await client.get("/api/v1/sds")).json()

    assert (binder["review_years"], binder["named"]) == (3, True)
    assert [
        (each["material_id"], each["missing"], each["old"], [s["name"] for s in each["sheets"]])
        for each in binder["entries"]
    ] == [(acetone, False, True, ["Acetone SDS"]), (peel, True, False, [])]


async def test_the_binder_lists_unnamed_sheets_until_the_member_lets_hoard_read_files(
    client, sign_in, db: WriteSession, material, initiative_stand_in
):
    _, acetone = await _binder(db, material)
    _files(initiative_stand_in, {21: "Acetone SDS"})
    await sign_in(client)

    binder = (await client.get("/api/v1/sds")).json()

    assert binder["named"] is False
    [sheet] = [each for each in binder["entries"] if each["material_id"] == acetone][0]["sheets"]
    assert (sheet["file_id"], sheet["name"], sheet["revised_on"]) == (21, None, "2020-01-01")
