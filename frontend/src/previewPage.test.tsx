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

function renderApp(
  url: string,
  extraApi: Record<string, () => Response> = {},
  role = "viewer",
) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role, auth_source: "local" }),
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
    client,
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

function titlePreview(
  tmdbId: number,
  type: "movie" | "series" = "movie",
  name = "Test Title",
  year = 2024,
  seasons: Array<{ season_number: number; episode_count: number; name: string }> = [],
  inLibrary: { title_id: number; stage: string } | null = null,
  requested = false,
): Record<string, unknown> {
  return {
    tmdb_id: tmdbId,
    type,
    name,
    year,
    overview: "An overview of this title.",
    poster_path: "/post.jpg",
    seasons,
    in_library: inLibrary,
    requested,
  };
}

describe("PreviewPage", () => {
  it("movie as requester: name, year, overview; Request sends correct body; success text appears", async () => {
    const { api } = renderApp("/discover/movie/42", {
      "GET /api/v1/discover/title/movie/42": () =>
        json(titlePreview(42, "movie", "Dune", 2021)),
      "POST /api/v1/requests": () =>
        json({ request: { id: 10, status: "requested" }, already_available: false }),
    }, "requester");

    await waitFor(() => screen.getByRole("heading", { level: 2, name: "Dune" }));
    expect(screen.getByText("2021 · Movie")).toBeTruthy();
    expect(screen.getByText("An overview of this title.")).toBeTruthy();

    // Click Request button
    const requestBtn = screen.getByRole("button", { name: "Request" });
    requestBtn.click();

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/requests")).toBe(true);
    });

    const postCall = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/requests");
    expect(postCall).toBeTruthy();
    expect(postCall!.body).toEqual({ tmdb_id: 42, type: "movie" });
    // Should NOT have a seasons key
    expect((postCall!.body as Record<string, unknown>).seasons).toBeUndefined();

    await waitFor(() => screen.getByText("Requested. You'll get it when it's ready."));
    expect(screen.getByText("Requested. You'll get it when it's ready.")).toBeTruthy();
  });

  it("shows the country name in the header meta when known", async () => {
    renderApp("/discover/movie/42", {
      "GET /api/v1/discover/title/movie/42": () =>
        json({ ...titlePreview(42, "movie", "Dune", 2021), origin_country: "US" }),
    });

    await waitFor(() => screen.getByRole("heading", { level: 2, name: "Dune" }));
    expect(screen.getByText("2021 · Movie · United States")).toBeTruthy();
  });

  it("shows no country segment when it is unknown", async () => {
    renderApp("/discover/series/43", {
      "GET /api/v1/discover/title/series/43": () =>
        json({ ...titlePreview(43, "series", "Dark", 2017), origin_country: null }),
    });

    await waitFor(() => screen.getByRole("heading", { level: 2, name: "Dark" }));
    const meta = screen.getByText("2017 · Series");
    expect(meta.textContent).toBe("2017 · Series");
    expect(meta.textContent?.endsWith("·")).toBe(false);
  });

  it("series: checkboxes with correct defaults; Request sends correct body", async () => {
    const { api } = renderApp("/discover/series/99", {
      "GET /api/v1/discover/title/series/99": () =>
        json(titlePreview(99, "series", "Breaking Bad", 2008, [
          { season_number: 0, episode_count: 3, name: "Specials" },
          { season_number: 1, episode_count: 10, name: "Season 1" },
          { season_number: 2, episode_count: 8, name: "Season 2" },
        ])),
      "POST /api/v1/requests": () =>
        json({ request: { id: 10, status: "requested" }, already_available: false }),
    }, "requester");

    await waitFor(() => screen.getByText("Breaking Bad"));

    // Check labels
    expect(screen.getByText("Specials (3 episodes)")).toBeTruthy();
    expect(screen.getByText("Season 1 (10 episodes)")).toBeTruthy();
    expect(screen.getByText("Season 2 (8 episodes)")).toBeTruthy();

    // Specials unchecked, 1 and 2 checked
    const checkboxes = screen.getAllByRole("checkbox") as HTMLInputElement[];
    expect(checkboxes.length).toBe(3);
    expect(checkboxes[0].checked).toBe(false); // Specials
    expect(checkboxes[1].checked).toBe(true);  // Season 1
    expect(checkboxes[2].checked).toBe(true);  // Season 2

    // Click Request - should send NO seasons key (all non-zero checked, no specials)
    const requestBtn = screen.getByRole("button", { name: "Request" });
    requestBtn.click();

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/requests")).toBe(true);
    });

    const postCall = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/requests");
    expect(postCall).toBeTruthy();
    expect((postCall!.body as Record<string, unknown>).seasons).toBeUndefined();
  });

  it("series: unchecking seasons toggles button disabled state", async () => {
    const { api } = renderApp("/discover/series/99", {
      "GET /api/v1/discover/title/series/99": () =>
        json(titlePreview(99, "series", "Breaking Bad", 2008, [
          { season_number: 0, episode_count: 3, name: "Specials" },
          { season_number: 1, episode_count: 10, name: "Season 1" },
          { season_number: 2, episode_count: 8, name: "Season 2" },
        ])),
    }, "requester");

    await waitFor(() => screen.getByText("Breaking Bad"));

    const checkboxes = screen.getAllByRole("checkbox") as HTMLInputElement[];
    expect(checkboxes.length).toBe(3);
    expect(checkboxes[0].checked).toBe(false); // Specials
    expect(checkboxes[1].checked).toBe(true);  // Season 1
    expect(checkboxes[2].checked).toBe(true);  // Season 2

    // Uncheck season 2
    checkboxes[2].click();
    expect((screen.getByRole("button", { name: "Request" }) as HTMLButtonElement).disabled).toBe(false);

    // Uncheck season 1 too
    checkboxes[1].click();
    expect((screen.getByRole("button", { name: "Request" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("409 response shows error message, button usable again", async () => {
    const { api } = renderApp("/discover/movie/55", {
      "GET /api/v1/discover/title/movie/55": () =>
        json(titlePreview(55, "movie", "Test Movie", 2023)),
      "POST /api/v1/requests": () =>
        new Response(JSON.stringify({ detail: "Requests aren't set up yet. Ask an admin." }), {
          status: 409,
          headers: { "Content-Type": "application/json" },
        }),
    }, "requester");

    await waitFor(() => screen.getByText("Test Movie"));

    const requestBtn = screen.getByRole("button", { name: "Request" });
    requestBtn.click();

    await waitFor(() => screen.getByText("Requests aren't set up yet. Ask an admin."));
    expect(screen.getByText("Requests aren't set up yet. Ask an admin.")).toBeTruthy();

    // Button should be usable again (not disabled)
    expect((requestBtn as HTMLButtonElement).disabled).toBe(false);
  });

  it("in_library: shows stage and 'Open in library' link, no Request button", async () => {
    const { api } = renderApp("/discover/movie/77", {
      "GET /api/v1/discover/title/movie/77": () =>
        json(titlePreview(77, "movie", "In Library Movie", 2022, [], { title_id: 5, stage: "downloading" })),
    }, "requester");

    await waitFor(() => screen.getByText("In Library Movie"));
    expect(screen.getByText("Downloading")).toBeTruthy();

    const openLink = screen.getByRole("link", { name: "Open in library" });
    expect(openLink.getAttribute("href")).toBe("/titles/5");

    // No Request button
    expect(screen.queryByRole("button", { name: "Request" })).toBeNull();
  });

  it("viewer: no Request button; requested: true shows 'Requested'", async () => {
    const { api } = renderApp("/discover/series/88", {
      "GET /api/v1/discover/title/series/88": () =>
        json(titlePreview(88, "series", "Viewer Title", 2020, [], null, true)),
    });

    // Viewer role is the default
    await waitFor(() => screen.getByText("Viewer Title"));

    // No Request button
    expect(screen.queryByRole("button", { name: "Request" })).toBeNull();

    // Requested text should show
    expect(screen.getByText("Requested")).toBeTruthy();
  });

  it("TMDB key missing: admin sees the This text and link, no Retry", async () => {
    renderApp("/discover/movie/42", {
      "GET /api/v1/discover/title/movie/42": () =>
        json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    }, "admin");

    await waitFor(() => screen.getByText(/This needs a TMDB API key\. It's free\./));
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("TMDB key missing: requester sees the This isn't set up yet text, no link, no Retry", async () => {
    renderApp("/discover/movie/42", {
      "GET /api/v1/discover/title/movie/42": () =>
        json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    }, "requester");

    await waitFor(() =>
      screen.getByText("This isn't set up yet. Ask your admin to add a TMDB API key."),
    );
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("a 500 still shows Retry", async () => {
    renderApp("/discover/movie/42", {
      "GET /api/v1/discover/title/movie/42": () =>
        json({ detail: "Server error" }, 500),
    }, "admin");

    await waitFor(() => screen.getByText(/Couldn't load this title\./));
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("/discover/person/1 shows 'Page not found.' and makes no title API call", async () => {
    const { api } = renderApp("/discover/person/1");

    await waitFor(() => screen.getByText("Page not found."));
    expect(screen.getByText("Page not found.")).toBeTruthy();

    // No discover/title call should have been made
    expect(api.calls.every((c) => !c.path.includes("/api/v1/discover/title"))).toBe(true);
  });
});
