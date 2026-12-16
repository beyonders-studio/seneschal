import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { type Answer, openSignedIn, signedIn } from "@/testing";

// The kit's options scroll themselves into view, which jsdom cannot.
Element.prototype.scrollIntoView ??= () => {};
// The contact picker measures itself, which jsdom has nothing to do with.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

/** What Settings reads: one of each kind of setting. */
const SETTINGS: Record<string, Answer> = {
  "GET /api/v1/settings": { status: 200, data: { currency: "EUR", warn_days: 30 } },
  "GET /api/v1/settings/units": {
    status: 200,
    data: {
      items: [
        { id: 1, name: "kg", standard: "kilogram", measure: "mass", aliases: ["kg", "kilo"] },
        { id: 2, name: "Jar", standard: null, measure: null, aliases: [] },
      ],
    },
  },
  "GET /api/v1/settings/categories": {
    status: 200,
    data: {
      items: [
        {
          id: 2,
          kind: "material",
          name: "Tea",
          picking: "earliest_expiry",
          default_type_id: 31,
          warn_days: null,
          needs_sds: false,
        },
      ],
    },
  },
  "GET /api/v1/settings/types": {
    status: 200,
    data: {
      items: [
        { id: 30, kind: "material", name: null, shape: "ingredient", is_default: true },
        { id: 31, kind: "material", name: "Tins", shape: "packaging", is_default: false },
        { id: 32, kind: "product", name: null, shape: "made", is_default: true },
      ],
    },
  },
  "GET /api/v1/settings/locations": {
    status: 200,
    data: {
      items: [
        { id: 3, name: null, main: true, contact_id: 11, consignee: false },
        { id: 4, name: "Back room", main: false, contact_id: null, consignee: false },
        { id: 6, name: "Gift shop", main: false, contact_id: 12, consignee: true },
      ],
    },
  },
  "GET /api/v1/contacts": {
    status: 200,
    data: {
      items: [
        { id: 11, name: "Corner shop", is_organization: true },
        { id: 12, name: "Storehouse", is_organization: true },
      ],
    },
  },
  "GET /api/v1/settings/reasons": {
    status: 200,
    data: {
      items: [
        { id: 5, key: null, name: "Spilled" },
        { id: 7, key: "personal_use", name: null },
      ],
    },
  },
  "GET /api/v1/holds/reasons": {
    status: 200,
    data: {
      items: [
        { id: 9, key: "curing", name: null },
        { id: 10, key: null, name: "Mould" },
      ],
    },
  },
  "GET /api/v1/properties": {
    status: 200,
    data: {
      items: [
        {
          id: 8,
          kind: "material",
          name: "Grade",
          type: "select",
          options: [{ value: "first", label: "First", color: "#22C55E" }],
          currency: null,
          counter: null,
        },
      ],
    },
  },
};

/** Opens the first row menu of `name` and chooses `action`. */
const choose = async (name: string, action: string) => {
  const [menu] = await screen.findAllByRole("button", { name: `Actions for ${name}` });
  fireEvent.keyDown(menu, { key: "Enter" });
  fireEvent.click(await screen.findByRole("menuitem", { name: action }));
};

const sent = (asked: { method?: string; url?: string; data?: string }[], method: string) =>
  asked.find(
    (request) => request.method === method && request.url?.startsWith("/api/v1/properties/")
  );

describe("Settings", () => {
  it("shows a member the settings without a way to change them", async () => {
    await openSignedIn("/settings/catalogue", signedIn({ page: "settings" }), SETTINGS);

    await screen.findByText("kilogram");
    screen.getByText("Jar");
    await screen.findByText("Tea");
    expect(screen.getByRole("combobox", { name: "Which lot of Tea goes first" })).toHaveProperty(
      "disabled",
      true
    );
    expect(screen.queryByRole("button", { name: "Add unit" })).toBeNull();
    expect(screen.queryByRole("button", { name: /kg/ })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Properties" })).toBeNull();

    fireEvent.click(screen.getByRole("link", { name: "Places and reasons" }));
    await screen.findByText("Main location");
    screen.getByText("Back room");
    await screen.findByText("Spilled");
    screen.getByText("Personal use");
    await screen.findByText("Curing");
    screen.getByText("Mould");
    await screen.findByText("Corner shop");
    expect(screen.queryByRole("combobox", { name: "Contact for Back room" })).toBeNull();
    // A consignee's location is marked, and the mark isn't changed here.
    within(screen.getByText("Gift shop").closest("tr") as HTMLElement).getByText("Consignee");
    expect(screen.queryByRole("switch")).toBeNull();

    fireEvent.click(screen.getByRole("link", { name: "Money" }));
    await screen.findByText("Euro (EUR)");
    expect(screen.queryByLabelText("Currency code")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Labour rate" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Overhead" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Purchase tax" })).toBeNull();
  });

  it("shows the labour rate to a member who sees costs", async () => {
    await openSignedIn(
      "/settings/money",
      signedIn({ page: "settings", permissions: ["use", "costs"] }),
      {
        ...SETTINGS,
        "GET /api/v1/settings": {
          status: 200,
          data: { currency: "EUR", labour_rate: "20.000000" },
        },
      }
    );

    await screen.findByText("€20");
    expect(screen.queryByLabelText("Per hour")).toBeNull();
  });

  it("lets an admin who sees costs set the labour rate", async () => {
    const rated = {
      ...SETTINGS,
      "GET /api/v1/settings": { status: 200, data: { currency: "EUR", labour_rate: "20.000000" } },
      "PATCH /api/v1/settings": { status: 200, data: { currency: "EUR", labour_rate: "22.5" } },
    };
    const asked = await openSignedIn(
      "/settings/money",
      signedIn({ page: "settings", admin: true, permissions: ["use", "costs"] }),
      rated
    );
    // The form is drawn again once the rate loads, and Settings is held back
    // while its sections load their words, so each step finds it afresh and
    // waits for it to show.
    const rate = () => screen.getByLabelText("Per hour");
    await waitFor(() => expect(rate()).toHaveProperty("value", "20"));
    fireEvent.change(rate(), { target: { value: "22.5" } });
    await waitFor(() => expect(rate()).toHaveProperty("value", "22.5"));
    fireEvent.click(
      await within(rate().closest("form") as HTMLElement).findByRole("button", { name: "Save" })
    );
    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "patch" && request.url === "/api/v1/settings")
          ?.data
      ).toBe(JSON.stringify({ labour_rate: "22.5" }))
    );
  });

  it("shows the overhead to an admin who sees costs", async () => {
    await openSignedIn(
      "/settings/money",
      signedIn({ page: "settings", admin: true, permissions: ["use", "costs"] }),
      {
        ...SETTINGS,
        "GET /api/v1/settings": { status: 200, data: { currency: "EUR", overhead: "12.5" } },
      }
    );

    await waitFor(() => expect(screen.getByLabelText("Percent")).toHaveProperty("value", "12.5"));
    expect(screen.getByLabelText("Currency code")).toHaveProperty("value", "EUR");
  });

  it("shows a member who sees costs whether purchase tax counts in cost", async () => {
    await openSignedIn(
      "/settings/money",
      signedIn({ page: "settings", permissions: ["use", "costs"] }),
      {
        ...SETTINGS,
        "GET /api/v1/settings": {
          status: 200,
          data: { currency: "EUR", purchase_tax_in_cost: true },
        },
      }
    );

    const counted = await screen.findByRole("switch", { name: "Purchase tax counts in cost" });
    expect(counted.getAttribute("aria-checked")).toBe("true");
    expect(counted).toHaveProperty("disabled", true);
  });

  it("lets an admin who sees costs count purchase tax in cost", async () => {
    const asked = await openSignedIn(
      "/settings/money",
      signedIn({ page: "settings", admin: true, permissions: ["use", "costs"] }),
      {
        ...SETTINGS,
        "GET /api/v1/settings": {
          status: 200,
          data: { currency: "EUR", purchase_tax_in_cost: false },
        },
        "PATCH /api/v1/settings": {
          status: 200,
          data: { currency: "EUR", purchase_tax_in_cost: true },
        },
      }
    );

    const counted = await screen.findByRole("switch", { name: "Purchase tax counts in cost" });
    expect(counted.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(counted);
    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "patch" && request.url === "/api/v1/settings")
          ?.data
      ).toBe(JSON.stringify({ purchase_tax_in_cost: true }))
    );
  });

  it("lets an admin keep each kind's types and name a category's default type", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "POST /api/v1/settings/types": {
          status: 201,
          data: {
            id: 33,
            kind: "material",
            name: "Labels",
            shape: "ingredient",
            is_default: false,
          },
        },
        "PATCH /api/v1/settings/types/31": { status: 200, data: {} },
        "PATCH /api/v1/settings/categories/2": { status: 200, data: {} },
      }
    );

    // Each kind's default type is named in the reader's words, and stays.
    await screen.findByRole("button", { name: "Actions for Made" });
    expect(screen.getAllByText("Default")).toHaveLength(2);
    const [menu] = await screen.findAllByRole("button", { name: "Actions for Ingredient" });
    fireEvent.keyDown(menu, { key: "Enter" });
    await screen.findByRole("menuitem", { name: "Rename" });
    expect(screen.queryByRole("menuitem", { name: "Delete" })).toBeNull();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });

    // Another type is added with a name, and starts from one of its kind's shapes.
    fireEvent.click(screen.getByRole("button", { name: "Add material type" }));
    fireEvent.change(await screen.findByLabelText("Type"), { target: { value: "Labels" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "post" && request.url?.endsWith("/types"))?.data
      ).toBe(JSON.stringify({ kind: "material", name: "Labels" }))
    );
    fireEvent.click(screen.getByRole("combobox", { name: "Page Tins starts from" }));
    fireEvent.click(await screen.findByRole("option", { name: "Ingredient" }));
    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "patch" && request.url?.endsWith("/types/31"))
          ?.data
      ).toBe(JSON.stringify({ shape: "ingredient" }))
    );

    const preferred = screen.getByRole("combobox", { name: "Type a new record in Tea takes" });
    within(preferred).getByText("Tins");
    fireEvent.click(preferred);
    fireEvent.click(await screen.findByRole("option", { name: "No default type" }));
    await waitFor(() =>
      expect(
        asked.find(
          (request) => request.method === "patch" && request.url?.endsWith("/categories/2")
        )?.data
      ).toBe(JSON.stringify({ default_type_id: null }))
    );
  });

  it("lets an admin add to them", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "POST /api/v1/settings/units": { status: 201, data: { id: 6, name: "box" } },
      }
    );

    fireEvent.click(await screen.findByRole("button", { name: "Add unit" }));
    fireEvent.change(await screen.findByLabelText("Unit"), { target: { value: " box " } });
    fireEvent.click(await screen.findByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByLabelText("Unit")).toBeNull());
    const added = asked.find(
      (request) => request.url === "/api/v1/settings/units" && request.method === "post"
    );
    expect(JSON.parse(added?.data)).toEqual({ name: "box" });
  });

  it("keeps the dialog open with the reason a name was refused", async () => {
    await openSignedIn("/settings/catalogue", signedIn({ page: "settings", admin: true }), {
      ...SETTINGS,
      "POST /api/v1/settings/units": { status: 409, data: { code: "NAME_TAKEN" } },
    });

    fireEvent.click(await screen.findByRole("button", { name: "Add unit" }));
    fireEvent.change(await screen.findByLabelText("Unit"), { target: { value: "kg" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("That name is already used.");
  });

  it("lets an admin add an option to a select", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/properties/8": { status: 200, data: {} },
      }
    );

    const properties = await screen.findByRole("region", { name: "Properties" });
    within(properties).getByRole("heading", { name: "Lots" });
    await choose("Grade", "Options");
    const dialog = await screen.findByRole("dialog", { name: "Options of Grade" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add option" }));
    const [, added] = within(dialog).getAllByLabelText("Option label");
    fireEvent.change(added, { target: { value: "Second grade" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(JSON.parse(sent(asked, "patch")?.data ?? "")).toEqual({
      options: [
        { value: "first", label: "First", color: "#22C55E" },
        { value: "second_grade", label: "Second grade", color: null },
      ],
    });
  });

  it("asks an admin before deleting a property", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "DELETE /api/v1/properties/8": { status: 204 },
      }
    );

    await choose("Grade", "Delete");
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));

    await waitFor(() => expect(sent(asked, "delete")).toBeDefined());
  });

  it("lets an admin pick which lot of a category goes first", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings/categories/2": {
          status: 200,
          data: { id: 2, kind: "material", name: "Tea", picking: "first_in" },
        },
      }
    );

    fireEvent.keyDown(
      await screen.findByRole("combobox", { name: "Which lot of Tea goes first" }),
      { key: "Enter" }
    );
    fireEvent.click(await screen.findByRole("option", { name: "First in, first out" }));

    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/settings/categories/2")).toBe(true)
    );
    const changed = asked.find((request) => request.url === "/api/v1/settings/categories/2");
    expect(JSON.parse(changed?.data ?? "")).toEqual({ picking: "first_in" });
  });

  it("lets an admin set how many days ahead lots are flagged as expiring soon", async () => {
    const asked = await openSignedIn(
      "/settings/general",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings": { status: 200, data: { currency: "EUR", warn_days: 45 } },
      }
    );
    const days = () => screen.getByLabelText("Days ahead");
    await waitFor(() => expect(days()).toHaveProperty("value", "30"));
    fireEvent.change(days(), { target: { value: "45" } });
    fireEvent.click(
      await within(days().closest("form") as HTMLElement).findByRole("button", { name: "Save" })
    );

    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "patch" && request.url === "/api/v1/settings")
          ?.data
      ).toBe(JSON.stringify({ warn_days: 45 }))
    );
  });

  it("lets an admin pick when a category's lots are flagged as expiring soon", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings/categories/2": {
          status: 200,
          data: { id: 2, kind: "material", name: "Tea", warn_days: 60 },
        },
      }
    );

    const choice = await screen.findByRole("combobox", {
      name: "When Tea's lots are flagged as expiring soon",
    });
    expect(choice.textContent).toContain("Default (30 days ahead)");
    fireEvent.keyDown(choice, { key: "Enter" });
    fireEvent.click(await screen.findByRole("option", { name: "60 days ahead" }));

    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/settings/categories/2")).toBe(true)
    );
    const changed = asked.find((request) => request.url === "/api/v1/settings/categories/2");
    expect(JSON.parse(changed?.data ?? "")).toEqual({ warn_days: 60 });
  });

  it("lets an admin turn off what this business doesn't do", async () => {
    const asked = await openSignedIn(
      "/settings/general",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings": {
          status: 200,
          data: { currency: "EUR", warn_days: 30, making: false, selling: true },
        },
      }
    );

    const making = await screen.findByRole("switch", { name: "Making things" });
    expect(making.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(making);

    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "patch" && request.url === "/api/v1/settings")
          ?.data
      ).toBe(JSON.stringify({ making: false }))
    );
  });

  it("hides the settings of making and selling where they are off", async () => {
    await openSignedIn("/settings/catalogue", signedIn({ page: "settings", admin: true }), {
      ...SETTINGS,
      "GET /api/v1/settings": {
        status: 200,
        data: { currency: "EUR", warn_days: 30, making: false, selling: false },
      },
    });

    await screen.findByRole("heading", { name: "Material categories" });
    await waitFor(() =>
      expect(screen.queryByRole("heading", { name: "Product categories" })).toBeNull()
    );

    // Without stores, their group holds only the tasks.
    fireEvent.click(screen.getByRole("link", { name: "Tasks" }));
    await screen.findByRole("heading", { name: "Tasks" });
    expect(screen.queryByRole("heading", { name: "Stores" })).toBeNull();
  });

  it("lets an admin say a category's materials need a safety data sheet", async () => {
    const asked = await openSignedIn(
      "/settings/catalogue",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings/categories/2": {
          status: 200,
          data: { id: 2, kind: "material", name: "Tea", needs_sds: true },
        },
      }
    );

    fireEvent.keyDown(
      await screen.findByRole("combobox", {
        name: "Whether Tea's materials need a safety data sheet",
      }),
      { key: "Enter" }
    );
    fireEvent.click(await screen.findByRole("option", { name: "Needs a safety data sheet" }));

    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/settings/categories/2")).toBe(true)
    );
    const changed = asked.find((request) => request.url === "/api/v1/settings/categories/2");
    expect(JSON.parse(changed?.data ?? "")).toEqual({ needs_sds: true });
  });

  it("lets an admin flag safety data sheets due for review", async () => {
    const asked = await openSignedIn(
      "/settings/general",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings": { status: 200, data: { currency: "EUR", sds_review_years: 3 } },
      }
    );

    const review = await screen.findByRole("combobox", {
      name: "Flag a safety data sheet as due for review",
    });
    expect(review.textContent).toContain("Never");
    fireEvent.keyDown(review, { key: "Enter" });
    fireEvent.click(await screen.findByRole("option", { name: "3 years after its revision" }));

    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "patch" && request.url === "/api/v1/settings")
          ?.data
      ).toBe(JSON.stringify({ sds_review_years: 3 }))
    );
  });

  it("lets an admin pick the contact holding a location's address", async () => {
    const asked = await openSignedIn(
      "/settings/places",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings/locations/4": {
          status: 200,
          data: { id: 4, name: "Back room", main: false, contact_id: 12 },
        },
      }
    );

    fireEvent.click(await screen.findByRole("combobox", { name: "Contact for Back room" }));
    fireEvent.click(await screen.findByRole("option", { name: "Storehouse" }));

    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/settings/locations/4")).toBe(true)
    );
    const changed = asked.find((request) => request.url === "/api/v1/settings/locations/4");
    expect(JSON.parse(changed?.data ?? "")).toEqual({ name: "Back room", contact_id: 12 });
  });

  it("lets an admin mark a location with a contact a consignee's", async () => {
    const asked = await openSignedIn(
      "/settings/places",
      signedIn({ page: "settings", admin: true }),
      {
        ...SETTINGS,
        "PATCH /api/v1/settings/locations/6": {
          status: 200,
          data: { id: 6, name: "Gift shop", main: false, contact_id: 12, consignee: false },
        },
      }
    );

    // A location naming no contact can't be one yet, and the main location never is.
    expect(
      await screen.findByRole("switch", { name: "Back room is a consignee's" })
    ).toHaveProperty("disabled", true);
    expect(screen.queryByRole("switch", { name: "Main location is a consignee's" })).toBeNull();
    fireEvent.click(screen.getByRole("switch", { name: "Gift shop is a consignee's" }));

    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/settings/locations/6")).toBe(true)
    );
    const changed = asked.find((request) => request.url === "/api/v1/settings/locations/6");
    expect(JSON.parse(changed?.data ?? "")).toEqual({ name: "Gift shop", consignee: false });
  });
});
