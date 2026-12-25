import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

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

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function item(id: number) {
  return {
    tmdb_id: id,
    type: "movie",
    name: `T${id}`,
    year: 2020,
    overview: "",
    poster_path: "/p.jpg",
    in_library: null,
    requested: false,
  };
}

const preview = {
  tmdb_id: 5,
  type: "movie",
  name: "Five",
  year: 2020,
  overview: "",
  poster_path: null,
  seasons: [],
  in_library: null,
  requested: false,
};

describe("Discover row routing", () => {
  it("/discover/trending opens the Trending row page", async () => {
    setViewportWidth(1280);
    renderApp("/discover/trending", {
      "GET /api/v1/discover/trending": () =>
        json({ items: [item(1), item(2)], page: 1, total_pages: 1 }),
    });
    await screen.findByRole("heading", { name: "Trending this week" });
    expect(screen.getByRole("link", { name: "All of Discover" })).toBeTruthy();
    expect(await screen.findByText("T1")).toBeTruthy();
  });

  it("/discover/movie/5 still opens the preview", async () => {
    setViewportWidth(1280);
    renderApp("/discover/movie/5", {
      "GET /api/v1/discover/title/movie/5": () => json(preview),
    });
    await screen.findByText("Five");
    expect(screen.queryByRole("heading", { name: "Trending this week" })).toBeNull();
    expect(screen.queryByText("Discover row not found.")).toBeNull();
  });

  it("/discover/bogus says the row is not found", async () => {
    setViewportWidth(1280);
    renderApp("/discover/bogus");
    await screen.findByText("Discover row not found.");
  });
});