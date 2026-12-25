import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import Shell from "./shell/Shell";
import HomePage from "./home/HomePage";
import { fakeApi, json, unauthorized } from "./test/fakeApi";
import { ThemeProvider, THEME_STORAGE_KEY, THEMES } from "./theme";

function stubColorScheme(prefersDark: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: query === "(prefers-color-scheme: dark)" ? prefersDark : false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
}

function healthy() {
  return json({ status: "ok", version: "1.2.3" });
}

function stubHealth() {
  fakeApi({
    "GET /api/health": () => healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": unauthorized,
  });
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

function renderShell() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <Shell user={{ name: "alice" }} onLogout={() => {}} role="admin">
            <HomePage role="admin" />
          </Shell>
        </ThemeProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function currentTheme() {
  return document.documentElement.dataset.theme;
}

function currentPalette() {
  return document.documentElement.dataset.palette;
}

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.palette;
  stubColorScheme(false);
  stubHealth();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Theme picker", () => {
  it("lists four themes in the picker", async () => {
    renderApp();

    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));

    const menu = screen.getByRole("menu", { name: "Themes" });
    const items = within(menu).getAllByRole("menuitemradio");
    expect(items).toHaveLength(4);
    for (const theme of THEMES) {
      expect(within(menu).getByText(theme.label)).toBeTruthy();
    }
  });

  it("links the button to the menu with aria-controls", async () => {
    renderApp();

    const button = screen.getByRole("button", { name: "Choose theme" });
    await userEvent.click(button);

    const menu = screen.getByRole("menu", { name: "Themes" });
    expect(button.getAttribute("aria-controls")).toBe(menu.id);
  });

  it("sets data-theme and data-palette when a theme is chosen", async () => {
    renderApp();

    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));
    await userEvent.click(screen.getByRole("menuitemradio", { name: /Heritage Line/ }));

    expect(currentTheme()).toBe("light");
    expect(currentPalette()).toBe("heritage");
  });

  it("persists the chosen theme and reload reads it back", async () => {
    renderApp();

    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));
    await userEvent.click(screen.getByRole("menuitemradio", { name: /Last Train/ }));

    expect(currentTheme()).toBe("dark");
    expect(currentPalette()).toBe("last-train");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("last-train");

    cleanup();
    delete document.documentElement.dataset.theme;
    delete document.documentElement.dataset.palette;

    const { unmount } = renderApp();
    await waitFor(() => {
      expect(currentTheme()).toBe("dark");
      expect(currentPalette()).toBe("last-train");
    });
    unmount();
  });

  it("migrates legacy 'light' value to station", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    stubColorScheme(true);

    renderApp();

    await waitFor(() => {
      expect(currentTheme()).toBe("light");
      expect(currentPalette()).toBe("station");
    });
  });

  it("migrates legacy 'dark' value to station-night", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    stubColorScheme(false);

    renderApp();

    await waitFor(() => {
      expect(currentTheme()).toBe("dark");
      expect(currentPalette()).toBe("station-night");
    });
  });

  it("falls back to OS preference for unknown saved values", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "purple");
    stubColorScheme(true);

    renderApp();

    await waitFor(() => {
      expect(currentTheme()).toBe("dark");
      expect(currentPalette()).toBe("station-night");
    });
  });

  it("opens the menu with Enter and moves selection with arrow keys", async () => {
    renderApp();

    const button = screen.getByRole("button", { name: "Choose theme" });
    button.focus();
    await userEvent.keyboard("{Enter}");

    expect(screen.getByRole("menu", { name: "Themes" })).toBeTruthy();

    const items = screen.getAllByRole("menuitemradio");
    expect(document.activeElement).toBe(items[0]);

    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(items[1]);

    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(items[2]);

    await userEvent.keyboard("{ArrowUp}");
    expect(document.activeElement).toBe(items[1]);
  });

  it("opens the menu with Space", async () => {
    renderApp();

    const button = screen.getByRole("button", { name: "Choose theme" });
    button.focus();
    await userEvent.keyboard(" ");

    expect(screen.getByRole("menu", { name: "Themes" })).toBeTruthy();
  });

  it("closes the menu with Escape and returns focus to the button", async () => {
    renderApp();

    const button = screen.getByRole("button", { name: "Choose theme" });
    await userEvent.click(button);

    await userEvent.keyboard("{Escape}");

    expect(screen.queryByRole("menu", { name: "Themes" })).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("positions the menu below the button using fixed positioning", async () => {
    renderApp();

    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));

    const menu = screen.getByRole("menu", { name: "Themes" });
    expect(menu.classList.contains("theme-picker-menu--fixed")).toBe(true);
    expect(menu.classList.contains("theme-picker-menu--below")).toBe(true);
    expect(menu.classList.contains("theme-picker-menu--above")).toBe(false);
  });

  it("opens below when the button is near the top", async () => {
    renderApp();

    const button = screen.getByRole("button", { name: "Choose theme" });
    Object.defineProperty(button, "getBoundingClientRect", {
      value: () =>
        ({
          top: 50,
          bottom: 80,
          left: 100,
          right: 130,
          width: 30,
          height: 30,
          x: 100,
          y: 50,
        } as DOMRect),
      configurable: true,
    });

    // Simulate a normal-height viewport
    Object.defineProperty(window, "innerHeight", {
      value: 900,
      writable: true,
      configurable: true,
    });

    await userEvent.click(button);

    const menu = screen.getByRole("menu", { name: "Themes" });
    expect(menu.classList.contains("theme-picker-menu--below")).toBe(true);
    expect(menu.classList.contains("theme-picker-menu--above")).toBe(false);
  });

  it("opens above when the button is near the bottom of a short viewport", async () => {
    renderApp();

    const button = screen.getByRole("button", { name: "Choose theme" });
    const origGetBBox = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = () =>
      ({
        top: 600,
        bottom: 630,
        left: 100,
        right: 130,
        width: 30,
        height: 30,
        x: 100,
        y: 600,
      } as DOMRect);

    // Simulate a short phone viewport (e.g. iPhone SE: 667px)
    Object.defineProperty(window, "innerHeight", {
      value: 667,
      writable: true,
      configurable: true,
    });

    await userEvent.click(button);

    const menu = screen.getByRole("menu", { name: "Themes" });
    await waitFor(() => {
      expect(menu.classList.contains("theme-picker-menu--above")).toBe(true);
      expect(menu.classList.contains("theme-picker-menu--below")).toBe(false);
      // Menu top should keep it inside the viewport (at least 8px from top)
      const topVal = menu.style.top;
      expect(parseInt(topVal, 10)).toBeGreaterThanOrEqual(8);
    });

    Element.prototype.getBoundingClientRect = origGetBBox;
  });

  it("shares the same theme state between App and Shell", async () => {
    const { unmount: unmountApp } = renderApp();
    await waitFor(() => expect(currentPalette()).toBe("station"));
    unmountApp();

    cleanup();
    delete document.documentElement.dataset.theme;
    delete document.documentElement.dataset.palette;

    localStorage.setItem(THEME_STORAGE_KEY, "heritage");

    const { unmount: unmountShell } = renderShell();
    await waitFor(() => {
      expect(currentTheme()).toBe("light");
      expect(currentPalette()).toBe("heritage");
    });

    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));
    await userEvent.click(screen.getByRole("menuitemradio", { name: /Last Train/ }));

    expect(currentTheme()).toBe("dark");
    expect(currentPalette()).toBe("last-train");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("last-train");

    unmountShell();
  });
});
