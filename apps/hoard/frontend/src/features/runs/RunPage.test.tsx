import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { RunLineRead, RunRead } from "@/api/generated/hoard.schemas";
import { SETTINGS } from "@/features/items/testing";
import { openSignedIn, signedIn } from "@/testing";

// The list scrolls the option it marks into view, which jsdom can't.
Element.prototype.scrollIntoView ??= () => {};

const lot = { id: 4, number: "L-1", expires_on: null, balance: "10.000000" };

const line = (overrides: Partial<RunLineRead> = {}): RunLineRead => ({
  id: 9,
  item: { id: 3, kind: "material", name: "Flour", attributes: {}, archived: false },
  sku: "FL-1",
  picture_id: 12,
  unit_id: 1,
  quantity: "4.000000",
  lot: null,
  assumed: false,
  lots: [lot],
  ...overrides,
});

const run = (overrides: Partial<RunRead> = {}): RunRead => ({
  id: 5,
  code: "R-0005",
  item: { id: 8, kind: "base", name: "Dough", attributes: {}, archived: false },
  status: "in_progress",
  location_id: 1,
  initiative_id: 7,
  planned_batches: "2.000000",
  planned_quantity: "8.000000",
  actual_quantity: null,
  assignee_ref: null,
  started_on: "2026-11-02",
  timer_since: null,
  timer_seconds: 0,
  deadline_on: null,
  completed_on: null,
  uncosted: false,
  recipe_id: 2,
  recipe_changed: false,
  recipe_notes: null,
  notes: null,
  labour_minutes: null,
  made_for: null,
  expires_on: null,
  output_lot: null,
  lines: [line()],
  shipped: [],
  created_at: "2026-11-01T09:00:00Z",
  created_by: "member-ref",
  updated_at: "2026-11-01T09:00:00Z",
  updated_by: "member-ref",
  ...overrides,
});

/** A fact of the run's, its label and its value. */
const fact = (label: string) => screen.getByText(label).parentElement as HTMLElement;

const ANSWERS = {
  ...SETTINGS,
  "GET /api/v1/members": { status: 200, data: { items: [] } },
  "GET /api/v1/documents": { status: 200, data: { items: [] } },
};

describe("RunPage", () => {
  it("completes a run with what it made", async () => {
    const asked = await openSignedIn(
      "/production/runs/5",
      signedIn({ page: "production", permissions: ["use", "costs"] }),
      {
        ...ANSWERS,
        "GET /api/v1/runs/5": { status: 200, data: run() },
        "POST /api/v1/runs/5/complete": {
          status: 200,
          data: run({
            status: "completed",
            actual_quantity: "7.000000",
            completed_on: "2026-11-03",
            cost: "8.000000",
            unit_cost: "1.142857",
            output_lot: { id: 6, number: "R-0005", expires_on: null, balance: "7.000000" },
            lines: [
              line({ lot, assumed: true, lots: [], unit_cost: "2.000000", cost: "8.000000" }),
            ],
          }),
        },
      }
    );

    await screen.findByRole("heading", { name: "Run R-0005" });
    fireEvent.click(screen.getByRole("button", { name: "Complete" }));
    const dialog = await screen.findByRole("dialog", { name: "Complete run R-0005" });
    fireEvent.change(within(dialog).getByLabelText("Made"), { target: { value: "7" } });
    fireEvent.change(within(dialog).getByLabelText("Completed on"), {
      target: { value: "2026-11-03" },
    });
    fireEvent.change(within(dialog).getByLabelText("Labour minutes"), { target: { value: "90" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Complete" }));

    await screen.findByText("Assumed");
    within(fact("Materials cost")).getByText("$8");
    screen.getByText("$2 / g");
    expect(screen.getByRole("button", { name: "Reopen" })).toBeTruthy();
    const completing = asked.find((request) => request.url?.endsWith("/complete"));
    expect(JSON.parse(completing?.data)).toEqual({
      actual_quantity: "7",
      completed_on: "2026-11-03",
      labour_minutes: 90,
    });
  });

  it("splits part of a line onto another lot, and takes a line off", async () => {
    const other = { id: 7, number: "L-2", expires_on: null, balance: "3.000000" };
    const asked = await openSignedIn(
      "/production/runs/5",
      signedIn({ page: "production", permissions: ["use"] }),
      {
        ...ANSWERS,
        "GET /api/v1/runs/5": {
          status: 200,
          data: run({ lines: [line({ lot, lots: [lot, other] })] }),
        },
        "POST /api/v1/runs/5/lines/9/split": {
          status: 200,
          data: run({
            lines: [
              line({ quantity: "3.000000", lot, lots: [lot, other] }),
              line({ id: 10, quantity: "1.000000", lot: other, lots: [lot, other] }),
            ],
          }),
        },
        "DELETE /api/v1/runs/5/lines/10": {
          status: 200,
          data: run({ lines: [line({ quantity: "3.000000", lot, lots: [lot, other] })] }),
        },
      }
    );

    const menu = await screen.findByRole("button", { name: "Actions for Flour" });
    fireEvent.keyDown(menu, { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Split across lots" }));
    const dialog = await screen.findByRole("dialog", { name: "Split Flour across lots" });
    fireEvent.change(within(dialog).getByLabelText("Amount to move, g"), {
      target: { value: "1" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Split across lots" }));

    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Actions for Flour" })).toHaveLength(2)
    );
    const [, moved] = screen.getAllByRole("button", { name: "Actions for Flour" });
    const splitting = asked.find((request) => request.url?.endsWith("/split"));
    // The lot the line doesn't keep is the one offered.
    expect(JSON.parse(splitting?.data)).toEqual({ quantity: "1", lot_id: 7 });

    fireEvent.keyDown(moved as HTMLElement, { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Remove" }));
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Actions for Flour" })).toHaveLength(1)
    );
    expect(asked.some((request) => request.url?.endsWith("/lines/10"))).toBe(true);
  });

  it("adds an ingredient its recipe doesn't hold", async () => {
    const asked = await openSignedIn(
      "/production/runs/5",
      signedIn({ page: "production", permissions: ["use"] }),
      {
        ...ANSWERS,
        "GET /api/v1/runs/5": { status: 200, data: run() },
      }
    );

    fireEvent.click(await screen.findByRole("button", { name: "Add an ingredient" }));
    const dialog = await screen.findByRole("dialog", { name: "Add an ingredient" });
    within(dialog).getByText(/used only in this run/);
    // Nothing is chosen yet, so nothing can be added.
    const add = within(dialog).getByRole("button", { name: "Add an ingredient" });
    expect((add as HTMLButtonElement).disabled).toBe(true);
    expect(asked.some((request) => request.url?.endsWith("/lines"))).toBe(false);
  });

  it("warns of an uncosted run, with no costs for who does not see them", async () => {
    await openSignedIn("/production/runs/5", signedIn({ page: "production" }), {
      ...ANSWERS,
      "GET /api/v1/runs/5": {
        status: 200,
        data: run({ status: "completed", uncosted: true, actual_quantity: "8.000000" }),
      },
    });

    await screen.findByText("This run is uncosted");
    expect(screen.queryByText("Materials cost")).toBeNull();
    expect(screen.queryByText("Labour cost")).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Unit cost" })).toBeNull();
  });
});

describe("RunPage, what it shows beside", () => {
  it("shows its figures, items, notes, the order it was made for and the orders it shipped to", async () => {
    await openSignedIn(
      "/production/runs/5",
      signedIn({ page: "production", permissions: ["use", "costs"] }),
      {
        ...ANSWERS,
        "GET /api/v1/runs/5": {
          status: 200,
          data: run({
            status: "completed",
            actual_quantity: "7.000000",
            completed_on: "2026-11-03",
            cost: "8.000000",
            labour_cost: "45.000000",
            notes: "Oven 2",
            recipe_notes: "Knead, then rest.",
            made_for: { id: 31, code: "O-31" },
            output_lot: { id: 6, number: "R-0005", expires_on: null, balance: "4.000000" },
            lines: [line({ lot, lots: [], unit_cost: "0.0555", cost: "0.222000" })],
            shipped: [
              {
                id: 40,
                order: { id: 31, code: "O-31" },
                ordered_on: "2026-11-04",
                store_customer: "C-77",
                shipped_on: "2026-11-05",
                item: { id: 8, kind: "variation", name: "Bread", attributes: {}, archived: false },
                quantity: "3.000000",
                assumed: true,
                total: "15.000000",
              },
            ],
          }),
        },
      }
    );

    await screen.findByRole("heading", { name: "Run R-0005" });
    within(fact("Labour cost")).getByText("$45");
    screen.getByText("FL-1");
    expect(document.querySelector('img[src="/api/v1/items/3/picture/12"]')).toBeTruthy();
    await screen.findByText("$0.06 / g");
    screen.getByText("Oven 2");
    screen.getByText("Knead, then rest.");
    screen.getByText("Made for order");
    const shipped = screen.getByRole("heading", { name: "Orders from this batch" });
    const table = shipped.parentElement as HTMLElement;
    within(table).getByText("Customer C-77 in the store");
    within(table).getByText("$15");
    within(table).getByText("Assumed");
    expect(within(table).getByRole("link", { name: "O-31" }).getAttribute("href")).toBe(
      "/orders/31"
    );
    await screen.findByText("No documents linked yet.");
  });
});

describe("RunPage, before it is completed", () => {
  it("marks short lines and says when its recipe has changed", async () => {
    await openSignedIn("/production/runs/5", signedIn({ page: "production" }), {
      ...ANSWERS,
      "GET /api/v1/runs/5": {
        status: 200,
        data: run({ recipe_changed: true, lines: [line({ short: "1.500000" })] }),
      },
    });

    await screen.findByText("Its recipe has changed");
    screen.getByText("1.5 short");
  });

  it("times a started run, pauses it, and fills its labour in when completing it", async () => {
    // A minute counted before a pause, and running again for 64 minutes 9 seconds.
    const since = new Date(Date.now() - (64 * 60 + 9) * 1000).toISOString();
    const asked = await openSignedIn("/production/runs/5", signedIn({ page: "production" }), {
      ...ANSWERS,
      "GET /api/v1/runs/5": {
        status: 200,
        data: run({ timer_since: since, timer_seconds: 60 }),
      },
      "POST /api/v1/runs/5/timer": {
        status: 200,
        data: run({ timer_since: null, timer_seconds: 3909 }),
      },
    });

    const timer = await screen.findByRole("timer");
    expect(timer.textContent).toMatch(/^1:05:(09|1\d)$/);
    fireEvent.click(screen.getByRole("button", { name: "Complete" }));
    const dialog = await screen.findByRole("dialog", { name: "Complete run R-0005" });
    expect(within(dialog).getByLabelText<HTMLInputElement>("Labour minutes").value).toBe("65");
    fireEvent.keyDown(dialog, { key: "Escape" });

    fireEvent.click(await screen.findByRole("button", { name: "Pause" }));
    await screen.findByText("Timer paused");
    expect(screen.getByRole("timer").textContent).toBe("1:05:09");
    screen.getByRole("button", { name: "Resume" });
    const pausing = asked.find((request) => request.url?.endsWith("/timer"));
    expect(JSON.parse(pausing?.data)).toEqual({ action: "pause" });
  });
});

describe("RunDialog", () => {
  it("plans as much as one ingredient allows, with what is short", async () => {
    const flour = {
      id: 3,
      kind: "material" as const,
      name: "Flour",
      attributes: {},
      archived: false,
    };
    const salt = {
      id: 4,
      kind: "material" as const,
      name: "Salt",
      attributes: {},
      archived: false,
    };
    await openSignedIn("/production/runs", signedIn({ page: "production" }), {
      ...SETTINGS,
      "GET /api/v1/runs": { status: 200, data: { items: [], total: 0 } },
      "GET /api/v1/bases": {
        status: 200,
        data: { items: [{ id: 8, name: "Dough" }], total: 1 },
      },
      "POST /api/v1/runs/preview": {
        status: 200,
        data: {
          batches: "1.5",
          quantity: "1230.000000",
          unit_id: 1,
          lines: [
            { item: flour, unit_id: 1, quantity: "600.000000", usable: "500", short: "100.000000" },
            { item: salt, unit_id: 1, quantity: "300.000000", usable: "300", short: null },
          ],
          most_batches: "1.25",
          use: {
            item_id: 4,
            unit_id: 1,
            amount: "300.000000",
            usable: "300.000000",
            expired: "100.000000",
            most: "250.000000",
          },
        },
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "New run" }));
    const dialog = await screen.findByRole("dialog", { name: "New production run" });
    fireEvent.click(within(dialog).getByRole("combobox", { name: "What it makes" }));
    fireEvent.click(await screen.findByRole("option", { name: /Dough/ }));

    fireEvent.click(
      await within(dialog).findByRole("switch", { name: "Make as much as one ingredient allows" })
    );

    await within(dialog).findByText("100 g short");
    within(dialog).getByText("100 g past its expiry date is left out.", { exact: false });
    within(dialog).getByText("Makes 1,230 g (1.5 batches).");
    within(dialog).getByRole("button", { name: "Make the most there's enough for: 250 g" });
  });
});
