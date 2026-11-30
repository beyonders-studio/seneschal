import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ItemLotRead } from "@/api/generated/hoard.schemas";
import { today } from "@/features/adjustments/labels";
import { materialDetail, SETTINGS, stockRow } from "@/features/items/testing";
import { expiresOnceOpened } from "@/features/lots/OpenLotDialog";
import { lotRead } from "@/features/lots/testing";
import { openSignedIn, signedIn } from "@/testing";

// The pickers scroll the option they mark into view, which jsdom can't.
Element.prototype.scrollIntoView ??= () => {};

const SEALED: ItemLotRead = {
  id: 1,
  location_id: 10,
  number: "A-1",
  dated_on: "2026-11-01",
  expires_on: "2099-06-01",
  notes: null,
  balance: "5.000000",
  on_hold: false,
  expiry: null,
  opened_on: null,
  opened_from_id: null,
  properties: [],
};

const ADHESIVE = materialDetail({
  name: "Lash adhesive",
  open_days: 42,
  stock: [stockRow(10, "6.000000")],
  lots: [
    SEALED,
    {
      ...SEALED,
      id: 2,
      balance: "1.000000",
      opened_on: "2026-11-20",
      opened_from_id: 1,
      expires_on: "2027-01-01",
    },
  ],
});

const page = { ...SETTINGS, "GET /api/v1/materials/5": { status: 200, data: ADHESIVE } };

describe("opening a lot", () => {
  it("expires on the earlier of the lot's expiry and its days after opening", () => {
    expect(expiresOnceOpened("2027-06-01", "2026-11-30", 42)).toBe("2027-01-11");
    expect(expiresOnceOpened("2026-12-10", "2026-11-30", 42)).toBe("2026-12-10");
    expect(expiresOnceOpened(null, "2026-11-30", 0)).toBe("2026-11-30");
    expect(expiresOnceOpened("2027-06-01", "2026-11-30", null)).toBe("2027-06-01");
    expect(expiresOnceOpened(null, "2026-11-30", null)).toBeNull();
  });

  it("shows how long an item keeps once opened, and marks its opened lots", async () => {
    await openSignedIn("/stock/materials/5", signedIn(), page);

    await screen.findByText("6 weeks after opening");
    const [, lots] = await screen.findAllByRole("table");
    const rows = within(lots).getAllByText("A-1");
    expect(rows).toHaveLength(2);
    expect(within(rows[0].closest("tr") as HTMLElement).queryByText(/^Opened /)).toBeNull();
    within(rows[1].closest("tr") as HTMLElement).getByText(/^Opened /);
  });

  it("opens some of a sealed lot from its item's page", async () => {
    const asked = await openSignedIn("/stock/materials/5", signedIn(), {
      ...page,
      "POST /api/v1/lots/1/open": {
        status: 201,
        data: lotRead({ id: 3, number: "A-1", opened_on: today(), opened_from_id: 1 }),
      },
    });

    fireEvent.click(await screen.findByRole("button", { name: "Open a lot" }));
    const dialog = await screen.findByRole("dialog", { name: "Open a lot" });
    // Only the sealed lot is offered, so there is nothing to pick.
    expect(within(dialog).queryByRole("combobox")).toBeNull();
    within(dialog).getByText(/^Once opened, it expires on /);
    fireEvent.change(within(dialog).getByLabelText("Quantity opened"), {
      target: { value: "1" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Open" }));

    await waitFor(() => {
      const opened = asked.find((request) => request.url === "/api/v1/lots/1/open");
      expect(JSON.parse(opened?.data ?? "{}")).toEqual({ quantity: "1", opened_on: today() });
    });
  });

  it("offers no opening while Hoard is read-only", async () => {
    await openSignedIn("/stock/materials/5", signedIn({ read_only: true }), page);
    await screen.findByText("6 weeks after opening");
    expect(screen.queryByRole("button", { name: "Open a lot" })).toBeNull();
  });

  it("undoes an opened lot's opening from its page and goes back to its lot", async () => {
    const opened = lotRead({
      id: 3,
      number: "A-1",
      opened_on: "2026-11-30",
      opened_from_id: 1,
      opening_undoable: true,
    });
    const asked = await openSignedIn("/stock/lots/3", signedIn(), {
      ...SETTINGS,
      "GET /api/v1/lots/3": { status: 200, data: opened },
      "GET /api/v1/lots/1": { status: 200, data: lotRead({ id: 1, number: "A-1" }) },
      "GET /api/v1/trace/lots/3": { status: 200, data: { back: [], forward: [] } },
      "GET /api/v1/trace/lots/1": { status: 200, data: { back: [], forward: [] } },
      "DELETE /api/v1/lots/3/opening": { status: 204, data: null },
    });

    const heading = await screen.findByRole("heading", { level: 2, name: "Lot A-1" });
    within(heading.parentElement as HTMLElement).getByText(/^Opened /);
    expect(screen.getByRole("link", { name: "Opened from lot A-1" }).getAttribute("href")).toBe(
      "/stock/lots/1"
    );
    // An opened lot isn't opened again.
    expect(screen.queryByRole("button", { name: "Open a lot" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Undo opening" }));
    const confirm = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirm).getByRole("button", { name: "Undo opening" }));

    await waitFor(() =>
      expect(
        asked.some(
          (request) => request.method === "delete" && request.url === "/api/v1/lots/3/opening"
        )
      ).toBe(true)
    );
    // The lot it was opened from, which isn't an opened lot.
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Opened from lot A-1" })).toBeNull()
    );
    await screen.findByRole("heading", { level: 2, name: "Lot A-1" });
    expect(asked.some((request) => request.url === "/api/v1/lots/1")).toBe(true);
  });
});
