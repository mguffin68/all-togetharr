import { describe, expect, it } from "vitest";

import { countryName, flagEmoji } from "./countryName";

describe("countryName", () => {
  it("returns the full English name for a code", () => {
    expect(countryName("US")).toBe("United States");
    expect(countryName("GB")).toBe("United Kingdom");
    expect(countryName("fr")).toBe("France");
  });

  it("never returns an empty segment for a blank code", () => {
    expect(countryName("")).toBe("");
    expect(countryName("  ")).toBe("");
  });

  it("falls back to the code for an unknown region", () => {
    expect(countryName("XX")).toBe("XX");
  });
});

describe("flagEmoji", () => {
  it("builds the regional-indicator flag for a two-letter code", () => {
    expect(flagEmoji("US")).toBe("🇺🇸");
    expect(flagEmoji("fr")).toBe("🇫🇷");
  });

  it("returns nothing for anything that is not two letters", () => {
    expect(flagEmoji("USA")).toBe("");
    expect(flagEmoji("1A")).toBe("");
    expect(flagEmoji("")).toBe("");
  });
});
