import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PurchaseLineRead, PurchaseRead } from "@/api/generated/hoard.schemas";
import { material, product, productDetail, SETTINGS, variation } from "@/features/items/testing";
import { openSignedIn, signedIn } from "@/testing";

const line = (overrides: Partial<PurchaseLineRead> = {}): PurchaseLineRead => ({
  id: 9,
  item: { id: 3, kind: "material", name: "Flour", attributes: {}, archived: false },
  sku: "FL-1",
  category_id: 2,
  purchase_quantity: "1.000000",
  tracking_quantity: "453.592000",
  purchase_unit_id: 4,
  tracking_unit_id: 1,
  unit_cost: "2.000000",
  total_cost: "2.000000",
  landed_cost: "0.004409",
  received_on: null,
  lot: null,
  ...overrides,
});

const purchase = (lines: PurchaseLineRead[]): PurchaseRead => ({
  id: 5,
  code: "P-0005",
  dated_on: "2026-11-01",
  supplier_contact_id: null,
  location_id: 1,
  paid: false,
  expected_on: "2026-11-03",
  overdue: true,
  notes: "Leave at the back door",
  discount: "0.000000",
  shipping: "0.000000",
  tax: "0.000000",
  total: "20.000000",
  lines,
  created_at: "2026-11-01T09:00:00Z",
  created_by: "member-ref",
  updated_at: "2026-11-01T09:00:00Z",
  updated_by: "member-ref",
});

/** The settings, with a pound to buy by beside the gram stock is counted in. */
const WITH_POUNDS = {
  ...SETTINGS,
  "GET /api/v1/settings/units": {
    status: 200,
    data: {
      items: [
        { id: 1, name: "g", standard: "gram", measure: "mass", aliases: ["g", "grams"] },
        { id: 4, name: "lb", standard: "pound", measure: "mass", aliases: ["lb"] },
      ],
    },
  },
};

describe("PurchasePage", () => {
  it("receives part of a line on the day it arrived", async () => {
    const asked = await openSignedIn(
      "/stock/purchases/5",
      signedIn({ permissions: ["use", "costs"] }),
      {
        "GET /api/v1/purchases/5": { status: 200, data: purchase([line()]) },
        "POST /api/v1/purchases/5/lines/9/receive": {
          status: 200,
          data: purchase([
            line({ purchase_quantity: "0.559075", tracking_quantity: "253.592000" }),
            line({
              id: 10,
              purchase_quantity: "0.440925",
              tracking_quantity: "200.000000",
              received_on: "2026-11-04",
              lot: { id: 4, number: "L-7", expires_on: null, notes: null },
            }),
          ]),
        },
        ...WITH_POUNDS,
        "GET /api/v1/contacts": { status: 200, data: { items: [] } },
        "GET /api/v1/members": { status: 200, data: { items: [] } },
      }
    );

    await screen.findByRole("heading", { name: "Purchase P-0005 Overdue" });
    // Each quantity names its unit, and the line its total.
    await screen.findByRole("cell", { name: "1 lb → 453.59 g" });
    // One pound at $2: its unit cost and its total.
    expect(screen.getAllByRole("cell", { name: "$2" })).toHaveLength(2);
    await screen.findByText("$20");
    screen.getByText("Leave at the back door");
    screen.getByText(/Expected Nov 3, 2026/);
    screen.getByRole("cell", { name: "FL-1" });
    await screen.findByRole("cell", { name: "Tea" });
    fireEvent.click(screen.getByRole("button", { name: "Receive" }));
    const dialog = await screen.findByRole("dialog", { name: "Receive line" });
    fireEvent.change(within(dialog).getByLabelText("Received on"), {
      target: { value: "2026-11-04" },
    });
    fireEvent.change(within(dialog).getByLabelText("Quantity received"), {
      target: { value: "200" },
    });
    fireEvent.change(within(dialog).getByLabelText("Lot number"), { target: { value: "L-7" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Receive" }));

    await screen.findByRole("cell", { name: "L-7" });
    screen.getByRole("cell", { name: "Nov 4, 2026" });
    expect(screen.getAllByRole("button", { name: "Receive" })).toHaveLength(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    const receive = asked.find((request) => request.url?.endsWith("/receive"));
    expect(JSON.parse(receive?.data)).toEqual({
      received_on: "2026-11-04",
      quantity: "200",
      number: "L-7",
    });
  });

  it("buys a product as a material is bought, and never a bundle", async () => {
    const asked = await openSignedIn(
      "/stock/purchases/5",
      signedIn({ permissions: ["use", "costs"] }),
      {
        "GET /api/v1/purchases/5": { status: 200, data: purchase([]) },
        "GET /api/v1/materials": { status: 200, data: { items: [material()], total: 1 } },
        "GET /api/v1/products": {
          status: 200,
          data: {
            items: [
              product({ name: "Infuser" }),
              product({ id: 8, name: "Gift box", bundle: true }),
            ],
            total: 2,
          },
        },
        "GET /api/v1/products/7": {
          status: 200,
          data: productDetail({ name: "Infuser", variations: [variation()] }),
        },
        "POST /api/v1/purchases/5/lines": { status: 201, data: purchase([]) },
        ...SETTINGS,
        "GET /api/v1/contacts": { status: 200, data: { items: [] } },
        "GET /api/v1/members": { status: 200, data: { items: [] } },
      }
    );

    fireEvent.click(await screen.findByRole("button", { name: "Add a line" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a line" });
    fireEvent.click(within(dialog).getByRole("combobox", { name: "Material or product" }));
    await screen.findByRole("option", { name: /Oolong/ });
    expect(screen.queryByRole("option", { name: /Gift box/ })).toBeNull();
    // Archived items are left out until the picker's switch asks for them.
    const archived = () =>
      asked.filter((request) => request.url === "/api/v1/materials" && request.params?.archived);
    expect(archived()).toEqual([]);
    fireEvent.click(within(dialog).getByRole("switch", { name: "Include archived", hidden: true }));
    await waitFor(() => expect(archived()).not.toEqual([]));
    fireEvent.click(await screen.findByRole("option", { name: /Infuser/ }));
    fireEvent.change(within(dialog).getByLabelText("Quantity bought"), {
      target: { value: "12" },
    });
    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/products/7")).toBe(true)
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const sent = asked.find((request) => request.url === "/api/v1/purchases/5/lines");
      expect(JSON.parse(sent?.data)).toEqual({
        item_id: 20,
        purchase_quantity: "12",
        unit_cost: "0",
      });
    });
  });

  it("names a material's units, and works out a unit cost from a total", async () => {
    const asked = await openSignedIn(
      "/stock/purchases/5",
      signedIn({ permissions: ["use", "costs"] }),
      {
        "GET /api/v1/purchases/5": { status: 200, data: purchase([]) },
        "GET /api/v1/materials": { status: 200, data: { items: [material()], total: 1 } },
        "GET /api/v1/products": { status: 200, data: { items: [], total: 0 } },
        "POST /api/v1/purchases/5/lines": { status: 201, data: purchase([]) },
        ...SETTINGS,
        "GET /api/v1/contacts": { status: 200, data: { items: [] } },
        "GET /api/v1/members": { status: 200, data: { items: [] } },
      }
    );

    fireEvent.click(await screen.findByRole("button", { name: "Add a line" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a line" });
    fireEvent.click(within(dialog).getByRole("combobox", { name: "Material or product" }));
    fireEvent.click(await screen.findByRole("option", { name: /Oolong/ }));
    fireEvent.change(await within(dialog).findByLabelText("Quantity bought (g)"), {
      target: { value: "4" },
    });
    within(dialog).getByLabelText("Quantity in stock (g)");
    fireEvent.change(within(dialog).getByLabelText("Total cost"), { target: { value: "10" } });
    expect(within(dialog).getByLabelText("Cost per g")).toHaveProperty("value", "2.5");
    // A unit cost typed in works out the total instead.
    fireEvent.change(within(dialog).getByLabelText("Cost per g"), { target: { value: "3" } });
    expect(within(dialog).getByLabelText("Total cost")).toHaveProperty("value", "12");
    fireEvent.change(within(dialog).getByLabelText("Total cost"), { target: { value: "10" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const sent = asked.find((request) => request.url === "/api/v1/purchases/5/lines");
      expect(JSON.parse(sent?.data)).toEqual({
        item_id: material().id,
        purchase_quantity: "4",
        total_cost: "10",
      });
    });
  });

  it("starts a new line from what its item last cost", async () => {
    const asked = await openSignedIn(
      "/stock/purchases/5",
      signedIn({ permissions: ["use", "costs"] }),
      {
        "GET /api/v1/purchases/5": { status: 200, data: purchase([]) },
        "GET /api/v1/materials": { status: 200, data: { items: [material()], total: 1 } },
        "GET /api/v1/products": { status: 200, data: { items: [], total: 0 } },
        "GET /api/v1/purchases/last-cost": {
          status: 200,
          data: { unit_cost: "2.333333", purchase_id: 3, code: "P-0003", dated_on: "2026-10-20" },
        },
        "POST /api/v1/purchases/5/lines": { status: 201, data: purchase([]) },
        ...SETTINGS,
        "GET /api/v1/contacts": { status: 200, data: { items: [] } },
        "GET /api/v1/members": { status: 200, data: { items: [] } },
      }
    );

    fireEvent.click(await screen.findByRole("button", { name: "Add a line" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a line" });
    fireEvent.click(within(dialog).getByRole("combobox", { name: "Material or product" }));
    fireEvent.click(await screen.findByRole("option", { name: /Oolong/ }));
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Cost per g")).toHaveProperty("value", "2.33")
    );
    within(dialog).getByText(/What it cost on P-0003, on Oct 20, 2026/);
    fireEvent.change(within(dialog).getByLabelText("Quantity bought (g)"), {
      target: { value: "3" },
    });
    expect(within(dialog).getByLabelText("Total cost")).toHaveProperty("value", "7");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const sent = asked.find((request) => request.url === "/api/v1/purchases/5/lines");
      // Left as it was filled in, the cost goes as exactly as it was kept.
      expect(JSON.parse(sent?.data)).toEqual({
        item_id: material().id,
        purchase_quantity: "3",
        unit_cost: "2.333333",
      });
    });
  });

  it("adds a material from the search and picks it", async () => {
    const rooibos = { ...material({ id: 12, name: "Rooibos" }), stock: [], lots: [] };
    const asked = await openSignedIn(
      "/stock/purchases/5",
      signedIn({ permissions: ["use", "costs"] }),
      {
        "GET /api/v1/purchases/5": { status: 200, data: purchase([]) },
        "GET /api/v1/materials": { status: 200, data: { items: [], total: 0 } },
        "GET /api/v1/products": { status: 200, data: { items: [], total: 0 } },
        "POST /api/v1/materials": { status: 201, data: rooibos },
        "POST /api/v1/purchases/5/lines": { status: 201, data: purchase([]) },
        ...SETTINGS,
        "GET /api/v1/contacts": { status: 200, data: { items: [] } },
        "GET /api/v1/members": { status: 200, data: { items: [] } },
      }
    );

    fireEvent.click(await screen.findByRole("button", { name: "Add a line" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a line" });
    fireEvent.click(within(dialog).getByRole("combobox", { name: "Material or product" }));
    fireEvent.change(await screen.findByPlaceholderText("Search"), {
      target: { value: "Rooibos" },
    });
    fireEvent.click(await screen.findByRole("option", { name: "Add “Rooibos”" }));
    // A purchase buys either kind, so the search asks which.
    await screen.findByText("Add “Rooibos” as a:");
    fireEvent.click(screen.getByRole("button", { name: "Material" }));
    const adding = await screen.findByRole("dialog", { name: "Add material" });
    expect(within(adding).getByLabelText("Name")).toHaveProperty("value", "Rooibos");
    // It opens above the line's dialog, which takes no clicks from it: its
    // words loading the first time it opens leave the page where it was.
    await waitFor(() => expect(adding.style.pointerEvents).not.toBe("none"));
    fireEvent.click(within(adding).getByRole("combobox", { name: "Counted in" }));
    fireEvent.click(await screen.findByRole("option", { name: /^g/ }));
    fireEvent.click(within(adding).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add material" })).toBeNull());
    // Picked, with its units.
    within(dialog).getByText("Rooibos");
    fireEvent.change(within(dialog).getByLabelText("Quantity bought (g)"), {
      target: { value: "100" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => {
      const sent = asked.find((request) => request.url === "/api/v1/purchases/5/lines");
      expect(JSON.parse(sent?.data)).toMatchObject({ item_id: 12, purchase_quantity: "100" });
    });
  });

  it("moves a received line's day, and the day the purchase is expected", async () => {
    const received = line({
      received_on: "2026-11-04",
      lot: { id: 4, number: "L-7", expires_on: null, notes: null },
    });
    const asked = await openSignedIn(
      "/stock/purchases/5",
      signedIn({ permissions: ["use", "costs"] }),
      {
        "GET /api/v1/purchases/5": { status: 200, data: purchase([received]) },
        "PATCH /api/v1/purchases/5/lines/9": { status: 200, data: purchase([received]) },
        "PATCH /api/v1/purchases/5": { status: 200, data: purchase([received]) },
        ...SETTINGS,
        "GET /api/v1/contacts": { status: 200, data: { items: [] } },
        "GET /api/v1/members": { status: 200, data: { items: [] } },
      }
    );

    fireEvent.keyDown(await screen.findByRole("button", { name: "Actions for Flour" }), {
      key: "Enter",
    });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Edit" }));
    const editLine = await screen.findByRole("dialog", { name: "Edit line" });
    fireEvent.change(within(editLine).getByLabelText("Received on"), {
      target: { value: "2026-11-06" },
    });
    fireEvent.click(within(editLine).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const edit = await screen.findByRole("dialog", { name: "Edit purchase" });
    fireEvent.change(within(edit).getByLabelText("Expected"), { target: { value: "" } });
    fireEvent.change(within(edit).getByLabelText("Notes"), { target: { value: " " } });
    fireEvent.click(within(edit).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    const [moved, changed] = asked.filter((request) => request.method === "patch");
    expect(JSON.parse(moved?.data)).toEqual({ received_on: "2026-11-06", unit_cost: "2.000000" });
    expect(JSON.parse(changed?.data)).toMatchObject({ expected_on: null, notes: null });
  });
});
