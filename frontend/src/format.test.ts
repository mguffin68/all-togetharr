import { describe, expect, it } from "vitest";

import { formatSize } from "./format";

describe("formatSize", () => {
  it("formats 0 bytes as 0 KB", () => {
    expect(formatSize(0)).toBe("0 KB");
  });

  it("formats 512 KB", () => {
    expect(formatSize(512 * 1024)).toBe("512 KB");
  });

  it("formats 734 MB without decimals", () => {
    expect(formatSize(734 * 1024 * 1024)).toBe("734 MB");
  });

  it("formats 1.5 GB with one decimal", () => {
    expect(formatSize(1.5 * 1024 ** 3)).toBe("1.5 GB");
  });

  it("formats 2 TB with two decimals", () => {
    expect(formatSize(2 * 1024 ** 4)).toBe("2.00 TB");
  });

  it("formats null and undefined as a dash", () => {
    expect(formatSize(null)).toBe("—");
    expect(formatSize(undefined)).toBe("—");
  });
});
