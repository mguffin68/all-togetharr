import { StrictMode } from "react";
import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import Shell from "./shell/Shell";
import HomePage from "./home/HomePage";
import { fakeApi, json, type Handler } from "./test/fakeApi";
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
  extraApi: Record<string, Handler> = {},
  options: { strict?: boolean } = {},
) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "viewer", auth_source: "local" }),
    ...extraApi,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  const tree = (
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>
  );
  return {
    ...render(options.strict === false ? tree : <StrictMode>{tree}</StrictMode>),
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

describe("role-based rail filtering", () => {
  function renderShell(path: string, role?: string | null) {
    window.history.replaceState(null, "", path);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <MemoryRouter initialEntries={[path]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Shell user={{ name: "alice" }} onLogout={() => {}} role={role}>
              <HomePage role={role} />
            </Shell>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
  }

  it("requester sees only Home, Library, Calendar in the rail", () => {
    renderShell("/", "requester");

    // nav rail only: use the nav element's links
    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLinks = nav.querySelectorAll("a.shell-nav-item");
    const navLabels = Array.from(navLinks).map(a => a.textContent?.trim());

    expect(navLabels).toContain("Home");
    expect(navLabels).toContain("Library");
    expect(navLabels).toContain("Calendar");

    expect(navLabels).not.toContain("Queue");
    expect(navLabels).not.toContain("Wanted");
    expect(navLabels).not.toContain("Indexers");
    expect(navLabels).not.toContain("Activity");
    expect(navLabels).not.toContain("System");
    expect(navLabels).not.toContain("Settings");
  });

  it("viewer sees only Home, Library, Calendar in the rail", () => {
    renderShell("/", "viewer");

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLinks = nav.querySelectorAll("a.shell-nav-item");
    const navLabels = Array.from(navLinks).map(a => a.textContent?.trim());

    expect(navLabels).toContain("Home");
    expect(navLabels).toContain("Library");
    expect(navLabels).toContain("Calendar");

    expect(navLabels).not.toContain("Queue");
    expect(navLabels).not.toContain("Wanted");
    expect(navLabels).not.toContain("Indexers");
    expect(navLabels).not.toContain("Activity");
    expect(navLabels).not.toContain("System");
    expect(navLabels).not.toContain("Settings");
  });

  it("manager sees all nav items including Queue and Wanted", () => {
    renderShell("/", "manager");

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLinks = nav.querySelectorAll("a.shell-nav-item");
    const navLabels = Array.from(navLinks).map(a => a.textContent?.trim());

    expect(navLabels).toContain("Home");
    expect(navLabels).toContain("Library");
    expect(navLabels).toContain("Queue");
    expect(navLabels).toContain("Calendar");
    expect(navLabels).toContain("Wanted");
    expect(navLabels).not.toContain("Indexers");
    expect(navLabels).not.toContain("Activity");
    expect(navLabels).toContain("System");
    expect(navLabels).toContain("Settings");
  });

  it("admin sees all nav items including Queue and Wanted", () => {
    renderShell("/", "admin");

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLinks = nav.querySelectorAll("a.shell-nav-item");
    const navLabels = Array.from(navLinks).map(a => a.textContent?.trim());

    expect(navLabels).toContain("Queue");
    expect(navLabels).toContain("Wanted");
    expect(navLabels).not.toContain("Indexers");
  });
});

describe("manager-only route gating", () => {
  it("requester opening /queue sees ManagersOnly and fetch was never called for downloads", async () => {
    const { api } = renderApp("/queue", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/downloads": () => json({ items: [] }),
    });

    expect(await screen.findByText("This page is for managers.")).toBeTruthy();
    expect(api.calls.some((c) => c.path.includes("/api/v1/downloads"))).toBe(false);
  });

  it("manager opening /queue sees Queue page and fetch is called for downloads", async () => {
    const { api } = renderApp("/queue", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "manager", auth_source: "local" }),
      "GET /api/v1/downloads": () => json({ items: [] }),
    });

    expect(screen.queryByText("This page is for managers.")).toBeNull();
    await waitFor(() => {
      expect(api.calls.some((c) => c.path.includes("/api/v1/downloads"))).toBe(true);
    });
  });

  it("requester opening /system sees ManagersOnly and fetch was never called for health checks", async () => {
    const { api } = renderApp("/system", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "requester", auth_source: "local" }),
      "GET /api/v1/health/checks": () => json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });

    expect(await screen.findByText("This page is for managers.")).toBeTruthy();
    expect(api.calls.some((c) => c.path.includes("/api/v1/health/checks"))).toBe(false);
  });
});

describe("/indexers redirect", () => {
  const flaresolverr = () =>
    json({ key: "indexers.flaresolverr_url", value: null, secret: false, is_set: false });

  it("manager opening /indexers is redirected to Settings and sees Settings are for admins", async () => {
    const { api } = renderApp("/indexers", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "manager", auth_source: "local" }),
    });

    expect(await screen.findByText("Settings are for admins.")).toBeTruthy();
    expect(window.location.pathname).toBe("/settings/indexers");
    expect(api.calls.some((c) => c.path.startsWith("/api/v1/indexers"))).toBe(false);
  });

  it("admin opening /indexers is redirected to Settings > Indexers and sees the Indexer activity panel", async () => {
    renderApp("/indexers", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/indexers": () => json([]),
      "GET /api/v1/indexers/stats": () => json({ days: 7, items: [] }),
      "GET /api/v1/settings/indexers.flaresolverr_url": flaresolverr,
    });

    expect(await screen.findByRole("region", { name: "Indexer activity" })).toBeTruthy();
    expect(window.location.pathname).toBe("/settings/indexers");
  });

  it("admin /indexers?x=1 redirect preserves the query string", async () => {
    renderApp("/indexers?x=1", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
      "GET /api/v1/indexers": () => json([]),
      "GET /api/v1/indexers/stats": () => json({ days: 7, items: [] }),
      "GET /api/v1/settings/indexers.flaresolverr_url": flaresolverr,
    });

    expect(await screen.findByRole("region", { name: "Indexer activity" })).toBeTruthy();
    expect(window.location.pathname).toBe("/settings/indexers");
    expect(window.location.search).toBe("?x=1");
  });
});

describe("TitlePage role gating", () => {
  it("viewer TitlePage never calls history or downloads APIs", async () => {
    let adminApiCalled = false;
    const movie = {
      id: 1,
      type: "movie",
      tmdb_id: 1399,
      tvdb_id: null,
      imdb_id: "tt0133093",
      name: "The Matrix",
      year: 1999,
      overview: "A computer hacker learns about the true nature of reality.",
      poster_path: "/matrix.jpg",
      status: "available",
      monitored: true,
      tags: ["sci-fi"],
      added_at: "2026-01-01T00:00:00Z",
      seasons: [],
      in_cinemas_at: "1999-03-31",
      digital_release_at: null,
      physical_release_at: null,
      minimum_availability: "released",
      available: true,
      available_on: null,
      jellyfin_url: null,
      watched_by: [],
    };

    const { api } = renderApp("/titles/1", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "viewer", auth_source: "local" }),
      "GET /api/v1/titles/1": () => json(movie),
      "GET /api/v1/titles/1/history": () => { adminApiCalled = true; return json({ items: [], total: 0, page: 1, page_size: 50 }); },
      "GET /api/v1/titles/1/downloads": () => { adminApiCalled = true; return json({ items: [] }); },
    });

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 2, name: "The Matrix" })).toBeTruthy();
    });

    expect(adminApiCalled).toBe(false);
    expect(api.calls.some((c) => c.path.includes("/api/v1/titles/1/history"))).toBe(false);
    expect(api.calls.some((c) => c.path.includes("/api/v1/titles/1/downloads"))).toBe(false);
  });

  it("manager TitlePage calls history and downloads APIs", async () => {
    const movie = {
      id: 1,
      type: "movie",
      tmdb_id: 1399,
      tvdb_id: null,
      imdb_id: "tt0133093",
      name: "The Matrix",
      year: 1999,
      overview: "A computer hacker learns about the true nature of reality.",
      poster_path: "/matrix.jpg",
      status: "available",
      monitored: true,
      tags: ["sci-fi"],
      added_at: "2026-01-01T00:00:00Z",
      seasons: [],
      in_cinemas_at: "1999-03-31",
      digital_release_at: null,
      physical_release_at: null,
      minimum_availability: "released",
      available: true,
      available_on: null,
      jellyfin_url: null,
      watched_by: [],
    };

    const { api } = renderApp("/titles/1", {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "manager", auth_source: "local" }),
      "GET /api/v1/titles/1": () => json(movie),
      "GET /api/v1/titles/1/history": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/1/downloads": () => json({ items: [] }),
    });

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 2, name: "The Matrix" })).toBeTruthy();
    });

    await waitFor(() => {
      expect(api.calls.some((c) => c.path.includes("/api/v1/titles/1/history"))).toBe(true);
    });
    await waitFor(() => {
      expect(api.calls.some((c) => c.path.includes("/api/v1/titles/1/downloads"))).toBe(true);
    });
  });
});

describe("HomePage role gating", () => {
  function homeApi(role: string) {
    return {
      "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role, auth_source: "local" }),
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/calendar": () => json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
      "GET /api/v1/media-server": () => json({ configured: false }),
      "GET /api/v1/download-client": () => json({ configured: false }),
      "GET /api/v1/downloads": () => json({ items: [] }),
      "GET /api/v1/health/checks": () => json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/discover/trending": () =>
        json({ items: [{ tmdb_id: 1, type: "movie", name: "Trending", year: 2024, overview: "", poster_path: "/p.jpg", in_library: null, requested: false }], page: 1, total_pages: 1 }),
      "GET /api/v1/discover/popular-movies": () =>
        json({ items: [{ tmdb_id: 2, type: "movie", name: "Popular", year: 2024, overview: "", poster_path: "/p.jpg", in_library: null, requested: false }], page: 1, total_pages: 1 }),
    };
  }

  const managerOnlyPaths = ["/api/v1/downloads", "/api/v1/health/checks", "/api/v1/root-folders"];

  it("viewer Home never calls downloads, health checks or root folders", async () => {
    const { api } = renderApp("/", homeApi("viewer"));

    // Trending panel mounts; a viewer's home panels fire queries.
    expect(await screen.findByRole("heading", { level: 2, name: "Trending this week" })).toBeTruthy();

    for (const path of managerOnlyPaths) {
      expect(api.calls.some((c) => c.path.includes(path))).toBe(false);
    }
  });

  it("manager Home calls downloads and health checks but never root folders", async () => {
    const { api } = renderApp("/", homeApi("manager"));

    await waitFor(() => {
      expect(api.calls.some((c) => c.path.includes("/api/v1/downloads"))).toBe(true);
    });
    await waitFor(() => {
      expect(api.calls.some((c) => c.path.includes("/api/v1/health/checks"))).toBe(true);
    });
    expect(screen.queryByRole("heading", { name: "Disk" })).toBeNull();
    expect(api.calls.some((c) => c.path.includes("/api/v1/root-folders"))).toBe(false);
  });
});

describe("guided setup routing", () => {
  const admin = (setup_state?: string) => ({
    id: 1,
    name: "alice",
    role: "admin",
    auth_source: "local",
    ...(setup_state ? { setup_state } : {}),
  });

  const setupStepApi = (): Record<string, () => Response> => ({
    "GET /api/v1/settings/tmdb.api_key": () =>
      json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    "GET /api/v1/download-client": () => json({ detail: "Not Found" }, 404),
    "GET /api/v1/indexers": () => json([]),
    "GET /api/v1/root-folders": () => json({ items: [] }),
    "GET /api/v1/media-server/servers": () => json([]),
    "GET /api/v1/health/checks": () =>
      json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
  });

  it("guide sends every other desktop path to /setup and opens step 2", async () => {
    for (const path of ["/", "/discover", "/settings/media", "/setupx"]) {
      const { api } = renderApp(path, {
        "GET /api/v1/auth/me": () => json(admin("guide")),
        ...setupStepApi(),
      });

      expect(
        await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
      ).toBeTruthy();
      expect(window.location.pathname).toBe("/setup/tmdb");
      expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
      expect(screen.queryByRole("search")).toBeNull();
      expect(screen.queryByLabelText("Search library and TMDB")).toBeNull();
      expect(api.calls.some((c) => c.path === "/api/v1/health/checks")).toBe(false);
      cleanup();
    }
  });

  it("guide keeps /setup/tmdb open without redirecting in a loop", async () => {
    const { api } = renderApp("/setup/tmdb", {
      "GET /api/v1/auth/me": () => json(admin("guide")),
      ...setupStepApi(),
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 80));

    expect(window.location.pathname).toBe("/setup/tmdb");
    expect(
      screen.getByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    expect(
      api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/settings/tmdb.api_key",
      ),
    ).toHaveLength(1);
  });

  it("checklist opens /setup paths and leaves the other paths normal", async () => {
    const setup = renderApp("/setup", {
      "GET /api/v1/auth/me": () => json(admin("checklist")),
      ...setupStepApi(),
    });
    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    expect(window.location.pathname).toBe("/setup/tmdb");
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(setup.api.calls.some((c) => c.path === "/api/v1/health/checks")).toBe(false);
    cleanup();

    const { api } = renderApp("/", {
      "GET /api/v1/auth/me": () => json(admin("checklist")),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });
    await waitFor(() =>
      expect(api.calls.some((c) => c.path === "/api/v1/health/checks")).toBe(true),
    );
    expect(window.location.pathname).toBe("/");
    expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
  });

  it("no setup_state sends the admin from setup paths to Home and sends no setup request", async () => {
    const { api } = renderApp("/setup/tmdb", {
      "GET /api/v1/auth/me": () => json(admin()),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });

    await waitFor(() => expect(window.location.pathname).toBe("/"));
    expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
    expect(api.calls.some((c) => c.path === "/api/v1/setup")).toBe(false);
    expect(api.calls.some((c) => c.path === "/api/v1/settings/tmdb.api_key")).toBe(false);
    expect(api.calls.some((c) => c.path === "/api/v1/download-client")).toBe(false);
  });

  it.each([
    ["manager", "guide"],
    ["manager", "checklist"],
    ["viewer", "guide"],
    ["requester", "checklist"],
  ])("non-admin %s with %s is sent from /setup to Home", async (role, state) => {
    const { api } = renderApp("/setup/tmdb", {
      "GET /api/v1/auth/me": () =>
        json({ id: 1, name: "alice", role, auth_source: "local", setup_state: state }),
      ...setupStepApi(),
    });

    await waitFor(() => expect(window.location.pathname).toBe("/"));
    expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
    expect(api.calls.some((c) => c.path === "/api/v1/settings/tmdb.api_key")).toBe(false);
  });

  it.each([
    { strict: true, label: "StrictMode" },
    { strict: false, label: "without StrictMode" },
  ])(
    "goes Home when the setup becomes done elsewhere at the next auth-me refetch ($label)",
    async ({ strict }) => {
      let done = false;
      const { client } = renderApp(
        "/setup/tmdb",
        {
          "GET /api/v1/auth/me": () => json(done ? admin() : admin("guide")),
          ...setupStepApi(),
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
      ).toBeTruthy();
      expect(window.location.pathname).toBe("/setup/tmdb");

      done = true;
      await act(async () => {
        await client.refetchQueries({ queryKey: ["auth-me"] });
      });

      await waitFor(() => expect(window.location.pathname).toBe("/"));
      expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
    },
  );

  it.each(["/m", "/m/"])("%s never redirects to the guided setup", async (path) => {
    const { api } = renderApp(path, {
      "GET /api/v1/auth/me": () => json(admin("guide")),
      ...setupStepApi(),
    });

    await waitFor(() => expect(document.querySelector(".phone-root")).toBeTruthy());
    await waitFor(() => expect(window.location.pathname.startsWith("/m/")).toBe(true));
    expect(window.location.pathname).not.toBe("/setup");
    expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
    expect(api.calls.some((c) => c.path === "/api/v1/settings/tmdb.api_key")).toBe(false);
  });
});

describe("guided setup last screen in the whole App", () => {
  function allDoneStepApi(): Record<string, () => Response> {
    return {
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: true }),
      "GET /api/v1/download-client": () =>
        json({
          id: 1,
          kind: "qbittorrent",
          base_url: "http://localhost:8080",
          username: "admin",
          has_password: true,
          category: "all-togetharr",
          enabled: true,
        }),
      "GET /api/v1/download-client/engine-token": () => json({ available: false }),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "GET /api/v1/indexers": () =>
        json([
          {
            id: 1,
            name: "Indexer",
            base_url: "http://tracker",
            has_api_key: true,
            categories: [2000],
            priority: 25,
            enabled: true,
            last_success_at: null,
            last_error_kind: null,
            consecutive_failures: 0,
            query_limit_per_day: null,
            grab_limit_per_day: null,
            disabled_until: null,
          },
        ]),
      "GET /api/v1/root-folders": () =>
        json({
          items: [
            {
              id: 1,
              path: "/data/media/movies",
              accessible: true,
              free_space: null,
              total_space: null,
            },
          ],
        }),
      "GET /api/v1/media-server/servers": () => json([]),
    };
  }

  function lastScreenApi(state: string, allDone = true): Record<string, () => Response> {
    return {
      "GET /api/v1/auth/me": () =>
        json({
          id: 1,
          name: "alice",
          role: "admin",
          auth_source: "local",
          setup_state: state,
        }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      ...allDoneStepApi(),
      ...(allDone
        ? {}
        : {
            "GET /api/v1/indexers": () => json([]),
            "GET /api/v1/root-folders": () => json({ items: [] }),
          }),
      "PUT /api/v1/setup": () => json({ state: allDone ? "done" : "checklist" }),
      "GET /api/v1/quality-profiles": () =>
        json({ items: [{ id: 1, name: "HD", is_default: true }] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    };
  }

  it("Add your first movie from the last screen ends on the add movie page, not Home", async () => {
    const { api } = renderApp("/setup/ready", lastScreenApi("guide"));

    expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
    await userEvent.click(screen.getByRole("link", { name: "Add your first movie" }));

    await waitFor(() => expect(window.location.pathname).toBe("/movies/add"));
    expect(await screen.findByRole("heading", { level: 2, name: "Add a movie" })).toBeTruthy();
    expect(screen.queryByText("Watching")).toBeNull();
    expect(screen.queryByText("Needs attention")).toBeNull();
    expect(
      api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
    ).toEqual({ state: "done" });
  });

  it("Import movies from a checklist last screen ends on the import page, not Home", async () => {
    const { api } = renderApp("/setup/ready", lastScreenApi("checklist"));

    expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
    await userEvent.click(screen.getByRole("link", { name: "Import movies" }));

    await waitFor(() => expect(window.location.pathname).toBe("/movies/import"));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Import existing library" }),
    ).toBeTruthy();
    expect(screen.queryByText("Watching")).toBeNull();
    expect(screen.queryByText("Needs attention")).toBeNull();
    expect(
      api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
    ).toEqual({ state: "done" });
  });

  describe.each([
    { strict: true, label: "StrictMode" },
    { strict: false, label: "without StrictMode" },
  ])("ways out $label", ({ strict }) => {
    const readyActions: Array<{
      name: string;
      role: "button" | "link";
      path: string;
      title: string;
      bodyHeading?: string;
    }> = [
      {
        name: "Add your first movie",
        role: "link",
        path: "/movies/add",
        title: "Add movie",
        bodyHeading: "Add a movie",
      },
      {
        name: "Import movies",
        role: "link",
        path: "/movies/import",
        title: "Import movies",
        bodyHeading: "Import existing library",
      },
      {
        name: "Import series",
        role: "link",
        path: "/series/import",
        title: "Import series",
        bodyHeading: "Import series",
      },
      { name: "Go to Home", role: "button", path: "/", title: "Home" },
    ];

    it.each(readyActions)(
      "All set: $name saves done then ends on $path ($title)",
      async ({ name, role, path, title, bodyHeading }) => {
        const { api } = renderApp("/setup/ready", lastScreenApi("guide", true), { strict });

        expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
        await userEvent.click(screen.getByRole(role, { name }));

        await waitFor(() => expect(window.location.pathname).toBe(path));
        expect(await screen.findByRole("heading", { level: 1, name: title })).toBeTruthy();
        if (bodyHeading) {
          await waitFor(() =>
            expect(
              screen.getByRole("heading", { level: 2, name: bodyHeading }),
            ).toBeTruthy(),
          );
        }
        expect(screen.queryByRole("heading", { level: 2, name: "All set" })).toBeNull();
        expect(
          api.calls
            .filter((c) => c.method === "PUT" && c.path === "/api/v1/setup")
            .map((c) => c.body),
        ).toEqual([{ state: "done" }]);
      },
    );

    it.each(
      ["guide", "checklist"].flatMap((state) =>
        readyActions
          .filter((action) => action.name !== "Add your first movie")
          .map((action) => ({ ...action, state })),
      ),
    )(
      "Almost there from $state: $name saves checklist then ends on $path ($title)",
      async ({ name, role, path, title, bodyHeading, state }) => {
        const { api, client } = renderApp(
          "/setup/ready",
          lastScreenApi(state, false),
          { strict },
        );

        expect(
          await screen.findByRole("heading", { level: 2, name: "Almost there" }),
        ).toBeTruthy();
        expect(screen.queryByRole("link", { name: "Add your first movie" })).toBeNull();
        await userEvent.click(screen.getByRole(role, { name }));

        await waitFor(() => expect(window.location.pathname).toBe(path));
        expect(await screen.findByRole("heading", { level: 1, name: title })).toBeTruthy();
        if (bodyHeading) {
          await waitFor(() =>
            expect(
              screen.getByRole("heading", { level: 2, name: bodyHeading }),
            ).toBeTruthy(),
          );
        }
        expect(screen.queryByRole("heading", { level: 2, name: "Almost there" })).toBeNull();
        expect(
          api.calls
            .filter((c) => c.method === "PUT" && c.path === "/api/v1/setup")
            .map((c) => c.body),
        ).toEqual([{ state: "checklist" }]);
        expect(client.getQueryData(["auth-me"])).toMatchObject({
          setup_state: "checklist",
        });
        if (path === "/") {
          expect(await screen.findByText("Finish setting up")).toBeTruthy();
          expect(screen.getByText("2 of 4 done")).toBeTruthy();
          const section = document.querySelector(".panel-home-setup") as HTMLElement;
          expect(section).toBeTruthy();
          expect(section.querySelectorAll(".warn-message")).toHaveLength(5);
        }
      },
    );

    it.each([
      { state: "guide", allDone: true, label: "all steps done" },
      { state: "checklist", allDone: false, label: "steps unfinished" },
    ])(
      "Finish later saves checklist and ends on Home ($state, $label)",
      async ({ state, allDone }) => {
        const { api } = renderApp(
          "/setup/tmdb",
          {
            ...lastScreenApi(state, allDone),
            "PUT /api/v1/setup": () => json({ state: "checklist" }),
          },
          { strict },
        );

        expect(
          await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
        ).toBeTruthy();
        await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

        await waitFor(() => expect(window.location.pathname).toBe("/"));
        expect(await screen.findByRole("heading", { level: 1, name: "Home" })).toBeTruthy();
        expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
        expect(
          api.calls
            .filter((c) => c.method === "PUT" && c.path === "/api/v1/setup")
            .map((c) => c.body),
        ).toEqual([{ state: "checklist" }]);
      },
    );

    it("stays on the step with the save error when the server answers an unexpected state", async () => {
      let answer: "guide" | "checklist" = "guide";
      const { api } = renderApp(
        "/setup/tmdb",
        {
          ...lastScreenApi("guide", false),
          "PUT /api/v1/setup": () => json({ state: answer }),
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
      ).toBeTruthy();
      await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

      expect(await screen.findByRole("alert")).toHaveProperty(
        "textContent",
        "Couldn't save. Try again.",
      );
      expect(window.location.pathname).toBe("/setup/tmdb");
      expect(
        screen.getByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
      ).toBeTruthy();
      expect(screen.queryByRole("heading", { level: 1, name: "Home" })).toBeNull();

      // The failed answer left no exit target behind: a real save still works.
      answer = "checklist";
      await userEvent.click(screen.getByRole("button", { name: "Finish later" }));
      await waitFor(() => expect(window.location.pathname).toBe("/"));
      expect(await screen.findByRole("heading", { level: 1, name: "Home" })).toBeTruthy();
      expect(
        api.calls
          .filter((c) => c.method === "PUT" && c.path === "/api/v1/setup")
          .map((c) => c.body),
      ).toEqual([{ state: "checklist" }, { state: "checklist" }]);
    });

    it("keeps the signed-out login on the start page when a save finishes after signing out", async () => {
      let resolvePut!: (response: Response) => void;
      const gate = new Promise<Response>((resolve) => {
        resolvePut = resolve;
      });
      renderApp(
        "/setup/ready",
        {
          ...lastScreenApi("guide", false),
          "PUT /api/v1/setup": () => gate,
          "POST /api/v1/auth/logout": () => json({ ok: true }),
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Almost there" }),
      ).toBeTruthy();
      await userEvent.click(screen.getByRole("link", { name: "Import movies" }));
      const header = screen.getByRole("banner");
      await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();

      await act(async () => {
        resolvePut(json({ state: "checklist" }));
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 30));
      });

      expect(window.location.pathname).toBe("/");
      expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
      expect(screen.queryByRole("heading", { level: 1, name: "Import movies" })).toBeNull();
      expect(screen.queryByRole("heading", { level: 1, name: "Home" })).toBeNull();
    });

    it("does not move anyone when a save finishes after Sign out was clicked but before logout answers", async () => {
      let resolvePut!: (response: Response) => void;
      const gate = new Promise<Response>((resolve) => {
        resolvePut = resolve;
      });
      let resolveLogout!: (response: Response) => void;
      const logoutGate = new Promise<Response>((resolve) => {
        resolveLogout = resolve;
      });
      renderApp(
        "/setup/ready",
        {
          ...lastScreenApi("guide", false),
          "PUT /api/v1/setup": () => gate,
          "POST /api/v1/auth/logout": () => logoutGate,
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Almost there" }),
      ).toBeTruthy();
      await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));
      const header = screen.getByRole("banner");
      await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));

      await act(async () => {
        resolvePut(json({ state: "checklist" }));
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 30));
      });
      expect(window.location.pathname).toBe("/setup/ready");
      expect(screen.queryByRole("heading", { level: 1, name: "Home" })).toBeNull();
      expect(
        screen.getByRole("heading", { level: 2, name: "Almost there" }),
      ).toBeTruthy();

      await act(async () => {
        resolveLogout(json({ ok: true }));
      });
      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
      expect(window.location.pathname).toBe("/");
    });

    it("leaves a step page to Home after a failed sign-out (500)", async () => {
      const { api } = renderApp(
        "/setup/tmdb",
        {
          ...lastScreenApi("guide", false),
          "POST /api/v1/auth/logout": () => json({ ok: true }, 500),
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
      ).toBeTruthy();
      const header = screen.getByRole("banner");
      await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
      await waitFor(() =>
        expect(
          api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/logout"),
        ).toBe(true),
      );
      expect(window.location.pathname).toBe("/setup/tmdb");

      await userEvent.click(screen.getByRole("button", { name: "Finish later" }));
      await waitFor(() => expect(window.location.pathname).toBe("/"));
      expect(await screen.findByRole("heading", { level: 1, name: "Home" })).toBeTruthy();
    });

    it("leaves the last page to the add movie page after a failed sign-out (network error)", async () => {
      const { api } = renderApp(
        "/setup/ready",
        {
          ...lastScreenApi("guide", true),
          "POST /api/v1/auth/logout": () => {
            throw new TypeError("Failed to fetch");
          },
        },
        { strict },
      );

      expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
      const header = screen.getByRole("banner");
      await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
      await waitFor(() =>
        expect(
          api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/logout"),
        ).toBe(true),
      );
      expect(window.location.pathname).toBe("/setup/ready");

      await userEvent.click(screen.getByRole("link", { name: "Add your first movie" }));
      await waitFor(() => expect(window.location.pathname).toBe("/movies/add"));
      expect(await screen.findByRole("heading", { level: 1, name: "Add movie" })).toBeTruthy();
    });

    it("leaves a step page to Home, then shows sign in when a held-open sign-out answers", async () => {
      let resolveLogout!: (response: Response) => void;
      const logoutGate = new Promise<Response>((resolve) => {
        resolveLogout = resolve;
      });
      const { api } = renderApp(
        "/setup/tmdb",
        {
          ...lastScreenApi("guide", false),
          "POST /api/v1/auth/logout": () => logoutGate,
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
      ).toBeTruthy();
      const header = screen.getByRole("banner");
      await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
      await waitFor(() =>
        expect(
          api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/logout"),
        ).toBe(true),
      );

      await userEvent.click(screen.getByRole("button", { name: "Finish later" }));
      await waitFor(() => expect(window.location.pathname).toBe("/"));
      expect(await screen.findByRole("heading", { level: 1, name: "Home" })).toBeTruthy();

      await act(async () => {
        resolveLogout(json({ ok: true }));
      });
      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    });

    it("does not take a different user out of the setup when an old save finishes", async () => {
      let currentUser = "alice";
      let resolvePut!: (response: Response) => void;
      const gate = new Promise<Response>((resolve) => {
        resolvePut = resolve;
      });
      const alice = {
        id: 1,
        name: "alice",
        role: "admin",
        auth_source: "local",
        setup_state: "guide",
      };
      const bob = {
        id: 2,
        name: "bob",
        role: "admin",
        auth_source: "local",
        setup_state: "guide",
      };
      const { client } = renderApp(
        "/setup/ready",
        {
          ...lastScreenApi("guide", false),
          "GET /api/v1/auth/me": () => json(currentUser === "alice" ? alice : bob),
          "PUT /api/v1/setup": () => gate,
        },
        { strict },
      );

      expect(
        await screen.findByRole("heading", { level: 2, name: "Almost there" }),
      ).toBeTruthy();
      await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

      currentUser = "bob";
      await act(async () => {
        await client.refetchQueries({ queryKey: ["auth-me"] });
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
      await act(async () => {
        resolvePut(json({ state: "checklist" }));
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 30));
      });

      // Bob starts at "/", which opens the guide on his first open step.
      expect(window.location.pathname).toBe("/setup/indexers");
      expect(screen.queryByRole("heading", { level: 1, name: "Home" })).toBeNull();
      expect(
        screen.getByRole("heading", { level: 2, name: "Step 4 of 6: Indexers" }),
      ).toBeTruthy();
      expect(client.getQueryData(["auth-me"])).toEqual(bob);
    });

    it("pressing Back after leaving does not loop", async () => {
      renderApp("/setup/tmdb", lastScreenApi("guide", true), { strict });
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
      for (const next of [
        "Step 3 of 6: Download client",
        "Step 4 of 6: Indexers",
        "Step 5 of 6: Root folders",
        "Step 6 of 6: Media server",
      ]) {
        await userEvent.click(screen.getByRole("button", { name: "Skip for now" }));
        expect(await screen.findByRole("heading", { level: 2, name: next })).toBeTruthy();
      }
      await userEvent.click(screen.getByRole("button", { name: "Continue" }));
      expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
      await userEvent.click(screen.getByRole("link", { name: "Add your first movie" }));
      await waitFor(() => expect(window.location.pathname).toBe("/movies/add"));
      expect(await screen.findByRole("heading", { level: 2, name: "Add a movie" })).toBeTruthy();

      await act(async () => {
        window.history.back();
      });

      await waitFor(() => expect(window.location.pathname).toBe("/"));
      expect(await screen.findByRole("heading", { level: 1, name: "Home" })).toBeTruthy();
      expect(screen.queryByRole("heading", { level: 2, name: /Step \d of 6/ })).toBeNull();
    });
  });
});
