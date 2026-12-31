import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, json, unauthorized, type Handler } from "./test/fakeApi";
import { ThemeProvider, THEME_STORAGE_KEY } from "./theme";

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

function stubHealth(response: Response | Error) {
  const { fetchMock } = fakeApi({
    "GET /api/health": () => {
      if (response instanceof Error) throw response;
      return response.clone();
    },
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": unauthorized,
  });
  return fetchMock;
}

function healthy() {
  return json({ status: "ok", version: "1.2.3" });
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
  stubHealth(healthy());
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("app shell", () => {
  it("renders the name and the main landmark", () => {
    renderApp();

    expect(screen.getByRole("heading", { level: 1, name: "All-Togetharr" })).toBeTruthy();
    expect(screen.getByRole("main")).toBeTruthy();
  });

  function stubAdminSystem(healthHandler: Handler) {
    const { fetchMock } = fakeApi({
      "GET /api/health": healthHandler,
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/logs": () => json({ components: ["indexers"], entries: [] }),
      "GET /api/v1/history": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/blocklist": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/sessions": () => json({ configured: true, items: [] }),
    });
    return fetchMock;
  }

  async function openSystemAbout() {
    window.history.replaceState(null, "", "/system");
    renderApp();
    await userEvent.click(await screen.findByRole("button", { name: /^About/ }));
  }

  it("shows version, build and API online in About and not in the top bar", async () => {
    stubAdminSystem(() => json({ status: "ok", version: "1.2.3", commit: "abc1234" }));
    await openSystemAbout();

    expect(await screen.findByText("Version 1.2.3")).toBeTruthy();
    expect(screen.getByText("Build abc1234")).toBeTruthy();
    expect(screen.getByText("API online")).toBeTruthy();

    const banner = screen.getByRole("banner");
    expect(banner.textContent ?? "").not.toMatch(/API|1\.2\.3|abc1234/);
  });

  it("shows API offline in About and not in the top bar when health fails", async () => {
    stubAdminSystem(() => new Response("{}", { status: 503 }));
    await openSystemAbout();

    expect(await screen.findByText("API offline")).toBeTruthy();
    const banner = screen.getByRole("banner");
    expect(banner.textContent ?? "").not.toMatch(/API/);
  });
});

describe("themes", () => {
  it("renders the station theme when the system prefers light", () => {
    renderApp();

    expect(currentTheme()).toBe("light");
    expect(currentPalette()).toBe("station");
    expect(screen.getByRole("button", { name: "Choose theme" })).toBeTruthy();
  });

  it("renders the station-night theme when the system prefers dark", () => {
    stubColorScheme(true);

    renderApp();

    expect(currentTheme()).toBe("dark");
    expect(currentPalette()).toBe("station-night");
  });

  it("remembers a chosen theme", async () => {
    renderApp();

    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));
    await userEvent.click(screen.getByRole("menuitemradio", { name: /Last Train/ }));

    expect(currentTheme()).toBe("dark");
    expect(currentPalette()).toBe("last-train");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("last-train");
  });

  it("prefers a saved theme over the system preference", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "heritage");
    stubColorScheme(true);

    renderApp();

    expect(currentTheme()).toBe("light");
    expect(currentPalette()).toBe("heritage");
  });

  it("ignores an invalid saved theme and falls back to the system preference", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "purple");
    stubColorScheme(true);

    renderApp();

    expect(currentTheme()).toBe("dark");
    expect(currentPalette()).toBe("station-night");
  });

  it("still works when browser storage is blocked", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });

    renderApp();
    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));
    await userEvent.click(screen.getByRole("menuitemradio", { name: /Station Night/ }));

    expect(currentTheme()).toBe("dark");
    expect(currentPalette()).toBe("station-night");
  });
});

describe("health checks when logged out", () => {
  it("does not request health checks when logged out", async () => {
    const { calls } = fakeApi({
      "GET /api/health": () => healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json({ detail: "Not authenticated" }, 401),
      "GET /api/v1/health/checks": () => json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });
    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(calls.some((c) => c.path === "/api/v1/health/checks")).toBe(false);
  });
});

describe("all clear subtitle", () => {
  function stubHealthChecks(checks: unknown) {
    const { fetchMock } = fakeApi({
      "GET /api/health": () => healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/health/checks": () => json(checks),
    });
    return fetchMock;
  }

  it("is shown on / with healthy checks", async () => {
    stubHealthChecks({ items: [], checked_at: "2026-01-01T12:00:00Z" });
    renderApp();
    await screen.findByText("All clear");
  });

  it("is not shown while health checks load", async () => {
    const { fetchMock } = fakeApi({
      "GET /api/health": () => healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/health/checks": () => new Promise(() => {}),
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    expect(screen.queryByText("All clear")).toBeNull();
  });

  it("is not shown when health checks error", async () => {
    const { fetchMock } = fakeApi({
      "GET /api/health": () => healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/health/checks": () => json({ detail: "boom" }, 500),
    });
    renderApp();
    await waitFor(() => {
      return screen.queryByText("All clear") === null;
    });
    expect(screen.queryByText("All clear")).toBeNull();
  });

  it("is not shown when there are items", async () => {
    stubHealthChecks({
      items: [
        { source: "indexers", level: "error", message: "Indexer down", fix: "Check the indexer." },
      ],
      checked_at: "2026-01-01T12:00:00Z",
    });
    renderApp();
    await screen.findByText("Indexer down");
    expect(screen.queryByText("All clear")).toBeNull();
  });
});
