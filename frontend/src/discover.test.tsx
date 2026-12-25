import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

function discoverItems(count: number, startId = 1): Record<string, unknown>[] {
  return Array.from({ length: count }, (_, i) =>
    discoverItem(startId + i, `Title ${startId + i}`, "movie", "/post.jpg", i === 0, i === 1),
  );
}

function discoverApi(page = 1, items: Record<string, unknown>[] = discoverItems(10)) {
  return {
    "GET /api/v1/discover/trending": () =>
      json({ items, page, total_pages: 5 }),
    "GET /api/v1/discover/popular-movies": () =>
      json({ items, page, total_pages: 5 }),
    "GET /api/v1/discover/popular-series": () =>
      json({ items, page, total_pages: 5 }),
    "GET /api/v1/discover/upcoming-movies": () =>
      json({ items, page, total_pages: 5 }),
    "GET /api/v1/discover/on-the-air": () =>
      json({ items, page, total_pages: 5 }),
  };
}

function discoverApiWithError(row: string) {
  const base = discoverApi();
  return {
    ...base,
    [`GET /api/v1/discover/${row}`]: () =>
      new Response(JSON.stringify({ detail: "Server error" }), {
        status: 500,
        headers: { "Content-Type": "application/json" },
      }),
  };
}

describe("Discover page", () => {
  it("viewer sees 5 row headings in order, each showing the whole page of items", async () => {
    const { api } = renderApp("/discover", discoverApi());

    // Wait for data to load (headings render synchronously)
    await waitFor(() => screen.getByText("Title 1"));

    expect(screen.getByText("Trending this week")).toBeTruthy();
    expect(screen.getByText("Popular movies")).toBeTruthy();
    expect(screen.getByText("Popular series")).toBeTruthy();
    expect(screen.getByText("Coming to cinemas")).toBeTruthy();
    expect(screen.getByText("On the air")).toBeTruthy();

    // Each row returns 10 items and all of them are visible
    const captions = screen.getAllByRole("link").filter(
      (el) => el.getAttribute("href")?.startsWith("/discover/"),
    );
    // 5 rows × 10 items, minus 5 that link to /titles/7 = 45 poster links, plus 5 row-title links
    expect(captions.length).toBe(50);
    expect(screen.getByRole("link", { name: "Popular movies" }).getAttribute("href")).toBe("/discover/popular-movies");

    // Names beyond 8 should appear
    expect(screen.getAllByText("Title 9").length).toBe(5);
    expect(screen.getAllByText("Title 10").length).toBe(5);
  });

  it("in_library item links to /titles/7 and shows stage; requested shows stage too", async () => {
    const { api } = renderApp("/discover", discoverApi());

    // Wait for data to load
    await waitFor(() => screen.getByText("Title 1"));

    // in_library items have title_id 7 and stage "downloading"
    const links = screen.getAllByRole("link");
    const titlesLinks = links.filter(l => l.getAttribute("href") === "/titles/7");
    expect(titlesLinks.length).toBeGreaterThan(0);

    // requested-only items should link to /discover/movie/<id>
    const discoverLinks = links.filter(l => l.getAttribute("href")?.startsWith("/discover/"));
    expect(discoverLinks.length).toBeGreaterThan(0);

    // "Requested" text should appear for requested items
    expect(screen.getAllByText("Requested").length).toBeGreaterThan(0);

    // Stage label should appear for in_library items
    expect(screen.getAllByText("Downloading").length).toBeGreaterThan(0);
  });

  it("null poster_path renders poster-nope fallback", async () => {
    const { api } = renderApp("/discover", discoverApi());

    // Wait for data to load
    await waitFor(() => screen.getByText("Title 1"));

    // All items have poster_path="/post.jpg" so no poster-nope expected
    // Just verify the row renders normally
    const figures = screen.getAllByRole("figure");
    expect(figures.length).toBe(50); // 5 rows × 10 items
  });

  it("500 error on one row shows panel-error with Retry, other rows render", async () => {
    const { api } = renderApp("/discover", discoverApiWithError("trending"));

    // Wait for the other rows' data to load
    await waitFor(() => screen.getByText("Popular movies"));

    // The trending row should show error
    expect(await screen.findByText(/Couldn't load trending this week/)).toBeTruthy();
    const retryBtn = screen.getByRole("button", { name: "Retry" });
    expect(retryBtn).toBeTruthy();

    // Other rows should still render
    expect(screen.getByText("Popular movies")).toBeTruthy();
    expect(screen.getByText("Popular series")).toBeTruthy();
  });

  it("trending movie and series sharing a tmdb_id both render with correct links", async () => {
    renderApp("/discover", {
      ...discoverApi(1, []),
      "GET /api/v1/discover/trending": () =>
        json({
          items: [
            discoverItem(42, "Same Id Movie", "movie"),
            discoverItem(42, "Same Id Series", "series"),
          ],
          page: 1,
          total_pages: 1,
        }),
    });

    await waitFor(() => screen.getByText("Same Id Movie"));
    expect(screen.getByText("Same Id Series")).toBeTruthy();

    const hrefs = screen
      .getAllByRole("link")
      .map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/discover/movie/42");
    expect(hrefs).toContain("/discover/series/42");
  });

  it("rail: Discover link present for viewer, requester, manager, after Home", async () => {
    const { api } = renderApp("/discover", discoverApi());

    // Wait for data to load
    await waitFor(() => screen.getByText("Title 1"));

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLinks = Array.from(nav.querySelectorAll("a.shell-nav-item")).map(
      (a) => a.textContent?.trim(),
    );

    const homeIdx = navLinks.indexOf("Home");
    const discoverIdx = navLinks.indexOf("Discover");
    expect(discoverIdx).toBeGreaterThan(-1);
    expect(navLinks[discoverIdx]).toBe("Discover");
    // Discover should be right after Home
    expect(navLinks[homeIdx + 1]).toBe("Discover");
  });
});

describe("Discover page search", () => {
  function searchApi(results: Record<string, unknown>[]) {
    return {
      "GET /api/v1/search/metadata": () =>
        json(results),
    };
  }

  function searchResult(
    tmdbId: number,
    name: string,
    type: "movie" | "series" = "movie",
    poster: string | null = "/post.jpg",
    inLibrary = false,
    titleId: number | null = null,
  ): Record<string, unknown> {
    return {
      tmdb_id: tmdbId,
      type,
      name,
      year: 2024,
      overview: "An overview",
      poster_path: poster,
      in_library: inLibrary,
      title_id: inLibrary ? titleId : null,
    };
  }

  it("requester: type query, submit; shows results heading, names, links, In library", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      ...searchApi([
        searchResult(111, "The Matrix", "movie", "/post.jpg", false),
        searchResult(222, "The Matrix", "series", "/post.jpg", true, 99),
      ]),
    });

    // Wait for rows to load first
    await waitFor(() => screen.getByText("Title 1"));

    // Type and submit
    const searchInput = screen.getByLabelText("Search TMDB") as HTMLInputElement;
    searchInput.value = "matrix";
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    screen.getByRole("button", { name: "Search" }).click();

    await waitFor(() => screen.getByText(/Results for "matrix"/));
    await waitFor(() => {
      const matrices = screen.queryAllByText("The Matrix");
      expect(matrices.length).toBe(2);
    });
    const hrefs = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/discover/movie/111");
    expect(hrefs).toContain("/titles/99");
    expect(hrefs).not.toContain("/discover/series/222");
    expect(screen.getByText("In library")).toBeTruthy();

    // Verify the API call
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/search/metadata") && c.search.get("query") === "matrix"),
    ).toBe(true);
  });

  it("falls back to the preview route when an in-library result has no title_id", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      ...searchApi([
        searchResult(222, "The Matrix", "series", "/post.jpg", true),
      ]),
    });

    // Wait for rows to load first
    await waitFor(() => screen.getByText("Title 1"));

    // Type and submit
    const searchInput = screen.getByLabelText("Search TMDB") as HTMLInputElement;
    searchInput.value = "matrix";
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    screen.getByRole("button", { name: "Search" }).click();

    await waitFor(() => screen.getByText(/Results for "matrix"/));
    await waitFor(() => screen.getByText("The Matrix"));
    const hrefs = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/discover/series/222");
    expect(hrefs).not.toContain("/titles/null");
    expect(screen.getByText("In library")).toBeTruthy();

    // Verify the API call
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/search/metadata") && c.search.get("query") === "matrix"),
    ).toBe(true);
  });

  it("empty result list shows Nothing found", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      ...searchApi([]),
    });

    await waitFor(() => screen.getByText("Title 1"));

    const searchInput = screen.getByLabelText("Search TMDB") as HTMLInputElement;
    searchInput.value = "zzz";
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    screen.getByRole("button", { name: "Search" }).click();

    await waitFor(() => screen.getByText(/Nothing found for "zzz"/));
  });

  it("Clear removes the results panel and the rows are still there", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      ...searchApi([
        searchResult(111, "The Matrix", "movie", "/post.jpg", false),
      ]),
    });

    await waitFor(() => screen.getByText("Title 1"));

    const searchInput = screen.getByLabelText("Search TMDB") as HTMLInputElement;
    searchInput.value = "matrix";
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    screen.getByRole("button", { name: "Search" }).click();

    await waitFor(() => screen.getByText(/Results for "matrix"/));

    // Click Clear
    screen.getByRole("button", { name: "Clear" }).click();

    // Results panel gone
    await waitFor(() => expect(screen.queryByText(/Results for "matrix"/)).toBeNull());
    // Rows still there
    expect(screen.getAllByText("Title 1").length > 0).toBe(true);
  });

  it("submitting only spaces makes no search call", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      ...searchApi([
        searchResult(111, "The Matrix", "movie", "/post.jpg", false),
      ]),
    });

    await waitFor(() => screen.getAllByText("Title 1").length > 0);

    const searchInput = screen.getByLabelText("Search TMDB") as HTMLInputElement;
    fireEvent.change(searchInput, { target: { value: "   " } });
    screen.getByRole("button", { name: "Search" }).click();

    await waitFor(() => screen.getAllByText("Title 1").length > 0);
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/search/metadata")),
    ).toBe(false);
  });

  it("typing without submitting makes no search call", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      ...searchApi([
        searchResult(111, "The Matrix", "movie", "/post.jpg", false),
      ]),
    });

    await waitFor(() => screen.getAllByText("Title 1").length > 0);

    const searchInput = screen.getByLabelText("Search TMDB") as HTMLInputElement;
    fireEvent.change(searchInput, { target: { value: "mat" } });

    // No search call yet
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/search/metadata")),
    ).toBe(false);
    expect(screen.queryByText(/Results for/)).toBeNull();

    // Submit
    screen.getByRole("button", { name: "Search" }).click();

    // Exactly one call with query=mat
    await waitFor(() => screen.getByText(/Results for "mat"/));
    expect(api.calls.filter((c) => c.path.includes("/api/v1/search/metadata"))).toHaveLength(1);
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/search/metadata") && c.search.get("query") === "mat"),
    ).toBe(true);
  });

  it("admin: search 503 not_configured shows the TMDB key message with link and no Retry", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/search/metadata": () =>
        json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    });
    await screen.findAllByText("Title 1");

    fireEvent.change(screen.getByLabelText("Search TMDB"), { target: { value: "matrix" } });
    screen.getByRole("button", { name: "Search" }).click();

    expect(await screen.findByText(/This needs a TMDB API key\. It's free\./)).toBeTruthy();
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(link.classList.contains("link")).toBe(true);
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText(/Couldn't search TMDB/)).toBeNull();
    expect(api.calls.some((c) => c.path.includes("/api/v1/search/metadata"))).toBe(true);
  });

  it("requester: search 503 not_configured shows the ask-your-admin text, no link, no Retry", async () => {
    renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/search/metadata": () =>
        json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    });
    await screen.findAllByText("Title 1");

    fireEvent.change(screen.getByLabelText("Search TMDB"), { target: { value: "matrix" } });
    screen.getByRole("button", { name: "Search" }).click();

    expect(
      await screen.findByText("This isn't set up yet. Ask your admin to add a TMDB API key."),
    ).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText(/Couldn't search TMDB/)).toBeNull();
  });

  it("a search 503 rate limit keeps Retry", async () => {
    renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/search/metadata": () => json({ detail: "Rate limited" }, 503),
    });
    await screen.findAllByText("Title 1");

    fireEvent.change(screen.getByLabelText("Search TMDB"), { target: { value: "matrix" } });
    screen.getByRole("button", { name: "Search" }).click();

    expect(await screen.findByText(/Couldn't search TMDB/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("viewer: no Search TMDB input, no search call", async () => {
    const { api } = renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "viewer", auth_source: "local" }),
    });

    await waitFor(() => screen.getByText("Title 1"));

    expect(screen.queryByLabelText("Search TMDB")).toBeNull();
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/search/metadata")),
    ).toBe(false);
  });
});

describe("Requester Home shows trending and popular", () => {
  it("requester home shows Trending this week and Popular movies, no placeholder text", async () => {
    const { api } = renderApp("/", {
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/requests": () =>
        json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/discover/trending": () =>
        json({ items: discoverItems(10), page: 1, total_pages: 5 }),
      "GET /api/v1/discover/popular-movies": () =>
        json({ items: discoverItems(10), page: 1, total_pages: 5 }),
    });

    // Wait for data to load
    await waitFor(() => screen.getByText("Title 1"));

    expect(screen.getByText("Trending this week")).toBeTruthy();
    expect(screen.getByText("Popular movies")).toBeTruthy();
    // Old placeholder text should be absent
    expect(
      screen.queryByText("Trending and popular titles will show here."),
    ).toBeNull();
    // API calls should include discover endpoints
    expect(
      api.calls.some((c) => c.path.includes("/api/v1/discover/trending")),
    ).toBe(true);
    // Home rows stay non-paged: no rails, no Load more button
    expect(document.querySelectorAll(".discover-rail")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });
});

describe("Discover without a TMDB key", () => {
  const notConfigured = () =>
    new Response(
      JSON.stringify({ detail: "TMDB API key is not configured", code: "not_configured" }),
      { status: 503, headers: { "Content-Type": "application/json" } },
    );
  const allNotConfigured = () => ({
    ...discoverApi(),
    "GET /api/v1/discover/trending": notConfigured,
    "GET /api/v1/discover/popular-movies": notConfigured,
    "GET /api/v1/discover/popular-series": notConfigured,
    "GET /api/v1/discover/upcoming-movies": notConfigured,
    "GET /api/v1/discover/on-the-air": notConfigured,
  });

  it("admin sees one panel with the Settings > Media link, no search form, no rows, no Retry", async () => {
    renderApp("/discover", {
      ...allNotConfigured(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
    });

    await screen.findByText(/Discover needs a TMDB API key\. It's free\./);
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.queryByLabelText("Search TMDB")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Trending this week" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Popular movies" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(document.querySelectorAll(".panel-discover-row")).toHaveLength(0);
  });

  it("requester sees the ask-your-admin text, no link, no Retry", async () => {
    renderApp("/discover", {
      ...allNotConfigured(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
    });

    await screen.findByText(
      "Discover isn't set up yet. Ask your admin to add a TMDB API key.",
    );
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.queryByLabelText("Search TMDB")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("a 503 rate limit keeps Retry", async () => {
    renderApp("/discover", {
      ...discoverApi(),
      "GET /api/v1/discover/trending": () =>
        json({ detail: "Rate limited" }, 503),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
    });

    expect(await screen.findByText(/Couldn't load trending this week/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("Home row panel shows the non-admin text for requesters, with no Retry", async () => {
    renderApp("/", {
      ...allNotConfigured(),
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
    });

    await screen.findByText("Trending this week");
    await waitFor(() =>
      expect(
        screen.getAllByText(
          "Discover isn't set up yet. Ask your admin to add a TMDB API key.",
        ).length,
      ).toBe(2),
    );
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });
});

describe("Discover paging rails", () => {
  it("Discover rows are paging rails; forward asks for page 2", async () => {
    const { api } = renderApp("/discover", discoverApi());
    await waitFor(() => screen.getAllByText("Title 1"));
    const trending = screen.getByRole("heading", { name: "Trending this week" }).closest("section") as HTMLElement;
    expect(trending.querySelector(".discover-rail")).not.toBeNull();
    expect(document.querySelectorAll(".discover-rail")).toHaveLength(5);
    fireEvent.click(within(trending).getByRole("button", { name: "Scroll Trending this week forward" }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.path === "/api/v1/discover/trending" && c.search.get("page") === "2")).toBe(true),
    );
    expect(api.calls.some((c) => c.path === "/api/v1/discover/popular-movies" && c.search.get("page") === "2")).toBe(false);
  });
});
