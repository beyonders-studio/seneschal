import { describe, expect, it } from "vitest";

import { formatMoney } from "@/lib/money";

describe("formatMoney", () => {
  it("shows a total in the currency's own places, and a whole one without", () => {
    expect(formatMoney("1234.5", "USD", "en")).toBe("$1,234.50");
    expect(formatMoney("1234.000000", "USD", "en")).toBe("$1,234");
    expect(formatMoney("1234.5", "JPY", "en")).toBe("¥1,235");
  });

  it("shows an exact amount to two places at most, without losing digits before them", () => {
    expect(formatMoney("0.256", "EUR", "en", { exact: true })).toBe("€0.26");
    expect(formatMoney("0.35", "JPY", "en", { exact: true })).toBe("¥0.35");
    expect(formatMoney("5.000000", "USD", "en", { exact: true })).toBe("$5");
    expect(formatMoney("98765432109876.123456", "USD", "en", { exact: true })).toBe(
      "$98,765,432,109,876.12"
    );
  });
});
