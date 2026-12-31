import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type FakeRequest, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

type Item = { id: number; name: string; type: "movie" | "series" };

function detail(item: Item) {
  return {
    ...item,
    tmdb_id: 1000 + item.id,
    tvdb_id: null,
    imdb_id: null,
    year: 2021,
    overview: null,
    poster_path: null,
    poster_url: null,
    backdrop_url: null,
    status: "available",
    monitored: true,
    tags: [],
    added_at: "2026-01-01T00:00:00Z",
    seasons: [],
    in_cinemas_at: null,
    digital_release_at: null,
    physical_release_at: null,
    minimum_availability: "released",
    available: true,
    available_on: null,
    jellyfin_url: null,
    jellyfin_item_id: null,
    watched_by: [],
    series_type: null,
    origin_country: null,
  };
}

/** A signed-in admin and a library that really loses the title on DELETE. */
function library(start: Item[], warning: string | null = null) {
  let items = start;
  let listGate: Promise<void> | null = null;
  let listsFail = false;
  const routes: Parameters<typeof fakeApi>[0] = {
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
    "GET /api/v1/titles": async (req: FakeRequest) => {
      if (listGate) await listGate;
      if (listsFail) return json({ detail: "Internal server error" }, 500);
      const type = req.search.get("type");
      const page = Number(req.search.get("page"));
      const size = Number(req.search.get("page_size"));
      const found = items.filter((i) => !type || i.type === type);
      return json({
        items: found.slice((page - 1) * size, page * size).map(detail),
        total: found.length,
        page,
        page_size: size,
      });
    },
  };
  for (const item of start) {
    const path = `/api/v1/titles/${item.id}`;
    routes[`GET ${path}`] = () =>
      items.includes(item) ? json(detail(item)) : json({ detail: "Not found" }, 404);
    routes[`GET ${path}/delete-preview`] = () =>
      json({ name: item.name, type: item.type, file_count: 0, size_bytes: 0, folder: null, active_downloads: 0 });
    routes[`DELETE ${path}`] = () => {
      items = items.filter((i) => i !== item);
      return json({ deleted: [], leftovers: [], warning });
    };
  }
  const api = fakeApi(routes);
  return {
    holdLists: () => {
      let release = () => {};
      listGate = new Promise((resolve) => (release = resolve));
      return () => {
        listGate = null;
        release();
      };
    },
    /** Answer every later list request with 500, so a reload after a delete fails. */
    failLists: (fail = true) => {
      listsFail = fail;
    },
    /** Every request after the DELETE, as "METHOD /path". */
    afterDelete: () => {
      const all = api.calls.map((c) => `${c.method} ${c.path}`);
      return all.slice(all.findIndex((c) => c.startsWith("DELETE ")) + 1);
    },
    /** Answer the title's own requests only after `gate`. */
    holdTitle: (id: number, gate: Promise<void>) => {
      const answer = routes[`GET /api/v1/titles/${id}`];
      routes[`GET /api/v1/titles/${id}`] = async (req) => {
        await gate;
        return answer(req);
      };
    },
    lastList: () => api.calls.filter((c) => c.path === "/api/v1/titles").pop()?.search,
  };
}

function renderAt(url: string, state: unknown = null) {
  window.history.pushState(state, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

async function deleteOpenTitle(kind: "movie" | "series") {
  await userEvent.click(await screen.findByRole("button", { name: `Delete ${kind}` }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(await within(dialog).findByRole("button", { name: "Delete" }));
}

async function openFromLibrary(name: string) {
  const panel = await screen.findByRole("region", { name: "Library" });
  await userEvent.click(await within(panel).findByRole("link", { name }));
  await screen.findByRole("heading", { level: 2, name });
}

async function closeWarning() {
  const dialog = await screen.findByRole("alertdialog");
  // For its first half second it cannot be closed.
  await new Promise((resolve) => setTimeout(resolve, 550));
  await userEvent.click(within(dialog).getByRole("button", { name: "OK" }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
}

const address = () => window.location.pathname + window.location.search;
const typeSelect = () => screen.findByRole("combobox", { name: "Type" }) as Promise<HTMLSelectElement>;

const severance: Item = { id: 7, name: "Severance", type: "series" };
const andor: Item = { id: 8, name: "Andor", type: "series" };
const arrival: Item = { id: 9, name: "Arrival", type: "movie" };

function manySeries(count: number): Item[] {
  return Array.from({ length: count }, (_, i) => ({ id: 100 + i, name: `Show ${i + 1}`, type: "series" }));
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
  localStorage.clear();
  sessionStorage.clear();
});

describe("the Library after a delete", () => {
  it.each(["posters", "list"])("still shows only series (%s)", async (view) => {
    library([severance, andor, arrival]);
    renderAt(`/library?type=series&view=${view}`);
    await openFromLibrary("Severance");
    await deleteOpenTitle("series");

    expect((await typeSelect()).value).toBe("series");
    const panel = screen.getByRole("region", { name: "Library" });
    await within(panel).findByRole("link", { name: "Andor" });
    await waitFor(() => expect(within(panel).queryByRole("link", { name: "Severance" })).toBeNull());
    expect(within(panel).queryByRole("link", { name: "Arrival" })).toBeNull();
  });

  it("keeps every part of the view, for a movie too", async () => {
    const movies = manySeries(60).map((i): Item => ({ ...i, type: "movie" }));
    const { lastList } = library(movies);
    const before = "/library?type=movie&status=available&q=a%26b+%23c&sort=added_at&view=list&page_size=25&page=2";
    renderAt(before);
    await openFromLibrary("Show 30");
    await deleteOpenTitle("movie");

    await typeSelect();
    expect(address()).toBe(before);
    await waitFor(() => expect(screen.queryByRole("link", { name: "Show 30" })).toBeNull());
    expect(Object.fromEntries(lastList()!)).toEqual({
      type: "movie", status: "available", q: "a&b #c", sort: "added_at", order: "desc", page: "2", page_size: "25",
    });
  });

  it("shows the new last page when the last page is now empty", async () => {
    library(manySeries(51));
    renderAt("/library?type=series&page_size=25&page=3");
    await openFromLibrary("Show 51");
    await deleteOpenTitle("series");

    await screen.findByRole("link", { name: "Show 50" });
    expect(address()).toBe("/library?type=series&page_size=25&page=2");
    expect(screen.queryByRole("link", { name: "Show 51" })).toBeNull();
  });

  it("does not show the deleted title or an empty Library while the list reloads", async () => {
    const { holdLists } = library(manySeries(51));
    renderAt("/library?type=series&page_size=25&page=3");
    await openFromLibrary("Show 51");
    const release = holdLists();
    await deleteOpenTitle("series");

    await typeSelect();
    expect(screen.queryByRole("link", { name: "Show 51" })).toBeNull();
    expect(screen.queryByText("No titles match these filters.")).toBeNull();
    release();
    await screen.findByRole("link", { name: "Show 50" });
    expect(address()).toBe("/library?type=series&page_size=25&page=2");
  });

  it("shows the error and Retry when the list cannot reload after deleting the only title", async () => {
    const { failLists } = library([severance]);
    renderAt("/library");
    await openFromLibrary("Severance");
    failLists();
    await deleteOpenTitle("series");

    const error = await screen.findByRole("alert");
    expect(error.textContent).toContain("Couldn't load the library.");
    const retry = within(error).getByRole("button", { name: "Retry" });
    expect(screen.queryByText("Loading...")).toBeNull();
    expect(document.querySelectorAll(".skeleton").length).toBe(0);

    failLists(false);
    await userEvent.click(retry);
    await screen.findByText(/Your library is empty/);
  });

  it("shows the error and Retry when the last page cannot reload, then Retry lands on the last page with titles", async () => {
    const { failLists } = library(manySeries(51));
    renderAt("/library?type=series&page_size=25&page=3");
    await openFromLibrary("Show 51");
    failLists();
    await deleteOpenTitle("series");

    const error = await screen.findByRole("alert");
    expect(error.textContent).toContain("Couldn't load the library.");
    const retry = within(error).getByRole("button", { name: "Retry" });
    expect(screen.queryByText("Loading...")).toBeNull();
    expect(document.querySelectorAll(".skeleton").length).toBe(0);

    failLists(false);
    await userEvent.click(retry);
    await screen.findByRole("link", { name: "Show 50" });
    expect(screen.queryByRole("link", { name: "Show 51" })).toBeNull();
    expect(address()).toBe("/library?type=series&page_size=25&page=2");
  });

  it("keeps the view after a delete that ends with a warning", async () => {
    library([severance, andor], "Couldn't remove 1 leftover item.");
    renderAt("/library?type=series");
    await openFromLibrary("Severance");
    await deleteOpenTitle("series");
    await closeWarning();

    expect((await typeSelect()).value).toBe("series");
  });

  it.each([
    ["at once", null],
    ["after a warning", "Couldn't remove 1 leftover item."],
  ])("asks for the list again but not for the deleted title (%s)", async (_label, warning) => {
    const { afterDelete } = library([severance, andor], warning);
    renderAt("/library?type=series");
    await openFromLibrary("Severance");
    await deleteOpenTitle("series");
    if (warning) await closeWarning();

    await typeSelect();
    await waitFor(() => expect(afterDelete()).toContain("GET /api/v1/titles"));
    expect(afterDelete().filter((c) => /\/titles\/7(\/|$)/.test(c))).toEqual([]);
  });

  it("does not show the deleted title from the cache when an older page of it is opened", async () => {
    const { holdTitle } = library([severance, andor]);
    renderAt("/titles/7");
    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await userEvent.click(screen.getByRole("link", { name: "Library" }));
    await openFromLibrary("Severance");
    await deleteOpenTitle("series");
    await typeSelect();

    let release = () => {};
    holdTitle(7, new Promise((resolve) => (release = resolve)));
    const popped = new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
    await act(async () => {
      window.history.go(-2);
      await popped;
    });
    expect(address()).toBe("/titles/7");
    expect(screen.queryByRole("heading", { level: 2, name: "Severance" })).toBeNull();
    release();
    await screen.findByText("Title not found.");
  });

  it("asks for another title again when it is opened after the delete", async () => {
    const { afterDelete } = library([severance, andor]);
    renderAt("/library?type=series");
    await openFromLibrary("Andor");
    await userEvent.click(screen.getByRole("link", { name: "Library" }));
    await openFromLibrary("Severance");
    await deleteOpenTitle("series");
    await openFromLibrary("Andor");

    await waitFor(() => expect(afterDelete()).toContain("GET /api/v1/titles/8"));
  });

  it("Back does not open the deleted title", async () => {
    library([severance, andor]);
    renderAt("/library?type=series");
    await openFromLibrary("Severance");
    await deleteOpenTitle("series");
    await typeSelect();

    const popped = new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
    await act(async () => {
      window.history.back();
      await popped;
    });
    expect(address()).toBe("/library?type=series");
    expect((await typeSelect()).value).toBe("series");
    expect(screen.queryByText("Title not found.")).toBeNull();
  });

  it("opens the whole Library when the title was opened directly", async () => {
    library([severance, arrival]);
    renderAt("/titles/7");
    await deleteOpenTitle("series");

    await screen.findByRole("link", { name: "Arrival" });
    expect(address()).toBe("/library");
  });

  // React Router keeps a page's state in history.state.usr.
  it.each([
    ["another site", { librarySearch: "https://evil.example/" }],
    ["a site without a scheme", { librarySearch: "//evil.example" }],
    ["not text", { librarySearch: { pathname: "//evil.example" } }],
    ["no object", "//evil.example"],
  ])("never leaves the Library when the page state holds %s", async (_label, usr) => {
    library([severance, arrival]);
    renderAt("/titles/7", { usr, key: "k", idx: 0 });
    await deleteOpenTitle("series");

    await screen.findByRole("link", { name: "Arrival" });
    expect(window.location.origin).toBe("http://localhost:3000");
    expect(window.location.pathname).toBe("/library");
    // Only a text filter can supply a query; a state that is not text leaves the search empty.
    const filter = typeof usr === "object" ? usr.librarySearch : undefined;
    if (typeof filter !== "string") {
      expect(window.location.search).toBe("");
    }
  });

  it("Back to library on a missing title keeps the view", async () => {
    library([andor]);
    renderAt("/titles/7", { usr: { librarySearch: "type=series" }, key: "k", idx: 0 });
    await userEvent.click(await screen.findByRole("link", { name: "Back to library" }));

    expect((await typeSelect()).value).toBe("series");
  });
});
