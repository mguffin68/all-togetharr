import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { CheckIcon, ImagePlusIcon, MinusIcon, TrashIcon, WallpaperIcon } from "./components/icons";

function expectGlyph(container: HTMLElement) {
  const svg = container.querySelector("svg");
  expect(svg).not.toBeNull();
  expect(svg!.getAttribute("width")).toBe("16");
  expect(svg!.getAttribute("height")).toBe("16");
  expect(svg!.getAttribute("viewBox")).toBe("0 0 24 24");
  expect(svg!.getAttribute("fill")).toBe("none");
  expect(svg!.getAttribute("stroke")).toBe("currentColor");
  expect(svg!.getAttribute("stroke-width")).toBe("1.5");
  expect(svg!.getAttribute("stroke-linecap")).toBe("round");
  expect(svg!.getAttribute("stroke-linejoin")).toBe("round");
  expect(svg!.getAttribute("aria-hidden")).toBe("true");
  expect(svg!.querySelectorAll("path").length).toBeGreaterThan(0);
}

describe("vendored Lucide icons", () => {
  afterEach(cleanup);

  it("ImagePlusIcon renders as a 16px currentColor stroke glyph", () => {
    const { container } = render(<ImagePlusIcon />);
    expectGlyph(container);
    expect(container.querySelectorAll("path").length).toBe(4);
    expect(container.querySelector("circle")).not.toBeNull();
  });

  it("WallpaperIcon renders as a 16px currentColor stroke glyph", () => {
    const { container } = render(<WallpaperIcon />);
    expectGlyph(container);
    expect(container.querySelectorAll("path").length).toBe(3);
    expect(container.querySelector("rect")).not.toBeNull();
    expect(container.querySelector("circle")).not.toBeNull();
  });

  it("TrashIcon renders as a 16px currentColor stroke glyph", () => {
    const { container } = render(<TrashIcon />);
    expectGlyph(container);
    expect(container.querySelectorAll("path").length).toBe(5);
  });

  it("CheckIcon renders as a 16px currentColor stroke glyph", () => {
    const { container } = render(<CheckIcon size={16} />);
    expectGlyph(container);
    expect(container.querySelectorAll("path").length).toBe(1);
    expect(container.querySelector("path")!.getAttribute("d")).toBe("M20 6 9 17l-5-5");
  });

  it("MinusIcon renders as a 16px currentColor stroke glyph", () => {
    const { container } = render(<MinusIcon size={16} />);
    expectGlyph(container);
    expect(container.querySelectorAll("path").length).toBe(1);
    expect(container.querySelector("path")!.getAttribute("d")).toBe("M5 12h14");
  });
});
