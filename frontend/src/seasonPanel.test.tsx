import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import TitlePage from "./titles/TitlePage";
import { ThemeProvider } from "./theme";
import { fakeApi, healthy, json, noContent } from "./test/fakeApi";

const admin = { id: 1, name: "alice", role: "admin", auth_source: "local" };

function episode(season: number, number: number, extra: Record<string, unknown> = {}) {
  return {
    id: season * 100 + number,
    season_number: season,
    episode_number: number,
    name: `Episode ${season}x${number}`,
    absolute_no: null,
    air_date: "2022-02-18",
    monitored: true,
    file_id: null,
    download_id: null,
    ...extra,
  };
}

const series = {
  id: 7,
  type: "series" as const,
  tmdb_id: 95396,
  tvdb_id: 371980,
  imdb_id: "tt11280740",
  name: "Severance",
  year: 2022,
  overview: "Mark leads a team of office workers.",
  poster_path: "/sev.jpg",
  status: "downloading",
  monitored: true,
  tags: [],
  added_at: "2026-01-01T00:00:00Z",
  seasons: [
    {
      id: 1,
      season_number: 1,
      monitored: true,
      size_bytes: 2 * 1024 ** 3,
      episodes: [
        episode(1, 1, { file_id: 55, download_id: 1 }),
        episode(1, 2, { air_date: "2027-01-01" }),
      ],
    },
    {
      id: 2,
      season_number: 2,
      monitored: true,
      size_bytes: 0,
      episodes: [
        episode(2, 1),
        episode(2, 2),
      ],
    },
    {
      id: 3,
      season_number: 0,
      monitored: false,
      size_bytes: 0,
      episodes: [episode(0, 1)],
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

// A season pack covering every episode of a 10-episode season. The API's
// episode_label for a pack is only "Season 1", so the dialog must build the
// covered-episode list from episode_ids itself.
const packSeries = {
  ...series,
  seasons: [
    {
      id: 1,
      season_number: 1,
      monitored: true,
      size_bytes: 20 * 1024 ** 3,
      episodes: Array.from({ length: 10 }, (_, index) =>
        episode(1, index + 1, index === 0 ? { file_id: 55, download_id: 1 } : { download_id: 1 }),
      ),
    },
  ],
};

function packDownload(episodeIds: number[]) {
  return json({
    items: [
      {
        id: 1,
        release_name: "Severance.S01.COMPLETE.1080p.BluRay.x264-GROUP",
        indexer_name: "NZBs",
        quality: "Bluray-1080p",
        size_bytes: 80 * 1024 ** 3,
        state: "completed",
        progress: 1,
        error_kind: null,
        manual_override: false,
        grabbed_at: "2026-11-20T12:30:00Z",
        imported_at: "2026-11-20T13:00:00Z",
        episode_label: "Season 1",
        episode_ids: episodeIds,
      },
    ],
  });
}

function renderAt(ui: ReactElement, handlers: Record<string, (req: unknown) => Response> = {}) {
  window.history.replaceState(null, "", "/titles/7");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(admin),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/titles/7": () => json(series),
    "GET /api/v1/titles/7/files": () =>
      json({ items: [{ id: 55, path: "/tv/Severance/Season 1/S01E01.mkv", size: 2 * 1024 ** 3 }] }),
    "GET /api/v1/titles/7/downloads": () =>
      json({
        items: [
          {
            id: 1,
            release_name: "Severance.S01E01-E10.1080p.BluRay.x264-GROUP",
            indexer_name: "NZBs",
            quality: "Bluray-1080p",
            size_bytes: 8 * 1024 ** 3,
            state: "completed",
            progress: 1,
            error_kind: null,
            manual_override: false,
            grabbed_at: "2026-11-20T12:30:00Z",
            imported_at: "2026-11-20T13:00:00Z",
            episode_label: "S01E01-E02",
            episode_ids: [101, 102],
          },
        ],
      }),
    ...handlers,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  return {
    ...render(
      <MemoryRouter initialEntries={["/titles/7"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Routes>
              <Route path="/titles/:id" element={ui} />
            </Routes>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    ),
    client,
    api,
  };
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

describe("season panels", () => {
  it("loads with every season collapsed and headers show icon, name, badge and size", async () => {
    renderAt(<TitlePage role="admin" />);

    await screen.findByText("Severance");

    const season2 = await screen.findByRole("region", { name: "Season 2" });
    const season1 = screen.getByRole("region", { name: "Season 1" });
    const specials = screen.getByRole("region", { name: "Specials" });

    // every season starts collapsed
    for (const region of [season2, season1, specials]) {
      const header = within(region).getByRole("button", { name: /Toggle/ });
      expect(header.getAttribute("aria-expanded")).toBe("false");
      // the body is not rendered while collapsed, so aria-controls must be absent
      expect(header.hasAttribute("aria-controls")).toBe(false);
      expect(within(region).queryByRole("table")).toBeNull();
    }

    // headers show icon, name, badge and size
    expect(within(season1).getByRole("button", { name: "Unmonitor Season 1" })).toBeTruthy();
    expect(within(season1).getByRole("heading", { name: "Season 1" })).toBeTruthy();
    expect(within(season1).getByTitle(/2 of 2 monitored/)).toBeTruthy();
    expect(within(season1).getByRole("img", { name: "1 of 2 episodes available" })).toBeTruthy();
    expect(within(season1).getByText(/1 \/ 2/)).toBeTruthy();
    expect(within(season1).getByText("2.0 GB")).toBeTruthy();

    // Season 2 has no files: no size badge
    expect(within(season2).getByRole("heading", { name: "Season 2" })).toBeTruthy();
    expect(within(season2).queryByText(/GB|MB|KB/)).toBeNull();

    // Specials is unmonitored: outline icon, neutral badge, no size
    expect(within(specials).getByRole("button", { name: "Monitor Specials" })).toBeTruthy();
    expect(within(specials).getByRole("heading", { name: "Specials" })).toBeTruthy();
    expect(within(specials).getByTitle(/Season unmonitored/)).toBeTruthy();
    expect(within(specials).getByRole("img", { name: "0 of 1 episodes available" })).toBeTruthy();
    expect(within(specials).getByText(/0 \/ 1/)).toBeTruthy();
  });

  it("clicking the monitor icon toggles monitoring and does NOT expand the panel", async () => {
    let patchBody: unknown = null;
    const api = renderAt(<TitlePage role="admin" />, {
      "PATCH /api/v1/titles/7/seasons/1": (_req) => {
        patchBody = (_req as { body: unknown }).body;
        return json({ id: 1, season_number: 1, monitored: false, size_bytes: 2 * 1024 ** 3, episodes: [] });
      },
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    const toggle = within(season1).getByRole("button", { name: /Toggle Season 1/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");

    await userEvent.click(within(season1).getByRole("button", { name: "Unmonitor Season 1" }));

    await vi.waitFor(() => expect(patchBody).toEqual({ monitored: false }));
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(within(season1).queryByRole("table")).toBeNull();
    expect(api.api.calls.some((c) => c.method === "PATCH" && c.path === "/api/v1/titles/7/seasons/1")).toBe(true);
  });

  it("clicking the header expands and the state persists across remount", async () => {
    const first = renderAt(<TitlePage role="admin" />);

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    const toggle = within(season1).getByRole("button", { name: /Toggle Season 1/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");

    await userEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(within(season1).getByRole("table")).toBeTruthy();

    // once open, aria-controls points at the rendered body
    expect(toggle.getAttribute("aria-controls")).toBe("season-1-body");
    expect(document.getElementById("season-1-body")).toBeTruthy();

    // remount with a fresh client — state comes from localStorage
    first.unmount();
    renderAt(<TitlePage role="admin" />);

    const season1Again = await screen.findByRole("region", { name: "Season 1" });
    expect(within(season1Again).getByRole("button", { name: /Toggle Season 1/ }).getAttribute("aria-expanded")).toBe("true");
    expect(within(season1Again).getByRole("table")).toBeTruthy();
  });

  it("sorts newest season first with Specials last", async () => {
    renderAt(<TitlePage role="admin" />);

    await screen.findByText("Severance");

    const regions = screen.getAllByRole("region");
    const names = regions.map((r) => r.getAttribute("aria-label"));
    expect(names).toEqual(["Season 2", "Season 1", "Specials"]);
  });

  it("labels the episode Play link with the media server name", async () => {
    const withPlay = {
      ...series,
      seasons: series.seasons.map((s, i) =>
        i === 0
          ? {
              ...s,
              episodes: s.episodes.map((e, j) =>
                j === 0 ? { ...e, jellyfin_url: "http://silo.example.com/web/index.html#!/details?id=1" } : e,
              ),
            }
          : s,
      ),
    };
    renderAt(<TitlePage role="admin" />, {
      "GET /api/v1/titles/7": () => json(withPlay),
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    const play = await within(season1).findByRole("link", { name: "Play S01E01 in Silo" });
    expect(play.getAttribute("href")).toBe("http://silo.example.com/web/index.html#!/details?id=1");
  });

  it("shows a Remove button for an episode with a file and a download_id", async () => {
    renderAt(<TitlePage role="admin" />);

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    expect(
      await within(season1).findByRole("button", { name: "Remove S01E01" }),
    ).toBeTruthy();
  });

  it("keeps Search, Remove and Delete in one actions cell for an admin", async () => {
    // The buttons share a 168px (156px under 767px) fixed-layout column, so the
    // cell has to carry all of them; a cell holding only some would let the
    // buttons split into two columns and overflow the panel.
    renderAt(<TitlePage role="admin" />);

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    const remove = await within(season1).findByRole("button", { name: "Remove S01E01" });
    const cell = remove.closest("td")!;
    expect(cell.className).toBe("season-col-actions");
    expect(within(cell).getByRole("button", { name: "Search S01E01" })).toBeTruthy();
    expect(await within(cell).findByRole("button", { name: "Delete file S01E01" })).toBeTruthy();
    expect(cell.querySelectorAll("button")).toHaveLength(3);
    // The episode table's unconditional 560px min-width hangs off this class.
    expect(cell.closest("table")!.parentElement!.className).toBe("table-scroll table-scroll--season");
  });

  it("names every episode a season-pack download covers in the dialog", async () => {
    // A pack's episode_label from the API is only "Season 1", so the dialog
    // must name the covered episodes from episode_ids itself.
    renderAt(<TitlePage role="admin" />, {
      "GET /api/v1/titles/7": () => json(packSeries),
      "GET /api/v1/titles/7/downloads": () =>
        packDownload([101, 102, 103, 104, 105, 106, 107, 108, 109, 110]),
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await userEvent.click(await within(season1).findByRole("button", { name: "Remove S01E01" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Removes 10 episodes");
    expect(dialog.textContent).toContain("S01E01-S01E10");
  });

  it("lists episodes individually when a pack covers non-contiguous episodes", async () => {
    renderAt(<TitlePage role="admin" />, {
      "GET /api/v1/titles/7": () => json(packSeries),
      "GET /api/v1/titles/7/downloads": () => packDownload([101, 103, 105]),
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await userEvent.click(await within(season1).findByRole("button", { name: "Remove S01E01" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Removes 3 episodes");
    expect(dialog.textContent).toContain("S01E01, S01E03, S01E05");
  });

  it("does not show Remove for an episode with no download_id", async () => {
    renderAt(<TitlePage role="admin" />);

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await within(season1).findByText(/Episode 1x2/);
    expect(within(season1).queryByRole("button", { name: "Remove S01E02" })).toBeNull();
  });

  it("does not show Remove for managers", async () => {
    renderAt(<TitlePage role="manager" />);

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await within(season1).findByText(/Episode 1x1/);
    expect(within(season1).queryByRole("button", { name: "Remove S01E01" })).toBeNull();
  });

  it("does not show Remove for viewers", async () => {
    renderAt(<TitlePage role="viewer" />);

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await within(season1).findByText(/Episode 1x1/);
    expect(within(season1).queryByRole("button", { name: "Remove S01E01" })).toBeNull();
  });

  it("admin deletes an episode file", async () => {
    const api = renderAt(<TitlePage role="admin" />, {
      "DELETE /api/v1/titles/7/files/55": () =>
        json({ deleted: "/tv/Severance/Season 1/S01E01.mkv", title_status: "downloading" }),
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await userEvent.click(await within(season1).findByRole("button", { name: "Delete file S01E01" }));

    const dialog = await screen.findByRole("dialog", { name: "Delete file" });
    expect(dialog.textContent).toContain("/tv/Severance/Season 1/S01E01.mkv");
    expect(dialog.textContent).toContain("2.0 GB");

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    const deleteCalls = api.api.calls.filter(
      (c) => c.method === "DELETE" && c.path === "/api/v1/titles/7/files/55",
    );
    expect(deleteCalls).toHaveLength(1);
    await waitFor(() => {
      const titleCalls = api.api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/titles/7");
      expect(titleCalls).toHaveLength(2);
    });
  });

  it("no Delete for non-admins", async () => {
    // Viewer: no Delete, and the SeasonPanel files query must stay disabled.
    // Seed the shared files cache up front: a guard-less Delete button would
    // then have data to render from, and the SeasonPanel query mounting
    // later on stale cache data would add a second fetch of the endpoint.
    const viewer = renderAt(<TitlePage role="viewer" />);
    viewer.client.setQueryData(["title-files", "7"], {
      items: [{ id: 55, path: "/tv/Severance/Season 1/S01E01.mkv", size: 2 * 1024 ** 3 }],
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));
    await within(season1).findByText(/Episode 1x1/);
    await waitFor(() => {
      expect(within(season1).queryByRole("button", { name: /Delete file/ })).toBeNull();
    });

    // TitlePage itself fetches the files list once for its summaries; the
    // SeasonPanel copy (enabled: isAdmin) must not add a second fetch.
    expect(
      viewer.api.calls.filter((c) => c.path === "/api/v1/titles/7/files"),
    ).toHaveLength(1);
    viewer.unmount();
    // the viewer's expansion persists in localStorage; reset it so the
    // manager page starts collapsed like the viewer did.
    localStorage.clear();

    // Manager: the actions cell renders (Search), so only the Delete
    // button's own isAdmin guard keeps Delete away. Seed the cache again —
    // with file data present, a guard-less button would render.
    const manager = renderAt(<TitlePage role="manager" />);
    manager.client.setQueryData(["title-files", "7"], {
      items: [{ id: 55, path: "/tv/Severance/Season 1/S01E01.mkv", size: 2 * 1024 ** 3 }],
    });

    const managerSeason1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(managerSeason1).getByRole("button", { name: /Toggle Season 1/ }));
    await within(managerSeason1).findByText(/Episode 1x1/);
    await waitFor(() => {
      expect(within(managerSeason1).queryByRole("button", { name: /Delete file/ })).toBeNull();
    });
    expect(
      manager.api.calls.filter((c) => c.path === "/api/v1/titles/7/files"),
    ).toHaveLength(1);
  });

  it("no Delete when the episode file is not in the files list", async () => {
    renderAt(<TitlePage role="admin" />, {
      "GET /api/v1/titles/7/files": () => json({ items: [] }),
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    // Wait for the downloads lookup to settle first: Remove proves the row's
    // async data has arrived, so a missing Delete is not just a slow query.
    await within(season1).findByRole("button", { name: "Remove S01E01" });
    expect(within(season1).queryByRole("button", { name: /Delete file S01E01/ })).toBeNull();
  });

  it("refetches the title after a successful removal", async () => {
    const api = renderAt(<TitlePage role="admin" />, {
      "DELETE /api/v1/downloads/1": () => noContent(),
    });

    const season1 = await screen.findByRole("region", { name: "Season 1" });
    await userEvent.click(within(season1).getByRole("button", { name: /Toggle Season 1/ }));

    await userEvent.click(await within(season1).findByRole("button", { name: "Remove S01E01" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    const titleCalls = api.api.calls.filter((c) => c.path === "/api/v1/titles/7");
    expect(titleCalls.length).toBeGreaterThan(1);
  });
});
