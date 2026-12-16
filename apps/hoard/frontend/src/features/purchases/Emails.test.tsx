import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { EmailRead, SearchHit } from "@/api/generated/hoard.schemas";
import { openSignedIn, signedIn } from "@/testing";

// The kit's picker measures itself, which jsdom cannot.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

const email: EmailRead = {
  id: 3,
  purchase_id: null,
  subject: "Your order",
  sender: "sales@mill.test",
  attachments: [{ name: "bill.pdf", content_type: "application/pdf", size: 12288 }],
  created_at: "2026-12-04T09:30:00Z",
  created_by: "member-ref",
};

const hit: SearchHit = {
  kind: "purchase",
  record_id: 5,
  title: "P-0005",
  subtitle: null,
  path: "/stock/purchases/5",
  codes: ["P-0005"],
  archived: false,
  exact: true,
  snippet: [],
};

const PURCHASES = {
  "GET /api/v1/purchases": { status: 200, data: { items: [], total: 0 } },
  "GET /api/v1/contacts": { status: 200, data: { items: [] } },
  "GET /api/v1/members": { status: 200, data: { items: [] } },
};

describe("Emails", () => {
  it("files an email Hoard couldn't match under the purchase picked", async () => {
    const asked = await openSignedIn(
      "/stock/purchases",
      signedIn({ permissions: ["use", "costs"] }),
      {
        ...PURCHASES,
        "GET /api/v1/emails": { status: 200, data: { items: [email], total: 1 } },
        "GET /api/v1/search": {
          status: 200,
          data: { items: [hit], total: 1, page: 1, page_size: 20, counts: {}, close_matches: [] },
        },
        "PATCH /api/v1/emails/3": { status: 200, data: { ...email, purchase_id: 5 } },
      }
    );

    await screen.findByRole("heading", { name: "Emails to file" });
    expect(screen.getByRole("link", { name: "bill.pdf (12 KB)" }).getAttribute("href")).toBe(
      "/api/v1/emails/3/attachments/0"
    );
    fireEvent.keyDown(await screen.findByRole("button", { name: "Actions for Your order" }), {
      key: "Enter",
    });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Pick its purchase" }));
    const dialog = await screen.findByRole("dialog", { name: "Pick its purchase" });
    fireEvent.click(within(dialog).getByRole("combobox", { name: "Purchase" }));
    fireEvent.change(await screen.findByPlaceholderText("Search by code or what it bought"), {
      target: { value: "P-0005" },
    });
    fireEvent.click(await screen.findByRole("option", { name: /P-0005/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const sent = asked.find((request) => request.url === "/api/v1/emails/3");
      expect(JSON.parse(sent?.data)).toEqual({ purchase_id: 5 });
    });
    const searched = asked.find((request) => request.url === "/api/v1/search");
    expect(searched?.params).toEqual({ q: "P-0005", kind: "purchase" });
  });

  it("asks nothing about emails for a member who doesn't see costs", async () => {
    const asked = await openSignedIn("/stock/purchases", signedIn(), PURCHASES);

    await screen.findByText("No purchases yet");
    expect(asked.some((request) => request.url === "/api/v1/emails")).toBe(false);
  });
});
