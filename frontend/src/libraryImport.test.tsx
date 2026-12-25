import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LibraryImportPage from "./library/LibraryImportPage";
import LibraryPage from "./library/LibraryPage";
import { fakeApi, json, type Handler } from "./test/fakeApi";

function scanItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    folder: `/movies/Movie ${id} (2024)`,
    name: `Movie ${id}`,
    parsed_title: `Movie ${id}`,
    parsed_year: 2024,
    tmdb_id: null,
    imdb_id: null,
    video_path: `/movies/Movie ${id} (2024)/movie${id}.mkv`,
    size: 2_147_483_648,
    quality: "WEBDL-1080p",
    status: "new",
    ...extra,
  };
}

function confidentMatch(req: { body: unknown }) {
  const body = req.body as { items: { folder: string }[] };
  return json({
    items: body.items.map((i) => ({
      folder: i.folder,
      candidates: [
        { tmdb_id: 1, name: "Matched", year: 2024, poster_path: "/p.jpg" },
      ],
      confident: true,
      error: null,
    })),
  });
}

function makeApi(opts: Record<string, Handler> = {}) {
  return fakeApi({
    "GET /api/v1/root-folders": () =>
      json({ items: [{ id: 7, path: "/movies", accessible: true }] }),
    "GET /api/v1/quality-profiles": () =>
      json({
        items: [
          { id: 1, name: "Same as title", is_default: true },
          { id: 2, name: "UHQ", is_default: false },
        ],
      }),
    "GET /api/v1/titles": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    ...opts,
  });
}

function renderImport(role: string | null = "admin") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/movies/import"]}>
        <Routes>
          <Route path="/movies/import" element={<LibraryImportPage role={role} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function renderLibrary(role: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/library"]}>
        <Routes>
          <Route path="/library" element={<LibraryPage role={role} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function scanAndWait(folder = "7") {
  await screen.findByRole("option", { name: "/movies" });
  await userEvent.selectOptions(screen.getByLabelText("Root folder"), folder);
  await userEvent.click(screen.getByRole("button", { name: "Scan" }));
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

describe("LibraryImportPage — role gate", () => {
  it("non-admin sees the admin-only message", async () => {
    renderImport("viewer");
    expect(await screen.findByText("Only admins can import a library.")).toBeTruthy();
  });

  it("manager sees the admin-only message", async () => {
    renderImport("manager");
    expect(await screen.findByText("Only admins can import a library.")).toBeTruthy();
  });
});

describe("LibraryPage — Import existing link", () => {
  it("admin sees Import movies next to Add movie", async () => {
    makeApi();
    renderLibrary("admin");
    expect(await screen.findByRole("link", { name: "Import movies" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Add movie" })).toBeTruthy();
  });

  it("viewer sees neither link", async () => {
    makeApi();
    renderLibrary("viewer");
    await screen.findByText(/Your library is empty/);
    expect(screen.queryByRole("link", { name: "Import movies" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Add movie" })).toBeNull();
  });

  it("manager sees Add movie but not Import movies", async () => {
    makeApi();
    renderLibrary("manager");
    expect(await screen.findByRole("link", { name: "Add movie" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Import movies" })).toBeNull();
  });

  it("admin sees Import series next to Import movies", async () => {
    makeApi();
    renderLibrary("admin");
    expect(await screen.findByRole("link", { name: "Import movies" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Import series" })).toBeTruthy();
  });

  it("manager does not see Import series", async () => {
    makeApi();
    renderLibrary("manager");
    await screen.findByText(/Add a movie/);
    expect(screen.queryByRole("link", { name: "Import series" })).toBeNull();
  });
});

describe("LibraryImportPage — scan", () => {
  it("shows counts incl. loose files and only new items get rows", async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({
          items: [
            scanItem(1),
            scanItem(2),
            scanItem(3),
            scanItem(4, { status: "in_library" }),
            scanItem(5, { status: "in_library" }),
          ],
          loose_files: 4,
        }),
      "POST /api/v1/library-import/match": confidentMatch,
    });
    renderImport();

    await scanAndWait();

    expect(
      await screen.findByText("5 folders found, 2 already in the library, 4 loose files skipped"),
    ).toBeTruthy();
    expect(await screen.findByText("Movie 1")).toBeTruthy();
    expect(screen.getByText("Movie 2")).toBeTruthy();
    expect(screen.getByText("Movie 3")).toBeTruthy();
    expect(screen.queryByText("Movie 4")).toBeNull();
    expect(screen.queryByText("Movie 5")).toBeNull();
  });

  it("scan 400 shows the alert", async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ detail: "Root folder path does not exist" }, 400),
    });
    renderImport();

    await scanAndWait();

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(await screen.findByText("Root folder path does not exist")).toBeTruthy();
  });
});

describe("LibraryImportPage — match", () => {
  it("matches in chunks of 25 and sends folder/title/year/tmdb_id", async () => {
    const newItems = Array.from({ length: 30 }, (_, i) => scanItem(i + 1));
    const api = makeApi({
      "GET /api/v1/library-import/scan": () => json({ items: newItems, loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => {
      const posts = api.calls.filter(
        (c) => c.method === "POST" && c.path === "/api/v1/library-import/match",
      );
      expect(posts.length).toBe(2);
    });

    const posts = api.calls.filter(
      (c) => c.method === "POST" && c.path === "/api/v1/library-import/match",
    );
    expect((posts[0].body as { items: unknown[] }).items.length).toBe(25);
    expect((posts[1].body as { items: unknown[] }).items.length).toBe(5);
    expect(
      (posts[0].body as { items: { folder: string; title: string; year: number; tmdb_id: number | null }[] }).items[0],
    ).toEqual({
      folder: "/movies/Movie 1 (2024)",
      title: "Movie 1",
      year: 2024,
      tmdb_id: null,
    });
  });

  it("confident rows are checked, others unchecked, empty candidates show No match", async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1), scanItem(2), scanItem(3)], loose_files: 0 }),
      "POST /api/v1/library-import/match": (req) => {
        const body = req.body as { items: { folder: string }[] };
        return json({
          items: body.items.map((i) => {
            if (i.folder.includes("Movie 1")) {
              return {
                folder: i.folder,
                candidates: [{ tmdb_id: 1, name: "Confident", year: 2024, poster_path: null }],
                confident: true,
                error: null,
              };
            }
            if (i.folder.includes("Movie 2")) {
              return {
                folder: i.folder,
                candidates: [{ tmdb_id: 2, name: "Unsure", year: 2024, poster_path: null }],
                confident: false,
                error: null,
              };
            }
            return { folder: i.folder, candidates: [], confident: false, error: null };
          }),
        });
      },
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByText(/Confident/)).toBeTruthy());
    expect(screen.getByLabelText("Select Movie 1") as HTMLInputElement).toHaveProperty("checked", true);
    expect(screen.getByLabelText("Select Movie 2") as HTMLInputElement).toHaveProperty("checked", false);
    expect(screen.getByText("No match")).toBeTruthy();
  });
});

describe("LibraryImportPage — match failure", () => {
  it("rows from earlier chunks are not overwritten by later chunks", async () => {
    const newItems = Array.from({ length: 30 }, (_, i) => scanItem(i + 1));
    makeApi({
      "GET /api/v1/library-import/scan": () => json({ items: newItems, loose_files: 0 }),
      "POST /api/v1/library-import/match": (req) => {
        const body = req.body as { items: { folder: string }[] };
        return json({
          items: body.items.map((i) => ({
            folder: i.folder,
            candidates: [
              { tmdb_id: 1, name: `Matched ${i.folder}`, year: 2024, poster_path: null },
            ],
            confident: true,
            error: null,
          })),
        });
      },
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByRole("button", { name: "Import 30 movies" })).toBeTruthy());

    expect(screen.getByText(/Matched \/movies\/Movie 1 \(/)).toBeTruthy();
    expect(screen.getByLabelText("Select Movie 1") as HTMLInputElement).toHaveProperty("checked", true);
    expect(screen.queryByText("No match")).toBeNull();
  });

  it("match 400 shows the alert with the API message", async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1), scanItem(2)], loose_files: 0 }),
      "POST /api/v1/library-import/match": () =>
        json({ detail: "TMDB API key is not configured" }, 400),
    });
    renderImport();

    await scanAndWait();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Matching failed: TMDB API key is not configured");
  });
});

describe("LibraryImportPage — change", () => {
  it("choosing another candidate updates the row and checks it", async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": () =>
        json({
          items: [
            {
              folder: "/movies/Movie 1 (2024)",
              candidates: [
                { tmdb_id: 1, name: "Top", year: 2024, poster_path: null },
                { tmdb_id: 2, name: "Alt", year: 2023, poster_path: null },
              ],
              confident: true,
              error: null,
            },
          ],
        }),
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByText(/Top/)).toBeTruthy());
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    await userEvent.click(screen.getByRole("button", { name: "Alt (2023)" }));

    expect(screen.getByText("Alt (2023)")).toBeTruthy();
    expect(screen.getByLabelText("Select Movie 1") as HTMLInputElement).toHaveProperty("checked", true);
  });

  it("searching calls /search/metadata and choosing a result sets it", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": () =>
        json({
          items: [
            { folder: "/movies/Movie 1 (2024)", candidates: [], confident: false, error: null },
          ],
        }),
      "GET /api/v1/search/metadata": () =>
        json([{ tmdb_id: 99, name: "Custom Movie", year: 2023, poster_path: "/custom.jpg" }]),
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByText("No match")).toBeTruthy());
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    await userEvent.type(screen.getByLabelText("Search movies"), "Custom Movie");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/search/metadata" &&
            c.search.get("query") === "Custom Movie" &&
            c.search.get("type") === "movie",
        ),
      ).toBe(true);
    });

    await userEvent.click(await screen.findByRole("button", { name: /Custom Movie/ }));

    expect(screen.getByText("Custom Movie (2023)")).toBeTruthy();
    expect(screen.getByLabelText("Select Movie 1") as HTMLInputElement).toHaveProperty("checked", true);
  });
});

describe("LibraryImportPage — import", () => {
  it("sends only checked rows with monitored false by default and the selected quality profile", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1), scanItem(2)], loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": () =>
        json({
          items: [{ folder: "/movies/Movie 1 (2024)", ok: true, title_id: 1, error: null }],
          imported: 1,
          failed: 0,
        }),
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByRole("button", { name: "Import 2 movies" })).toBeTruthy());
    await userEvent.click(screen.getByLabelText("Select Movie 2"));
    await userEvent.selectOptions(screen.getByLabelText("Quality profile"), "2");
    await userEvent.click(screen.getByRole("button", { name: "Import 1 movies" }));

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/library-import")).toBe(true);
    });

    const post = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/library-import");
    expect(post?.body).toEqual({
      items: [{ folder: "/movies/Movie 1 (2024)", tmdb_id: 1 }],
      monitored: false,
      quality_profile_id: 2,
    });
  });

  it("monitored true when ticked", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": () =>
        json({
          items: [{ folder: "/movies/Movie 1 (2024)", ok: true, title_id: 1, error: null }],
          imported: 1,
          failed: 0,
        }),
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByRole("button", { name: "Import 1 movies" })).toBeTruthy());
    await userEvent.click(screen.getByLabelText("Monitor imported movies for upgrades"));
    await userEvent.click(screen.getByRole("button", { name: "Import 1 movies" }));

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/library-import")).toBe(true);
    });

    const post = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/library-import");
    expect(post?.body).toEqual({
      items: [{ folder: "/movies/Movie 1 (2024)", tmdb_id: 1 }],
      monitored: true,
      quality_profile_id: 1,
    });
  });

  it("120 checked rows -> 2 POSTs (100 + 20); imported rows removed", async () => {
    const newItems = Array.from({ length: 120 }, (_, i) => scanItem(i + 1));
    const api = makeApi({
      "GET /api/v1/library-import/scan": () => json({ items: newItems, loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": (req) => {
        const body = req.body as { items: { folder: string }[] };
        return json({
          items: body.items.map((i) => ({ folder: i.folder, ok: true, title_id: 1, error: null })),
          imported: body.items.length,
          failed: 0,
        });
      },
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByRole("button", { name: "Import 120 movies" })).toBeTruthy());
    await userEvent.click(screen.getByRole("button", { name: "Import 120 movies" }));

    await waitFor(() => {
      const posts = api.calls.filter(
        (c) => c.method === "POST" && c.path === "/api/v1/library-import",
      );
      expect(posts.length).toBe(2);
    });

    const posts = api.calls.filter(
      (c) => c.method === "POST" && c.path === "/api/v1/library-import",
    );
    expect((posts[0].body as { items: unknown[] }).items.length).toBe(100);
    expect((posts[1].body as { items: unknown[] }).items.length).toBe(20);

    expect(await screen.findByText(/Imported 120 movies\./)).toBeTruthy();
    expect(screen.queryByLabelText("Select Movie 1")).toBeNull();
    expect(screen.queryByLabelText("Select Movie 120")).toBeNull();
  });

  it("summary text and failed list shown; imported rows removed", async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [scanItem(1), scanItem(2), scanItem(3)], loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": (req) => {
        const body = req.body as { items: { folder: string }[] };
        return json({
          items: body.items.map((i) =>
            i.folder.includes("Movie 2")
              ? { folder: i.folder, ok: false, title_id: null, error: "Already in library" }
              : { folder: i.folder, ok: true, title_id: 1, error: null },
          ),
          imported: body.items.length - 1,
          failed: 1,
        });
      },
    });
    renderImport();

    await scanAndWait();

    await waitFor(() => expect(screen.getByRole("button", { name: "Import 3 movies" })).toBeTruthy());
    await userEvent.click(screen.getByRole("button", { name: "Import 3 movies" }));

    expect(await screen.findByText("Imported 2 movies.")).toBeTruthy();
    expect(screen.getByText(/Already in library/)).toBeTruthy();
    expect(screen.queryByLabelText("Select Movie 1")).toBeNull();
    expect(screen.queryByLabelText("Select Movie 3")).toBeNull();
    expect(screen.getByLabelText("Select Movie 2")).toBeTruthy();
  });
});

function seriesItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    folder: `/series/Show ${id} (2019)`,
    name: `Show ${id}`,
    parsed_title: `Show ${id}`,
    parsed_year: 2019,
    tmdb_id: null,
    tvdb_id: null,
    imdb_id: null,
    video_count: id === 1 ? 4 : 3,
    size: 10_737_418_240,
    video_path: null,
    quality: null,
    status: "new",
    ...extra,
  };
}

function renderSeriesImport(role: string | null = "admin") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/series/import"]}>
        <Routes>
          <Route path="/series/import" element={<LibraryImportPage role={role} titleType="series" />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function seriesScanAndWait(folder = "7") {
  await screen.findByRole("option", { name: "/movies" });
  await userEvent.selectOptions(screen.getByLabelText("Root folder"), folder);
  await userEvent.click(screen.getByRole("button", { name: "Scan" }));
}

describe("series import", () => {
  it("the scan request has type=series; rows show folder name and Files column with video_count", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({
          items: [seriesItem(1), seriesItem(2)],
          loose_files: 0,
        }),
      "POST /api/v1/library-import/match": (req) => {
        const body = req.body as { type: string; items: { folder: string }[] };
        expect(body.type).toBe("series");
        return json({
          items: body.items.map((i) => ({
            folder: i.folder,
            candidates: [
              { tmdb_id: 1, name: "Matched Show", year: 2019, poster_path: "/p.jpg" },
            ],
            confident: true,
            error: null,
          })),
        });
      },
    });
    renderSeriesImport();

    await seriesScanAndWait();

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/library-import/scan" &&
            c.search.get("type") === "series",
        ),
      ).toBe(true);
    });

    expect(await screen.findByText("Show 1")).toBeTruthy();
    expect(screen.getByText("Show 2")).toBeTruthy();
    expect(screen.getByText("4")).toBeTruthy();
    expect(screen.getByText("3")).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Files" })).toBeTruthy();
  });

  it("the match request body has type: series", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [seriesItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": (req) => {
        const body = req.body as { type: string };
        expect(body.type).toBe("series");
        return json({
          items: [
            {
              folder: "/series/Show 1 (2019)",
              candidates: [
                { tmdb_id: 1, name: "Matched Show", year: 2019, poster_path: null },
              ],
              confident: true,
              error: null,
            },
          ],
        });
      },
    });
    renderSeriesImport();

    await seriesScanAndWait();

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "POST" &&
            c.path === "/api/v1/library-import/match",
        ),
      ).toBe(true);
    });
  });

  it("the Monitor select defaults to None; importing posts type:series, monitor:none and no monitored key", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [seriesItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": () =>
        json({
          items: [
            {
              folder: "/series/Show 1 (2019)",
              ok: true,
              title_id: 1,
              error: null,
              matched: 3,
              unmatched: [],
              duplicates: [],
            },
          ],
          imported: 1,
          failed: 0,
        }),
    });
    renderSeriesImport();

    await seriesScanAndWait();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Import 1 series" })).toBeTruthy(),
    );

    const monitorSelect = screen.getByLabelText("Monitor") as HTMLSelectElement;
    expect(monitorSelect.value).toBe("none");

    await userEvent.click(screen.getByRole("button", { name: "Import 1 series" }));

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/library-import"),
      ).toBe(true);
    });

    const post = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/library-import");
    expect(post?.body).toEqual({
      type: "series",
      items: [{ folder: "/series/Show 1 (2019)", tmdb_id: 1 }],
      monitor: "none",
      quality_profile_id: 1,
    });
    expect((post?.body as Record<string, unknown>).monitored).toBeUndefined();
  });

  it("choosing All episodes posts monitor:all", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [seriesItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": () =>
        json({
          items: [
            {
              folder: "/series/Show 1 (2019)",
              ok: true,
              title_id: 1,
              error: null,
              matched: 3,
              unmatched: [],
              duplicates: [],
            },
          ],
          imported: 1,
          failed: 0,
        }),
    });
    renderSeriesImport();

    await seriesScanAndWait();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Import 1 series" })).toBeTruthy(),
    );

    await userEvent.selectOptions(screen.getByLabelText("Monitor"), "all");
    await userEvent.click(screen.getByRole("button", { name: "Import 1 series" }));

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/library-import"),
      ).toBe(true);
    });

    const post = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/library-import");
    expect((post?.body as { monitor: string }).monitor).toBe("all");
  });

  it('button reads "Import 1 series"; after success shows result line with matched/unmatched', async () => {
    makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [seriesItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      "POST /api/v1/library-import": () =>
        json({
          items: [
            {
              folder: "/series/Show (2019)",
              ok: true,
              title_id: 1,
              error: null,
              matched: 3,
              unmatched: ["Extras/bts.mkv"],
              duplicates: [],
            },
          ],
          imported: 1,
          failed: 0,
        }),
    });
    renderSeriesImport();

    await seriesScanAndWait();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Import 1 series" })).toBeTruthy(),
    );

    await userEvent.click(screen.getByRole("button", { name: "Import 1 series" }));

    expect(await screen.findByText(/Imported 1 series\./)).toBeTruthy();
    expect(await screen.findByText(/Show \(2019\).*3 files linked/)).toBeTruthy();
    expect(await screen.findByText("Show files")).toBeTruthy();
    expect(await screen.findByText("Not matched: Extras/bts.mkv")).toBeTruthy();
  });

  it("the manual picker searches with type=series", async () => {
    const api = makeApi({
      "GET /api/v1/library-import/scan": () =>
        json({ items: [seriesItem(1)], loose_files: 0 }),
      "POST /api/v1/library-import/match": () =>
        json({
          items: [
            {
              folder: "/series/Show 1 (2019)",
              candidates: [],
              confident: false,
              error: null,
            },
          ],
        }),
      "GET /api/v1/search/metadata": () =>
        json([
          { tmdb_id: 99, name: "Custom Show", year: 2023, poster_path: "/custom.jpg" },
        ]),
    });
    renderSeriesImport();

    await seriesScanAndWait();

    await waitFor(() => expect(screen.getByText("No match")).toBeTruthy());
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    await userEvent.type(screen.getByLabelText("Search series"), "Custom Show");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/search/metadata" &&
            c.search.get("query") === "Custom Show" &&
            c.search.get("type") === "series",
        ),
      ).toBe(true);
    });
  });
});
