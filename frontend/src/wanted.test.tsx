import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import WantedPage from "./wanted/WantedPage";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

const AT = "2026-11-21T08:00:00Z";

function wantedTitle(
  id: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    id,
    name: `Title ${id}`,
    year: 2024,
    available: false,
    available_on: "2026-12-01",
    minimum_availability: "released",
    ...extra,
  };
}

function wantedEpisode(
  episodeId: number,
  titleId: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    episode_id: episodeId,
    title_id: titleId,
    series_name: `Series ${titleId}`,
    season_number: 1,
    episode_number: 2,
    label: "S01E02",
    name: "Episode Name",
    air_date: "2024-03-01",
    downloading: false,
    ...extra,
  };
}

function wantedCutoffMovie(
  titleId: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    title_id: titleId,
    name: `Title ${titleId}`,
    year: 2024,
    quality: "WEBDL-1080p",
    format_score: 70,
    cutoff: "BluRay-1080p",
    downloading: false,
    ...extra,
  };
}

function wantedCutoffEpisode(
  episodeId: number,
  titleId: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    episode_id: episodeId,
    title_id: titleId,
    series_name: `Series ${titleId}`,
    season_number: 1,
    episode_number: 2,
    label: "S01E02",
    name: "Episode Name",
    air_date: "2024-03-01",
    downloading: false,
    quality: "WEBDL-1080p",
    format_score: 70,
    cutoff: "BluRay-1080p",
    ...extra,
  };
}

function manualFile(
  id: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    path: `/downloads/movie${id}.mkv`,
    name: `Movie ${id}.mkv`,
    size: 2_147_483_648,
    parsed_title: `Movie ${id}`,
    parsed_year: 2024,
    quality: "WEBDL-1080p",
    suggestions: [{ title_id: 100 + id, name: `Suggested ${id}`, year: 2024 }],
    already_imported: false,
    ...extra,
  };
}

function makeApi(opts: Partial<Record<string, Handler>> = {}) {
  return fakeApi({
    "GET /api/v1/wanted": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/wanted/episodes": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/wanted/cutoff": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/root-folders": () =>
      json({ items: [{ id: 1, path: "/movies", accessible: true, free_space: 1000, total_space: 2000 }] }),
    "GET /api/v1/remote-path-mappings": () =>
      json({ items: [{ id: 1, local_path: "/remote/movies" }] }),
    "GET /api/v1/titles": () =>
      json({ items: [], total: 0, page: 1, page_size: 20 }),
    ...opts,
  });
}

function renderWanted(initialPath: string, role: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const rendered = render(
    <MemoryRouter initialEntries={[initialPath]}>
      <QueryClientProvider client={client}>
        <Routes>
          <Route path="/wanted/*" element={<WantedPage role={role} />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...rendered, client };
}

beforeEach(() => {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("wanted missing tab", () => {
  it("lists rows with title links", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1), wantedTitle(2)],
          total: 2,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "admin");

    const links = await screen.findAllByRole("link", { name: /Title \d+/ });
    expect(links.map((l) => l.getAttribute("href"))).toEqual([
      "/titles/1",
      "/titles/2",
    ]);
  });

  it("shows Not yet available badge with date", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1, { available: false, available_on: "2026-12-15" })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "admin");

    expect(await screen.findByText(/Not yet available/)).toBeTruthy();
    expect(await screen.findByText(/until/)).toBeTruthy();
  });

  it("shows Missing for available titles", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1, { available: true, available_on: null })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "admin");

    // Wait for the status badge - a standalone "Missing" (not "Not yet available")
    await waitFor(async () => {
      const tables = await screen.findAllByRole("table");
      expect(tables[0].textContent).toContain("Missing");
      expect(tables[0].textContent).not.toContain("Loading");
    });
  });

  it("sends POST auto-search and shows Queued 1 search in toolbar", async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/titles/1/auto-search": () => json({ queued: true }),
    });

    renderWanted("/wanted/missing", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "POST" && c.path === "/api/v1/titles/1/auto-search",
        ),
      ).toBe(true);
    });

    expect(await screen.findByText("Queued 1 search.")).toBeTruthy();
  });

  it("shows Nothing new to search when queued is false", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/titles/1/auto-search": () => json({ queued: false }),
    });

    renderWanted("/wanted/missing", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search" }));

    expect(await screen.findByText("Nothing new to search.")).toBeTruthy();
  });

  it("hides Search buttons for viewer", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "viewer");

    expect(screen.queryByRole("button", { name: "Search" })).toBeNull();
  });

  it("hides Manual import tab for viewer", async () => {
    makeApi();
    renderWanted("/wanted/missing", "viewer");

    expect(screen.queryByRole("tab", { name: "Manual import" })).toBeNull();
  });

  it("requests page 2 when Next is clicked", async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 120,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "admin");

    const nextButtons = await screen.findAllByRole("button", { name: "Next" });
    await userEvent.click(nextButtons[0]);

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) => c.method === "GET" && c.path === "/api/v1/wanted" && c.search.get("page") === "2",
        ),
      ).toBe(true);
    });
  });

  it("shows the empty state when there are no missing titles", async () => {
    makeApi();
    renderWanted("/wanted/missing", "admin");
    expect(await screen.findByText("Nothing missing.")).toBeTruthy();
  });

  it("episodes panel lists rows with series link, episode label, name, air date, tag", async () => {
    makeApi({
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [wantedEpisode(1, 10)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "manager");

    // Series link
    const links = await screen.findAllByRole("link", { name: /Series \d+/ });
    expect(links[0].getAttribute("href")).toBe("/titles/10");

    // Episode label from API
    expect(await screen.findByText("S01E02")).toBeTruthy();

    // Episode name
    expect(await screen.findByText("Episode Name")).toBeTruthy();

    // Air date formatted (not UTC bug)
    const formattedDate = new Date(2024, 2, 1).toLocaleDateString();
    expect(await screen.findByText(formattedDate)).toBeTruthy();

    // Missing tag - use findAllByText since "Missing" also appears in the tab name
    const missingElements = await screen.findAllByText("Missing");
    expect(missingElements.length).toBeGreaterThanOrEqual(1);
  });

  it("episodes panel shows Downloading tag", async () => {
    makeApi({
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [wantedEpisode(1, 10, { downloading: true })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "manager");

    expect(await screen.findByText("Downloading")).toBeTruthy();
  });

  it("episodes panel shows TBA when name is null", async () => {
    makeApi({
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [wantedEpisode(1, 10, { name: null })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "manager");

    expect(await screen.findByText("TBA")).toBeTruthy();
  });

  it("episode rows contain a series link with class wanted-ep-series", async () => {
    makeApi({
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [wantedEpisode(1, 10)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "manager");

    const epSeriesLinks = await screen.findAllByRole("link", { name: "Series 10" });
    const epSeriesEl = epSeriesLinks.find(
      (l) => typeof l.className === "string" && l.className.includes("wanted-ep-series"),
    );
    expect(epSeriesEl).toBeTruthy();
  });
});

describe("wanted cutoff tab", () => {
  it("requests type=movie and shows quality and cutoff", async () => {
    const api = makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [wantedCutoffMovie(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/cutoff", "admin");

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/wanted/cutoff" &&
            c.search.get("type") === "movie",
        ),
      ).toBe(true);
    });

    // Both movie and episode panels render; use findAllByText since both show the same mock data
    const qualityEls = await screen.findAllByText("WEBDL-1080p");
    expect(qualityEls.length).toBeGreaterThanOrEqual(1);
    const cutoffEls = await screen.findAllByText("BluRay-1080p");
    expect(cutoffEls.length).toBeGreaterThanOrEqual(1);
  });

  it("requests type=episode and shows quality and cutoff", async () => {
    const api = makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [wantedCutoffEpisode(1, 10)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/cutoff", "admin");

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/wanted/cutoff" &&
            c.search.get("type") === "episode",
        ),
      ).toBe(true);
    });

    // Both movie and episode panels render; use findAllByText since both show the same mock data
    const qualityEls = await screen.findAllByText("WEBDL-1080p");
    expect(qualityEls.length).toBeGreaterThanOrEqual(1);
    const cutoffEls = await screen.findAllByText("BluRay-1080p");
    expect(cutoffEls.length).toBeGreaterThanOrEqual(1);
  });

  it("shows empty state for movies below cutoff", async () => {
    makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [],
          total: 0,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/cutoff", "admin");
    expect(await screen.findByText("No movies below cutoff.")).toBeTruthy();
  });

  it("shows empty state for episodes below cutoff", async () => {
    makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [],
          total: 0,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/cutoff", "admin");
    expect(await screen.findByText("No episodes below cutoff.")).toBeTruthy();
  });

  it("cutoff movie row links to /titles/<title_id>", async () => {
    makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [wantedCutoffMovie(42)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/cutoff", "admin");

    const links = await screen.findAllByRole("link");
    const titleLink = links.find((l) => l.getAttribute("href") === "/titles/42");
    expect(titleLink).toBeTruthy();
  });
});

describe("wanted bulk search and selection", () => {
  it("selecting one movie and one episode then Search selected posts correct body", async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1), wantedTitle(2)],
          total: 2,
          page: 1,
          page_size: 50,
        }),
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [wantedEpisode(10, 100), wantedEpisode(11, 100)],
          total: 2,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ queued: 1 }),
    });

    renderWanted("/wanted/missing", "manager");

    // Check first movie checkbox (aria-label="Select Title 1")
    await userEvent.click(await screen.findByRole("checkbox", { name: "Select Title 1" }));

    // Check first episode checkbox by finding the row with "Series 100"
    await waitFor(async () => {
      const checkboxes = screen.getAllByRole("checkbox");
      let episodeCheckbox: Element | null = null;
      for (const cb of checkboxes) {
        const row = cb.closest("tr");
        if (row && row.textContent?.includes("Series 100")) {
          episodeCheckbox = cb;
          break;
        }
      }
      expect(episodeCheckbox).toBeTruthy();
      if (episodeCheckbox) {
        await userEvent.click(episodeCheckbox);
      }
    });

    // Click "Search selected (2)"
    await userEvent.click(await screen.findByRole("button", { name: "Search selected (2)" }));

    await waitFor(() => {
      const postCall = api.calls.find(
        (c) =>
          c.method === "POST" &&
          c.path === "/api/v1/wanted/search" &&
          c.body &&
          typeof (c.body as { movie_ids: number[] }).movie_ids === "object",
      );
      expect(postCall).toBeTruthy();
      if (postCall) {
        const body = postCall.body as { movie_ids: number[]; episode_ids: number[] };
        expect(body.movie_ids).toContain(1);
        // Episode uses episode_id from API
        expect(body.episode_ids).toContain(10);
      }
    });
  });

  it("Cutoff Search selected posts upgrade: true", async () => {
    const api = makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [wantedCutoffMovie(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ queued: 1 }),
    });

    renderWanted("/wanted/cutoff", "manager");

    const checkboxes = await screen.findAllByRole("checkbox");
    // First is header, second is row (keyed by title_id)
    await userEvent.click(checkboxes[1]);

    await userEvent.click(await screen.findByRole("button", { name: "Search selected (1)" }));

    await waitFor(() => {
      const postCall = api.calls.find(
        (c) =>
          c.method === "POST" &&
          c.path === "/api/v1/wanted/search" &&
          c.body &&
          typeof (c.body as { upgrade: boolean }).upgrade === "boolean",
      );
      expect(postCall).toBeTruthy();
      if (postCall) {
        const body = postCall.body as { movie_ids: number[]; upgrade: boolean };
        expect(body.upgrade).toBe(true);
      }
    });
  });

  it('"Search all cutoff unmet" posts {all_cutoff_unmet: true}', async () => {
    const api = makeApi({
      "GET /api/v1/wanted/cutoff": () =>
        json({
          items: [wantedCutoffMovie(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ queued: 1 }),
    });

    renderWanted("/wanted/cutoff", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search all cutoff unmet" }));

    await waitFor(() => {
      const postCall = api.calls.find(
        (c) =>
          c.method === "POST" &&
          c.path === "/api/v1/wanted/search" &&
          c.body &&
          typeof (c.body as { all_cutoff_unmet: boolean }).all_cutoff_unmet === "boolean",
      );
      expect(postCall).toBeTruthy();
      if (postCall) {
        const body = postCall.body as { all_cutoff_unmet: boolean };
        expect(body.all_cutoff_unmet).toBe(true);
      }
    });
  });

  it('"Search all missing" posts {all_missing: true}', async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [],
          total: 0,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ queued: 1 }),
    });

    renderWanted("/wanted/missing", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search all missing" }));

    await waitFor(() => {
      const postCall = api.calls.find(
        (c) =>
          c.method === "POST" &&
          c.path === "/api/v1/wanted/search" &&
          c.body &&
          typeof (c.body as { all_missing: boolean }).all_missing === "boolean",
      );
      expect(postCall).toBeTruthy();
      if (postCall) {
        const body = postCall.body as { all_missing: boolean };
        expect(body.all_missing).toBe(true);
      }
    });
  });

  it("header checkbox selects the page rows", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1), wantedTitle(2)],
          total: 2,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "manager");

    const checkboxes = await screen.findAllByRole("checkbox");
    // First checkbox is the header
    await userEvent.click(checkboxes[0]);

    // Both movie row checkboxes should now be checked
    const allCheckboxes = screen.getAllByRole("checkbox");
    // Checkbox 0 is header, 1 and 2 are rows
    expect(allCheckboxes[1]).toHaveProperty("checked", true);
    expect(allCheckboxes[2]).toHaveProperty("checked", true);
  });

  it("selection clears after success", async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ queued: 1 }),
    });

    renderWanted("/wanted/missing", "manager");

    const checkboxes = await screen.findAllByRole("checkbox");
    // Check the row checkbox (index 1, after header)
    await userEvent.click(checkboxes[1]);

    // Now search all
    await userEvent.click(await screen.findByRole("button", { name: "Search all missing" }));

    await waitFor(() => {
      const allCheckboxes = screen.getAllByRole("checkbox");
      // Row checkbox should be unchecked after search success
      expect(allCheckboxes[1]).toHaveProperty("checked", false);
    });
  });

  it("status text for 0 searches", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/titles/1/auto-search": () => json({ queued: false }),
    });

    renderWanted("/wanted/missing", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search" }));

    expect(await screen.findByText("Nothing new to search.")).toBeTruthy();
  });

  it("status text for 3 searches", async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1), wantedTitle(2), wantedTitle(3)],
          total: 3,
          page: 1,
          page_size: 50,
        }),
      "GET /api/v1/wanted/episodes": () =>
        json({
          items: [],
          total: 0,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ queued: 3 }),
    });

    renderWanted("/wanted/missing", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search all missing" }));

    expect(await screen.findByText("Queued 3 searches.")).toBeTruthy();
  });

  it("ApiError 409 from search shows its message", async () => {
    const api = makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      "POST /api/v1/wanted/search": () => json({ detail: "Already queued" }, 409),
    });

    renderWanted("/wanted/missing", "manager");

    await userEvent.click(await screen.findByRole("button", { name: "Search all missing" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) => c.method === "POST" && c.path === "/api/v1/wanted/search",
        ),
      ).toBe(true);
    });

    expect(await screen.findByText("Already queued")).toBeTruthy();
  });

  it("viewer sees no checkboxes, no toolbar buttons, but sees Cutoff tab", async () => {
    makeApi({
      "GET /api/v1/wanted": () =>
        json({
          items: [wantedTitle(1)],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderWanted("/wanted/missing", "viewer");

    // No checkboxes
    expect(screen.queryByRole("checkbox")).toBeNull();

    // No toolbar buttons (Search selected / Search all don't exist)
    expect(screen.queryByRole("button", { name: "Search selected" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Search all missing" })).toBeNull();

    // Cutoff tab is visible
    expect(screen.getByRole("tab", { name: "Cutoff unmet" })).toBeTruthy();
  });

  it("no Tailwind colour or rounded classes in Wanted page", async () => {
    makeApi();
    renderWanted("/wanted/missing", "admin");

    const body = document.body;
    const allElements = body.querySelectorAll("*");
    for (const el of allElements) {
      const classes = el.className;
      if (typeof classes === "string") {
        expect(classes).not.toMatch(/\btext-orange/);
        expect(classes).not.toMatch(/\btext-green/);
        expect(classes).not.toMatch(/\btext-red/);
        expect(classes).not.toMatch(/\btext-yellow/);
        expect(classes).not.toMatch(/\brounded/);
      }
    }
  });
});

describe("wanted import tab", () => {
  it("Scan sends GET /api/v1/manual-import?path=<encoded>", async () => {
    const api = makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1)],
        }),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/manual-import" &&
            c.search.get("path") === "/downloads/movie1.mkv",
        ),
      ).toBe(true);
    });
  });

  it("select is pre-filled with first suggestion", async () => {
    makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1)],
        }),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      const selects = screen.getAllByRole("combobox");
      const titleSelect = selects.find((s) => s !== pathInput) as HTMLSelectElement;
      expect(titleSelect.value).toBe("101");
    });
  });

  it("already_imported rows unchecked with label", async () => {
    makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1, { already_imported: true, suggestions: [] })],
        }),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      expect(screen.getByText("Already imported")).toBeTruthy();
    });

    const checkboxes = screen.getAllByRole("checkbox");
    expect(checkboxes[0] as HTMLInputElement).toHaveProperty("checked", false);
  });

  it("ticking an already-imported row sends it on import", async () => {
    const api = makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1, { already_imported: true, suggestions: [{ title_id: 101, name: "Suggested", year: 2024 }] })],
        }),
      "POST /api/v1/manual-import": () =>
        json({
          results: [{ path: "/downloads/movie1.mkv", title_id: null, ok: true, error: null, dest: "/movies/movie1.mkv" }],
        }),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      expect(screen.getByText("Already imported")).toBeTruthy();
    });

    const checkbox = screen.getByRole("checkbox");
    await userEvent.click(checkbox);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Import 1 files" })).toBeTruthy();
    });

    await userEvent.click(screen.getByRole("button", { name: "Import 1 files" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "POST" &&
            c.path === "/api/v1/manual-import",
        ),
      ).toBe(true);
    });
  });

  it("'Choose another…' search sends /api/v1/titles?type=movie&q=...", async () => {
    const api = makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1, { suggestions: [{ title_id: 101, name: "Suggested", year: 2024 }] })],
        }),
      "GET /api/v1/titles": () =>
        json({ items: [{ id: 200, name: "Custom Movie", year: 2023 }], total: 1, page: 1, page_size: 20 }),
    });

    const { container } = renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      const titleSelect = container.querySelector("select") as HTMLSelectElement;
      expect(titleSelect.value).toBe("101");
    });

    const titleSelect = container.querySelector("select") as HTMLSelectElement;
    await userEvent.selectOptions(titleSelect, "Choose another…");

    const searchInput = screen.getByPlaceholderText("Search movies…");
    await userEvent.type(searchInput, "Custom Movie");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/titles" &&
            c.search.get("type") === "movie" &&
            c.search.get("q") === "Custom Movie",
        ),
      ).toBe(true);
    });
  });

  it("Import sends only checked rows with {path, title_id}", async () => {
    const api = makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1)],
        }),
      "POST /api/v1/manual-import": () =>
        json({
          results: [{ path: "/downloads/movie1.mkv", title_id: 101, ok: true, error: null, dest: "/movies/movie1.mkv" }],
        }),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Import 1 files" })).toBeTruthy();
    });

    await userEvent.click(screen.getByRole("button", { name: "Import 1 files" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "POST" &&
            c.path === "/api/v1/manual-import" &&
            c.body &&
            Array.isArray((c.body as { items: unknown[] }).items) &&
            (c.body as { items: { path: string; title_id: number }[] }).items[0].path === "/downloads/movie1.mkv" &&
            (c.body as { items: { title_id: number }[] }).items[0].title_id === 101,
        ),
      ).toBe(true);
    });

    expect(await screen.findByText("Imported")).toBeTruthy();
  });

  it("400 scan shows the detail text", async () => {
    const api = makeApi({
      "GET /api/v1/manual-import": () =>
        json({ detail: "Path is not inside a root folder or download path" }, 400),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/outside/path.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "GET" && c.path === "/api/v1/manual-import")).toBe(true);
    });

    expect(await screen.findByText("Path is not inside a root folder or download path")).toBeTruthy();
  });

  it("checked row with no title is not counted and not sent", async () => {
    const api = makeApi({
      "GET /api/v1/manual-import": () =>
        json({
          items: [manualFile(1, { suggestions: [] })],
        }),
    });

    renderWanted("/wanted/import", "manager");

    const pathInput = screen.getByRole("combobox", { name: "Path" });
    await userEvent.type(pathInput, "/downloads/movie1.mkv");
    await userEvent.click(await screen.findByRole("button", { name: "Scan" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Import 0 files" })).toBeTruthy();
    });

    await userEvent.click(screen.getByRole("checkbox"));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Import 0 files" })).toBeTruthy();
    });

    await userEvent.click(screen.getByRole("button", { name: "Import 0 files" }));

    await waitFor(() => {
      expect(api.calls.filter((c) => c.method === "POST" && c.path === "/api/v1/manual-import").length).toBe(0);
    });
  });
});
