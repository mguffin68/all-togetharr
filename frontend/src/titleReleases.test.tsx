import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type FakeRequest, type Handler, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const admin = { id: 1, name: "alice", role: "admin", auth_source: "local" };
const viewer = { id: 2, name: "beth", role: "viewer", auth_source: "jellyfin" };

const movie = {
  id: 8,
  type: "movie" as const,
  tmdb_id: 414076,
  tvdb_id: null,
  imdb_id: "tt2015387",
  name: "Arrival",
  year: 2016,
  overview: "A linguist works with the military.",
  poster_path: null,
  status: "available",
  monitored: true,
  tags: [],
  added_at: "2026-01-01T00:00:00Z",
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

const series = { ...movie, id: 7, type: "series", tmdb_id: 95396, name: "Severance", year: 2022, in_cinemas_at: null, digital_release_at: null, physical_release_at: null, minimum_availability: "released", available: true, available_on: null };

const SEARCHED_AT = "2026-11-20T12:00:00Z";

function release(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    indexer_id: 1,
    indexer_name: "NZBs",
    guid: `g${id}`,
    name: `Arrival.2016.1080p.BluRay.x264-GROUP.${id}`,
    size_bytes: 8 * 1024 ** 3,
    seeders: 42,
    peers: 3,
    quality: "Bluray-1080p",
    published_at: SEARCHED_AT,
    flags: [],
    info_url: null,
    has_magnet: true,
    accepted: true,
    score: 10,
    format_score: 5,
    matched_formats: ["HD-1080p"],
    rejections: [],
    ...extra,
  };
}

function releasesResponse() {
  return {
    title_id: 8,
    searched_at: SEARCHED_AT,
    cached: false,
    indexers: [{ id: 1, name: "NZBs", ok: true, error_kind: null, result_count: 2 }],
    releases: [
      release(101, { name: "Arrival.2016.1080p.BluRay.x264-GROUP" }),
      release(102, {
        name: "Arrival.2016.CAM.x264-GROUP",
        size_bytes: 850 * 1024 ** 2,
        quality: "CAM-576p",
        seeders: 0,
        accepted: false,
        score: 0,
        format_score: 0,
        matched_formats: [],
        rejections: [
          { code: "quality_not_allowed", message: "Quality CAM-576p is not in the profile." },
          { code: "no_seeders", message: "No seeders." },
        ],
      }),
    ],
  };
}

function grabOk(id: number, manualOverride = false) {
  return json(
    {
      id: 500 + id,
      title_id: 8,
      release_name: `Arrival.2016.1080p.BluRay.x264-GROUP.${id}`,
      quality: "Bluray-1080p",
      state: "queued",
      manual_override: manualOverride,
      grabbed_at: "2026-11-20T12:30:00Z",
    },
    201,
  );
}

interface ApiOptions {
  me?: object;
  releases?: Handler;
  grab101?: Handler;
  grab102?: Handler;
}

function makeApi(opts: ApiOptions = {}) {
  return fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(opts.me ?? admin),
    "GET /api/v1/root-folders": () => json({ items: [] }),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/titles/7": () => json(series),
    "GET /api/v1/titles/8": () => json(movie),
    "GET /api/v1/titles/8/releases": opts.releases ?? (() => json(releasesResponse())),
    "POST /api/v1/releases/101/grab": opts.grab101 ?? (() => grabOk(101)),
    "POST /api/v1/releases/102/grab": opts.grab102 ?? (() => grabOk(102, true)),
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

function releaseCalls(calls: FakeRequest[]) {
  return calls.filter((c) => c.path === "/api/v1/titles/8/releases");
}

// The Releases section is collapsed by default; open it before asserting on
// the panel's contents.
async function openReleases() {
  const btn = await screen.findByRole("button", { name: /Releases/ });
  await userEvent.click(btn);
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

describe("title releases", () => {
  it("lists releases with quality, size, seeders and score", async () => {
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    expect(await screen.findByRole("heading", { level: 2, name: /Releases/ })).toBeTruthy();
    expect(await screen.findByText("Arrival.2016.1080p.BluRay.x264-GROUP")).toBeTruthy();
    expect(screen.getByText("Arrival.2016.CAM.x264-GROUP")).toBeTruthy();
    expect(screen.getAllByText("Bluray-1080p").length).toBeGreaterThan(0);
    expect(screen.getByText("8.0 GB")).toBeTruthy();
    expect(screen.getByText("850 MB")).toBeTruthy();
    expect(screen.getByText("42")).toBeTruthy();
    expect(screen.getByText("10")).toBeTruthy();
  });

  it("shows the format score and matched formats", async () => {
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.1080p.BluRay.x264-GROUP");
    expect(screen.getByText("+5")).toBeTruthy();
    expect(screen.getByText("HD-1080p")).toBeTruthy();
  });

  it("shows em dash for formats when matched_formats is empty", async () => {
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.CAM.x264-GROUP");
    expect(screen.getByText("—")).toBeTruthy();
  });

  it("shows the rejection reasons on rejected rows", async () => {
    const user = userEvent.setup();
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.CAM.x264-GROUP");
    await user.click(screen.getByRole("button", { name: "Why?" }));
    expect(await screen.findByText("Quality CAM-576p is not in the profile.")).toBeTruthy();
    expect(screen.getByText("No seeders.")).toBeTruthy();
  });

  it("renders Accepted and Rejected as status tags", async () => {
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.1080p.BluRay.x264-GROUP");
    const accepted = screen.getByText("Accepted").closest(".tag");
    expect(accepted?.className).toContain("tag--ok");
    const rejected = screen.getByText("Rejected").closest(".tag");
    expect(rejected?.className).toContain("tag--bad");
  });

  it("reveals the full rejection reasons when Why? is clicked", async () => {
    const user = userEvent.setup();
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.CAM.x264-GROUP");
    expect(screen.queryByText("No seeders.")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Why?" }));

    expect(await screen.findByText("Quality CAM-576p is not in the profile.")).toBeTruthy();
    expect(screen.getByText("No seeders.")).toBeTruthy();
  });

  it("warns about indexers that failed the search", async () => {
    makeApi({
      releases: () =>
        json({
          title_id: 8,
          searched_at: SEARCHED_AT,
          cached: false,
          indexers: [
            { id: 1, name: "NZBs", ok: false, error_kind: "unreachable", result_count: 0 },
            { id: 2, name: "Other", ok: true, error_kind: null, result_count: 1 },
          ],
          releases: [release(101, { indexer_name: "Other" })],
        }),
    });

    renderAt("/titles/8");

    await openReleases();

    expect(
      await screen.findByText("Indexer NZBs is unavailable (unreachable). Results may be incomplete."),
    ).toBeTruthy();
    expect(screen.queryByText("No releases found.")).toBeNull();
    expect(screen.getByText("Arrival.2016.1080p.BluRay.x264-GROUP.101")).toBeTruthy();
  });

  it("grabs an accepted release with an empty body", async () => {
    const user = userEvent.setup();
    const { calls } = makeApi();

    renderAt("/titles/8");

    await openReleases();

    await user.click(await screen.findByRole("button", { name: "Grab" }));

    await waitFor(() => {
      expect(calls.some((c) => c.path === "/api/v1/releases/101/grab")).toBe(true);
    });
    const grabCall = calls.find((c) => c.path === "/api/v1/releases/101/grab");
    expect(grabCall?.body).toEqual({});

    const row = screen.getByRole("row", { name: "Arrival.2016.1080p.BluRay.x264-GROUP" });
    await within(row).findByText("Grabbed");
  });

  it("grabs a rejected release only after confirming", async () => {
    const user = userEvent.setup();
    const { calls } = makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.CAM.x264-GROUP");
    await user.click(screen.getByRole("button", { name: "Grab anyway" }));

    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await user.click(await screen.findByRole("button", { name: "Confirm" }));

    await waitFor(() => {
      expect(calls.some((c) => c.path === "/api/v1/releases/102/grab")).toBe(true);
    });
    const grabCall = calls.find((c) => c.path === "/api/v1/releases/102/grab");
    expect(grabCall?.body).toEqual({ override: true });
  });

  it("cancels an override without grabbing", async () => {
    const user = userEvent.setup();
    const { calls } = makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.CAM.x264-GROUP");
    await user.click(screen.getByRole("button", { name: "Grab anyway" }));

    await user.click(await screen.findByRole("button", { name: "Cancel" }));

    expect(await screen.findByRole("button", { name: "Grab anyway" })).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows a 409 grab conflict inline on the row", async () => {
    const user = userEvent.setup();
    makeApi({
      grab101: () => json({ detail: "A download is already in progress for this title." }, 409),
    });

    renderAt("/titles/8");

    await openReleases();

    await user.click(await screen.findByRole("button", { name: "Grab" }));

    expect(
      await screen.findByText("A download is already in progress for this title."),
    ).toBeTruthy();
  });

  it("shows a 502 client failure inline on the row", async () => {
    const user = userEvent.setup();
    makeApi({
      grab101: () =>
        json(
          { detail: "Couldn't reach the download client.", error_kind: "client_unreachable" },
          502,
        ),
    });

    renderAt("/titles/8");

    await openReleases();

    await user.click(await screen.findByRole("button", { name: "Grab" }));

    expect(
      await screen.findByText("Couldn't reach the download client."),
    ).toBeTruthy();
  });

  it("searches again with refresh", async () => {
    const user = userEvent.setup();
    const { calls } = makeApi();

    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("Arrival.2016.1080p.BluRay.x264-GROUP");
    expect(releaseCalls(calls).length).toBe(1);
    expect(releaseCalls(calls)[0].search.get("refresh")).toBe("false");

    await user.click(screen.getByRole("button", { name: "Search again" }));

    await waitFor(() => {
      expect(releaseCalls(calls).length).toBe(2);
    });
    expect(releaseCalls(calls)[1].search.get("refresh")).toBe("true");
  });

  it("Search again lives in the section header, not the toggle button", async () => {
    const user = userEvent.setup();
    makeApi();

    renderAt("/titles/8");

    await openReleases();

    const searchAgain = await screen.findByRole("button", { name: "Search again" });
    const headButton = screen.getByRole("button", { name: /Releases/ });
    expect(headButton.contains(searchAgain)).toBe(false);
    expect(searchAgain.closest(".collapsible-actions")).toBeTruthy();

    await user.click(headButton);
    expect(screen.queryByRole("button", { name: "Search again" })).toBeNull();
  });

  it("hides the panel from viewers", async () => {
    const { calls } = makeApi({ me: viewer });

    renderAt("/titles/8");

    await screen.findByText("A linguist works with the military.");
    expect(screen.queryByText("Releases")).toBeNull();
    expect(calls.some((c) => c.path.includes("/releases"))).toBe(false);
  });

  it("hides the panel for series", async () => {
    const { calls } = makeApi();

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByText("Releases")).toBeNull();
    expect(calls.some((c) => c.path.includes("/releases"))).toBe(false);
  });

  it("shows not-yet-available note when title is unavailable", async () => {
    makeApi({
      releases: () => json(releasesResponse()),
    });
    // Override the movie to be unavailable
    const origGet = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(admin),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json(series),
      "GET /api/v1/titles/8": () => json({ ...movie, available: false, available_on: "2027-03-01" }),
      "GET /api/v1/titles/8/releases": () => json(releasesResponse()),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
    });
    vi.stubGlobal("fetch", origGet.fetchMock);
    renderAt("/titles/8");

    await openReleases();

    await screen.findByText("A linguist works with the military.");
    expect(
      await screen.findByText(/Not yet available\. Auto-search waits until/),
    ).toBeTruthy();
  });

  it("does not show the note when title is available", async () => {
    makeApi();

    renderAt("/titles/8");

    await screen.findByText("A linguist works with the military.");
    expect(screen.queryByText(/Not yet available/)).toBeNull();
  });

  it("admin clicks Search S01E01 and sees scoped releases", async () => {
    const user = userEvent.setup();
    const { calls } = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(admin),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json({ ...series, seasons: [{ id: 10, season_number: 1, monitored: true, size_bytes: 0, episodes: [{ id: 101, season_number: 1, episode_number: 1, name: "Pilot", absolute_no: null, air_date: "2022-02-18", monitored: true, file_id: null }] }] }),
      "GET /api/v1/titles/8": () => json(movie),
      "GET /api/v1/titles/7/releases": () => json({
        title_id: 7,
        searched_at: SEARCHED_AT,
        cached: false,
        indexers: [{ id: 1, name: "NZBs", ok: true, error_kind: null, result_count: 1 }],
        releases: [
          release(201, {
            name: "Severance.S01E01.Pilot.1080p.WEB.x264-GROUP",
            size_bytes: 4 * 1024 ** 3,
            quality: "Bluray-1080p",
            seeders: 10,
            accepted: true,
            score: 9,
            format_score: 3,
            matched_formats: ["HD-1080p"],
            rejections: [],
            season_pack: false,
          }),
        ],
      }),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
      "POST /api/v1/releases/201/grab": () => grabOk(201),
      "POST /api/v1/releases/301/grab": () => grabOk(301),
    });

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await user.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    expect(await screen.findByRole("button", { name: "Search S01E01" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Search S01E01" }));

    await waitFor(() => {
      expect(calls.some((c) => c.path.includes("/api/v1/titles/7/releases"))).toBe(true);
    });
    const searchCall = calls.find((c) => c.path.includes("/api/v1/titles/7/releases"));
    expect(searchCall?.search.get("season")).toBe("1");
    expect(searchCall?.search.get("episode")).toBe("1");

    const panel = await screen.findByRole("region", { name: "Releases" });
    expect(within(panel).getByText("S01E01")).toBeTruthy();
    expect(screen.getByText("Severance.S01E01.Pilot.1080p.WEB.x264-GROUP")).toBeTruthy();
  });

  it("Search Season 1 shows season-only heading", async () => {
    const user = userEvent.setup();
    const { calls } = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(admin),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json({ ...series, seasons: [{ id: 10, season_number: 1, monitored: true, size_bytes: 0, episodes: [{ id: 101, season_number: 1, episode_number: 1, name: "Pilot", absolute_no: null, air_date: "2022-02-18", monitored: true, file_id: null }] }] }),
      "GET /api/v1/titles/8": () => json(movie),
      "GET /api/v1/titles/7/releases": () => json({
        title_id: 7,
        searched_at: SEARCHED_AT,
        cached: false,
        indexers: [{ id: 1, name: "NZBs", ok: true, error_kind: null, result_count: 1 }],
        releases: [
          release(202, {
            name: "Severance.S01.1080p.WEB.x264-GROUP",
            size_bytes: 4 * 1024 ** 3,
            quality: "Bluray-1080p",
            seeders: 10,
            accepted: true,
            score: 9,
            format_score: 3,
            matched_formats: ["HD-1080p"],
            rejections: [],
            season_pack: false,
          }),
        ],
      }),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
      "POST /api/v1/releases/202/grab": () => grabOk(202),
      "POST /api/v1/releases/301/grab": () => grabOk(301),
    });

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await user.click(screen.getByRole("button", { name: "Search Season 1" }));

    await waitFor(() => {
      expect(calls.some((c) => c.path.includes("/api/v1/titles/7/releases"))).toBe(true);
    });
    const searchCall = calls.find((c) => c.path.includes("/api/v1/titles/7/releases"));
    expect(searchCall?.search.get("season")).toBe("1");
    expect(searchCall?.search.has("episode")).toBe(false);

    const panel = await screen.findByRole("region", { name: "Releases" });
    expect(within(panel).getByText("Season 1")).toBeTruthy();
  });

  it("season_pack row shows Pack tag", async () => {
    const user = userEvent.setup();
    const { calls } = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(admin),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json({ ...series, seasons: [{ id: 10, season_number: 1, monitored: true, size_bytes: 0, episodes: [{ id: 101, season_number: 1, episode_number: 1, name: "Pilot", absolute_no: null, air_date: "2022-02-18", monitored: true, file_id: null }] }] }),
      "GET /api/v1/titles/8": () => json(movie),
      "GET /api/v1/titles/7/releases": () => json({
        title_id: 7,
        searched_at: SEARCHED_AT,
        cached: false,
        indexers: [{ id: 1, name: "NZBs", ok: true, error_kind: null, result_count: 1 }],
        releases: [
          release(203, {
            name: "Severance.S01.COMPLETE.1080p.WEB.x264-GROUP",
            size_bytes: 20 * 1024 ** 3,
            quality: "Bluray-1080p",
            seeders: 5,
            accepted: true,
            score: 8,
            format_score: 2,
            matched_formats: ["HD-1080p"],
            rejections: [],
            season_pack: true,
          }),
        ],
      }),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
      "POST /api/v1/releases/203/grab": () => grabOk(203),
      "POST /api/v1/releases/301/grab": () => grabOk(301),
    });

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await user.click(screen.getByRole("button", { name: "Search Season 1" }));

    await screen.findByText("Severance.S01.COMPLETE.1080p.WEB.x264-GROUP");
    const packTag = screen.getByText("Pack").closest(".tag");
    expect(packTag?.className).toContain("tag--neutral");
  });

  it("Close button removes the panel", async () => {
    const user = userEvent.setup();
    const { calls } = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(admin),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json({ ...series, seasons: [{ id: 10, season_number: 1, monitored: true, size_bytes: 0, episodes: [{ id: 101, season_number: 1, episode_number: 1, name: "Pilot", absolute_no: null, air_date: "2022-02-18", monitored: true, file_id: null }] }] }),
      "GET /api/v1/titles/8": () => json(movie),
      "GET /api/v1/titles/7/releases": () => json({
        title_id: 7,
        searched_at: SEARCHED_AT,
        cached: false,
        indexers: [{ id: 1, name: "NZBs", ok: true, error_kind: null, result_count: 1 }],
        releases: [
          release(204, {
            name: "Severance.S01E01.1080p.WEB.x264-GROUP",
            size_bytes: 4 * 1024 ** 3,
            quality: "Bluray-1080p",
            seeders: 10,
            accepted: true,
            score: 9,
            format_score: 3,
            matched_formats: ["HD-1080p"],
            rejections: [],
            season_pack: false,
          }),
        ],
      }),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
      "POST /api/v1/releases/204/grab": () => grabOk(204),
      "POST /api/v1/releases/301/grab": () => grabOk(301),
    });

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await user.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));
    await user.click(screen.getByRole("button", { name: "Search S01E01" }));

    const panel = await screen.findByRole("region", { name: "Releases" });
    expect(within(panel).getByText("S01E01")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Close" }));

    expect(screen.queryByRole("region", { name: "Releases" })).toBeNull();
  });

  it("viewer sees no Search buttons", async () => {
    const { calls } = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(viewer),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json({ ...series, seasons: [{ id: 10, season_number: 1, monitored: true, size_bytes: 0, episodes: [{ id: 101, season_number: 1, episode_number: 1, name: "Pilot", absolute_no: null, air_date: "2022-02-18", monitored: true, file_id: null }] }] }),
      "GET /api/v1/titles/8": () => json(movie),
      "GET /api/v1/titles/8/releases": () => json(releasesResponse()),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
    });

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    expect(screen.queryByRole("button", { name: /Search Season/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Search S\d+E\d+/ })).toBeNull();
    expect(calls.some((c) => c.path.includes("/releases"))).toBe(false);
  });

  it("409 grab error shows in series releases panel row", async () => {
    const user = userEvent.setup();
    const { calls } = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(admin),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json({ ...series, seasons: [{ id: 10, season_number: 1, monitored: true, size_bytes: 0, episodes: [{ id: 101, season_number: 1, episode_number: 1, name: "Pilot", absolute_no: null, air_date: "2022-02-18", monitored: true, file_id: null }] }] }),
      "GET /api/v1/titles/8": () => json(movie),
      "GET /api/v1/titles/7/releases": () => json({
        title_id: 7,
        searched_at: SEARCHED_AT,
        cached: false,
        indexers: [{ id: 1, name: "NZBs", ok: true, error_kind: null, result_count: 1 }],
        releases: [
          release(301, {
            name: "Severance.S01E01.1080p.WEB.x264-GROUP",
            size_bytes: 4 * 1024 ** 3,
            quality: "Bluray-1080p",
            seeders: 10,
            accepted: true,
            score: 9,
            format_score: 3,
            matched_formats: ["HD-1080p"],
            rejections: [],
            season_pack: false,
          }),
        ],
      }),
      "GET /api/v1/titles/8/releases": () => json(releasesResponse()),
      "POST /api/v1/releases/101/grab": () => grabOk(101),
      "POST /api/v1/releases/102/grab": () => grabOk(102, true),
      "POST /api/v1/releases/301/grab": () => json({ detail: "Grabbing episodes is not supported yet" }, 409),
    });

    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await user.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));
    await user.click(screen.getByRole("button", { name: "Search S01E01" }));

    await screen.findByText("Severance.S01E01.1080p.WEB.x264-GROUP");
    await user.click(await screen.findByRole("button", { name: "Grab" }));

    expect(
      await screen.findByText("Grabbing episodes is not supported yet"),
    ).toBeTruthy();
  });
});
