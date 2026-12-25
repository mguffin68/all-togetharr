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
  { id: 10, path: "/shows", accessible: true },
  { id: 11, path: "/shows/4k", accessible: false },
];
const RESULTS: Array<{
  tmdb_id: number; name: string; year?: number | null;
  overview: string | null; poster_path: string | null; in_library: boolean;
}> = [
  { tmdb_id: 1, name: "Severance", year: 2022, overview: "Office workers", poster_path: "/sev.jpg", in_library: false },
  { tmdb_id: 2, name: "The Bear", year: 2022, overview: "A chef", poster_path: "/bear.jpg", in_library: false },
];

/* ── Shared setup ──────────────────────────────────────── */

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderPage(role: string | null = "admin") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/series/add"]}>
        <Routes>
          <Route path="/series/add" element={<AddMoviePage role={role} titleType="series" />} />
          <Route path="/titles/:id" element={<p>Title page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/* ── 1. Search query params ─────────────────────────────── */

describe("AddMoviePage (series) — search", () => {
  it('types "severance" and GETs /api/v1/search/metadata?query=severance&type=series', async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search series"), "severance");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("listitem", { name: "Severance" });

    const req = api.calls.find((c) => c.path === "/api/v1/search/metadata");
    expect(req?.search.get("query")).toBe("severance");
    expect(req?.search.get("type")).toBe("series");
  });
});

/* ── 2. Picker fields ───────────────────────────────────── */

describe("AddMoviePage (series) — picker", () => {
  it("shows Monitor and Series type, and no Minimum availability", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
      "GET /api/v1/search/metadata": () => json(RESULTS),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage();

    await userEvent.type(screen.getByLabelText("Search series"), "severance");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const item = await screen.findByRole("listitem", { name: "Severance" });

    await userEvent.click(within(item).getByRole("button", { name: "Add" }));

    expect(within(item).getByLabelText("Monitor")).toBeTruthy();
    expect(within(item).getByLabelText("Series type")).toBeTruthy();
    expect(within(item).queryByLabelText("Minimum availability")).toBeNull();
  });
});

/* ── 3. Add posts expected body ─────────────────────────── */

describe("AddMoviePage (series) — add", () => {
  it("posts type=series with chosen monitor and series_type", async () => {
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

    await userEvent.type(screen.getByLabelText("Search series"), "severance");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const item = await screen.findByRole("listitem", { name: "Severance" });

    await userEvent.click(within(item).getByRole("button", { name: "Add" }));
    await userEvent.selectOptions(within(item).getByLabelText("Monitor"), "pilot");
    await userEvent.selectOptions(within(item).getByLabelText("Series type"), "daily");
    await userEvent.click(within(item).getByRole("button", { name: "Add series" }));
    await new Promise((r) => setTimeout(r, 100));

    expect(postBody).toEqual({
      tmdb_id: 1,
      type: "series",
      quality_profile_id: 1,
      root_folder_id: 10,
      monitor: "pilot",
      series_type: "daily",
    });
  });
});

/* ── 4. Role gate ───────────────────────────────────────── */

describe("AddMoviePage (series) — role gate", () => {
  it("shows the role-gate text for requesters", async () => {
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: PROFILES }),
      "GET /api/v1/root-folders": () => json({ items: FOLDERS }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("viewer");

    expect(await screen.findByText("Adding series needs a manager or admin.")).toBeTruthy();
  });
});
