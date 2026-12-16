import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { KitRead, UsePreview, UseRead, UseSummary } from "@/api/generated/hoard.schemas";
import { today } from "@/features/adjustments/labels";
import { SETTINGS } from "@/features/items/testing";
import { openSignedIn, signedIn } from "@/testing";

// The pickers scroll the option they mark into view, which jsdom can't.
Element.prototype.scrollIntoView ??= () => {};

const WAX = { id: 5, kind: "material", name: "Hard wax", attributes: {}, archived: false } as const;
const STRIPS = {
  id: 6,
  kind: "material",
  name: "Strips",
  attributes: {},
  archived: false,
} as const;

const BRAZILIAN: KitRead = {
  id: 7,
  name: "Brazilian wax",
  notes: null,
  status: "active",
  lines: [
    {
      item: WAX,
      unit_id: 1,
      written: "25.000000",
      amount: "25.000000",
      ratio: "6.250000",
      tracking_unit_id: 1,
      quantity: "25.000000",
      percent: null,
      on_hand: "400.000000",
      cost: { amount: "0.500000", last_known: false },
    },
    {
      item: STRIPS,
      unit_id: 1,
      written: "4.000000",
      amount: "4.000000",
      ratio: "1.000000",
      tracking_unit_id: 1,
      quantity: "4.000000",
      percent: null,
      on_hand: "0.000000",
      cost: { amount: null, last_known: false },
    },
  ],
  cost: { labour: null, total: "0.500000", incomplete: true, unit_cost: "0.500000" },
};

const KITTING = {
  ...SETTINGS,
  "GET /api/v1/settings": {
    status: 200,
    data: { currency: "USD", auto_manufacture: "off", regimes: [], kits: true },
  },
  "GET /api/v1/kits": { status: 200, data: { items: [BRAZILIAN] } },
  "GET /api/v1/uses": { status: 200, data: { items: [], total: 0 } },
};

const LOT = {
  id: 40,
  number: "W-1",
  expires_on: "2099-01-01",
  opened_on: null,
  balance: "40.000000",
  expiry: "expiring",
} as const;

const SUMMARY: UseSummary = {
  id: 3,
  dated_on: "2026-11-30",
  location_id: 10,
  member_ref: null,
  notes: null,
  kits: [{ kit_id: 7, name: "Brazilian wax", count: 2 }],
  drawn: 1,
};

const USE: UseRead = {
  ...SUMMARY,
  initiative_id: 7,
  lines: [
    {
      item: WAX,
      kit_id: 7,
      quantity: "50.000000",
      tracking_unit_id: 1,
      lot: LOT,
      assumed: true,
    },
  ],
  cost: null,
};

describe("kits", () => {
  it("are sections of Stock only while use is recorded by kit", async () => {
    await openSignedIn("/stock/materials", signedIn(), {
      ...SETTINGS,
      "GET /api/v1/materials": { status: 200, data: { items: [], total: 0 } },
    });
    const sections = await screen.findByRole("navigation", { name: "Stock records" });
    await within(sections).findByRole("link", { name: "Materials" });
    expect(within(sections).queryByRole("link", { name: "Kits" })).toBeNull();
  });

  it("list what each uses and costs, and a new one is added", async () => {
    const asked = await openSignedIn("/stock/kits", signedIn({ permissions: ["use", "costs"] }), {
      ...KITTING,
      "POST /api/v1/kits": {
        status: 201,
        data: { ...BRAZILIAN, id: 8, name: "Dermaplaning" },
      },
      "GET /api/v1/kits/8": {
        status: 200,
        data: { ...BRAZILIAN, id: 8, name: "Dermaplaning", lines: [] },
      },
      "GET /api/v1/uses?kit_id=8&limit=10": { status: 200, data: { items: [], total: 0 } },
    });

    const sections = await screen.findByRole("navigation", { name: "Stock records" });
    within(sections).getByRole("link", { name: "Used" });
    const row = (await screen.findByRole("link", { name: "Brazilian wax" })).closest("tr");
    within(row as HTMLElement).getByText("2 items");
    within(row as HTMLElement).getByText("Incomplete");

    fireEvent.click(screen.getByRole("button", { name: "Add a kit" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a kit" });
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Dermaplaning" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const made = asked.find(
        (request) => request.method === "post" && request.url === "/api/v1/kits"
      );
      expect(JSON.parse(made?.data ?? "{}")).toEqual({
        name: "Dermaplaning",
        notes: null,
        lines: [],
      });
    });
  });

  it("are recorded used with a tally, showing what it draws first", async () => {
    const preview: UsePreview = {
      dated_on: today(),
      location_id: 10,
      lines: [{ ...USE.lines[0], lots: [LOT] }],
    };
    const asked = await openSignedIn("/stock/uses", signedIn(), {
      ...KITTING,
      "POST /api/v1/uses/preview": { status: 200, data: preview },
      "POST /api/v1/uses": { status: 201, data: USE },
      "GET /api/v1/uses/3": { status: 200, data: USE },
    });

    fireEvent.click(await screen.findByRole("button", { name: "Record what was used" }));
    const dialog = await screen.findByRole("dialog", { name: "Record what was used" });
    const more = await within(dialog).findByRole("button", { name: "One more Brazilian wax" });
    fireEvent.click(more);
    fireEvent.click(more);
    expect(within(dialog).getByLabelText<HTMLInputElement>("How many Brazilian wax").value).toBe(
      "2"
    );
    // What it draws: the wax, from a lot that expires soon.
    await within(dialog).findByText("Expires soon");
    within(dialog).getByText("50 g");
    fireEvent.click(within(dialog).getByRole("button", { name: "Record" }));

    await waitFor(() => {
      const recorded = asked.find(
        (request) => request.method === "post" && request.url === "/api/v1/uses"
      );
      expect(JSON.parse(recorded?.data ?? "{}")).toEqual({
        dated_on: today(),
        location_id: null,
        kits: [{ kit_id: 7, count: 2 }],
        extras: [],
        lots: [],
        member_ref: null,
        notes: null,
      });
    });
    await screen.findByRole("heading", { level: 2, name: /^Used on / });
  });

  it("uses are deleted from their page, putting back what they drew", async () => {
    const asked = await openSignedIn("/stock/uses/3", signedIn(), {
      ...KITTING,
      "GET /api/v1/uses/3": { status: 200, data: USE },
      "DELETE /api/v1/uses/3": { status: 204, data: null },
    });

    await screen.findByRole("heading", { level: 2, name: /^Used on / });
    screen.getByText("2 × Brazilian wax");
    within(screen.getByRole("link", { name: "W-1" }).closest("tr") as HTMLElement).getByText(
      "Assumed"
    );

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete" }));

    await waitFor(() =>
      expect(
        asked.some((request) => request.method === "delete" && request.url === "/api/v1/uses/3")
      ).toBe(true)
    );
  });
});
