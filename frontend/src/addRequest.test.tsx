import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route } from "react-router";

import AddMoviePage from "./add/AddMoviePage";
import { fakeApi, json } from "./test/fakeApi";
import App from "./App";
import { ThemeProvider } from "./theme";

/* ── Data ──────────────────────────────────────────────── */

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

function renderPage(initialEntry = "/movies/add", role = "requester") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/movies/add" element={<AddMoviePage role={role} />} />
          <Route path="/series/add" element={<AddMoviePage role={role} titleType="series" />} />
          <Route path="/titles/:id" element={<p>Title page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/* ── 1. Requester heading ───────────────────────────────── */

describe("AddMoviePage — requester mode", () => {
  it('shows "Request a movie" heading for movies', async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    expect(screen.getByRole("heading", { name: "Request a movie" })).toBeTruthy();
    expect(screen.queryByLabelText("Search series")).toBeNull();
  });

  it('does NOT request quality-profiles or root-folders for requester', async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("listitem", { name: "Dune" });

    const qualityProfileCalls = api.calls.filter((c) => c.path === "/api/v1/quality-profiles");
    const rootFolderCalls = api.calls.filter((c) => c.path === "/api/v1/root-folders");
    expect(qualityProfileCalls.length).toBe(0);
    expect(rootFolderCalls.length).toBe(0);
  });

  it('shows "Request a series" heading for series', async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("/series/add", "requester");

    expect(screen.getByRole("heading", { name: "Request a series" })).toBeTruthy();
  });
});

/* ── 2. Request button for every result ─────────────────── */

describe("AddMoviePage — requester buttons", () => {
  it("shows Request button for every result, including in-library", async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));

    const duneItem = await screen.findByRole("listitem", { name: "Dune" });
    expect(within(duneItem).getByRole("button", { name: "Request" })).toBeTruthy();

    const bladeItem = await screen.findByRole("listitem", { name: "Blade Runner 2049" });
    expect(within(bladeItem).getByRole("button", { name: "Request" })).toBeTruthy();

    const seenItem = await screen.findByRole("listitem", { name: "Already Seen" });
    expect(within(seenItem).getByText("In library")).toBeTruthy();
    expect(within(seenItem).getByRole("button", { name: "Request" })).toBeTruthy();
  });
});

/* ── 3. Request POST and success ────────────────────────── */

describe("AddMoviePage — request POST", () => {
  it("POSTs /api/v1/requests with {tmdb_id: 1, type: \"movie\"} and shows success message", async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/requests": (_req) => {
        postBody = (_req as { body: unknown }).body;
        return json({
          request: { status: "requested", name: "Dune" },
          already_available: false,
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Request" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(postBody).toEqual({ tmdb_id: 1, type: "movie" });
    expect(await screen.findByText("Requested. You'll get it when it's ready.")).toBeTruthy();
  });

  it("shows \"Already available to watch.\" when already_available is true", async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/requests": (_req) => {
        return json({
          request: { status: "available", name: "Dune" },
          already_available: true,
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Request" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(await screen.findByText("Already available to watch.")).toBeTruthy();
  });

  it("shows \"Already available to watch.\" when status is available", async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/requests": (_req) => {
        return json({
          request: { status: "available", name: "Dune" },
          already_available: false,
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Request" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(await screen.findByText("Already available to watch.")).toBeTruthy();
  });
});

describe("AddMoviePage — per-result pending", () => {
  it("only the clicked result shows Requesting… while the POST is held", async () => {
    let release: (r: Response) => void = () => {};
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/requests": () => new Promise<Response>((res) => { release = res; }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });
    const bladeItem = screen.getByRole("listitem", { name: "Blade Runner 2049" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Request" }));

    const pending = await within(duneItem).findByRole("button", { name: "Requesting…" });
    expect((pending as HTMLButtonElement).disabled).toBe(true);
    const other = within(bladeItem).getByRole("button", { name: "Request" }) as HTMLButtonElement;
    expect(other.disabled).toBe(false);

    release(json({ request: { status: "requested", name: "Dune" }, already_available: false }, 201));
    expect(await within(duneItem).findByText("Requested. You'll get it when it's ready.")).toBeTruthy();
    expect(within(bladeItem).getByRole("button", { name: "Request" })).toBeTruthy();
  });
});

/* ── 4. 409 error ───────────────────────────────────────── */

describe("AddMoviePage — 409 error", () => {
  it("shows \"Requests aren't set up yet. Ask an admin.\" under that result", async () => {
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/requests": () => json({ detail: "Requests aren't set up yet. Ask an admin." }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search movies"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Request" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(await screen.findByText("Requests aren't set up yet. Ask an admin.")).toBeTruthy();
  });
});

/* ── 5. Series mode ─────────────────────────────────────── */

describe("AddMoviePage — requester series mode", () => {
  it('shows "Request a series" heading and POSTs type "series"', async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/search/metadata": () => json(RESULTS),
      "POST /api/v1/requests": (_req) => {
        postBody = (_req as { body: unknown }).body;
        return json({
          request: { status: "requested", name: "Dune" },
          already_available: false,
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("/series/add", "requester");

    expect(screen.getByRole("heading", { name: "Request a series" })).toBeTruthy();

    await userEvent.type(screen.getByLabelText("Search series"), "dune");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const duneItem = await screen.findByRole("listitem", { name: "Dune" });

    await userEvent.click(within(duneItem).getByRole("button", { name: "Request" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(postBody).toEqual({ tmdb_id: 1, type: "series" });
  });
});

/* ── 6. LibraryPage as requester ────────────────────────── */

describe("LibraryPage — requester", () => {
  it('shows "Request movie" and "Request series" and no "Add movie"', async () => {
    const alice = { id: 1, name: "alice", role: "requester", auth_source: "local" };
    const api = fakeApi({
      "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(alice),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
    );
    window.history.replaceState(null, "", "/library");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await screen.findByRole("link", { name: "Request movie" });

    expect(screen.getByRole("link", { name: "Request movie" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Request series" })).toBeTruthy();
    expect(() => screen.getByRole("link", { name: "Add movie" })).toThrow();
  });
});
