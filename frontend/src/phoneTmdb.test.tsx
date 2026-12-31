import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { ApiError } from "./api";
import { tmdbFailureText, tmdbKeyText } from "./phone/PhoneTmdbNotice";
import { ThemeProvider } from "./theme";
import { fakeApi, healthy, json, type Handler } from "./test/fakeApi";

const ADMIN = {
  id: 1,
  name: "alice",
  role: "admin",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const MANAGER = {
  id: 2,
  name: "sam",
  role: "manager",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const REQUESTER = {
  id: 3,
  name: "pat",
  role: "requester",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const VIEWER = {
  id: 4,
  name: "lee",
  role: "viewer",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const ADMIN_PANEL_TEXT = "Discover needs a TMDB API key. It's free. You add it on the full desktop site.";
const OTHER_PANEL_TEXT = "Discover isn't set up yet. Ask your admin to add a TMDB API key.";
const ADMIN_SHEET_TEXT = "This needs a TMDB API key. It's free. You add it on the full desktop site.";
const OTHER_SHEET_TEXT = "This isn't set up yet. Ask your admin to add a TMDB API key.";

const MOVIE_DUNE = {
  tmdb_id: 42,
  type: "movie" as const,
  name: "Dune",
  year: 2021,
  overview: "A noble family becomes embroiled in a war for control.",
  poster_path: "/dune.jpg",
  in_library: null,
  requested: false,
};

const DISCOVER_PATHS = [
  "GET /api/v1/discover/trending",
  "GET /api/v1/discover/popular-movies",
  "GET /api/v1/discover/popular-series",
  "GET /api/v1/discover/upcoming-movies",
  "GET /api/v1/discover/on-the-air",
] as const;

const MISSING_KEY = () =>
  json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503);

function emptyPage(page = 1, totalPages = 1) {
  return { items: [], page, total_pages: totalPages };
}

function defaultDiscoverRoutes(overrides: Record<string, Handler> = {}) {
  return {
    "GET /api/health": healthy("1.0.0"),
    "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
    "GET /api/v1/auth/me": () => json(REQUESTER),
    "GET /api/v1/discover/trending": () => json({ items: [MOVIE_DUNE], page: 1, total_pages: 1 }),
    "GET /api/v1/discover/popular-movies": () => json(emptyPage()),
    "GET /api/v1/discover/popular-series": () => json(emptyPage()),
    "GET /api/v1/discover/upcoming-movies": () => json(emptyPage()),
    "GET /api/v1/discover/on-the-air": () => json(emptyPage()),
    ...overrides,
  };
}

function noKeyDiscoverRoutes(): Record<string, Handler> {
  return Object.fromEntries(DISCOVER_PATHS.map((path) => [path, MISSING_KEY]));
}

function discoverRoutesWithKey(hasKey: () => boolean): Record<string, Handler> {
  const good = defaultDiscoverRoutes();
  return Object.fromEntries(
    DISCOVER_PATHS.map((path) => [path, () => (hasKey() ? good[path]() : MISSING_KEY())]),
  );
}

function renderPhone(path = "/m/discover") {
  window.history.replaceState(null, "", path);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    ),
  };
}

let originalSwDescriptor: PropertyDescriptor | undefined;
let originalIoDescriptor: PropertyDescriptor | undefined;

beforeEach(() => {
  onlineManager.setOnline(true);
  vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
  originalSwDescriptor = Object.getOwnPropertyDescriptor(navigator, "serviceWorker");
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { register: vi.fn().mockResolvedValue({ update: vi.fn().mockResolvedValue(undefined) }) },
  });
  originalIoDescriptor = Object.getOwnPropertyDescriptor(globalThis, "IntersectionObserver");
  document.body.style.overflow = "";
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.body.style.overflow = "";
  window.history.replaceState(null, "", "/");
  if (originalSwDescriptor) {
    Object.defineProperty(navigator, "serviceWorker", originalSwDescriptor);
  } else {
    Reflect.deleteProperty(navigator as unknown as Record<string, unknown>, "serviceWorker");
  }
  if (originalIoDescriptor) {
    Object.defineProperty(globalThis, "IntersectionObserver", originalIoDescriptor);
  } else {
    Reflect.deleteProperty(globalThis as unknown as Record<string, unknown>, "IntersectionObserver");
  }
});

describe("phone TMDB notice pure helpers", () => {
  it("maps each known failure code to its short reason and returns null otherwise", () => {
    expect(tmdbFailureText(new ApiError(401, "bad key", "unauthorized"))).toBe(
      "TMDB rejected the API key.",
    );
    expect(tmdbFailureText(new ApiError(503, "slow down", "rate_limited"))).toBe(
      "TMDB is busy. Try again in a minute.",
    );
    expect(tmdbFailureText(new ApiError(502, "offline", "network"))).toBe(
      "Couldn't reach TMDB.",
    );
    expect(tmdbFailureText(new ApiError(502, "html", "bad_response"))).toBe(
      "TMDB sent an unexpected answer.",
    );
    expect(tmdbFailureText(new ApiError(503, "no key", "not_configured"))).toBeNull();
    expect(tmdbFailureText(new ApiError(500, "oops", "unknown_code"))).toBeNull();
    expect(tmdbFailureText(new ApiError(500, "oops"))).toBeNull();
    expect(tmdbFailureText(new Error("plain error"))).toBeNull();
  });

  it("builds the missing-key text for each role and context", () => {
    expect(tmdbKeyText("admin", true)).toBe(ADMIN_PANEL_TEXT);
    expect(tmdbKeyText("admin")).toBe(ADMIN_SHEET_TEXT);
    expect(tmdbKeyText("manager", true)).toBe(OTHER_PANEL_TEXT);
    expect(tmdbKeyText("requester")).toBe(OTHER_SHEET_TEXT);
  });
});

describe("phone Discover missing TMDB key panel", () => {
  it("shows one admin panel with the link and Retry, and no search box or rows", async () => {
    const api = fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/auth/me": () => json(ADMIN),
        ...noKeyDiscoverRoutes(),
      }),
    );
    renderPhone();

    expect(await screen.findByRole("heading", { level: 3, name: "TMDB key needed" })).toBeTruthy();
    expect(screen.getByText(ADMIN_PANEL_TEXT)).toBeTruthy();
    expect(screen.queryByText(OTHER_PANEL_TEXT)).toBeNull();

    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByRole("searchbox", { name: "Search movies and series" })).toBeNull();
    expect(screen.queryByText(/Couldn't load/i)).toBeNull();
    expect(api.calls.filter((c) => c.path.startsWith("/api/v1/discover/"))).toHaveLength(5);
  });

  it.each([
    ["manager", MANAGER],
    ["requester", REQUESTER],
    ["viewer", VIEWER],
  ])("shows one plain panel without a link for %s", async (_label, userRecord) => {
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/auth/me": () => json(userRecord),
        ...noKeyDiscoverRoutes(),
      }),
    );
    renderPhone();

    expect(await screen.findByRole("heading", { level: 3, name: "TMDB key needed" })).toBeTruthy();
    expect(screen.getByText(OTHER_PANEL_TEXT)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("detects a missing key from any row, not just trending", async () => {
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/popular-movies": MISSING_KEY,
      }),
    );
    renderPhone();

    expect(await screen.findByRole("heading", { level: 3, name: "TMDB key needed" })).toBeTruthy();
    expect(screen.getByText(OTHER_PANEL_TEXT)).toBeTruthy();
  });

  it("sends no extra Discover requests while the panel is open and recovers on Retry", async () => {
    const user = userEvent.setup();
    let hasKey = false;
    const api = fakeApi(
      defaultDiscoverRoutes(discoverRoutesWithKey(() => hasKey)),
    );
    renderPhone();

    expect(await screen.findByRole("heading", { level: 3, name: "TMDB key needed" })).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(api.calls.filter((c) => c.path.startsWith("/api/v1/discover/"))).toHaveLength(5);

    hasKey = true;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 3, name: "Trending this week" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 3, name: "TMDB key needed" })).toBeNull();
  });

  it("shows one panel when search fails for a missing key, keeping the typed text on Retry", async () => {
    const user = userEvent.setup();
    let hasKey = false;
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/search/metadata": () =>
          hasKey
            ? json([
                {
                  tmdb_id: 42,
                  type: "movie",
                  name: "Dune",
                  year: 2021,
                  overview: "Desert epic.",
                  poster_path: "/dune.jpg",
                  in_library: false,
                  title_id: null,
                },
              ])
            : MISSING_KEY(),
      }),
    );
    renderPhone();

    const input = await screen.findByRole("searchbox", { name: "Search movies and series" });
    await user.type(input, "Dune{Enter}");

    expect(await screen.findByRole("heading", { level: 3, name: "TMDB key needed" })).toBeTruthy();
    expect(screen.queryByRole("searchbox", { name: "Search movies and series" })).toBeNull();
    expect(screen.queryByRole("heading", { level: 3, name: "Trending this week" })).toBeNull();

    hasKey = true;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 3, name: "Search results" })).toBeTruthy();
    const restoredInput = screen.getByRole("searchbox", { name: "Search movies and series" }) as HTMLInputElement;
    expect(restoredInput.value).toBe("Dune");
    expect(await within(screen.getByRole("heading", { level: 3, name: "Search results" }).closest("section")!).findByRole("button", { name: /Dune/i })).toBeTruthy();
  });

  it("focuses the panel heading and announces an alert when the panel replaces a search box being typed in", async () => {
    const user = userEvent.setup();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/search/metadata": MISSING_KEY,
      }),
    );
    renderPhone();

    const input = await screen.findByRole("searchbox", { name: "Search movies and series" });
    await user.type(input, "Dune");
    expect(document.activeElement).toBe(input);
    await user.type(input, "{Enter}");

    const heading = await screen.findByRole("heading", { level: 3, name: "TMDB key needed" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(heading.getAttribute("tabindex")).toBe("-1");
    expect(within(heading.closest("section")!).getByRole("alert")).toHaveProperty(
      "textContent",
      OTHER_PANEL_TEXT,
    );
  });

  it("focuses the panel heading and keeps the alert after a Retry that fails again", async () => {
    const user = userEvent.setup();
    fakeApi(defaultDiscoverRoutes(noKeyDiscoverRoutes()));
    renderPhone();

    const heading = await screen.findByRole("heading", { level: 3, name: "TMDB key needed" });
    await waitFor(() => expect(document.activeElement).toBe(heading));

    await user.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      const current = screen.getByRole("heading", { level: 3, name: "TMDB key needed" });
      expect(document.activeElement).toBe(current);
    });
    expect(
      within(
        screen.getByRole("heading", { level: 3, name: "TMDB key needed" }).closest("section")!,
      ).getByRole("alert"),
    ).toHaveProperty("textContent", OTHER_PANEL_TEXT);
  });

  it("keeps focus in an open title sheet when the discover panel appears", async () => {
    const user = userEvent.setup();
    let hasKey = true;
    fakeApi(defaultDiscoverRoutes(discoverRoutesWithKey(() => hasKey)));
    const { queryClient } = renderPhone();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    const closeButton = within(dialog).getByRole("button", { name: "Close title details" });
    await waitFor(() => expect(document.activeElement).toBe(closeButton));

    hasKey = false;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["discover"] });
    });

    const heading = await screen.findByRole("heading", { level: 3, name: "TMDB key needed" });
    expect(document.activeElement).toBe(closeButton);
    expect(document.activeElement).not.toBe(heading);
  });

  it("shows the panel when a row that already has titles gets no key on a refresh", async () => {
    let hasKey = true;
    fakeApi(defaultDiscoverRoutes(discoverRoutesWithKey(() => hasKey)));
    const { queryClient } = renderPhone();
    expect(
      await screen.findByRole("heading", { level: 3, name: "Trending this week" }),
    ).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 3, name: "TMDB key needed" })).toBeNull();

    hasKey = false;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["discover"] });
    });

    expect(await screen.findByRole("heading", { level: 3, name: "TMDB key needed" })).toBeTruthy();
    expect(screen.getByText(OTHER_PANEL_TEXT)).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 3, name: "Trending this week" })).toBeNull();
  });
});

describe("phone Discover other TMDB failures", () => {
  it("shows the reason only on the failing row and retries only that row", async () => {
    const user = userEvent.setup();
    let failRow = true;
    const api = fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/popular-movies": () =>
          failRow
            ? json({ detail: "TMDB unreachable", code: "network" }, 502)
            : json(emptyPage()),
      }),
    );
    renderPhone();

    const section = (await screen.findByRole("heading", { level: 3, name: "Popular movies" })).closest("section")!;
    expect(await within(section).findByText("Couldn't load popular movies.")).toBeTruthy();
    expect(within(section).getByText("Couldn't reach TMDB.")).toBeTruthy();
    expect(within(section).getAllByRole("button", { name: "Retry" })).toHaveLength(1);
    expect(screen.queryByRole("heading", { level: 3, name: "TMDB key needed" })).toBeNull();
    expect(await screen.findByRole("heading", { level: 3, name: "Trending this week" })).toBeTruthy();

    const before = api.calls.length;
    failRow = false;
    await user.click(within(section).getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(within(section).queryByText("Couldn't load popular movies.")).toBeNull();
    });
    const after = api.calls.slice(before).filter((c) => c.path.startsWith("/api/v1/discover/"));
    expect(after.length).toBeGreaterThan(0);
    expect(after.every((c) => c.path === "/api/v1/discover/popular-movies")).toBe(true);
  });

  it("keeps five row messages and does not show the missing-key panel for 503 rate_limited", async () => {
    const rateLimited: Handler = () =>
      json({ detail: "TMDB rate limited", code: "rate_limited" }, 503);
    fakeApi(
      defaultDiscoverRoutes(
        Object.fromEntries(DISCOVER_PATHS.map((path) => [path, rateLimited])),
      ),
    );
    renderPhone();

    expect(await screen.findByText("Couldn't load trending this week.")).toBeTruthy();
    for (const text of [
      "Couldn't load popular movies.",
      "Couldn't load popular series.",
      "Couldn't load coming to cinemas.",
      "Couldn't load on the air.",
    ]) {
      expect(screen.getByText(text)).toBeTruthy();
    }
    expect(screen.getAllByText("TMDB is busy. Try again in a minute.")).toHaveLength(5);
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(5);
    expect(screen.queryByRole("heading", { level: 3, name: "TMDB key needed" })).toBeNull();
  });

  it("shows the known reason for search errors and keeps the server text otherwise", async () => {
    const user = userEvent.setup();
    let failWithCode: "bad_response" | "plain" = "bad_response";
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/search/metadata": () =>
          failWithCode === "bad_response"
            ? json({ detail: "Bad upstream body", code: "bad_response" }, 502)
            : json({ detail: "Search failed upstream" }, 500),
      }),
    );
    renderPhone();

    const input = await screen.findByRole("searchbox", { name: "Search movies and series" });
    await user.type(input, "Dune{Enter}");
    expect(await screen.findByText("TMDB sent an unexpected answer.")).toBeTruthy();
    expect(screen.queryByText("Bad upstream body")).toBeNull();

    failWithCode = "plain";
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Search failed upstream")).toBeTruthy();
  });
});

describe("phone Title Sheet TMDB messages", () => {
  it.each([
    ["admin", ADMIN, ADMIN_SHEET_TEXT, true],
    ["requester", REQUESTER, OTHER_SHEET_TEXT, false],
  ])("shows the %s missing-key notice once and Retry recovers", async (_label, userRecord, text, isAdmin) => {
    const user = userEvent.setup();
    let hasKey = false;
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/auth/me": () => json(userRecord),
        "GET /api/v1/discover/title/movie/42": () =>
          hasKey
            ? json({ ...MOVIE_DUNE, seasons: [], origin_country: "US", vote_average: 7.8 })
            : MISSING_KEY(),
      }),
    );
    renderPhone();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText(text)).toBeTruthy();
    expect(within(dialog).getAllByRole("alert")).toHaveLength(1);
    expect(within(dialog).getByRole("alert")).toHaveProperty("textContent", text);
    expect(within(dialog).queryByText(/Retry loading details/i)).toBeNull();
    expect(within(dialog).queryByText("Couldn't load title details.")).toBeNull();

    const link = within(dialog).queryByRole("link", { name: "Add your TMDB key" });
    if (isAdmin) {
      expect(link?.getAttribute("href")).toBe("/settings/media");
      expect(link?.getAttribute("target")).toBe("_blank");
      expect(link?.getAttribute("rel")).toBe("noopener noreferrer");
    } else {
      expect(link).toBeNull();
    }

    hasKey = true;
    await user.click(within(dialog).getByRole("button", { name: "Retry" }));
    expect(await within(dialog).findByRole("button", { name: "Request" })).toBeTruthy();
    expect(within(dialog).queryByText(text)).toBeNull();
  });

  it("shows the known reason for 502 unauthorized in the alert and keeps the bottom bar", async () => {
    const user = userEvent.setup();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({ detail: "TMDB key rejected", code: "unauthorized" }, 502),
      }),
    );
    renderPhone();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("TMDB rejected the API key.")).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(within(dialog).getByText(/Retry loading details to check request status\./)).toBeTruthy();
    expect(within(dialog).queryByRole("heading", { name: "TMDB key needed" })).toBeNull();
  });

  it.each([
    ["admin", ADMIN, ADMIN_SHEET_TEXT, true],
    ["requester", REQUESTER, OTHER_SHEET_TEXT, false],
  ])(
    "shows the %s missing-key text and admin link when the request answers 503 not_configured",
    async (_label, userRecord, text, isAdmin) => {
      const user = userEvent.setup();
      fakeApi(
        defaultDiscoverRoutes({
          "GET /api/v1/auth/me": () => json(userRecord),
          "GET /api/v1/discover/title/movie/42": () =>
            json({ ...MOVIE_DUNE, seasons: [], origin_country: "US", vote_average: 7.8 }),
          "POST /api/v1/requests": MISSING_KEY,
        }),
      );
      renderPhone();

      await user.click(await screen.findByRole("button", { name: /Dune/i }));
      const dialog = await screen.findByRole("dialog");
      await user.click(await within(dialog).findByRole("button", { name: "Request" }));
      expect(await within(dialog).findByText(text)).toBeTruthy();
      expect(within(dialog).getByRole("alert")).toHaveProperty("textContent", text);

      const link = within(dialog).queryByRole("link", { name: "Add your TMDB key" });
      if (isAdmin) {
        expect(link?.getAttribute("href")).toBe("/settings/media");
        expect(link?.getAttribute("target")).toBe("_blank");
        expect(link?.getAttribute("rel")).toBe("noopener noreferrer");
      } else {
        expect(link).toBeNull();
      }
    },
  );

  it("clears a missing-key request error when the preview loads again after it", async () => {
    const user = userEvent.setup();
    let failRequest = true;

    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({ ...MOVIE_DUNE, seasons: [], origin_country: "US", vote_average: 7.8 }),
        "POST /api/v1/requests": () =>
          failRequest
            ? MISSING_KEY()
            : json({ request: { status: "requested", stage: "requested" } }),
      }),
    );
    const { queryClient } = renderPhone();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    await user.click(await within(dialog).findByRole("button", { name: "Request" }));
    expect(await within(dialog).findByText(OTHER_SHEET_TEXT)).toBeTruthy();

    const before = queryClient.getQueryState(["discover-title", "movie", 42])?.dataUpdatedAt ?? 0;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["discover-title"] });
    });
    await waitFor(() =>
      expect(
        queryClient.getQueryState(["discover-title", "movie", 42])?.dataUpdatedAt,
      ).toBeGreaterThan(before),
    );

    await waitFor(() => expect(within(dialog).queryByText(OTHER_SHEET_TEXT)).toBeNull());
    expect(within(dialog).queryByRole("alert")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Request" })).toBeTruthy();

    failRequest = false;
    await user.click(within(dialog).getByRole("button", { name: "Request" }));
    expect(await within(dialog).findByText("Requested. You'll get it when it's ready.")).toBeTruthy();
  });

  it("keeps a non-key request error after the preview loads again", async () => {
    const user = userEvent.setup();

    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({ ...MOVIE_DUNE, seasons: [], origin_country: "US", vote_average: 7.8 }),
        "POST /api/v1/requests": () => json({ detail: "Request failed upstream" }, 500),
      }),
    );
    const { queryClient } = renderPhone();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    await user.click(await within(dialog).findByRole("button", { name: "Request" }));
    expect(await within(dialog).findByText("Request failed upstream")).toBeTruthy();

    const before = queryClient.getQueryState(["discover-title", "movie", 42])?.dataUpdatedAt ?? 0;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["discover-title"] });
    });
    await waitFor(() =>
      expect(
        queryClient.getQueryState(["discover-title", "movie", 42])?.dataUpdatedAt,
      ).toBeGreaterThan(before),
    );

    expect(within(dialog).getByText("Request failed upstream")).toBeTruthy();
  });
});
