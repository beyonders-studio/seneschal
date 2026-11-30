import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { SetupsRead } from "@/api/generated/hoard.schemas";
import { SETTINGS } from "@/features/items/testing";
import { openSignedIn, signedIn } from "@/testing";

const offered = (added: boolean, started = false): SetupsRead => ({
  setups: [
    { key: "bakery_food", added: false, words: ["units.case"], questions: [] },
    { key: "cosmetics_soap", added: false, words: ["hold_reasons.curing"], questions: [] },
    {
      key: "crafts_assembly",
      added: false,
      words: ["base_word", "recipe_word", "types.merch", "types.component"],
      questions: [],
    },
    { key: "drinks", added, words: ["units.bottle_750ml", "reasons.spill"], questions: [] },
    { key: "restaurant_bar", added: false, words: ["reasons.sent_back"], questions: [] },
    {
      key: "esthetics_skin_care",
      added: false,
      words: ["reasons.given_as_sample"],
      questions: [
        { key: "records_use", default: true, after: null },
        // A question asked only after a yes to the one before.
        { key: "follows_records_use", default: true, after: "records_use" },
        { key: "sells_retail", default: false, after: null },
      ],
    },
  ],
  started,
});

const answers = (setups: SetupsRead) => ({
  ...SETTINGS,
  "GET /api/v1/materials": { status: 200, data: { items: [], total: 0 } },
  "GET /api/v1/setups": { status: 200, data: setups },
  "POST /api/v1/setups/drinks/add": { status: 200, data: offered(true).setups[3] },
  "POST /api/v1/setups/crafts_assembly/add": { status: 200, data: offered(false).setups[2] },
  "POST /api/v1/setups/blank": { status: 200, data: offered(false, true) },
  "POST /api/v1/setups/esthetics_skin_care/add": { status: 200, data: offered(true).setups[5] },
});

// The list scrolls the option it marks into view, which jsdom can't.
Element.prototype.scrollIntoView ??= () => {};

const admin = signedIn({ admin: true });
const QUESTION = "What kind of business is this?";

async function open() {
  await screen.findByRole("heading", { name: QUESTION });
  fireEvent.keyDown(screen.getByRole("combobox", { name: "Kind of business" }), { key: "Enter" });
  return screen.findAllByRole("option");
}

async function choose(industry: string) {
  await screen.findByRole("heading", { name: QUESTION });
  const start = screen.getByRole("button", { name: "Start" });
  expect(start).toHaveProperty("disabled", true);
  await open();
  fireEvent.click(screen.getByRole("option", { name: industry }));
  fireEvent.click(start);
}

describe("IndustryPicker", () => {
  it("lists each industry Hoard has a setup for, and something else", async () => {
    await openSignedIn("/stock/materials", admin, answers(offered(false)));

    const options = await open();

    expect(options.map((option) => option.textContent)).toEqual([
      "Bakery and food",
      "Cosmetics and soap",
      "Crafts and assembly",
      "Tea, coffee and drinks",
      "Restaurant, café and bar",
      "Esthetics and skin care",
      "Something else",
    ]);
  });

  it("adds the industry's setup in the admin's words", async () => {
    const asked = await openSignedIn("/stock/materials", admin, answers(offered(false)));

    await choose("Tea, coffee and drinks");

    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "post" && request.url?.includes("setups"))?.data
      ).toBe(
        JSON.stringify({
          words: { "units.bottle_750ml": "Bottle, 750 mL", "reasons.spill": "Spill" },
          answers: {},
        })
      )
    );
  });

  it("adds crafts and assembly, which calls recipes bills of materials", async () => {
    const asked = await openSignedIn("/stock/materials", admin, answers(offered(false)));

    await choose("Crafts and assembly");

    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "post" && request.url?.includes("setups"))?.data
      ).toBe(
        JSON.stringify({
          words: {
            base_word: "sub-assembly",
            recipe_word: "bill of materials",
            "types.merch": "Merch",
            "types.component": "Component",
          },
          answers: {},
        })
      )
    );
  });

  it("asks a setup's questions in a wizard, skipping one that follows a no", async () => {
    const asked = await openSignedIn("/stock/materials", admin, answers(offered(false)));

    await choose("Esthetics and skin care");

    const wizard = await screen.findByRole("dialog", {
      name: "Set Hoard up for Esthetics and skin care",
    });
    // The first question offers its default, yes; answered no, the one
    // following it is skipped.
    const first = within(wizard).getByRole("radiogroup", {
      name: "Record what each treatment uses?",
    });
    expect(within(first).getByRole("radio", { name: /^Yes/ }).getAttribute("aria-checked")).toBe(
      "true"
    );
    fireEvent.click(within(first).getByRole("radio", { name: /^No/ }));
    fireEvent.click(within(wizard).getByRole("button", { name: "Next" }));
    const retail = within(wizard).getByRole("radiogroup", { name: "Do you sell retail products?" });
    fireEvent.click(within(retail).getByRole("radio", { name: /^Yes/ }));
    fireEvent.click(within(wizard).getByRole("button", { name: "Start" }));

    await waitFor(() =>
      expect(
        asked.find((request) => request.method === "post" && request.url?.includes("esthetics"))
          ?.data
      ).toBe(
        JSON.stringify({
          words: { "reasons.given_as_sample": "Given as a sample" },
          answers: { records_use: false, sells_retail: true },
        })
      )
    );
  });

  it("starts blank for something else", async () => {
    const asked = await openSignedIn("/stock/materials", admin, answers(offered(false)));

    await choose("Something else");

    await waitFor(() =>
      expect(
        asked.some((request) => request.method === "post" && request.url === "/api/v1/setups/blank")
      ).toBe(true)
    );
    expect(asked.some((request) => request.url?.endsWith("/add"))).toBe(false);
  });

  it("is not asked of a member", async () => {
    const asked = await openSignedIn("/stock/materials", signedIn(), answers(offered(false)));

    await screen.findByRole("heading", { level: 1 });
    expect(asked.some((request) => request.url === "/api/v1/setups")).toBe(false);
    expect(screen.queryByRole("heading", { name: QUESTION })).toBeNull();
  });

  it.each([
    ["once the organization has begun", offered(false, true)],
    ["once a setup is added", offered(true)],
  ])("is not asked %s", async (_when, setups) => {
    const asked = await openSignedIn("/stock/materials", admin, answers(setups));

    await waitFor(() =>
      expect(asked.some((request) => request.url === "/api/v1/setups")).toBe(true)
    );
    expect(screen.queryByRole("heading", { name: QUESTION })).toBeNull();
  });
});
