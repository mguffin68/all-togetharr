import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route } from "react-router";

import AddMoviePage from "./add/AddMoviePage";
import { fakeApi, json } from "./test/fakeApi";

/* ── Data ──────────────────────────────────────────────── */

const PROFILES = [
  { id: 1, name: "Same as title", is_default: true },
  { id: 2, name: "UHQ", is_default: false },
];
const FOLDERS = [
  { id: 10, path: "/movies", accessible: true },
  { id: 11, path: "/movies/4k", accessible: false },
];
const RESULTS: Array<{
  tmdb_id: number; name: string; year?: number | null;
  overview: string | null; poster_path: string | null; in_library: boolean;
}> = [
  { tmdb_id: 1, name: "Dune", year: 2021, overview: "Noble family", poster_path: "/dune.jpg", in_library: false },
  { tmdb_id: 2, name: "Blade Runner 2049", year: 2017, overview: "Officer K", poster_path: "/br.jpg", in_library: false },
  { tmdb_id: 3, name: "Already Seen", year: 2020, overview: "Already here", poster_path: "/seen.jpg", in_library: true },
];

/* ── Shared setup ──────────────────────────────────────── */

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderPage(role: string = "admin") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/movies/add"]}>
        <Routes>
          <Route path="/movies/add" element={<AddMoviePage role={role} />} />
          <Route path="/titles/:id" element={<p>Title page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/* ── 1. Search query params ─────────────────────────────── */

describe("AddMoviePage — search", () => {
  it('types "dune" and GETs /api/v1/search/metadata?query=dune&type=movie', async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("listitem", { name: "Dune" });

    const req = api.calls.find((c) => c.path === "/api/v1/search/metadata");
    expect(req?.search.get("query")).toBe("dune");
    expect(req?.search.get("type")).toBe("movie");
  });
});

/* ── 2. in_library movie ────────────────────────────────── */

describe("AddMoviePage — in_library", () => {
  it("shows 'In library' label, no Add button", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    // Search "already" to surface the movie with in_library: true
    await userEvent.type(screen.getByLabelText("Search movies"), "already");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const item = await screen.findByRole("listitem", { name: "Already Seen" });

    expect(within(item).getByText("In library")).toBeTruthy();
    expect(() => within(item).getByRole("button", { name: "Add" })).toThrow();
  });
});

/* ── 3. Add with defaults ───────────────────────────────── */

describe("AddMoviePage — add defaults", () => {
  it("posts correct default body", async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/titles": (_req) => {
        postBody = (_req as { body: unknown }).body;
        return json({ id: 99 }, 201);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Add" }));
    await userEvent.click(within(duneItem).getByRole("button", { name: "Add movie" }));
    await new Promise((r) => setTimeout(r, 100));

    expect(postBody).toEqual({
      tmdb_id: 1,
      type: "movie",
      quality_profile_id: 1,
      root_folder_id: 10,
      minimum_availability: "released",
    });
  });
});

/* ── 4. Changed selects ─────────────────────────────────── */

describe("AddMoviePage — changed selects", () => {
  it("changing profile + folder changes posted ids", async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/titles": (_req) => {
        postBody = (_req as { body: unknown }).body;
        return json({ id: 99 }, 201);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const bladeItem = await screen.findByRole("listitem", { name: "Blade Runner 2049" });

     await userEvent.click(within(bladeItem).getByRole("button", { name: "Add" }));

    await userEvent.selectOptions(within(bladeItem).getByLabelText("Quality profile"), "2");
    await userEvent.selectOptions(within(bladeItem).getByLabelText("Root folder"), "11");

    await userEvent.click(within(bladeItem).getByRole("button", { name: "Add movie" }));
    await new Promise((r) => setTimeout(r, 80));

    expect(postBody).toEqual({
      tmdb_id: 2,
      type: "movie",
      quality_profile_id: 2,
      root_folder_id: 11,
      minimum_availability: "released",
    });
  });

  it("posts minimum_availability when changed", async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/titles": (_req) => {
        postBody = (_req as { body: unknown }).body;
        return json({ id: 99 }, 201);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Add" }));

    await userEvent.selectOptions(within(duneItem).getByLabelText("Minimum availability"), "in_cinemas");

    await userEvent.click(within(duneItem).getByRole("button", { name: "Add movie" }));
    await new Promise((r) => setTimeout(r, 80));

    expect(postBody).toEqual({
      tmdb_id: 1,
      type: "movie",
      quality_profile_id: 1,
      root_folder_id: 10,
      minimum_availability: "in_cinemas",
    });
  });
});

/* ── 5. 201 navigation ──────────────────────────────────── */

describe("AddMoviePage — 201 nav", () => {
  it("201 navigates to title page", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/titles": () => json({ id: 99 }, 201),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });
    await userEvent.click(within(duneItem).getByRole("button", { name: "Add" }));
    await userEvent.click(within(duneItem).getByRole("button", { name: "Add movie" }));
    await new Promise((r) => setTimeout(r, 200));
    await screen.findByText("Title page");
  });
});

/* ── 6. 409 response ────────────────────────────────────── */

describe("AddMoviePage — 409", () => {
  it("409 shows error inline in the row", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/titles": () => json({ detail: "Movie already in library" }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
     const duneItem = await screen.findByRole("listitem", { name: "Dune" });
    await userEvent.click(within(duneItem).getByRole("button", { name: "Add" }));
    await userEvent.click(within(duneItem).getByRole("button", { name: "Add movie" }));
    await screen.findByText("Movie already in library");
  });
});

/* ── 7. Empty root folders ──────────────────────────────── */

describe("AddMoviePage — empty root folders", () => {
  it("shows message with link", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    const link = await screen.findByRole("link", { name: "Go to Settings" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.getByText("Add a root folder in Settings first.")).toBeTruthy();
  });
});

/* ── 8. Empty quality profiles ──────────────────────────── */

describe("AddMoviePage — empty quality profiles", () => {
  it("shows message", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    expect(await screen.findByText(/Add a (root folder|quality profile)/)).toBeTruthy();
  });
});

/* ── 9. Empty search results ────────────────────────────── */

describe("AddMoviePage — no search results", () => {
  it("shows 'No movies found.'", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "nonexistent");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("No movies found.")).toBeTruthy();
  });
});

/* ── 9b. TMDB key missing ───────────────────────────────── */

describe("AddMoviePage — TMDB key missing", () => {
  const notConfigured = () =>
    json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503);

  it("admin sees the This text and link, no Retry", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": notConfigured,
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByText(/This needs a TMDB API key\. It's free\./);
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("requester sees the This isn't set up yet text, no link, no Retry", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": notConfigured,
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("requester");

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByText(
      "This isn't set up yet. Ask your admin to add a TMDB API key.",
    );
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("a 500 still shows Retry", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json({ detail: "Server error" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByText(/Server error/);
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });
});

/* ── 10. Role gate ──────────────────────────────────────── */

describe("AddMoviePage — role gate", () => {
  it("viewer sees permission message", async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={["/movies/add"]}>
          <Routes>
            <Route path="/movies/add" element={<AddMoviePage role="viewer" />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Adding movies needs a manager or admin.")).toBeTruthy();
  });
});
