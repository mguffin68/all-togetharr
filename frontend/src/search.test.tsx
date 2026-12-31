import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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
    "GET /api/v1/auth/me": () =>
      json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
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

describe("SearchInput", () => {
  it("typing and pressing Enter navigates to /search?q=...", async () => {
    const { api } = renderApp("/");

    const input = await screen.findByRole("textbox", {
      name: "Search library and TMDB",
    }) as HTMLInputElement;
    expect(input).toBeTruthy();

    fireEvent.change(input, { target: { value: "matrix" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => {
      expect(window.location.pathname).toBe("/search");
      expect(window.location.search).toBe("?q=matrix");
    });
  });

  it("blank Enter does not navigate", async () => {
    const { api } = renderApp("/");

    const input = await screen.findByRole("textbox", {
      name: "Search library and TMDB",
    }) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => {
      expect(window.location.pathname).toBe("/");
    });
  });

  it("Ctrl+K focuses the input", async () => {
    renderApp("/");

    const input = await screen.findByRole("textbox", {
      name: "Search library and TMDB",
    }) as HTMLInputElement;
    expect(document.activeElement).not.toBe(input);

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });

    await waitFor(() => {
      expect(document.activeElement).toBe(input);
    });
  });

  it("Escape blurs the input", async () => {
    renderApp("/");

    const input = await screen.findByRole("textbox", {
      name: "Search library and TMDB",
    }) as HTMLInputElement;
    await userEvent.click(input);
    expect(document.activeElement).toBe(input);

    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(document.activeElement).not.toBe(input);
    });
  });

  it("the box shows the current q on /search", async () => {
    renderApp("/search?q=hello");

    const input = await screen.findByRole("textbox", {
      name: "Search library and TMDB",
    }) as HTMLInputElement;
    expect(input.value).toBe("hello");
  });
});

describe("SearchPage", () => {
  it("shows library hits linking to /titles/{id}", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/titles": () =>
        json({
          items: [
            {
              id: 10,
              type: "movie",
              name: "The Matrix",
              year: 1999,
              poster_path: "/post.jpg",
              status: "available",
            },
          ],
          total: 1,
          page: 1,
          page_size: 20,
        }),
    });

    await waitFor(() => screen.getByText("In your library"));
    await waitFor(() => screen.getByText("The Matrix"));

    const hrefs = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/titles/10");
  });

  it("shows TMDB hits linking to /titles/{id} for in-library results and to /discover/{type}/{id} otherwise", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json([
          {
            tmdb_id: 603,
            type: "movie",
            name: "The Matrix",
            year: 1999,
            poster_path: "/post.jpg",
            in_library: false,
            title_id: null,
          },
          {
            tmdb_id: 1,
            type: "series",
            name: "The Matrix Rebooted",
            year: 2024,
            poster_path: "/post2.jpg",
            in_library: true,
            title_id: 42,
          },
        ]),
    });

    await waitFor(() => screen.getByText("From TMDB"));
    await waitFor(() => screen.getByText("The Matrix"));
    await waitFor(() => screen.getByText("The Matrix Rebooted"));

    const hrefs = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/discover/movie/603");
    expect(hrefs).toContain("/titles/42");
    expect(hrefs).not.toContain("/discover/series/1");
    expect(screen.getByText("In library")).toBeTruthy();
  });

  it("falls back to the preview route when an in-library result has no title_id", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json([
          {
            tmdb_id: 603,
            type: "movie",
            name: "The Matrix",
            year: 1999,
            poster_path: "/post.jpg",
            in_library: true,
            title_id: null,
          },
        ]),
    });

    await waitFor(() => screen.getByText("The Matrix"));

    const hrefs = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/discover/movie/603");
    expect(hrefs).not.toContain("/titles/null");
  });

  it("library empty state shows 'Nothing in your library matches'", async () => {
    renderApp("/search?q=zzz", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json([]),
    });

    await waitFor(() =>
      screen.getByText("Nothing in your library matches."),
    );
  });

  it("TMDB empty state shows 'Nothing found on TMDB'", async () => {
    renderApp("/search?q=zzz", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json([]),
    });

    await waitFor(() => screen.getByText("Nothing found on TMDB."));
  });

  it("viewer role hides the TMDB section", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "viewer", auth_source: "local" }),
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
    });

    await waitFor(() => screen.getByText("In your library"));
    expect(screen.queryByText("From TMDB")).toBeNull();
  });

  it("403 on TMDB search hides the section", async () => {
    const { api } = renderApp("/search?q=matrix", {
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        new Response(JSON.stringify({ detail: "Not authorized" }), {
          status: 403,
          headers: { "Content-Type": "application/json" },
        }),
    });

    await waitFor(() => screen.getByText("In your library"));
    await waitFor(() =>
      expect(
        api.calls.some((c) => c.path.includes("/api/v1/search/metadata")),
      ).toBe(true),
    );
    // The section shows "Searching TMDB…" until the 403 has been read.
    await waitFor(() => expect(screen.queryByText("From TMDB")).toBeNull());
    expect(screen.queryByText("Not authorized")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("502 shows detail + Retry on TMDB search", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        new Response(JSON.stringify({ detail: "Bad Gateway" }), {
          status: 502,
          headers: { "Content-Type": "application/json" },
        }),
    });

    await waitFor(() => screen.getByText("Bad Gateway"));
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("TMDB key missing: admin sees the This text and link, no Retry", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    });

    await waitFor(() => screen.getByText(/This needs a TMDB API key\. It's free\./));
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("TMDB key missing: requester sees the This isn't set up yet text, no link, no Retry", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    });

    await waitFor(() =>
      screen.getByText("This isn't set up yet. Ask your admin to add a TMDB API key."),
    );
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("a 503 rate limit keeps the detail and Retry", async () => {
    renderApp("/search?q=matrix", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () =>
        json({ detail: "Rate limited" }, 503),
    });

    await waitFor(() => screen.getByText(/Rate limited/));
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("empty q shows 'Type in the search box and press Enter'", async () => {
    renderApp("/search");

    await waitFor(() =>
      screen.getByText("Type in the search box and press Enter."),
    );
  });

  it("wraps long query and result text", async () => {
    const longText = "q".repeat(120);
    renderApp(`/search?q=${longText}`, {
      "GET /api/v1/titles": () =>
        json({
          items: [
            {
              id: 11,
              type: "movie",
              name: longText,
              year: 2020,
              poster_path: null,
              status: "available",
            },
          ],
          total: 1,
          page: 1,
          page_size: 20,
        }),
      "GET /api/v1/search/metadata": () => json([]),
    });

    await waitFor(() => screen.getByText(longText, { selector: "a" }));
    expect(document.querySelector(".search-page")).toBeTruthy();
  });

  it("shows the query in the heading", async () => {
    renderApp("/search?q=hello", {
      "GET /api/v1/titles": () =>
        json({ items: [], total: 0, page: 1, page_size: 20 }),
      "GET /api/v1/search/metadata": () => json([]),
    });

    // Wait for the library section to render (confirms SearchPage is mounted)
    await waitFor(() => screen.getByText("In your library"));
    // The heading should contain "hello" - find it in the h2
    const h2s = screen.getAllByRole("heading", { level: 2 });
    expect(h2s.length).toBeGreaterThan(0);
    expect(h2s[0].textContent).toContain("hello");
  });
});
