import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { ThemeProvider } from "./theme";
import {
  formatActivityLabel,
  formatDownloadPercent,
  libraryPosterUrl,
  PAGE_SIZE,
  parseLibraryPage,
  parseLibraryStatus,
  parseLibraryType,
  resolvePlayInJellyfin,
  type PhoneLibraryTitle,
  type PhoneLibraryTitleDetail,
} from "./phone/phoneLibrary";
import { fakeApi, healthy, json, type Handler } from "./test/fakeApi";

const VIEWER = {
  id: 3,
  name: "pat",
  role: "viewer",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const REQUESTER = {
  id: 2,
  name: "sam",
  role: "requester",
  auth_source: "local",
  ntfy_topic: null,
  jellyfin_linked: false,
};

const MOVIE_AVAILABLE: PhoneLibraryTitle = {
  id: 1,
  type: "movie",
  tmdb_id: 101,
  name: "Arrival",
  year: 2016,
  overview: "A linguist works with the military to communicate with aliens.",
  poster_path: "/arrival.jpg",
  poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Farrival.jpg&size=preview",
  status: "available",
  added_at: "2026-12-01T12:00:00Z",
  origin_country: "US",
  jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-movie-1",
  series_status: null,
  episode_count: null,
  episode_file_count: null,
};

const SERIES_DOWNLOADING: PhoneLibraryTitle = {
  id: 2,
  type: "series",
  tmdb_id: 202,
  name: "Andor",
  year: 2022,
  overview: "A thief becomes a rebel spy.",
  poster_path: "/andor.jpg",
  poster_url: null,
  status: "downloading",
  added_at: "2026-12-02T12:00:00Z",
  origin_country: "GB",
  jellyfin_url: null,
  series_status: "continuing",
  episode_count: 12,
  episode_file_count: 6,
};

const MOVIE_NO_POSTER: PhoneLibraryTitle = {
  id: 3,
  type: "movie",
  tmdb_id: 303,
  name: "Dune",
  year: 2021,
  overview: "A noble family fights for Arrakis.",
  poster_path: null,
  poster_url: null,
  status: "approved",
  added_at: "2026-12-03T12:00:00Z",
  origin_country: "US",
  jellyfin_url: null,
  series_status: null,
  episode_count: null,
  episode_file_count: null,
};

function makeDetail(
  seed: PhoneLibraryTitle,
  overrides: Partial<PhoneLibraryTitleDetail> = {},
): PhoneLibraryTitleDetail {
  return {
    ...seed,
    episode_count: null,
    episode_file_count: null,
    jellyfin_item_id: seed.type === "movie" && seed.jellyfin_url ? "jf-movie-1" : null,
    seasons: [],
    latest_activity: {
      kind: "added",
      at: seed.added_at,
      progress: null,
      state: null,
      episode_label: null,
    },
    ...overrides,
  };
}

function defaultRoutes(
  user = VIEWER,
  overrides: Record<string, Handler> = {},
): Record<string, Handler> {
  return {
    "GET /api/health": healthy("1.0.0"),
    "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
    "GET /api/v1/auth/me": () => json(user),
    "GET /api/v1/titles": () =>
      json({
        items: [MOVIE_AVAILABLE, SERIES_DOWNLOADING, MOVIE_NO_POSTER],
        total: 3,
        page: 1,
        page_size: PAGE_SIZE,
      }),
    "GET /api/v1/titles/1": () =>
      json(
        makeDetail(MOVIE_AVAILABLE, {
          latest_activity: {
            kind: "imported",
            at: "2026-12-20T10:00:00Z",
            progress: null,
            state: null,
            episode_label: null,
          },
        }),
      ),
    "GET /api/v1/titles/2": () =>
      json(
        makeDetail(SERIES_DOWNLOADING, {
          latest_activity: {
            kind: "downloading",
            at: "2026-12-22T18:00:00Z",
            progress: 0.42,
            state: "downloading",
            episode_label: "S01E07",
          },
          seasons: [
            {
              id: 10,
              season_number: 0,
              monitored: true,
              episodes: [
                {
                  id: 100,
                  season_number: 0,
                  episode_number: 1,
                  name: "Special",
                  air_date: "2022-09-01",
                  monitored: true,
                  file_id: 1,
                  jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-sp",
                },
              ],
            },
            {
              id: 11,
              season_number: 1,
              monitored: true,
              episodes: [
                {
                  id: 101,
                  season_number: 1,
                  episode_number: 1,
                  name: "Kassa",
                  air_date: "2022-09-21",
                  monitored: true,
                  file_id: 2,
                  jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-s01e01",
                },
              ],
            },
          ],
        }),
      ),
    "GET /api/v1/titles/3": () => json(makeDetail(MOVIE_NO_POSTER)),
    ...overrides,
  };
}

function renderPhoneLibrary(path = "/m/library") {
  window.history.replaceState({}, "", path);
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  document.documentElement.dataset.theme = "light";
  document.body.style.overflow = "";
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("phoneLibrary pure helpers", () => {
  it("parses page, type, and status safely", () => {
    expect(parseLibraryPage("5")).toBe(5);
    expect(parseLibraryPage("2000000")).toBe(1_000_000);
    expect(parseLibraryPage("0")).toBe(1);
    expect(parseLibraryPage("-2")).toBe(1);
    expect(parseLibraryPage("abc")).toBe(1);
    expect(parseLibraryPage("12px")).toBe(1);
    expect(parseLibraryPage(null)).toBe(1);

    expect(parseLibraryType("movie")).toBe("movie");
    expect(parseLibraryType("series")).toBe("series");
    expect(parseLibraryType("anime")).toBe("");
    expect(parseLibraryType(undefined)).toBe("");

    expect(parseLibraryStatus("available")).toBe("available");
    expect(parseLibraryStatus("downloading")).toBe("downloading");
    expect(parseLibraryStatus("missing")).toBe("missing");
    expect(parseLibraryStatus("requested")).toBe("requested");
    expect(parseLibraryStatus("wanted")).toBe("");
    expect(parseLibraryStatus("approved")).toBe("");
  });

  it("validates libraryPosterUrl and rejects external/unsafe URLs", () => {
    const proxied = "/api/v1/images?src=https%3A%2F%2Fexample.com%2Fp.jpg&size=preview";
    expect(libraryPosterUrl(proxied, "/fallback.jpg")).toBe(proxied);
    expect(libraryPosterUrl("https://evil.example/x.jpg", "/fallback.jpg")).toBe(
      "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Ffallback.jpg&size=preview",
    );
    expect(libraryPosterUrl("javascript:alert(1)", null)).toBeNull();
    expect(libraryPosterUrl(null, "not-a-path")).toBeNull();
  });

  it("formats activity labels and clamps download percentages", () => {
    expect(formatActivityLabel("downloading", "queued")).toBe("Queued");
    expect(formatActivityLabel("downloading", "stalled")).toBe("Stalled");
    expect(formatActivityLabel("downloading", "paused")).toBe("Paused");
    expect(formatActivityLabel("downloading", "downloading")).toBe("Downloading");
    expect(formatActivityLabel("download_removed", null)).toBe("Download removed");
    expect(formatActivityLabel("requested", null)).toBe("Requested");
    expect(formatActivityLabel("grabbed", null)).toBe("Grabbed");
    expect(formatActivityLabel("imported", null)).toBe("Imported");

    expect(formatDownloadPercent(0.424)).toBe("42%");
    expect(formatDownloadPercent(-0.2)).toBe("0%");
    expect(formatDownloadPercent(1.5)).toBe("100%");
    expect(formatDownloadPercent(Number.NaN)).toBeNull();
    expect(formatDownloadPercent(null)).toBeNull();
  });

  it("resolves Jellyfin links safely and prefers Season 1 over Specials", () => {
    expect(resolvePlayInJellyfin(MOVIE_AVAILABLE, null)).toEqual({
      url: "https://jellyfin.example.test/web/#/details?id=jf-movie-1",
      label: "Play in Jellyfin",
    });

    // Rejects javascript: and data: URLs
    expect(
      resolvePlayInJellyfin({ type: "movie", jellyfin_url: "javascript:alert(1)" }, null),
    ).toBeNull();
    expect(
      resolvePlayInJellyfin({ type: "movie", jellyfin_url: "data:text/html,hi" }, null),
    ).toBeNull();

    const seriesDetail = makeDetail(SERIES_DOWNLOADING, {
      seasons: [
        {
          id: 1,
          season_number: 0,
          monitored: true,
          episodes: [
            {
              id: 1,
              season_number: 0,
              episode_number: 1,
              name: "Special",
              air_date: "2022-01-01",
              monitored: true,
              file_id: 1,
              jellyfin_url: "https://jellyfin.example.test/special",
            },
          ],
        },
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            {
              id: 2,
              season_number: 1,
              episode_number: 2,
              name: "Ep2",
              air_date: "2022-09-21",
              monitored: true,
              file_id: 2,
              jellyfin_url: "https://jellyfin.example.test/s01e02",
            },
            {
              id: 3,
              season_number: 1,
              episode_number: 1,
              name: "Ep1",
              air_date: "2022-09-21",
              monitored: true,
              file_id: 3,
              jellyfin_url: "javascript:bad()",
            },
          ],
        },
      ],
    });
    expect(resolvePlayInJellyfin(SERIES_DOWNLOADING, seriesDetail)).toEqual({
      url: "https://jellyfin.example.test/s01e02",
      label: "Play S01E02 in Jellyfin",
    });

    // The active server name flows into both label forms
    expect(resolvePlayInJellyfin(MOVIE_AVAILABLE, null, "Silo")).toEqual({
      url: "https://jellyfin.example.test/web/#/details?id=jf-movie-1",
      label: "Play in Silo",
    });
    expect(resolvePlayInJellyfin(SERIES_DOWNLOADING, seriesDetail, "Silo")).toEqual({
      url: "https://jellyfin.example.test/s01e02",
      label: "Play S01E02 in Silo",
    });

    // Falls back to Specials if no regular season episode has a valid URL
    const specialsOnly = makeDetail(SERIES_DOWNLOADING, {
      seasons: [seriesDetail.seasons[0]],
    });
    expect(resolvePlayInJellyfin(SERIES_DOWNLOADING, specialsOnly)).toEqual({
      url: "https://jellyfin.example.test/special",
      label: "Play S00E01 in Jellyfin",
    });

    // Series-level jellyfin_url takes precedence over episode URLs both from seed and detail
    const syncedSeed = {
      type: "series" as const,
      jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-series-1",
    };
    expect(resolvePlayInJellyfin(syncedSeed, null)).toEqual({
      url: "https://jellyfin.example.test/web/#/details?id=jf-series-1",
      label: "Play in Jellyfin",
    });
    expect(
      resolvePlayInJellyfin(
        syncedSeed,
        makeDetail(SERIES_DOWNLOADING, {
          jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-series-1",
          seasons: seriesDetail.seasons,
        }),
      ),
    ).toEqual({
      url: "https://jellyfin.example.test/web/#/details?id=jf-series-1",
      label: "Play in Jellyfin",
    });

    // Stale seed.jellyfin_url clears when fresh detail.jellyfin_url is null with no episode URLs
    expect(
      resolvePlayInJellyfin(
        syncedSeed,
        makeDetail(SERIES_DOWNLOADING, { jellyfin_url: null, seasons: [] }),
      ),
    ).toBeNull();
  });
});

describe("PhoneLibraryView", () => {
  it("renders cards with unified StageCell on every card, series EpisodeProgress, and fallback on null/error", async () => {
    const api = fakeApi(defaultRoutes());
    renderPhoneLibrary();

    await screen.findByRole("button", { name: /Arrival/ });

    // Every card shows its unified StageCell including Available
    const cards = document.querySelectorAll(".phone-library-card");
    expect(cards.length).toBe(3);

    const arrivalCard = cards[0] as HTMLElement;
    expect(within(arrivalCard).getByText("Available")).toBeTruthy();
    expect(within(arrivalCard).queryByRole("progressbar")).toBeNull();
    const arrivalImg = arrivalCard.querySelector("img") as HTMLImageElement;
    expect(arrivalImg.getAttribute("src")).toBe(MOVIE_AVAILABLE.poster_url);
    expect(arrivalImg.getAttribute("loading")).toBe("lazy");

    // Image error triggers Station Blue fallback
    fireEvent.error(arrivalImg);
    expect(arrivalCard.querySelector(".phone-poster-fallback")).toBeTruthy();

    // Series card renders EpisodeProgress (#54) outside <button> and proxied poster_path fallback
    const andorCard = cards[1] as HTMLElement;
    expect(within(andorCard).getByText("Downloading")).toBeTruthy();
    const bar = within(andorCard).getByRole("progressbar", { name: "Episodes downloaded" });
    expect(bar.getAttribute("aria-valuenow")).toBe("6");
    expect(bar.getAttribute("aria-valuemax")).toBe("12");
    expect(within(andorCard).getByText("6 / 12")).toBeTruthy();
    expect(andorCard.querySelector("button")?.contains(bar)).toBe(false);
    expect(andorCard.querySelector("img")?.getAttribute("src")).toBe(
      "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fandor.jpg&size=preview",
    );

    // Movie with null poster shows fallback immediately
    const duneCard = cards[2] as HTMLElement;
    expect(duneCard.querySelector(".phone-poster-fallback")).toBeTruthy();
    expect(within(duneCard).getByText("Approved")).toBeTruthy();

    // No desktop /titles/:id links or management controls
    expect(document.querySelector('a[href^="/titles/"]')).toBeNull();
    expect(screen.queryByRole("button", { name: /delete|edit|monitor|manual import/i })).toBeNull();
    // No unauthorized calls
    expect(
      api.calls.some((c) => /\/(history|downloads|wanted|requests)(\/|\?|$)/.test(c.path)),
    ).toBe(false);
  });

  it("updates URL params and resets page on search, type, and status filters", async () => {
    const api = fakeApi(defaultRoutes());
    renderPhoneLibrary("/m/library?page=2");
    const user = userEvent.setup();

    await screen.findByRole("button", { name: /Arrival/ });

    // Type filter -> Movies
    const typeGroup = screen.getByRole("group", { name: "Media type" });
    await user.click(within(typeGroup).getByRole("button", { name: "Movies" }));
    await waitFor(() => {
      expect(window.location.search).toContain("type=movie");
      expect(window.location.search).not.toContain("page=");
    });

    // Status filter -> Missing
    const statusGroup = screen.getByRole("group", { name: "Status filter" });
    await user.click(within(statusGroup).getByRole("button", { name: "Missing" }));
    await waitFor(() => {
      expect(window.location.search).toContain("status=missing");
    });

    // Search submit immediately
    const searchInput = screen.getByRole("searchbox", { name: "Search library" });
    await user.type(searchInput, "Dune");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => {
      expect(window.location.search).toContain("q=Dune");
    });

    expect(
      api.calls.some(
        (c) =>
          c.path === "/api/v1/titles" &&
          c.search.get("page") === "1" &&
          c.search.get("page_size") === String(PAGE_SIZE) &&
          c.search.get("type") === "movie" &&
          c.search.get("status") === "missing" &&
          c.search.get("q") === "Dune",
      ),
    ).toBe(true);

    // Clear search
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    await waitFor(() => {
      expect(window.location.search).not.toContain("q=");
    });

    // Reset clears remaining filters
    await user.click(screen.getByRole("button", { name: "Reset" }));
    await waitFor(() => {
      expect(window.location.search).toBe("");
    });
  });

  it("debounces search input before calling the API", async () => {
    vi.useFakeTimers();
    const api = fakeApi(defaultRoutes());
    renderPhoneLibrary();

    await act(async () => {
      await vi.runAllTimersAsync();
    });

    const input = screen.getByRole("searchbox", { name: "Search library" });
    fireEvent.change(input, { target: { value: "And" } });
    expect(api.calls.some((c) => c.search.get("q") === "And")).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });
    expect(api.calls.some((c) => c.search.get("q") === "And")).toBe(true);
  });

  it("cancels pending debounce timer on immediate submit so page 2 is not overwritten", async () => {
    vi.useFakeTimers();
    const api = fakeApi(
      defaultRoutes(VIEWER, {
        "GET /api/v1/titles": (req) => {
          const page = Number(req.search.get("page") ?? "1");
          return json({
            items: [MOVIE_AVAILABLE],
            total: 100,
            page,
            page_size: PAGE_SIZE,
          });
        },
      }),
    );

    renderPhoneLibrary();
    await act(async () => {
      await vi.runAllTimersAsync();
    });

    const input = screen.getByRole("searchbox", { name: "Search library" });
    fireEvent.change(input, { target: { value: "Arr" } });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });
    fireEvent.submit(screen.getByRole("search"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(window.location.search).toBe("?q=Arr");

    const topNav = screen.getByRole("navigation", { name: "Library pages (top)" });
    fireEvent.click(within(topNav).getByRole("button", { name: "Next" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(window.location.search).toContain("q=Arr");
    expect(window.location.search).toContain("page=2");

    const callsBeforeTimer = api.calls.filter((c) => c.path === "/api/v1/titles").length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    expect(window.location.search).toContain("q=Arr");
    expect(window.location.search).toContain("page=2");
    expect(api.calls.filter((c) => c.path === "/api/v1/titles").length).toBe(callsBeforeTimer);
  });

  it("does not prematurely clamp page against stale keepPreviousData placeholder", async () => {
    let resolvePage5: ((res: Response) => void) | undefined;
    const page5Promise = new Promise<Response>((resolve) => {
      resolvePage5 = resolve;
    });

    fakeApi(
      defaultRoutes(VIEWER, {
        "GET /api/v1/titles": (req) => {
          const status = req.search.get("status");
          const page = Number(req.search.get("page") ?? "1");
          if (status === "downloading") {
            return json({
              items: [SERIES_DOWNLOADING],
              total: 3,
              page: 1,
              page_size: PAGE_SIZE,
            });
          }
          if (page === 5) {
            return page5Promise;
          }
          return json({
            items: [MOVIE_AVAILABLE],
            total: 500,
            page,
            page_size: PAGE_SIZE,
          });
        },
      }),
    );

    renderPhoneLibrary("/m/library?status=downloading");
    await screen.findByRole("button", { name: /Andor/ });

    // Navigate to ?page=5 while listQuery keeps the 1-page placeholder data.
    await act(async () => {
      window.history.pushState({}, "", "/m/library?page=5");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(window.location.search).toBe("?page=5");

    // Once real data arrives with 500 items (11 pages), ?page=5 remains valid.
    await act(async () => {
      resolvePage5?.(
        json({
          items: [MOVIE_AVAILABLE],
          total: 500,
          page: 5,
          page_size: PAGE_SIZE,
        }),
      );
      await page5Promise;
    });

    await waitFor(() => {
      expect(screen.getAllByText("Page 5 of 11").length).toBe(2);
    });
    expect(window.location.search).toBe("?page=5");
  });

  it("paginates 10,000 titles with page_size=48 and clamps out-of-range page", async () => {
    const api = fakeApi(
      defaultRoutes(VIEWER, {
        "GET /api/v1/titles": (req) => {
          const page = Number(req.search.get("page") ?? "1");
          return json({
            items: [MOVIE_AVAILABLE],
            total: 10000,
            page,
            page_size: PAGE_SIZE,
          });
        },
      }),
    );

    renderPhoneLibrary("/m/library?page=999");

    // Clamps to 209 (Math.ceil(10000 / 48))
    await waitFor(() => {
      expect(window.location.search).toBe("?page=209");
    });
    expect(screen.getAllByText("Page 209 of 209").length).toBe(2);

    const user = userEvent.setup();
    const topNav = screen.getByRole("navigation", { name: "Library pages (top)" });
    expect(within(topNav).getByRole("button", { name: "Next" }).hasAttribute("disabled")).toBe(true);

    await user.click(within(topNav).getByRole("button", { name: "Previous" }));
    await waitFor(() => {
      expect(window.location.search).toBe("?page=208");
    });

    expect(
      api.calls
        .filter((c) => c.path === "/api/v1/titles")
        .every((c) => c.search.get("page_size") === String(PAGE_SIZE)),
    ).toBe(true);
  });

  it("opens accessible title sheet, restores focus, locks body scroll, and isolates titles", async () => {
    const api = fakeApi(defaultRoutes());
    renderPhoneLibrary();
    const user = userEvent.setup();

    const arrivalBtn = await screen.findByRole("button", { name: /Arrival/ });
    await user.click(arrivalBtn);

    const dialog = await screen.findByRole("dialog", { name: "Arrival" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(document.body.style.overflow).toBe("hidden");
    const closeBtn = within(dialog).getByRole("button", { name: "Close title details" });
    expect(document.activeElement).toBe(closeBtn);

    // Imported activity + movie Play in Jellyfin link
    expect(await within(dialog).findByText("Imported")).toBeTruthy();
    const playLink = within(dialog).getByRole("link", { name: "Play in Jellyfin" });
    expect(playLink.getAttribute("href")).toBe(MOVIE_AVAILABLE.jellyfin_url);
    expect(playLink.getAttribute("target")).toBe("_blank");
    expect(playLink.getAttribute("rel")).toBe("noopener noreferrer");

    // Dismiss via Escape restores focus & body overflow
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.body.style.overflow).toBe("");
    expect(document.activeElement).toBe(arrivalBtn);

    // Open series title -> preserves episode counts, shows downloading progress & S01E01 Jellyfin link
    const andorBtn = screen.getByRole("button", { name: /Andor/ });
    await user.click(andorBtn);

    const seriesDialog = await screen.findByRole("dialog", { name: "Andor" });
    expect(within(seriesDialog).getByText("6 / 12")).toBeTruthy();
    const activity = within(seriesDialog).getByRole("region", { name: "Latest activity" });
    expect(await within(activity).findByText("Downloading")).toBeTruthy();
    expect(within(activity).getByText("S01E07")).toBeTruthy();
    expect(within(activity).getByText("42%")).toBeTruthy();
    const dlBar = within(activity).getByRole("progressbar", { name: "Download progress" });
    expect(dlBar.getAttribute("aria-valuenow")).toBe("42");

    // Prefers Season 1 S01E01 over Season 0 Special
    const epPlay = within(seriesDialog).getByRole("link", { name: "Play S01E01 in Jellyfin" });
    expect(epPlay.getAttribute("href")).toBe(
      "https://jellyfin.example.test/web/#/details?id=jf-s01e01",
    );

    // Dismiss via backdrop click
    const backdrop = document.querySelector(".phone-sheet-backdrop") as HTMLElement;
    await user.click(backdrop);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(andorBtn);

    // Never called manager-only endpoints for viewer
    expect(
      api.calls.some((c) => /\/(history|downloads|wanted|requests)(\/|\?|$)/.test(c.path)),
    ).toBe(false);
  });

  it("shows Play in Silo when the active media server is Silo", async () => {
    fakeApi(
      defaultRoutes(VIEWER, {
        "GET /api/v1/auth/setup": () =>
          json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
      }),
    );
    renderPhoneLibrary();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /Arrival/ }));
    const dialog = await screen.findByRole("dialog", { name: "Arrival" });
    const playLink = await within(dialog).findByRole("link", { name: "Play in Silo" });
    expect(playLink.getAttribute("href")).toBe(MOVIE_AVAILABLE.jellyfin_url);
  });

  it("names Silo in the sheet notes when the active media server is Silo", async () => {
    fakeApi(
      defaultRoutes(VIEWER, {
        "GET /api/v1/auth/setup": () =>
          json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
        "GET /api/v1/titles/1": () =>
          json(makeDetail(MOVIE_AVAILABLE, { jellyfin_url: null, seasons: [] })),
      }),
    );
    renderPhoneLibrary();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /Arrival/ }));
    const dialog = await screen.findByRole("dialog", { name: "Arrival" });
    expect(await within(dialog).findByText("Not linked to Silo yet.")).toBeTruthy();

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    await user.click(screen.getByRole("button", { name: /Dune/ }));
    const duneDialog = await screen.findByRole("dialog", { name: "Dune" });
    expect(
      await within(duneDialog).findByText("Approved — available in Silo once imported."),
    ).toBeTruthy();
  });

  it("uses generic wording in sheet notes when no media server is configured", async () => {
    fakeApi(
      defaultRoutes(VIEWER, {
        "GET /api/v1/auth/setup": () => json({ required: false, media_server: null }),
        "GET /api/v1/titles/1": () =>
          json(makeDetail(MOVIE_AVAILABLE, { jellyfin_url: null, seasons: [] })),
      }),
    );
    renderPhoneLibrary();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /Arrival/ }));
    const dialog = await screen.findByRole("dialog", { name: "Arrival" });
    expect(await within(dialog).findByText("Not linked to a media server yet.")).toBeTruthy();
    expect(within(dialog).queryByText(/Jellyfin/)).toBeNull();

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    await user.click(screen.getByRole("button", { name: /Dune/ }));
    const duneDialog = await screen.findByRole("dialog", { name: "Dune" });
    expect(
      await within(duneDialog).findByText("Approved — available once imported."),
    ).toBeTruthy();
    expect(within(duneDialog).queryByText(/Jellyfin/)).toBeNull();
  });

  it("polls downloading title every 5s while sheet is open and preserves focus", async () => {
    vi.useFakeTimers();
    let detailCalls = 0;
    fakeApi(
      defaultRoutes(REQUESTER, {
        "GET /api/v1/titles/2": () => {
          detailCalls += 1;
          return json(
            makeDetail(SERIES_DOWNLOADING, {
              jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-andor",
              latest_activity: {
                kind: "downloading",
                at: "2026-12-22T18:00:00Z",
                progress: detailCalls === 1 ? 0.42 : 0.75,
                state: "downloading",
                episode_label: "S01E07",
              },
            }),
          );
        },
      }),
    );

    renderPhoneLibrary();
    await act(async () => {
      await vi.runOnlyPendingTimersAsync();
    });

    fireEvent.click(screen.getByRole("button", { name: /Andor/ }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(screen.getByText("42%")).toBeTruthy();

    const playLink = screen.getByRole("link", { name: "Play in Jellyfin" });
    playLink.focus();
    expect(document.activeElement).toBe(playLink);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(screen.getByText("75%")).toBeTruthy();
    expect(detailCalls).toBeGreaterThanOrEqual(2);
    expect(document.activeElement).toBe(playLink);
  });

  it("shows inline error + Retry when title detail fails, and handles download_removed", async () => {
    let failOnce = true;
    fakeApi(
      defaultRoutes(REQUESTER, {
        "GET /api/v1/titles/3": () => {
          if (failOnce) {
            failOnce = false;
            return json({ detail: "Boom" }, 500);
          }
          return json(
            makeDetail(MOVIE_NO_POSTER, {
              latest_activity: {
                kind: "download_removed",
                at: "2026-12-22T12:00:00Z",
                progress: null,
                state: null,
                episode_label: null,
              },
            }),
          );
        },
      }),
    );

    renderPhoneLibrary();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /Dune/ }));
    const dialog = await screen.findByRole("dialog", { name: "Dune" });
    const alert = await within(dialog).findByRole("alert");
    expect(within(alert).getByText("Boom")).toBeTruthy();

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await within(dialog).findByText("Download removed")).toBeTruthy();
    expect(
      within(dialog).getByText("Approved — available in Jellyfin once imported."),
    ).toBeTruthy();
  });

  it("shows zero 403 calls for requester role across list and detail views", async () => {
    const api = fakeApi(defaultRoutes(REQUESTER));
    renderPhoneLibrary();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /Arrival/ }));
    await screen.findByRole("dialog", { name: "Arrival" });

    expect(
      api.calls.some((c) => /\/(history|downloads|wanted|requests)(\/|\?|$)/.test(c.path)),
    ).toBe(false);
  });

  it("prefers series-level jellyfin_url over episode URLs from seed while loading and after detail loads", async () => {
    const seriesUrl = "https://jellyfin.example.test/web/#/details?id=jf-series-andor";
    const syncedAndor = { ...SERIES_DOWNLOADING, jellyfin_url: seriesUrl };
    let resolveDetail!: (res: Response) => void;
    const detailPending = new Promise<Response>((resolve) => {
      resolveDetail = resolve;
    });

    fakeApi({
      ...defaultRoutes(REQUESTER),
      "GET /api/v1/titles": () =>
        json({ items: [syncedAndor], total: 1, page: 1, page_size: 25 }),
      "GET /api/v1/titles/2": () => detailPending,
    });

    renderPhoneLibrary();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Andor/ }));

    const dialog = await screen.findByRole("dialog", { name: "Andor" });
    // Immediately available from list seed while detail is still pending
    const seedPlay = within(dialog).getByRole("link", { name: "Play in Jellyfin" });
    expect(seedPlay.getAttribute("href")).toBe(seriesUrl);

    // Still prefers series-level URL after detail arrives with season episode URLs
    await act(async () => {
      resolveDetail(
        json(
          makeDetail(syncedAndor, {
            seasons: [
              {
                id: 1,
                season_number: 1,
                monitored: true,
                episodes: [
                  {
                    id: 10,
                    season_number: 1,
                    episode_number: 1,
                    name: "Kassa",
                    air_date: "2022-09-21",
                    monitored: true,
                    file_id: 100,
                    jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-s01e01",
                  },
                ],
              },
            ],
          }),
        ),
      );
    });

    const detailPlay = await within(dialog).findByRole("link", { name: "Play in Jellyfin" });
    expect(detailPlay.getAttribute("href")).toBe(seriesUrl);
    expect(within(dialog).queryByRole("link", { name: "Play S01E01 in Jellyfin" })).toBeNull();
  });

  it("clears stale seed jellyfin_url if fresh detail returns null without episode URLs", async () => {
    const staleAndor = {
      ...SERIES_DOWNLOADING,
      jellyfin_url: "https://jellyfin.example.test/web/#/details?id=jf-stale",
    };

    fakeApi({
      ...defaultRoutes(REQUESTER),
      "GET /api/v1/titles": () =>
        json({ items: [staleAndor], total: 1, page: 1, page_size: 25 }),
      "GET /api/v1/titles/2": () =>
        json(makeDetail(SERIES_DOWNLOADING, { jellyfin_url: null, seasons: [] })),
    });

    renderPhoneLibrary();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Andor/ }));

    const dialog = await screen.findByRole("dialog", { name: "Andor" });
    await waitFor(() => {
      expect(within(dialog).queryByRole("link", { name: "Play in Jellyfin" })).toBeNull();
    });
  });
});
