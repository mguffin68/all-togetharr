import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { CountryFlag } from "./queue/CountryFlag";

afterEach(() => {
  cleanup();
});

describe("CountryFlag", () => {
  it("shows a flag image for an upper-case country code", () => {
    render(<CountryFlag code="DE" />);

    const flag = screen.getByRole("img", { name: "Germany" });
    expect(flag.tagName).toBe("IMG");
    expect(flag.getAttribute("title")).toBe("Germany");
    const src = flag.getAttribute("src") ?? "";
    expect(src).toContain("de.svg");
    expect(src.startsWith("data:")).toBe(false);
    expect(src.startsWith("http")).toBe(false);
  });

  it("upper-cases a lower-case country code", () => {
    render(<CountryFlag code="de" />);

    const flag = screen.getByRole("img", { name: "Germany" });
    expect(flag.tagName).toBe("IMG");
    expect(flag.getAttribute("title")).toBe("Germany");
    const src = flag.getAttribute("src") ?? "";
    expect(src).toContain("de.svg");
    expect(src.startsWith("data:")).toBe(false);
    expect(src.startsWith("http")).toBe(false);
  });

  it.each([
    ["null", null],
    ["undefined", undefined],
    ["empty", ""],
    ["XX", "XX"],
    ["ZZ", "ZZ"],
    ["USA", "USA"],
  ])("shows the placeholder for %s", (_label, code) => {
    render(<CountryFlag code={code} />);

    const placeholder = screen.getByRole("img", { name: "Unknown country" });
    expect(placeholder.tagName).toBe("SPAN");
    expect(placeholder.getAttribute("title")).toBe("Unknown country");
    expect(placeholder.className).toContain("peer-flag--unknown");
    expect(screen.queryByRole("img", { name: "Germany" })).toBeNull();
    expect(document.querySelector("img")).toBeNull();
  });
});
