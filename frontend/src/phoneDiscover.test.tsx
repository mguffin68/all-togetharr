import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { ThemeProvider } from "./theme";
import {
  formatVoteAverage,
  phonePosterProxyUrl,
  resolveDiscoverStatus,
} from "./phone/phonePoster";
import { fakeApi, healthy, json, type Handler } from "./test/fakeApi";

const REQUESTER = {
  id: 2,
  name: "sam",
  role: "requester",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const VIEWER = {
  id: 3,
  name: "pat",
  role: "viewer",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const ROW_TITLES = [
  "Trending this week",
  "Popular movies",
  "Popular series",
  "Coming to cinemas",
  "On the air",
] as const;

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

const SERIES_ANDOR = {
  tmdb_id: 83867,
  type: "series" as const,
  name: "Andor",
  year: 2022,
  overview: "The tale of the burgeoning rebellion against the Empire.",
  poster_path: null,
  in_library: null,
  requested: false,
};

const IN_LIB_ITEM = {
  tmdb_id: 99,
  type: "movie" as const,
  name: "Arrival",
  year: 2016,
  overview: "A linguist works with the military to communicate with aliens.",
  poster_path: "/arrival.jpg",
  in_library: { title_id: 7, stage: "downloading" as const },
  requested: true,
};

const REQUESTED_ITEM = {
  tmdb_id: 100,
  type: "movie" as const,
  name: "Heat",
  year: 1995,
  overview: "A group of high-end professional thieves start to feel the heat.",
  poster_path: "/heat.jpg",
  in_library: null,
  requested: true,
};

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
    "GET /api/v1/discover/popular-series": () => json({ items: [SERIES_ANDOR], page: 1, total_pages: 1 }),
    "GET /api/v1/discover/upcoming-movies": () => json(emptyPage()),
    "GET /api/v1/discover/on-the-air": () => json(emptyPage()),
    ...overrides,
  };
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

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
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

describe("phonePoster pure helpers", () => {
  it("builds proxied preview URLs only for leading-slash TMDB paths", () => {
    expect(phonePosterProxyUrl("/abc.jpg")).toBe(
      `/api/v1/images?src=${encodeURIComponent("https://image.tmdb.org/t/p/w342/abc.jpg")}&size=preview`,
    );
    expect(phonePosterProxyUrl(null)).toBeNull();
    expect(phonePosterProxyUrl("")).toBeNull();
    expect(phonePosterProxyUrl("https://evil.example/a.jpg")).toBeNull();
  });

  it("resolves unified discover status with in_library precedence", () => {
    expect(resolveDiscoverStatus({ stage: "downloading" }, true)).toBe("downloading");
    expect(resolveDiscoverStatus({ stage: "available" }, false)).toBe("available");
    expect(resolveDiscoverStatus(null, true)).toBe("requested");
    expect(resolveDiscoverStatus(null, false)).toBeNull();
  });

  it("formats positive finite vote_average values and omits others", () => {
    expect(formatVoteAverage(7.84)).toBe("7.8 / 10");
    expect(formatVoteAverage(8)).toBe("8.0 / 10");
    expect(formatVoteAverage(0)).toBeNull();
    expect(formatVoteAverage(-1)).toBeNull();
    expect(formatVoteAverage(null)).toBeNull();
    expect(formatVoteAverage(Number.NaN)).toBeNull();
    expect(formatVoteAverage(Number.POSITIVE_INFINITY)).toBeNull();
  });
});

describe("Phone Discover rows, paging, posters, and errors", () => {
  it("renders all 5 Discover rows with sr-only h2 Discover heading and h3 row headings", async () => {
    fakeApi(defaultDiscoverRoutes());
    renderPhone();

    expect(await screen.findByRole("heading", { level: 2, name: "Discover" })).toBeTruthy();
    for (const title of ROW_TITLES) {
      expect(await screen.findByRole("heading", { level: 3, name: title })).toBeTruthy();
    }
  });

  it("uses proxied poster URLs, falls back on null or img error, and shows unified status flaps", async () => {
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/trending": () =>
          json({ items: [MOVIE_DUNE, SERIES_ANDOR, IN_LIB_ITEM, REQUESTED_ITEM], page: 1, total_pages: 1 }),
        "GET /api/v1/discover/popular-series": () => json(emptyPage()),
      }),
    );
    renderPhone();

    const trendingSection = (await screen.findByRole("heading", { level: 3, name: "Trending this week" })).closest("section")!;
    const duneBtn = await within(trendingSection).findByRole("button", { name: /Dune/i });
    const duneImg = duneBtn.querySelector("img")!;
    expect(duneImg.getAttribute("src")).toBe(
      `/api/v1/images?src=${encodeURIComponent("https://image.tmdb.org/t/p/w342/dune.jpg")}&size=preview`,
    );

    // Null poster_path renders Station Blue fallback without img
    const andorBtn = within(trendingSection).getByRole("button", { name: /Andor/i });
    expect(andorBtn.querySelector("img")).toBeNull();
    expect(andorBtn.querySelector(".phone-poster-fallback")).toBeTruthy();

    // Error on loaded poster img swaps to fallback
    fireEvent.error(duneImg);
    expect(duneBtn.querySelector("img")).toBeNull();
    expect(duneBtn.querySelector(".phone-poster-fallback")).toBeTruthy();

    // Unified status flaps
    const arrivalBtn = within(trendingSection).getByRole("button", { name: /Arrival/i });
    expect(within(arrivalBtn).getByText("Downloading")).toBeTruthy();
    const heatBtn = within(trendingSection).getByRole("button", { name: /Heat/i });
    expect(within(heatBtn).getByText("Requested")).toBeTruthy();
  });

  it("paginates horizontally on scroll, deduplicates across pages, and stops at total_pages", async () => {
    const api = fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/trending": ({ search }) => {
          const page = Number(search.get("page") ?? "1");
          if (page === 1) {
            return json({ items: [MOVIE_DUNE, SERIES_ANDOR], page: 1, total_pages: 2 });
          }
          return json({
            items: [MOVIE_DUNE, IN_LIB_ITEM], // MOVIE_DUNE repeated; must deduplicate
            page: 2,
            total_pages: 2,
          });
        },
        "GET /api/v1/discover/popular-series": () => json(emptyPage()),
      }),
    );
    renderPhone();

    const trendingSection = (await screen.findByRole("heading", { level: 3, name: "Trending this week" })).closest("section")!;
    await within(trendingSection).findByRole("button", { name: /Dune/i });

    const rail = trendingSection.querySelector(".phone-poster-rail")!;
    Object.defineProperty(rail, "scrollWidth", { value: 1000, configurable: true });
    Object.defineProperty(rail, "clientWidth", { value: 360, configurable: true });
    Object.defineProperty(rail, "scrollLeft", { value: 500, configurable: true });
    fireEvent.scroll(rail);

    await within(trendingSection).findByRole("button", { name: /Arrival/i });
    const duneButtons = within(trendingSection).getAllByRole("button", { name: /Dune/i });
    expect(duneButtons).toHaveLength(1);

    // Further scroll should not fetch page 3
    fireEvent.scroll(rail);
    const pageCalls = api.calls.filter((c) => c.path === "/api/v1/discover/trending");
    expect(pageCalls).toHaveLength(2);
  });

  it("shows rail-end error with Try again when next page fails, and recovers", async () => {
    const user = userEvent.setup();
    let failPage2 = true;
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/trending": ({ search }) => {
          const page = Number(search.get("page") ?? "1");
          if (page === 1) {
            return json({ items: [MOVIE_DUNE], page: 1, total_pages: 2 });
          }
          if (failPage2) {
            return json({ detail: "TMDB unavailable" }, 502);
          }
          return json({ items: [IN_LIB_ITEM], page: 2, total_pages: 2 });
        },
      }),
    );
    renderPhone();

    const trendingSection = (await screen.findByRole("heading", { level: 3, name: "Trending this week" })).closest("section")!;
    await within(trendingSection).findByRole("button", { name: /Dune/i });

    const rail = trendingSection.querySelector(".phone-poster-rail")!;
    Object.defineProperty(rail, "scrollWidth", { value: 1000, configurable: true });
    Object.defineProperty(rail, "clientWidth", { value: 360, configurable: true });
    Object.defineProperty(rail, "scrollLeft", { value: 600, configurable: true });
    fireEvent.scroll(rail);

    expect(await within(trendingSection).findByText("Couldn't load more.")).toBeTruthy();
    failPage2 = false;
    await user.click(within(trendingSection).getByRole("button", { name: "Try again" }));
    expect(await within(trendingSection).findByRole("button", { name: /Arrival/i })).toBeTruthy();
  });

  it("shows first-page row error with Retry and recovers", async () => {
    const user = userEvent.setup();
    let failFirst = true;
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/trending": () => {
          if (failFirst) return json({ detail: "Boom" }, 500);
          return json({ items: [MOVIE_DUNE], page: 1, total_pages: 1 });
        },
      }),
    );
    renderPhone();

    const trendingSection = (await screen.findByRole("heading", { level: 3, name: "Trending this week" })).closest("section")!;
    expect(await within(trendingSection).findByText("Couldn't load trending this week.")).toBeTruthy();

    failFirst = false;
    await user.click(within(trendingSection).getByRole("button", { name: "Retry" }));
    expect(await within(trendingSection).findByRole("button", { name: /Dune/i })).toBeTruthy();
  });

  it("paginates horizontally via IntersectionObserver when rail sentinel intersects", async () => {
    let observerCallback: IntersectionObserverCallback | null = null;
    const observeSpy = vi.fn();
    const disconnectSpy = vi.fn();

    class MockIntersectionObserver {
      constructor(cb: IntersectionObserverCallback) {
        observerCallback = cb;
      }
      observe = observeSpy;
      unobserve = vi.fn();
      disconnect = disconnectSpy;
    }

    vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);

    const api = fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/trending": ({ search }) => {
          const page = Number(search.get("page") ?? "1");
          if (page === 1) {
            return json({ items: [MOVIE_DUNE], page: 1, total_pages: 2 });
          }
          return json({ items: [IN_LIB_ITEM], page: 2, total_pages: 2 });
        },
      }),
    );
    renderPhone();

    const trendingSection = (await screen.findByRole("heading", { level: 3, name: "Trending this week" })).closest("section")!;
    await within(trendingSection).findByRole("button", { name: /Dune/i });
    expect(observeSpy).toHaveBeenCalledTimes(1);
    expect(observerCallback).not.toBeNull();

    await act(async () => {
      observerCallback!(
        [{ isIntersecting: true } as IntersectionObserverEntry],
        {} as IntersectionObserver,
      );
    });

    await within(trendingSection).findByRole("button", { name: /Arrival/i });
    expect(api.calls.filter((c) => c.path === "/api/v1/discover/trending")).toHaveLength(2);
    expect(disconnectSpy).toHaveBeenCalled();
  });
});

describe("Phone Discover search and viewer role gating", () => {
  it("submits search, handles empty state, retries errors, and clears back to rows", async () => {
    const user = userEvent.setup();
    let failOnce = false;
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/search/metadata": ({ search }) => {
          const q = search.get("query");
          if (failOnce) {
            failOnce = false;
            return json({ detail: "Search failed upstream" }, 502);
          }
          if (q === "zzzz") return json([]);
          return json([
            {
              tmdb_id: 42,
              type: "movie",
              name: "Dune",
              year: 2021,
              overview: "Desert epic.",
              poster_path: "/dune.jpg",
              in_library: true,
              title_id: 5,
            },
          ]);
        },
      }),
    );
    renderPhone();

    const input = await screen.findByRole("searchbox", { name: "Search movies and series" });
    await user.type(input, "Dune{Enter}");

    const resultsHeading = await screen.findByRole("heading", { level: 3, name: "Search results" });
    const resultsSection = resultsHeading.closest("section")!;
    const card = await within(resultsSection).findByRole("button", { name: /Dune/i });
    expect(within(card).getByText("In library")).toBeTruthy();

    // Empty state
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    expect(await screen.findByRole("heading", { level: 3, name: "Trending this week" })).toBeTruthy();

    await user.type(input, "zzzz{Enter}");
    expect(await screen.findByText(/No results for/i)).toBeTruthy();

    // Error + Retry
    failOnce = true;
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    await user.type(input, "Dune{Enter}");
    expect(await screen.findByText("Search failed upstream")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: /Dune/i })).toBeTruthy();
  });

  it("debounces live search after 350ms for >= 2 trimmed chars", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/search/metadata": () => json([]),
      }),
    );
    renderPhone();

    const input = await screen.findByRole("searchbox", { name: "Search movies and series" });
    fireEvent.change(input, { target: { value: "Du" } });

    expect(api.calls.filter((c) => c.path === "/api/v1/search/metadata")).toHaveLength(0);
    await act(async () => {
      vi.advanceTimersByTime(360);
    });

    await waitFor(() => {
      const searchCalls = api.calls.filter((c) => c.path === "/api/v1/search/metadata");
      expect(searchCalls).toHaveLength(1);
      expect(searchCalls[0].search.get("query")).toBe("Du");
    });
  });

  it("hides search bar and Request button for viewer while allowing browsing and sheet view", async () => {
    const user = userEvent.setup();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/auth/me": () => json(VIEWER),
        "GET /api/v1/discover/title/movie/42": () =>
          json({
            ...MOVIE_DUNE,
            seasons: [],
            origin_country: "US",
            vote_average: 7.8,
          }),
      }),
    );
    renderPhone();

    await screen.findByRole("heading", { level: 3, name: "Trending this week" });
    expect(screen.queryByRole("searchbox", { name: "Search movies and series" })).toBeNull();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("7.8 / 10")).toBeTruthy();
    expect(within(dialog).getByText(/United States/)).toBeTruthy();
    expect(within(dialog).getByText(/cannot submit requests/i)).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: "Request" })).toBeNull();
  });
});

describe("Phone Title Sheet, focus retention, rating, season checkboxes, and requests", () => {
  it("opens and dismisses via Close, backdrop, and Escape restoring focus and body overflow", async () => {
    const user = userEvent.setup();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({
            ...MOVIE_DUNE,
            seasons: [],
            origin_country: "US",
            vote_average: 7.8,
          }),
      }),
    );
    renderPhone();

    const trigger = await screen.findByRole("button", { name: /Dune/i });
    await user.click(trigger);

    const dialog = await screen.findByRole("dialog");
    expect(document.body.style.overflow).toBe("hidden");
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Close title details" }));

    // Close button
    await user.click(within(dialog).getByRole("button", { name: "Close title details" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.style.overflow).toBe("");
    expect(document.activeElement).toBe(trigger);

    // Escape
    await user.click(trigger);
    await screen.findByRole("dialog");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(trigger);

    // Backdrop click
    await user.click(trigger);
    const dialogAgain = await screen.findByRole("dialog");
    await user.click(dialogAgain.parentElement!);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("shows rating only when positive and omits admin/release controls", async () => {
    const user = userEvent.setup();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/series/83867": () =>
          json({
            ...SERIES_ANDOR,
            seasons: [{ season_number: 1, episode_count: 12, name: "Season 1" }],
            origin_country: "GB",
            vote_average: 0,
          }),
      }),
    );
    renderPhone();

    const seriesSection = (await screen.findByRole("heading", { level: 3, name: "Popular series" })).closest("section")!;
    await user.click(await within(seriesSection).findByRole("button", { name: /Andor/i }));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText(/United Kingdom/)).toBeTruthy();
    expect(within(dialog).queryByText(/\/ 10/)).toBeNull();
    expect(within(dialog).queryByText(/Quality profile/i)).toBeNull();
    expect(within(dialog).queryByText(/Root folder/i)).toBeNull();
    expect(within(dialog).queryByText(/Release/i)).toBeNull();
    expect(within(dialog).queryByText(/Delete/i)).toBeNull();
  });

  it("submits movie request without seasons and invalidates queries", async () => {
    const user = userEvent.setup();
    const api = fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({
            ...MOVIE_DUNE,
            seasons: [],
            origin_country: "US",
            vote_average: 7.8,
          }),
        "POST /api/v1/requests": () =>
          json(
            {
              request: { status: "requested", stage: "approved" },
              already_available: false,
            },
            201,
          ),
      }),
    );
    const { queryClient } = renderPhone();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    const requestBtn = await within(dialog).findByRole("button", { name: "Request" });
    await user.click(requestBtn);

    expect(await within(dialog).findByText("Requested. You'll get it when it's ready.")).toBeTruthy();
    expect(within(dialog).getByText("Approved")).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: "Request" })).toBeNull();

    const postCall = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/requests");
    expect(postCall?.body).toEqual({ tmdb_id: 42, type: "movie" });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discover"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discover-title", "movie", 42] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discover-search"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["requests"] });
  });

  it("handles series season checkboxes: excludes Specials, omits seasons when all checked, keeps focus, sends subset, and disables at 0", async () => {
    const user = userEvent.setup();
    const sentPayloads: unknown[] = [];
    let allowRequest = false;

    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/series/83867": () =>
          json({
            ...SERIES_ANDOR,
            seasons: [
              { season_number: 0, episode_count: 3, name: "Specials" },
              { season_number: 1, episode_count: 12, name: "Season 1" },
              { season_number: 2, episode_count: 12, name: "Season 2" },
            ],
            origin_country: "US",
            vote_average: 8.4,
          }),
        "POST /api/v1/requests": ({ body }) => {
          sentPayloads.push(body);
          if (!allowRequest) {
            return json({ detail: "Requests aren't set up yet. Ask an admin." }, 409);
          }
          return json(
            {
              request: { status: "requested", stage: "requested" },
              already_available: false,
            },
            201,
          );
        },
      }),
    );
    renderPhone();

    const seriesSection = (await screen.findByRole("heading", { level: 3, name: "Popular series" })).closest("section")!;
    await user.click(await within(seriesSection).findByRole("button", { name: /Andor/i }));
    const dialog = await screen.findByRole("dialog");

    // Specials excluded
    expect(await within(dialog).findByText("Season 1")).toBeTruthy();
    expect(within(dialog).getByText("Season 2")).toBeTruthy();
    expect(within(dialog).queryByText("Specials")).toBeNull();

    const s1Checkbox = within(dialog).getByRole("checkbox", { name: /Season 1/i }) as HTMLInputElement;
    const s2Checkbox = within(dialog).getByRole("checkbox", { name: /Season 2/i }) as HTMLInputElement;
    expect(s1Checkbox.checked).toBe(true);
    expect(s2Checkbox.checked).toBe(true);

    // Submitting with all regular seasons checked omits seasons key; 409 renders inline alert and stays retryable
    await user.click(within(dialog).getByRole("button", { name: "Request" }));
    expect(await within(dialog).findByRole("alert")).toBeTruthy();
    expect(within(dialog).getByText("Requests aren't set up yet. Ask an admin.")).toBeTruthy();
    expect(sentPayloads[0]).toEqual({ tmdb_id: 83867, type: "series" });

    // Unchecking Season 1 keeps focus on checkbox (never jumps back to Close!)
    await user.click(s1Checkbox);
    expect(s1Checkbox.checked).toBe(false);
    expect(document.activeElement).toBe(s1Checkbox);

    // Unchecking Season 2 disables Request with hint
    await user.click(s2Checkbox);
    expect(within(dialog).getByText("Select at least one season.")).toBeTruthy();
    expect((within(dialog).getByRole("button", { name: "Request" }) as HTMLButtonElement).disabled).toBe(true);

    // Re-check Season 2 only and submit -> sends seasons: [2]
    await user.click(s2Checkbox);
    allowRequest = true;
    await user.click(within(dialog).getByRole("button", { name: "Request" }));
    expect(await within(dialog).findByText("Requested. You'll get it when it's ready.")).toBeTruthy();
    expect(sentPayloads[1]).toEqual({ tmdb_id: 83867, type: "series", seasons: [2] });
  });

  it("displays Available flap and confirmation when already_available is true", async () => {
    const user = userEvent.setup();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({
            ...MOVIE_DUNE,
            seasons: [],
            origin_country: "US",
            vote_average: null,
          }),
        "POST /api/v1/requests": () =>
          json({ request: null, already_available: true }, 200),
      }),
    );
    renderPhone();

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    const dialog = await screen.findByRole("dialog");
    await user.click(await within(dialog).findByRole("button", { name: "Request" }));

    expect(await within(dialog).findByText("Already available to watch.")).toBeTruthy();
    expect(within(dialog).getByText("Available")).toBeTruthy();
  });

  it("shows inline status for in_library/requested items and lets fresh preview in_library: null override stale seed", async () => {
    const user = userEvent.setup();
    const staleItem = {
      tmdb_id: 101,
      type: "movie" as const,
      name: "Blade Runner",
      year: 1982,
      overview: "A blade runner must pursue and terminate four replicants.",
      poster_path: "/br.jpg",
      in_library: { title_id: 77, stage: "available" as const },
      requested: false,
    };

    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/trending": () =>
          json({ items: [IN_LIB_ITEM, REQUESTED_ITEM, staleItem], page: 1, total_pages: 1 }),
        "GET /api/v1/discover/title/movie/99": () =>
          json({ ...IN_LIB_ITEM, seasons: [], origin_country: "US", vote_average: 7.9 }),
        "GET /api/v1/discover/title/movie/100": () =>
          json({ ...REQUESTED_ITEM, seasons: [], origin_country: "US", vote_average: 8.3 }),
        "GET /api/v1/discover/title/movie/101": () =>
          json({
            ...staleItem,
            in_library: null,
            requested: false,
            seasons: [],
            origin_country: "US",
            vote_average: 8.1,
          }),
      }),
    );
    renderPhone();

    const trending = (await screen.findByRole("heading", { level: 3, name: "Trending this week" })).closest("section")!;

    // in_library state
    await user.click(await within(trending).findByRole("button", { name: /Arrival/i }));
    let dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("In your library — Downloading.")).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: "Request" })).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Close title details" }));

    // requested state
    await user.click(within(trending).getByRole("button", { name: /Heat/i }));
    dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Already requested.")).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: "Request" })).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Close title details" }));

    // Fresh preview in_library: null overrides stale seed.in_library
    await user.click(within(trending).getByRole("button", { name: /Blade Runner/i }));
    dialog = await screen.findByRole("dialog");
    const requestBtn = await within(dialog).findByRole("button", { name: "Request" });
    expect((requestBtn as HTMLButtonElement).disabled).toBe(false);
    expect(within(dialog).queryByText("Already available to watch.")).toBeNull();
  });

  it("isolates in-flight request state across titles on both resolve and reject while invalidating Title A", async () => {
    const user = userEvent.setup();
    const deferredResolve = createDeferred<Response>();

    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({ ...MOVIE_DUNE, seasons: [], origin_country: "US", vote_average: 7.8 }),
        "GET /api/v1/discover/title/series/83867": () =>
          json({
            ...SERIES_ANDOR,
            seasons: [{ season_number: 1, episode_count: 12, name: "Season 1" }],
            origin_country: "US",
            vote_average: 8.4,
          }),
        "POST /api/v1/requests": () => deferredResolve.promise,
      }),
    );
    const { queryClient } = renderPhone();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    // Start request on Title A (Dune)
    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    let dialog = await screen.findByRole("dialog");
    await user.click(await within(dialog).findByRole("button", { name: "Request" }));
    expect(await within(dialog).findByRole("button", { name: "Requesting…" })).toBeTruthy();

    // Switch to Title B (Andor) while Title A is still pending
    await user.click(within(dialog).getByRole("button", { name: "Close title details" }));
    const seriesSection = (await screen.findByRole("heading", { level: 3, name: "Popular series" })).closest("section")!;
    await user.click(await within(seriesSection).findByRole("button", { name: /Andor/i }));
    dialog = await screen.findByRole("dialog");

    const titleBRequestBtn = await within(dialog).findByRole("button", { name: "Request" });
    expect((titleBRequestBtn as HTMLButtonElement).disabled).toBe(false);
    expect(within(dialog).queryByRole("button", { name: "Requesting…" })).toBeNull();

    // Resolve Title A: invalidation must run for A, and Title B must remain unaffected
    await act(async () => {
      deferredResolve.resolve(
        json({ request: { status: "requested", stage: "approved" }, already_available: false }, 201),
      );
      await deferredResolve.promise;
    });

    await waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discover"] });
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discover-title", "movie", 42] });
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discover-search"] });
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["requests"] });
    });
    expect(within(dialog).getByRole("button", { name: "Request" })).toBeTruthy();
    expect(within(dialog).queryByText("Requested. You'll get it when it's ready.")).toBeNull();
    expect(within(dialog).queryByText("Approved")).toBeNull();

    // Error case: start request on Title A again, switch to Title B, reject Title A
    await user.click(within(dialog).getByRole("button", { name: "Close title details" }));
    const deferredReject = createDeferred<Response>();
    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/movie/42": () =>
          json({ ...MOVIE_DUNE, seasons: [], origin_country: "US", vote_average: 7.8 }),
        "GET /api/v1/discover/title/series/83867": () =>
          json({
            ...SERIES_ANDOR,
            seasons: [{ season_number: 1, episode_count: 12, name: "Season 1" }],
            origin_country: "US",
            vote_average: 8.4,
          }),
        "POST /api/v1/requests": () => deferredReject.promise,
      }),
    );

    await user.click(await screen.findByRole("button", { name: /Dune/i }));
    dialog = await screen.findByRole("dialog");
    await user.click(await within(dialog).findByRole("button", { name: "Request" }));
    expect(await within(dialog).findByRole("button", { name: "Requesting…" })).toBeTruthy();

    await user.click(within(dialog).getByRole("button", { name: "Close title details" }));
    await user.click(await within(seriesSection).findByRole("button", { name: /Andor/i }));
    dialog = await screen.findByRole("dialog");
    expect((within(dialog).getByRole("button", { name: "Request" }) as HTMLButtonElement).disabled).toBe(false);

    await act(async () => {
      deferredReject.resolve(json({ detail: "Upstream boom" }, 500));
      await deferredReject.promise;
    });

    await waitFor(() => {
      expect(within(dialog).queryByRole("alert")).toBeNull();
    });
    expect(within(dialog).queryByText("Upstream boom")).toBeNull();
    expect((within(dialog).getByRole("button", { name: "Request" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("renders accessible Seasons group pre-checked on first render for cached series preview and disables controls while submitting", async () => {
    const user = userEvent.setup();
    const deferred = createDeferred<Response>();

    fakeApi(
      defaultDiscoverRoutes({
        "GET /api/v1/discover/title/series/83867": () =>
          json({
            ...SERIES_ANDOR,
            seasons: [
              { season_number: 0, episode_count: 3, name: "Specials" },
              { season_number: 1, episode_count: 12, name: "Season 1" },
              { season_number: 2, episode_count: 12, name: "Season 2" },
            ],
            origin_country: "US",
            vote_average: 8.4,
          }),
        "POST /api/v1/requests": () => deferred.promise,
      }),
    );

    const { queryClient } = renderPhone();
    queryClient.setQueryData(["discover-title", "series", 83867], {
      ...SERIES_ANDOR,
      seasons: [
        { season_number: 0, episode_count: 3, name: "Specials" },
        { season_number: 1, episode_count: 12, name: "Season 1" },
        { season_number: 2, episode_count: 12, name: "Season 2" },
      ],
      origin_country: "US",
      vote_average: 8.4,
    });

    const seriesSection = (await screen.findByRole("heading", { level: 3, name: "Popular series" })).closest("section")!;
    const andorBtn = await within(seriesSection).findByRole("button", { name: /Andor/i });
    await user.click(andorBtn);

    // Synchronously assert Seasons group and checked state on initial open (no unchecked flash)
    const dialog = screen.getByRole("dialog");
    const seasonsGroup = within(dialog).getByRole("group", { name: "Seasons" });
    const s1 = within(seasonsGroup).getByRole("checkbox", { name: /Season 1/i }) as HTMLInputElement;
    const s2 = within(seasonsGroup).getByRole("checkbox", { name: /Season 2/i }) as HTMLInputElement;
    const toggleAll = within(seasonsGroup).getByRole("button", { name: "Clear all" }) as HTMLButtonElement;
    expect(s1.checked).toBe(true);
    expect(s2.checked).toBe(true);
    expect(within(dialog).queryByText("Select at least one season.")).toBeNull();
    expect((within(dialog).getByRole("button", { name: "Request" }) as HTMLButtonElement).disabled).toBe(false);

    // Season controls are disabled while the current title's request is pending
    await user.click(within(dialog).getByRole("button", { name: "Request" }));
    expect(await within(dialog).findByRole("button", { name: "Requesting…" })).toBeTruthy();
    expect(s1.disabled).toBe(true);
    expect(s2.disabled).toBe(true);
    expect(toggleAll.disabled).toBe(true);

    await act(async () => {
      deferred.resolve(
        json({ request: { status: "requested", stage: "requested" }, already_available: false }, 201),
      );
      await deferred.promise;
    });
    expect(await within(dialog).findByText("Requested. You'll get it when it's ready.")).toBeTruthy();
  });
});
