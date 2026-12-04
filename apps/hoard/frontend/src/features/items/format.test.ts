import { describe, expect, it } from "vitest";

import { fromField, inField } from "@/features/items/format";

describe("inField", () => {
  it("opens an amount to two places at most, as the API reads it", () => {
    expect(inField("12.000000")).toBe("12");
    expect(inField("1234.567000")).toBe("1234.57");
    expect(inField("0.003125")).toBe("0");
    expect(inField("-0.001000")).toBe("0");
    expect(inField(null)).toBe("");
    expect(inField("")).toBe("");
  });
});

describe("fromField", () => {
  it("saves the stored amount while the field shows what it opened with", () => {
    expect(fromField("0", "0.003125")).toBe("0.003125");
    expect(fromField("28.35", "28.349523")).toBe("28.349523");
  });

  it("saves what was typed once the field changed", () => {
    expect(fromField("0.5", "0.003125")).toBe("0.5");
    expect(fromField("", "0.003125")).toBe("");
    expect(fromField("3", null)).toBe("3");
  });
});
