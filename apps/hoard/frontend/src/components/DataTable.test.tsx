import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import "@/i18n";
import { DataTable, visibleColumns } from "@/components/DataTable";

describe("visibleColumns", () => {
  const shownFrom = { sku: "sm", notes: "md" } as const;

  it("leaves out each column narrower than it shows from", () => {
    expect(visibleColumns(shownFrom, "base")).toEqual({ sku: false, notes: false });
    expect(visibleColumns(shownFrom, "sm")).toEqual({ notes: false });
    expect(visibleColumns(shownFrom, "lg")).toEqual({});
  });

  it("shows every column until the table is measured", () => {
    expect(visibleColumns(shownFrom, null)).toEqual({});
  });

  it("keeps a column the caller hides hidden however wide", () => {
    expect(visibleColumns(shownFrom, "xl", { cost: false })).toEqual({ cost: false });
    expect(visibleColumns(shownFrom, "base", { sku: true })).toEqual({
      sku: false,
      notes: false,
    });
  });
});

describe("DataTable", () => {
  it("shows every column where the table can't be measured", async () => {
    render(
      <DataTable
        columns={[
          { id: "name", header: () => "Name", cell: ({ row }) => row.original.name },
          { id: "sku", header: () => "SKU", cell: ({ row }) => row.original.sku },
        ]}
        data={[{ name: "Olive oil", sku: "OIL-1" }]}
        shownFrom={{ sku: "md" }}
      />
    );
    await screen.findByText("OIL-1");
  });
});
