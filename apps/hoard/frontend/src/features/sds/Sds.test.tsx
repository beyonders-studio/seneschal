import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PurchaseRead, SdsBinderRead, SdsEntryRead } from "@/api/generated/hoard.schemas";
import { materialDetail, SETTINGS } from "@/features/items/testing";
import { openSignedIn, signedIn } from "@/testing";

// The kit's options scroll themselves into view, which jsdom cannot.
Element.prototype.scrollIntoView ??= () => {};
// The file picker measures itself, which jsdom has nothing to do with.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

/** Settings with a Chemical type of material, 33. */
const CHEMICALS = {
  ...SETTINGS,
  "GET /api/v1/settings/types": {
    status: 200,
    data: {
      items: [
        ...(SETTINGS["GET /api/v1/settings/types"].data as { items: object[] }).items,
        { id: 33, kind: "material", name: "Chemical", shape: "chemical", is_default: false },
      ],
    },
  },
};

const entry = (fields: Partial<SdsEntryRead>): SdsEntryRead => ({
  material_id: 5,
  name: "Acetone",
  status: "active",
  category_id: 2,
  tracking_unit_id: 1,
  needed: true,
  missing: false,
  old: false,
  on_hand: "2.000000",
  stocked_at: [10],
  sheets: [],
  ...fields,
});

const binder = (fields: Partial<SdsBinderRead>): SdsBinderRead => ({
  review_years: 3,
  named: true,
  items: [],
  ...fields,
});

describe("Safety data sheets", () => {
  it("shows a chemical's sheets first, and links one with the date it was revised", async () => {
    const asked = await openSignedIn("/stock/materials/5", signedIn(), {
      ...CHEMICALS,
      "GET /api/v1/materials/5": {
        status: 200,
        data: materialDetail({ name: "Acetone", type_id: 33, sds_needed: true, sds_missing: true }),
      },
      "GET /api/v1/documents": { status: 200, data: { items: [] } },
      "GET /api/v1/files": {
        status: 200,
        data: {
          items: [{ id: 50, name: "Acetone SDS", file_type: "upload", initiative_name: "Studio" }],
        },
      },
      "POST /api/v1/documents": {
        status: 201,
        data: {
          id: 7,
          file_id: 50,
          name: "Acetone SDS",
          file_type: "upload",
          role: "sds",
          revised_on: "2025-04-01",
          created_at: "2026-11-29T10:00:00Z",
          created_by: "member-ref",
        },
      },
    });

    await screen.findByText(/needs a safety data sheet and has none/);
    screen.getByText("No safety data sheet");
    fireEvent.change(screen.getByLabelText("Revised on, as the sheet says"), {
      target: { value: "2025-04-01" },
    });
    const [picker] = screen.getAllByRole("combobox", { name: "Thing" });
    fireEvent.click(picker);
    fireEvent.click(await screen.findByRole("option", { name: /Acetone SDS/ }));

    await waitFor(() => {
      const posted = asked.find(
        (each) => each.method === "post" && each.url === "/api/v1/documents"
      );
      expect(JSON.parse(String(posted?.data))).toEqual({
        file_id: 50,
        material_id: 5,
        role: "sds",
        revised_on: "2025-04-01",
      });
    });
  });

  it("lists the binder, flagging what is missing a sheet or due for review", async () => {
    await openSignedIn("/stock/sds", signedIn(), {
      ...SETTINGS,
      "GET /api/v1/sds": {
        status: 200,
        data: binder({
          items: [
            entry({ material_id: 5, name: "Acetone", missing: true }),
            entry({
              material_id: 6,
              name: "Peel",
              old: true,
              sheets: [{ id: 1, file_id: 21, name: "Peel SDS", revised_on: "2020-01-01" }],
            }),
            entry({ material_id: 7, name: "Old disinfectant", status: "archived" }),
          ],
        }),
      },
    });

    await screen.findByText("1 material needs a safety data sheet.");
    const acetone = screen.getByRole("link", { name: "Acetone" }).closest("tr") as HTMLElement;
    within(acetone).getByText("No safety data sheet");
    const peel = screen.getByRole("link", { name: "Peel" }).closest("tr") as HTMLElement;
    within(peel).getByText("Due for review");
    within(peel).getByText("Peel SDS");
    screen.getByRole("heading", { name: "No longer used" });
    screen.getByRole("link", { name: "Old disinfectant" });
    screen.getByRole("button", { name: "Print" });
  });

  it("asks to read the member's files when the binder couldn't name its sheets", async () => {
    await openSignedIn("/stock/sds", signedIn(), {
      ...SETTINGS,
      "GET /api/v1/sds": {
        status: 200,
        data: binder({
          named: false,
          items: [entry({ sheets: [{ id: 1, file_id: 21, name: null, revised_on: null }] })],
        }),
      },
    });

    await screen.findByRole("button", { name: "Ask in Initiative" });
    screen.getByText("A file you can't open");
    screen.getByText(/revision date not given/);
  });

  it("asks for a material's sheet while its purchase line is received", async () => {
    const acetone = {
      id: 3,
      kind: "material" as const,
      name: "Acetone",
      attributes: {},
      archived: false,
    };
    const purchase: PurchaseRead = {
      id: 5,
      code: "P-0005",
      dated_on: "2026-11-01",
      supplier_contact_id: null,
      location_id: 1,
      paid: false,
      expected_on: null,
      overdue: false,
      notes: null,
      lines: [
        {
          id: 9,
          item: acetone,
          sku: null,
          category_id: 2,
          purchase_quantity: "1.000000",
          tracking_quantity: "1.000000",
          purchase_unit_id: 1,
          tracking_unit_id: 1,
          received_on: null,
          lot: null,
          sds_missing: true,
        },
      ],
      created_at: "2026-11-01T09:00:00Z",
      created_by: "member-ref",
      updated_at: "2026-11-01T09:00:00Z",
      updated_by: "member-ref",
    };
    await openSignedIn("/stock/purchases/5", signedIn(), {
      ...SETTINGS,
      "GET /api/v1/purchases/5": { status: 200, data: purchase },
      "GET /api/v1/contacts": { status: 200, data: { items: [] } },
      "GET /api/v1/members": { status: 200, data: { items: [] } },
    });

    fireEvent.click(await screen.findByRole("button", { name: "Receive" }));
    const dialog = await screen.findByRole("dialog", { name: "Receive line" });
    within(dialog).getByText(/Acetone needs a safety data sheet and has none/);
    expect(
      within(dialog).getByRole("link", { name: "Link its safety data sheet" }).getAttribute("href")
    ).toBe("/stock/materials/3");
  });
});
