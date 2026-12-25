import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };

function episode(season: number, number: number, extra: Record<string, unknown> = {}) {
  return {
    id: season * 100 + number,
    season_number: season,
    episode_number: number,
    name: `Episode name ${season}x${number}`,
    absolute_no: null,
    air_date: "2022-02-18",
    monitored: true,
    file_id: null,
    download_id: null,
    ...extra,
  };
}

const severance = {
  id: 7,
  type: "series",
  tmdb_id: 95396,
  tvdb_id: 371980,
  imdb_id: "tt11280740",
  name: "Severance",
  year: 2022,
  overview: "Mark leads a team of office workers.",
  poster_path: "/sev.jpg",
  poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fsev.jpg&size=preview",
  backdrop_url: null,
  status: "downloading",
  monitored: true,
  tags: ["drama"],
  added_at: "2026-01-01T00:00:00Z",
  seasons: [
    {
      id: 1,
      season_number: 0,
      monitored: false,
      episodes: [episode(0, 1, { name: "Behind the scenes" })],
    },
    {
      id: 2,
      season_number: 1,
      monitored: true,
      episodes: [
        episode(1, 1, { name: "Good News About Hell", file_id: 55, download_id: 1 }),
        episode(1, 2, { name: null, air_date: null }),
      ],
    },
  ],
  in_cinemas_at: null,
  digital_release_at: null,
  physical_release_at: null,
  minimum_availability: "released",
  available: true,
  available_on: null,
  jellyfin_url: null,
  watched_by: [],
};

const arrival = {
  ...severance,
  id: 8,
  type: "movie",
  name: "Arrival",
  year: 2016,
  overview: "A linguist works with the military.",
  poster_path: null,
  poster_url: null,
  backdrop_url: null,
  status: "available",
  tags: [],
  seasons: [],
  in_cinemas_at: "2016-11-11",
  digital_release_at: null,
  physical_release_at: null,
  minimum_availability: "released",
  available: true,
  available_on: null,
  jellyfin_url: null,
  watched_by: [],
};

/** Jellyfin item id used by the in-app player tests. */
const ITEM_ID = "a".repeat(32);

/** A playable /play/{id}/info response, as returned by the backend. */
const playableInfo = {
  playable: true,
  reason: null,
  stream_url: "/api/v1/play/aaaa/stream",
  fallback_url: "http://jf/web/#/details?id=aaaa",
  position_seconds: 0,
  runtime_seconds: 7200,
  play_session_id: null,
  media_source_id: null,
  can_report: false,
};

/** Route table entry stubbing POST /api/v1/play/{ITEM_ID}/info. */
function playInfoRoutes(): Record<string, Handler> {
  return { [`POST /api/v1/play/${ITEM_ID}/info`]: () => json(playableInfo) };
}

function titleApi(
  detail: Handler,
  movieDetail?: Handler,
  extra: Record<string, Handler> = {},
) {
  return fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(alice),
    "GET /api/v1/titles/7": detail,
    "GET /api/v1/titles/8": movieDetail ?? (() => json(arrival)),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    ...extra,
  });
}

function renderAt(url: string) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

/** Open a collapsed season panel by clicking its header toggle. */
async function openSeason(name: string) {
  const region = await screen.findByRole("region", { name });
  await userEvent.click(within(region).getByRole("button", { name: new RegExp(`Toggle ${name}`) }));
  return region;
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("title page", () => {
  it("shows the title's metadata", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    expect(await screen.findByRole("heading", { level: 2, name: "Severance" })).toBeTruthy();
    expect(screen.getByText("2022 · Series")).toBeTruthy();
    expect(screen.getByText("Downloading")).toBeTruthy();
    expect(screen.getByText("Mark leads a team of office workers.")).toBeTruthy();
    expect(screen.getByText("drama")).toBeTruthy();
    const poster = screen.getByRole("img", { name: "Poster for Severance" });
    expect(poster.getAttribute("src")).toBe("/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fsev.jpg&size=preview");
  });

  it("renders the meta line, fallback tile letter and status flap", async () => {
    const movie2020 = { ...arrival, name: "Dune", year: 2020, status: "available" };
    titleApi(() => json(severance), () => json(movie2020));

    renderAt("/titles/8");

    expect(await screen.findByText("2020 · Movie")).toBeTruthy();
    expect(document.querySelector(".title-poster-fallback")?.textContent).toBe("D");
    expect(screen.getByText("Available")).toBeTruthy();
  });

  it("has no Back to library link on a loaded title", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    expect(await screen.findByRole("heading", { level: 2, name: "Severance" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Back to library" })).toBeNull();
    expect(document.querySelector(".title-back-link")).toBeNull();
  });

  it("lists seasons with their episodes", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    expect(within(season1).getByText(/Good News About Hell/)).toBeTruthy();
    expect(within(season1).getByText(/Episode 2/)).toBeTruthy();
    expect(within(season1).getByText("Downloaded")).toBeTruthy();
    expect(within(season1).getByText("Missing")).toBeTruthy();

    const specials = await openSeason("Specials");
    expect(within(specials).getByText(/Behind the scenes/)).toBeTruthy();
  });

  it("shows no seasons for a movie", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/8");

    expect(await screen.findByRole("heading", { level: 2, name: "Arrival" })).toBeTruthy();
    expect(screen.getByText("2016 · Movie")).toBeTruthy();
    expect(screen.queryByRole("region", { name: /Season/ })).toBeNull();
    expect(screen.queryByRole("img", { name: /Poster/ })).toBeNull();
  });

  it("says when the title doesn't exist", async () => {
    titleApi(() => json({ detail: "Title not found" }, 404));

    renderAt("/titles/7");

    expect(await screen.findByText("Title not found.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to library" })).toBeTruthy();
  });

  it("treats a non-numeric id as not found without calling the API", async () => {
    const { calls } = titleApi(() => json(severance));

    renderAt("/titles/abc");

    expect(await screen.findByText("Title not found.")).toBeTruthy();
    expect(calls.some((c) => c.path.startsWith("/api/v1/titles/"))).toBe(false);
  });

  it("shows an error when the title can't load", async () => {
    titleApi(() => json({ detail: "boom" }, 500));

    renderAt("/titles/7");

    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't load this title.");
  });

  it("shows 'Not yet available' badge when available is false", async () => {
    const unavailableMovie = {
      ...arrival,
      available: false,
      available_on: "2027-06-15",
    };
    titleApi(() => json(severance), () => json(unavailableMovie));

    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    expect(screen.getByText("Not yet available")).toBeTruthy();
    expect(screen.getByText("Available from 6/15/2027")).toBeTruthy();
  });

  it("does not show the badge when available is true", async () => {
    titleApi(() => json(severance), () => json(arrival));

    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    expect(screen.queryByText("Not yet available")).toBeNull();
    expect(screen.queryByText(/Available from/)).toBeNull();
  });

  it("shows release dates with 'Unknown' for nulls", async () => {
    const noDates = {
      ...arrival,
      in_cinemas_at: null,
      digital_release_at: null,
      physical_release_at: null,
    };
    titleApi(() => json(severance), () => json(noDates));

    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    const details = screen.getByText("Details").closest("section");
    expect(details).not.toBeNull();
    expect(within(details!).getByText("In cinemas", { selector: "dt" })).toBeTruthy();
    expect(within(details!).getByText("Digital", { selector: "dt" })).toBeTruthy();
    expect(within(details!).getByText("Physical", { selector: "dt" })).toBeTruthy();
    expect(within(details!).getAllByText("Unknown").length).toBe(3);
  });

  it("shows manager availability editor with Save", async () => {
    const manager = { id: 3, name: "carl", role: "manager", auth_source: "local" };
    let patchBody: unknown = null;
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(manager),
      "GET /api/v1/titles/8": () => json({ ...arrival, minimum_availability: "released" }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "PATCH /api/v1/titles/8": (_req) => {
        patchBody = (_req as { body: unknown }).body;
        return json({ ...arrival, minimum_availability: "announced" });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    expect(screen.getByText("Minimum availability")).toBeTruthy();
    expect(screen.getByRole("combobox")).toBeTruthy();
    await userEvent.selectOptions(screen.getByRole("combobox"), "announced");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Saved");
    expect(patchBody).toEqual({ minimum_availability: "announced" });
  });

  it("shows 422 error text on save failure", async () => {
    const manager = { id: 3, name: "carl", role: "manager", auth_source: "local" };
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(manager),
      "GET /api/v1/titles/8": () => json({ ...arrival, minimum_availability: "released" }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "PATCH /api/v1/titles/8": () => json({ detail: "Invalid availability value" }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    await userEvent.selectOptions(screen.getByRole("combobox"), "announced");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Invalid availability value")).toBeTruthy();
  });

  it("viewer sees plain text and no Save button", async () => {
    const viewer = { id: 4, name: "dave", role: "viewer", auth_source: "local" };
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(viewer),
      "GET /api/v1/titles/8": () => json({ ...arrival, minimum_availability: "announced" }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    expect(screen.getByText(/Minimum availability/)).toBeTruthy();
    expect(screen.getByText(/Announced/)).toBeTruthy();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });

  it("series titles show no availability section", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByText("Release dates")).toBeNull();
    expect(screen.queryByText("Minimum availability")).toBeNull();
  });

  it("series with available: false shows no badge or availability section", async () => {
    const unavailableSeries = {
      ...severance,
      available: false,
      available_on: null,
      in_cinemas_at: null,
      digital_release_at: null,
      physical_release_at: null,
    };
    titleApi(() => json(unavailableSeries));

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByText("Not yet available")).toBeNull();
    expect(screen.queryByText(/Available from/)).toBeNull();
    expect(screen.queryByText("Release dates")).toBeNull();
    expect(screen.queryByText("Minimum availability")).toBeNull();
  });

  it("shows a Play in Jellyfin link when jellyfin_url is set", async () => {
    const withUrl = { ...severance, jellyfin_url: "http://jellyfin.example.com/web/index.html#!/details?id=7" };
    titleApi(() => json(withUrl));

    renderAt("/titles/7");

    const link = await screen.findByRole("link", { name: "Play in Jellyfin" });
    expect(link.getAttribute("href")).toBe("http://jellyfin.example.com/web/index.html#!/details?id=7");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("shows a Play in Silo link when the media server is Silo", async () => {
    const withUrl = { ...severance, jellyfin_url: "http://silo.example.com/web/index.html#!/details?id=7" };
    titleApi(() => json(withUrl), undefined, {
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
    });

    renderAt("/titles/7");

    const link = await screen.findByRole("link", { name: "Play in Silo" });
    expect(link.getAttribute("href")).toBe("http://silo.example.com/web/index.html#!/details?id=7");
  });

  it("synced series renders primary Play in Jellyfin, no in-app Play, and keeps episode Play links", async () => {
    const syncedSeries = {
      ...severance,
      type: "series",
      jellyfin_url: "https://jellyfin.example.test/web/#/details?id=ser-1",
      jellyfin_item_id: null,
      seasons: [
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            episode(1, 1, {
              name: "Good News About Hell",
              file_id: 55,
              download_id: 1,
              jellyfin_url: "https://jellyfin.example.test/web/#/details?id=ep-1",
            }),
          ],
        },
      ],
    };
    titleApi(() => json(syncedSeries));

    renderAt("/titles/7");

    const seriesLink = await screen.findByRole("link", { name: "Play in Jellyfin" });
    expect(seriesLink.className).toContain("btn--primary");
    expect(seriesLink.getAttribute("href")).toBe("https://jellyfin.example.test/web/#/details?id=ser-1");
    expect(seriesLink.getAttribute("target")).toBe("_blank");
    expect(seriesLink.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();

    // Episode-level Play link inside SeasonPanel stays intact
    await userEvent.click(screen.getByRole("heading", { level: 2, name: "Season 1" }));
    const epPlay = await screen.findByRole("link", { name: "Play S01E01 in Jellyfin" });
    expect(epPlay.getAttribute("href")).toBe("https://jellyfin.example.test/web/#/details?id=ep-1");
  });

  it("hides the Play in Jellyfin link when jellyfin_url is null", async () => {
    titleApi(() => json({ ...severance, jellyfin_url: null }));

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByRole("link", { name: "Play in Jellyfin" })).toBeNull();
  });

  it("shows watched_by names", async () => {
    titleApi(() => json({ ...severance, watched_by: ["admin", "viewer2"] }));

    renderAt("/titles/7");

    expect(await screen.findByText("Watched by admin, viewer2")).toBeTruthy();
  });

  it("shows the Details panel with 'In cinemas' date and 'Minimum availability'", async () => {
    titleApi(() => json(severance), () => json(arrival));

    renderAt("/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    const details = screen.getByText("Details").closest("section")!;
    expect(within(details).getByText("In cinemas", { selector: "dt" })).toBeTruthy();
    expect(within(details).getByText("11/11/2016")).toBeTruthy();
    expect(within(details).getByText("Minimum availability")).toBeTruthy();
  });

  it("renders a title tag with the tag--neutral class", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    await screen.findByText("drama");
    const tag = screen.getByText("drama").closest(".tag");
    expect(tag?.classList.contains("tag--neutral")).toBe(true);
  });

  it("shows a tag--ok 'Downloaded' for an episode with a file", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    const downloaded = within(season1).getByText("Downloaded");
    expect(downloaded.closest(".tag")?.classList.contains("tag--ok")).toBe(true);
  });

  it("hides the watched_by line when empty", async () => {
    titleApi(() => json({ ...severance, watched_by: [] }));

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByText(/Watched by/)).toBeNull();
  });

  it("marks the episode of an active download Downloading and leaves the rest Missing", async () => {
    titleApi(() => json(severance), undefined, {
      "GET /api/v1/titles/7/downloads": () =>
        json({
          items: [
            {
              id: 1,
              release_name: "Severance.S01E02.1080p",
              indexer_name: "NZBs",
              quality: "WEB-DL-1080p",
              size_bytes: 1_000_000,
              state: "downloading",
              progress: 0.3,
              error_kind: null,
              manual_override: false,
              grabbed_at: "2026-11-20T12:30:00Z",
              imported_at: null,
              episode_label: "S01E02",
              episode_ids: [102],
            },
          ],
        }),
    });

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    const downloading = await within(season1).findByText("Downloading");
    expect(downloading.closest(".tag")?.classList.contains("tag--warn")).toBe(true);
    expect(within(season1).getByText("Downloaded")).toBeTruthy();
    expect(within(season1).queryByText("Missing")).toBeNull();

    const specials = await openSeason("Specials");
    expect(within(specials).getByText("Missing")).toBeTruthy();
  });

  it("keeps Missing for episodes whose download has settled", async () => {
    titleApi(() => json(severance), undefined, {
      "GET /api/v1/titles/7/downloads": () =>
        json({
          items: [
            {
              id: 1,
              release_name: "Severance.S01E02.1080p",
              indexer_name: "NZBs",
              quality: "WEB-DL-1080p",
              size_bytes: 1_000_000,
              state: "completed",
              progress: 1,
              error_kind: null,
              manual_override: false,
              grabbed_at: "2026-11-20T12:30:00Z",
              imported_at: "2026-11-20T12:40:00Z",
              episode_label: "S01E02",
              episode_ids: [102],
            },
          ],
        }),
    });

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    expect(within(season1).getByText("Missing")).toBeTruthy();
    expect(within(season1).queryByText("Downloading")).toBeNull();
  });
});

describe("title page — series monitor toggles", () => {
  const manager = { id: 3, name: "carl", role: "manager", auth_source: "local" };

  function seriesApi(
    detail: Handler,
    patchHandlers: Record<string, Handler> = {},
    user: { id: number; name: string; role: string; auth_source: string } = manager,
  ) {
    return fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(user),
      "GET /api/v1/titles/7": detail,
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      ...patchHandlers,
    });
  }

  it("manager sees season and episode checkboxes with checked state and counts", async () => {
    const api = seriesApi(() => json(severance));
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    const seasonMonitor = within(season1).getByRole("button", { name: "Unmonitor Season 1" });
    expect(seasonMonitor.getAttribute("aria-pressed")).toBe("true");
    const seasonBadge = within(season1).getByTitle(/2 of 2 monitored/);
    expect(seasonBadge).toBeTruthy();

    const ep1 = within(season1).getByRole("checkbox", { name: "Monitor S01E01" }) as HTMLInputElement;
    const ep2 = within(season1).getByRole("checkbox", { name: "Monitor S01E02" }) as HTMLInputElement;
    expect(ep1.checked).toBe(true);
    expect(ep2.checked).toBe(true);

    const specials = await openSeason("Specials");
    const specialsMonitor = within(specials).getByRole("button", { name: "Monitor Specials" });
    expect(specialsMonitor.getAttribute("aria-pressed")).toBe("false");
    const specialsBadge = within(specials).getByTitle(/1 of 1 monitored/);
    expect(specialsBadge).toBeTruthy();
  });

  it("a requester sees no downloads panel and makes no downloads call", async () => {
    const requester = { id: 5, name: "erin", role: "requester", auth_source: "local" };
    const api = seriesApi(
      () => json(severance),
      { "GET /api/v1/titles/7/downloads": () => json({ items: [] }) },
      requester,
    );
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByRole("heading", { level: 2, name: "Downloads" })).toBeNull();
    expect(api.calls.some((call) => call.path === "/api/v1/titles/7/downloads")).toBe(false);
  });

  it("shows no Downloads section and the episode-row Remove entry point to an admin on a series", async () => {
    const api = seriesApi(
      () => json(severance),
      {
        "GET /api/v1/titles/7/downloads": () =>
          json({
            items: [
              {
                id: 1,
                release_name: "Severance.S01E01.1080p",
                indexer_name: "NZBs",
                quality: "WEB-DL-1080p",
                size_bytes: 1_000_000,
                state: "completed",
                progress: 1,
                error_kind: null,
                manual_override: false,
                grabbed_at: "2026-11-20T12:30:00Z",
                imported_at: "2026-11-20T12:40:00Z",
                episode_label: "S01E01",
                episode_ids: [101],
              },
            ],
          }),
      },
      alice,
    );
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByRole("heading", { level: 2, name: "Downloads" })).toBeNull();

    const season1 = await openSeason("Season 1");
    expect(
      await within(season1).findByRole("button", { name: "Remove S01E01" }),
    ).toBeTruthy();
  });

  it("shows no episode-row Remove to a manager", async () => {
    const api = seriesApi(() => json(severance), {
      "GET /api/v1/titles/7/downloads": () =>
        json({
          items: [
            {
              id: 1,
              release_name: "Severance.S01E01.1080p",
              indexer_name: "NZBs",
              quality: "WEB-DL-1080p",
              size_bytes: 1_000_000,
              state: "completed",
              progress: 1,
              error_kind: null,
              manual_override: false,
              grabbed_at: "2026-11-20T12:30:00Z",
              imported_at: "2026-11-20T12:40:00Z",
              episode_label: "S01E01",
              episode_ids: [101],
            },
          ],
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    await within(season1).findByText(/Good News About Hell/);
    expect(within(season1).queryByRole("button", { name: "Remove S01E01" })).toBeNull();
  });

  it("clicking the season checkbox PATCHes the season", async () => {
    let patchBody: unknown = null;
    const api = seriesApi(() => json(severance), {
      "PATCH /api/v1/titles/7/seasons/1": (_req) => {
        patchBody = (_req as { body: unknown }).body;
        return json({ id: 2, monitored: false });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: "Unmonitor Season 1" }));

    await vi.waitFor(() => expect(patchBody).toEqual({ monitored: false }));
    const patch = api.calls.find((c) => c.method === "PATCH" && c.path === "/api/v1/titles/7/seasons/1");
    expect(patch).toBeTruthy();
  });

  it("clicking an episode checkbox PATCHes the episode", async () => {
    let patchBody: unknown = null;
    const api = seriesApi(() => json(severance), {
      "PATCH /api/v1/titles/7/episodes/101": (_req) => {
        patchBody = (_req as { body: unknown }).body;
        return json({ id: 101, monitored: false });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    await userEvent.click(within(season1).getByRole("checkbox", { name: "Monitor S01E01" }));

    await vi.waitFor(() => expect(patchBody).toEqual({ monitored: false }));
    const patch = api.calls.find((c) => c.method === "PATCH" && c.path === "/api/v1/titles/7/episodes/101");
    expect(patch).toBeTruthy();
  });

  it("viewer sees no checkboxes", async () => {
    const viewer = { id: 4, name: "dave", role: "viewer", auth_source: "local" };
    const api = seriesApi(() => json(severance), {}, viewer);
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("shows an error in the season panel when the PATCH fails", async () => {
    const api = seriesApi(() => json(severance), {
      "PATCH /api/v1/titles/7/seasons/1": () => json({ detail: "Season is locked" }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: "Unmonitor Season 1" }));

    expect(await within(season1).findByText("Season is locked")).toBeTruthy();
  });

  it("shows Daily in the meta line for a daily series", async () => {
    const daily = { ...severance, series_type: "daily" };
    titleApi(() => json(daily));

    renderAt("/titles/7");

    expect(await screen.findByText("2022 · Series · Daily")).toBeTruthy();
  });

  it("shows the full country name after year and type", async () => {
    const withCountry = { ...severance, origin_country: "US" };
    titleApi(() => json(withCountry));

    renderAt("/titles/7");

    expect(await screen.findByText("2022 · Series · United States")).toBeTruthy();
  });

  it("shows the country name for a movie", async () => {
    const movie = { ...arrival, origin_country: "GB" };
    titleApi(() => json(severance), () => json(movie));

    renderAt("/titles/8");

    expect(await screen.findByText("2016 · Movie · United Kingdom")).toBeTruthy();
  });

  it("shows nothing for an unknown country: no segment and no stray separator", async () => {
    const unknown = { ...severance, origin_country: null };
    titleApi(() => json(unknown));

    renderAt("/titles/7");

    const meta = await screen.findByText("2022 · Series");
    expect(meta.textContent).toBe("2022 · Series");
    expect(meta.textContent).not.toContain("· Series ·");
    expect(meta.textContent?.endsWith("·")).toBe(false);
  });
});

describe("title page — episode Play link and watched mark", () => {
  it("shows a Play link when episode has a file and jellyfin_url", async () => {
    const withJellyfin = {
      ...severance,
      seasons: [
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            episode(1, 1, { name: "Good News About Hell", file_id: 55, jellyfin_url: "http://jellyfin.example.com/web/index.html#!/details?id=ep1" }),
          ],
        },
      ],
    };
    titleApi(() => json(withJellyfin));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    const playLink = within(season1).getByRole("link", { name: "Play S01E01 in Jellyfin" });
    expect(playLink.getAttribute("href")).toBe("http://jellyfin.example.com/web/index.html#!/details?id=ep1");
    expect(playLink.getAttribute("target")).toBe("_blank");
    expect(playLink.getAttribute("rel")).toBe("noopener noreferrer");
    expect(playLink.classList.contains("tag")).toBe(true);
    expect(playLink.classList.contains("tag--ok")).toBe(true);
    expect(within(season1).queryByText("Downloaded")).toBeNull();
  });

  it("shows the Play link to a viewer too", async () => {
    const viewer = { id: 4, name: "dave", role: "viewer", auth_source: "local" };
    const withJellyfin = {
      ...severance,
      seasons: [
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            episode(1, 1, { name: "Good News About Hell", file_id: 55, jellyfin_url: "http://jellyfin.example.com/web/index.html#!/details?id=ep1" }),
          ],
        },
      ],
    };
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(viewer),
      "GET /api/v1/titles/7": () => json(withJellyfin),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    const playLink = within(season1).getByRole("link", { name: "Play S01E01 in Jellyfin" });
    expect(playLink).toBeTruthy();
  });

  it("still shows Downloaded when episode has a file but no jellyfin_url", async () => {
    const noJellyfin = {
      ...severance,
      seasons: [
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            episode(1, 1, { name: "Good News About Hell", file_id: 55 }),
          ],
        },
      ],
    };
    titleApi(() => json(noJellyfin));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    expect(within(season1).getByText("Downloaded")).toBeTruthy();
  });

  it("shows Missing when episode has no file", async () => {
    const missing = {
      ...severance,
      seasons: [
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            episode(1, 1, { name: "Good News About Hell", file_id: null }),
          ],
        },
      ],
    };
    titleApi(() => json(missing));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    expect(within(season1).getByText("Missing")).toBeTruthy();
  });

  it("shows watched mark when watched_by is non-empty", async () => {
    const withWatchers = {
      ...severance,
      seasons: [
        {
          id: 2,
          season_number: 1,
          monitored: true,
          episodes: [
            episode(1, 1, { name: "Good News About Hell", file_id: 55, watched_by: ["anna", "mike"] }),
          ],
        },
      ],
    };
    titleApi(() => json(withWatchers));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    const watched = within(season1).getByRole("img", { name: "Watched by anna, mike" });
    expect(watched.classList.contains("episode-watched")).toBe(true);
    expect(watched.closest(".title-cell")).not.toBeNull();
  });

  it("does not show episode-watched when watched_by is empty", async () => {
    titleApi(() => json(severance));

    renderAt("/titles/7");

    const season1 = await openSeason("Season 1");
    expect(within(season1).queryByRole("img", { name: /Watched by/ })).toBeNull();
    expect(within(season1).queryByText(/episode-watched/)).toBeNull();
  });
});

describe("title page — header management actions", () => {
  const artworkData = {
    posters: [],
    backgrounds: [],
    current: {
      poster_url: null,
      backdrop_url: null,
      poster_overridden: false,
      backdrop_overridden: false,
    },
  };

  const deletePreview = {
    name: "Arrival",
    type: "movie",
    file_count: 0,
    size_bytes: 0,
    folder: null,
    active_downloads: 0,
  };

  /** Render the title page as `role` at `url` with the artwork and delete-preview endpoints stubbed. */
  function renderAs(role: string, url = "/titles/7") {
    const user = { id: 9, name: role, role, auth_source: "local" };
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(user),
      "GET /api/v1/titles/7": () => json(severance),
      "GET /api/v1/titles/8": () => json(arrival),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7/artwork": () => json(artworkData),
      "GET /api/v1/titles/8/artwork": () => json(artworkData),
      "GET /api/v1/titles/7/delete-preview": () =>
        json({ ...deletePreview, name: "Severance", type: "series" }),
      "GET /api/v1/titles/8/delete-preview": () => json(deletePreview),
    });
    renderAt(url);
    return api;
  }

  function headerActions(): HTMLElement {
    const actions = document.querySelector(".title-header-actions");
    expect(actions).not.toBeNull();
    return actions as HTMLElement;
  }

  it("puts Change poster and Change background in the header corner as icon-only buttons", async () => {
    renderAs("admin");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    const actions = headerActions();
    expect(actions.closest(".title-header")).not.toBeNull();

    const poster = within(actions).getByRole("button", { name: "Change poster" });
    const background = within(actions).getByRole("button", { name: "Change background" });
    expect(poster.getAttribute("title")).toBe("Change poster");
    expect(background.getAttribute("title")).toBe("Change background");
    expect(poster.classList.contains("queue-action-btn")).toBe(true);
    expect(background.classList.contains("queue-action-btn")).toBe(true);

    // Icon-only: the accessible name comes from aria-label, not visible text.
    expect(poster.textContent).toBe("");
    expect(background.textContent).toBe("");
    expect(poster.querySelector("svg")).not.toBeNull();
    expect(background.querySelector("svg")).not.toBeNull();

    // Both sit in the upper row, above the Delete button.
    const upperRow = actions.firstElementChild as HTMLElement;
    expect(upperRow.contains(poster)).toBe(true);
    expect(upperRow.contains(background)).toBe(true);
    expect(within(upperRow).queryByRole("button", { name: /^Delete / })).toBeNull();
  });

  it("no longer puts Change poster under the poster image", async () => {
    renderAs("admin");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    // The poster is a direct header child: nothing sits between it and the
    // title text, and the artwork buttons live only in the actions block.
    const poster = screen.getByRole("img", { name: "Poster for Severance" });
    expect(poster.closest(".title-header-actions")).toBeNull();
    expect(poster.nextElementSibling?.classList.contains("title-text")).toBe(true);
  });

  it("opens the poster picker from the header action", async () => {
    renderAs("admin");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await userEvent.click(within(headerActions()).getByRole("button", { name: "Change poster" }));

    expect(await screen.findByRole("dialog", { name: "Change poster" })).toBeTruthy();
  });

  it("opens the background picker from the header action", async () => {
    renderAs("admin");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await userEvent.click(within(headerActions()).getByRole("button", { name: "Change background" }));

    expect(await screen.findByRole("dialog", { name: "Change background" })).toBeTruthy();
  });

  it("keeps Delete movie as a text label with an icon in the lower right and opens its dialog", async () => {
    renderAs("admin", "/titles/8");

    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    const actions = headerActions();
    const deleteButton = within(actions).getByRole("button", { name: "Delete movie" });
    expect(deleteButton.textContent).toContain("Delete movie");
    expect(deleteButton.querySelector("svg")).not.toBeNull();
    expect(deleteButton.classList.contains("btn--ghost")).toBe(true);
    // Delete is its own row, below the icon-only artwork buttons.
    expect(actions.firstElementChild?.contains(deleteButton)).toBe(false);

    await userEvent.click(deleteButton);
    expect(await screen.findByRole("dialog", { name: "Delete movie" })).toBeTruthy();
  });

  it("keeps Delete series as the label for series", async () => {
    renderAs("admin");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    const deleteButton = within(headerActions()).getByRole("button", { name: "Delete series" });
    expect(deleteButton.textContent).toContain("Delete series");
    expect(deleteButton.querySelector("svg")).not.toBeNull();
  });

  it("viewers see none of the management actions", async () => {
    renderAs("viewer");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(document.querySelector(".title-header-actions")).toBeNull();
    expect(screen.queryByRole("button", { name: "Change poster" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Change background" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Delete (movie|series)$/ })).toBeNull();
  });

  it("managers see the artwork actions but no delete", async () => {
    renderAs("manager");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    const actions = headerActions();
    expect(within(actions).getByRole("button", { name: "Change poster" })).toBeTruthy();
    expect(within(actions).getByRole("button", { name: "Change background" })).toBeTruthy();
    expect(within(actions).queryByRole("button", { name: /^Delete (movie|series)$/ })).toBeNull();
  });
});

describe("title page — in-app player", () => {
  const JF_URL = "http://jf/web/#/details?id=aaaa";

  function headerEl(): HTMLElement {
    const header = document.querySelector(".title-header");
    expect(header).not.toBeNull();
    return header as HTMLElement;
  }

  it("opens the player from the Play button", async () => {
    const api = titleApi(
      () => json(severance),
      () => json({ ...arrival, jellyfin_url: JF_URL, jellyfin_item_id: ITEM_ID }),
      playInfoRoutes(),
    );

    renderAt("/titles/8");
    await screen.findByRole("heading", { level: 2, name: "Arrival" });

    const playButton = screen.getByRole("button", { name: "Play" });
    expect(playButton.className).toContain("btn--primary");
    await userEvent.click(playButton);
    expect(await screen.findByRole("dialog", { name: "Arrival" })).toBeTruthy();
    expect(api.calls.filter((call) => call.method === "POST" && call.path === `/api/v1/play/${ITEM_ID}/info`)).toHaveLength(1);

    await userEvent.click(screen.getByRole("button", { name: "Close player" }));
    expect(screen.queryByRole("dialog", { name: "Arrival" })).toBeNull();
  });

  it("no Play button without a Jellyfin item id", async () => {
    titleApi(() => json(severance), () => json({ ...arrival, jellyfin_item_id: null }));

    renderAt("/titles/8");
    await screen.findByRole("heading", { level: 2, name: "Arrival" });

    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();
  });

  it("series have no Play button even with a Jellyfin item id", async () => {
    titleApi(() => json({ ...severance, jellyfin_url: JF_URL, jellyfin_item_id: ITEM_ID }));

    renderAt("/titles/7");
    await screen.findByRole("heading", { level: 2, name: "Severance" });

    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();
    expect(screen.getByRole("link", { name: "Play in Jellyfin" })).toBeTruthy();
  });

  it("the Jellyfin link stays next to Play", async () => {
    titleApi(
      () => json(severance),
      () => json({ ...arrival, jellyfin_url: JF_URL, jellyfin_item_id: ITEM_ID }),
      playInfoRoutes(),
    );

    renderAt("/titles/8");
    await screen.findByRole("heading", { level: 2, name: "Arrival" });

    const header = headerEl();
    expect(within(header).getByRole("button", { name: "Play" })).toBeTruthy();
    const link = within(header).getByRole("link", { name: "Play in Jellyfin" });
    expect(link.getAttribute("href")).toBe(JF_URL);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("Play in Jellyfin is primary when there is no Play, secondary when there is", async () => {
    titleApi(() => json(severance), () => json({ ...arrival, jellyfin_url: JF_URL, jellyfin_item_id: null }));
    const primaryView = renderAt("/titles/8");
    await screen.findByRole("heading", { level: 2, name: "Arrival" });

    const primary = within(headerEl()).getByRole("link", { name: "Play in Jellyfin" });
    expect(primary.classList.contains("btn--primary")).toBe(true);
    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();
    primaryView.unmount();

    titleApi(
      () => json(severance),
      () => json({ ...arrival, jellyfin_url: JF_URL, jellyfin_item_id: ITEM_ID }),
      playInfoRoutes(),
    );
    renderAt("/titles/8");
    await screen.findByRole("heading", { level: 2, name: "Arrival" });

    const secondary = within(headerEl()).getByRole("link", { name: "Play in Jellyfin" });
    expect(secondary.classList.contains("btn")).toBe(true);
    expect(secondary.classList.contains("btn--primary")).toBe(false);
  });
});
