import { cleanup, render, screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SetupFrame from "./setup/SetupFrame";
import { ThemeProvider } from "./theme";

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderFrame(props: React.ComponentProps<typeof SetupFrame>) {
  return render(
    <ThemeProvider>
      <SetupFrame {...props} />
    </ThemeProvider>,
  );
}

describe("SetupFrame", () => {
  it("renders one h1, one main and the shell frame classes", () => {
    const { container } = renderFrame({
      title: "Set up All-Togetharr",
      children: <p>Body</p>,
    });

    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Set up All-Togetharr" })).toBeTruthy();
    expect(screen.getAllByRole("main")).toHaveLength(1);
    expect(within(screen.getByRole("main")).getByText("Body")).toBeTruthy();

    for (const cls of [
      "shell-root",
      "shell-nav",
      "shell-brand",
      "shell-main",
      "shell-topbar",
      "shell-content",
      "shell-outlet",
    ]) {
      expect(container.querySelector(`.${cls}`)).toBeTruthy();
    }
    expect(screen.getByText("All-Togetharr")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Choose theme" })).toBeTruthy();
  });

  it("has no main navigation and no search box", () => {
    renderFrame({ title: "Set up All-Togetharr", children: <p>Body</p> });

    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Setup steps" })).toBeNull();
  });

  it("lists steps in order and marks the current one", () => {
    renderFrame({
      title: "Set up All-Togetharr",
      steps: ["Admin account", "TMDB key", "Download client"],
      current: 1,
      children: <p>Body</p>,
    });

    const nav = screen.getByRole("navigation", { name: "Setup steps" });
    const list = within(nav).getByRole("list");
    expect(list.tagName).toBe("OL");
    const items = within(list).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "1 Admin account",
      "2 TMDB key",
      "3 Download client",
    ]);
    expect(within(items[0]).getByText("1")).toBeTruthy();
    expect(within(items[1]).getByText("2")).toBeTruthy();
    expect(within(items[2]).getByText("3")).toBeTruthy();
    expect(items[1].getAttribute("aria-current")).toBe("step");
    expect(items[0].getAttribute("aria-current")).toBeNull();
    expect(items[2].getAttribute("aria-current")).toBeNull();
  });

  it("marks no step current when current is omitted", () => {
    renderFrame({
      title: "Set up All-Togetharr",
      steps: ["Admin account", "TMDB key"],
      children: <p>Body</p>,
    });

    const nav = screen.getByRole("navigation", { name: "Setup steps" });
    for (const item of within(nav).getAllByRole("listitem")) {
      expect(item.getAttribute("aria-current")).toBeNull();
    }
  });

  it("renders actions in the top bar next to the theme picker", () => {
    renderFrame({
      title: "Set up All-Togetharr",
      actions: <button type="button">Finish later</button>,
      children: <p>Body</p>,
    });

    const header = screen.getByRole("banner");
    expect(within(header).getByRole("button", { name: "Finish later" })).toBeTruthy();
    expect(within(header).getByRole("button", { name: "Choose theme" })).toBeTruthy();
  });

  it("stacks the rail on top below 768 px", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    expect(css).toMatch(/@media \(max-width: 767px\) \{[\s\S]*\.setup-frame \{[\s\S]*grid-template-rows: auto 1fr;/);
  });

  it("gives the topbar title enough line height for descenders", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    expect(css).toMatch(/\.shell-topbar-title \{[^}]*line-height: 1\.3;/);
  });
});
