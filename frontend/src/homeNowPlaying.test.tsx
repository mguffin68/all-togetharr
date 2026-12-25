import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

function setViewportWidth(width: number) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => {
      const m = query.match(/max-width:\s*(\d+)px/);
      if (!m) return { matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() };
      const breakpoint = Number(m[1]);
      return { matches: width <= breakpoint, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    }),
  );
}

function desktopView() {
  setViewportWidth(1024);
}

function renderApp(url: string, extraApi: Record<string, () => Response> = {}) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "viewer", auth_source: "local" }),
    ...extraApi,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  return {
    ...render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    ),
    api,
  };
}

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.title = "";
  window.history.replaceState(null, "", "/");
});

function sessionItem() {
  return {
    id: "session-1",
    user: "bob",
    client: "Jellyfin Web",
    device: "Living Room TV",
    kind: "movie",
    title: "Heat (1995)",
    position_seconds: 600,
    runtime_seconds: 7200,
    paused: false,
    play_method: "direct_play",
    transcode_reasons: [],
    video_codec: null,
    audio_codec: null,
  };
}

function homeApi(role: string) {
  return {
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role, auth_source: "local" }),
    "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
    "GET /api/v1/titles": () => json({ items: [] }),
    "GET /api/v1/discover/trending": () => json({ items: [], page: 1, total_pages: 1 }),
    "GET /api/v1/discover/popular-movies": () => json({ items: [], page: 1, total_pages: 1 }),
    "GET /api/v1/calendar": () => json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    "GET /api/v1/media-server": () => json({ configured: false }),
    "GET /api/v1/download-client": () => json({ configured: false }),
    "GET /api/v1/downloads": () => json({ items: [] }),
    "GET /api/v1/health/checks": () => json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    "GET /api/v1/root-folders": () => json({ items: [] }),
    "GET /api/v1/watching": () =>
      json({ configured: true, linked: true, live: [sessionItem()], resume: [] }),
  };
}

// The Watching heading is the first panel heading in the main column for every role.
async function watchingHeading(): Promise<HTMLElement> {
  return screen.findByRole("heading", { level: 2, name: /^Watching/ });
}

describe("Home Watching panel", () => {
  it.each(["admin", "manager", "requester", "viewer"])(
    "%s sees the Watching panel first in the main column with the session title",
    async (role) => {
      renderApp("/", homeApi(role));

      const heading = await watchingHeading();
      const main = document.querySelector<HTMLElement>(".home-main")!;
      expect(main).toBeTruthy();
      const mainHeadings = within(main).getAllByRole("heading", { level: 2 });
      expect(mainHeadings[0].textContent).toMatch(/^Watching/);
      expect(mainHeadings[0]).toBe(heading);

      const sidebar = document.querySelector<HTMLElement>(".home-sidebar")!;
      expect(sidebar).toBeTruthy();
      const sidebarWatching = within(sidebar).queryAllByRole("heading", {
        level: 2,
        name: /^Watching/,
      });
      expect(sidebarWatching).toHaveLength(0);

      const panel = heading.closest("section") as HTMLElement;
      expect(await within(panel).findByText("Heat (1995)")).toBeTruthy();
    },
  );

  it.each(["admin", "manager"])(
    "%s sees the Watching heading before the Arrivals heading",
    async (role) => {
      renderApp("/", homeApi(role));

      const watching = await watchingHeading();
      const arrivals = await screen.findByRole("heading", { level: 2, name: /^Arrivals/ });
      expect(
        watching.compareDocumentPosition(arrivals) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    },
  );

  it.each(["admin", "manager"])(
    "%s sees a System link inside the Watching panel heading",
    async (role) => {
      renderApp("/", homeApi(role));
      const heading = await watchingHeading();
      const link = within(heading).getByRole("link", { name: "System" });
      expect(link.getAttribute("href")).toBe("/system");
    },
  );

  it.each(["requester", "viewer"])(
    "%s sees no System link inside the Watching panel heading",
    async (role) => {
      renderApp("/", homeApi(role));
      const heading = await watchingHeading();
      expect(within(heading).queryByRole("link", { name: "System" })).toBeNull();
    },
  );

  it.each(["admin", "manager", "requester", "viewer"])(
    "%s makes no /api/v1/sessions request and the old Continue watching copy is gone",
    async (role) => {
      const { api } = renderApp("/", homeApi(role));
      await watchingHeading();

      expect(api.calls.some((c) => c.path === "/api/v1/sessions")).toBe(false);
      expect(
        screen.queryByText("What the household is watching will show here"),
      ).toBeNull();
      expect(
        screen.queryByRole("heading", { level: 2, name: /Continue watching/ }),
      ).toBeNull();
    },
  );

  it("an unlinked requester sees the link-account prompt and Account link", async () => {
    renderApp("/", {
      ...homeApi("requester"),
      "GET /api/v1/watching": () =>
        json({ configured: true, linked: false, live: [], resume: [] }),
    });

    const heading = await watchingHeading();
    const panel = heading.closest("section") as HTMLElement;
    expect(await within(panel).findByText(/Link your Jellyfin account/)).toBeTruthy();
    const account = within(panel).getByRole("link", { name: "Account" });
    expect(account.getAttribute("href")).toBe("/account");
  });
});