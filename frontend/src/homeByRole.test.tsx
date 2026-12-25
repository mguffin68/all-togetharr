import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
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

function makeRequest(n: number, name: string, year: number | null, stage: "requested" | "downloading" | "available") {
  return {
    id: n,
    title_id: 100 + n,
    tmdb_id: 1000 + n,
    type: "movie",
    name,
    year,
    poster_path: null,
    seasons: null,
    status: stage === "available" ? "available" : "requested",
    stage,
    user: { id: 1, name: "alice" },
    created_at: "2026-11-20T12:00:00Z",
    available_at: null,
  };
}

function discoverItem(
  tmdbId: number,
  name: string,
  type: "movie" | "series" = "movie",
  poster: string | null = "/post.jpg",
  inLibrary = false,
  requested = false,
): Record<string, unknown> {
  return {
    tmdb_id: tmdbId,
    type,
    name,
    year: 2024,
    overview: "An overview",
    poster_path: poster,
    in_library: inLibrary ? { title_id: 7, stage: "downloading" } : null,
    requested,
  };
}

function homeApi(role: string, requestItems: Record<string, unknown>[]) {
  return {
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role, auth_source: "local" }),
    "GET /api/v1/requests": () => json({ items: requestItems, total: requestItems.length, page: 1 }),
    "GET /api/v1/titles": () => json({ items: [] }),
    "GET /api/v1/discover/trending": () =>
      json({ items: [discoverItem(1, "Trending One")], page: 1, total_pages: 1 }),
    "GET /api/v1/discover/popular-movies": () =>
      json({ items: [discoverItem(2, "Popular One")], page: 1, total_pages: 1 }),
    "GET /api/v1/calendar": () => json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    "GET /api/v1/media-server": () => json({ configured: false }),
    "GET /api/v1/download-client": () => json({ configured: false }),
    "GET /api/v1/downloads": () => json({ items: [] }),
    "GET /api/v1/health/checks": () => json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    "GET /api/v1/root-folders": () => json({ items: [] }),
  };
}

describe("Home by role", () => {
  it("requester with 6 requests: first 5 shown, 6th not, stage label, All requests link, Trending; no Recently added / This week", async () => {
    const names = ["Alpha One", "Alpha Two", "Alpha Three", "Alpha Four", "Alpha Five", "Alpha Six"];
    renderApp(
      "/",
      homeApi(
        "requester",
        names.map((name, i) => makeRequest(i + 1, name, 2024, i === 2 ? "downloading" : "requested")),
      ),
    );

    expect(await screen.findByText("My requests")).toBeTruthy();
    await screen.findByText("Alpha Five");
    for (const name of names.slice(0, 5)) {
      expect(screen.getByText(name)).toBeTruthy();
    }
    expect(screen.queryByText("Alpha Six")).toBeNull();
    expect(screen.getByText("Downloading")).toBeTruthy();
    const allLink = screen.getByRole("link", { name: "All requests" });
    expect(allLink.getAttribute("href")).toBe("/requests");
    expect(screen.getByRole("heading", { level: 2, name: "Trending this week" })).toBeTruthy();
    expect(screen.queryByText("Recently added")).toBeNull();
    expect(screen.queryByText("This week")).toBeNull();
  });

  it("requester with 0 requests shows the empty copy", async () => {
    renderApp("/", homeApi("requester", []));

    expect(await screen.findByText("My requests")).toBeTruthy();
    expect(await screen.findByText("Nothing requested yet.")).toBeTruthy();
  });

  it("viewer sees Trending this week, no My requests, and never calls /api/v1/requests", async () => {
    const { api } = renderApp("/", homeApi("viewer", []));

    expect(await screen.findByRole("heading", { level: 2, name: "Trending this week" })).toBeTruthy();
    expect(screen.queryByText("My requests")).toBeNull();
    expect(api.calls.some((c) => c.path === "/api/v1/requests")).toBe(false);
  });

  it("manager sees the Requests panel with request names and keeps Recently added", async () => {
    renderApp("/", {
      ...homeApi("manager", [makeRequest(1, "Alpha One", 2024, "downloading")]),
      "GET /api/v1/titles": () =>
        json({ items: [{ id: 1, name: "Arrival", poster_path: "/arrival.jpg" }] }),
    });

    expect(await screen.findByRole("heading", { level: 2, name: /Requests/ })).toBeTruthy();
    expect(await screen.findByText("Alpha One")).toBeTruthy();
    expect(screen.getByText("Recently added")).toBeTruthy();
  });
});
