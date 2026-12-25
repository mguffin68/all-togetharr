import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type FakeRequest, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };

function title(id: number, name: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    type: "movie",
    tmdb_id: 1000 + id,
    tvdb_id: null,
    imdb_id: null,
    name,
    year: 2021,
    overview: null,
    poster_path: null,
    poster_url: null,
    status: "available",
    monitored: true,
    tags: [],
    added_at: "2026-01-01T00:00:00Z",
    ...extra,
  };
}

type Page = { items: unknown[]; total: number };

/** Signed-in API whose title list is produced from the request's query string. */
function libraryApi(list: (search: URLSearchParams) => Page | Response) {
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(alice),
    "GET /api/v1/titles": (req: FakeRequest) => {
      const result = list(req.search);
      if (result instanceof Response) return result;
      return json({
        ...result,
        page: Number(req.search.get("page") ?? "1"),
        page_size: Number(req.search.get("page_size") ?? "50"),
      });
    },
  });
  const listCalls = () => api.calls.filter((c) => c.path === "/api/v1/titles");
  const lastList = () => {
    const all = listCalls();
    return all[all.length - 1]?.search;
  };
  return { ...api, listCalls, lastList };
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

function currentParams() {
  return new URLSearchParams(window.location.search);
}

/** The pagination groups, in document order. */
function paginationBlocks() {
  return screen.queryAllByRole("group", { name: "Pagination" });
}

/** The page-size select in the library header (shared by both views). */
function pageSizeSelect() {
  return screen.getByLabelText("Titles per page") as HTMLSelectElement;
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
});

describe("library list", () => {
  it("lists titles with their year and the total", async () => {
    const { lastList } = libraryApi(() => ({
      items: [title(1, "Arrival", { year: 2016 }), title(2, "Severance", { type: "series", year: 2022 })],
      total: 2,
    }));

    renderAt("/library?view=list");

    expect(await screen.findByText("Arrival")).toBeTruthy();
    expect(screen.getByText("Severance")).toBeTruthy();
    expect(screen.getByText("2016")).toBeTruthy();
    expect(screen.getByText("2 titles")).toBeTruthy();
    expect(lastList()?.get("page")).toBe("1");
  });

  it("links each title to its page", async () => {
    libraryApi(() => ({ items: [title(7, "Arrival")], total: 1 }));

    renderAt("/library?view=list");

    const link = await screen.findByRole("link", { name: /Arrival/ });
    expect(link.getAttribute("href")).toBe("/titles/7");
  });

  it("says when the library is empty", async () => {
    libraryApi(() => ({ items: [], total: 0 }));

    renderAt("/library?view=list");

    expect(await screen.findByText(/Your library is empty/)).toBeTruthy();
  });

  it("renders rows as table rows with a link to the title and a status flap", async () => {
    libraryApi(() => ({ items: [title(7, "Arrival", { status: "available" })], total: 1 }));

    renderAt("/library?view=list");

    const row = await screen.findByRole("row", { name: /Arrival/ });
    const link = within(row).getByRole("link", { name: /Arrival/ });
    expect(link.getAttribute("href")).toBe("/titles/7");
    expect(within(row).getByText("Available")).toBeTruthy();
  });

  it("sends sort=added_at with order=desc when Recently added is chosen", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 1 }));

    renderAt("/library?view=list");
    await screen.findByText("Arrival");
    await userEvent.selectOptions(screen.getByLabelText("Sort"), "added_at");

    await waitFor(() => expect(lastList()?.get("sort")).toBe("added_at"));
    expect(lastList()?.get("order")).toBe("desc");
  });

  it("shows Add a movie and import links in the empty state for admins", async () => {
    libraryApi(() => ({ items: [], total: 0 }));

    renderAt("/library?view=list");

    const empty = await screen.findByText(/Your library is empty/);
    const panel = empty.closest("section") as HTMLElement;
    expect(within(panel).getByRole("link", { name: "Add a movie" })).toBeTruthy();
    expect(within(panel).getByRole("link", { name: /import the folders you already have/ })).toBeTruthy();
  });

  it("clears the filters with the Clear filters button", async () => {
    libraryApi(() => ({ items: [], total: 0 }));

    renderAt("/library?view=list&type=series&status=available&q=sev&page=2");
    await screen.findByText(/No titles match these filters/);
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));

    await waitFor(() => {
      const params = currentParams();
      expect(params.get("type")).toBeNull();
      expect(params.get("status")).toBeNull();
      expect(params.get("q")).toBeNull();
      expect(params.get("page")).toBeNull();
    });
  });

  it("says when no titles match the filters", async () => {
    libraryApi(() => ({ items: [], total: 0 }));

    renderAt("/library?view=list&type=series");

    expect(await screen.findByText("No titles match these filters.")).toBeTruthy();
  });

  it("shows an error when the list can't load", async () => {
    libraryApi(() => json({ detail: "boom" }, 500));

    renderAt("/library?view=list");

    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't load the library.");
  });
});

describe("library filters", () => {
  it("filters by type and keeps it in the URL", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 1 }));

    renderAt("/library?view=list&page=2");
    await screen.findByText("Arrival");
    await userEvent.selectOptions(screen.getByLabelText("Type"), "movie");

    await waitFor(() => expect(lastList()?.get("type")).toBe("movie"));
    expect(lastList()?.get("page")).toBe("1");
    expect(currentParams().get("type")).toBe("movie");
    expect(currentParams().get("page")).toBeNull();
  });

  it("filters by status", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 1 }));

    renderAt("/library?view=list");
    await screen.findByText("Arrival");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "downloading");

    await waitFor(() => expect(lastList()?.get("status")).toBe("downloading"));
    expect(currentParams().get("status")).toBe("downloading");
  });

  it("searches by name when the search is submitted", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 1 }));

    renderAt("/library?view=list");
    await screen.findByText("Arrival");
    await userEvent.type(screen.getByLabelText("Search"), "dune{Enter}");

    await waitFor(() => expect(lastList()?.get("q")).toBe("dune"));
    expect(currentParams().get("q")).toBe("dune");
  });

  it("restores filters and page from the URL", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Severance")], total: 120 }));

    renderAt("/library?view=list&type=series&status=available&q=sev&page=2");
    await screen.findByText("Severance");

    const params = lastList();
    expect(params?.get("type")).toBe("series");
    expect(params?.get("status")).toBe("available");
    expect(params?.get("q")).toBe("sev");
    expect(params?.get("page")).toBe("2");
    expect((screen.getByLabelText("Type") as HTMLSelectElement).value).toBe("series");
    expect((screen.getByLabelText("Status") as HTMLSelectElement).value).toBe("available");
    expect((screen.getByLabelText("Search") as HTMLInputElement).value).toBe("sev");
  });

  it("ignores unknown filter values in the URL", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 1 }));

    renderAt("/library?view=list&type=cartoon&status=lost&page=abc");
    await screen.findByText("Arrival");

    const params = lastList();
    expect(params?.has("type")).toBe(false);
    expect(params?.has("status")).toBe(false);
    expect(params?.get("page")).toBe("1");
  });
});

describe("library paging", () => {
  it("pages forward and back", async () => {
    const { lastList } = libraryApi((s) => ({
      items: [title(Number(s.get("page")), `Title on page ${s.get("page")}`)],
      total: 120,
    }));

    renderAt("/library?view=list");
    await screen.findByText("Title on page 1");
    let blocks = paginationBlocks();
    expect(blocks).toHaveLength(2);
    expect(within(blocks[0]).getByText("Page 1 of 3")).toBeTruthy();
    expect((within(blocks[0]).getByRole("button", { name: "Previous" }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(blocks[0]).getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled).toBe(false);

    await userEvent.click(within(blocks[0]).getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Title on page 2")).toBeTruthy();
    expect(lastList()?.get("page")).toBe("2");
    expect(currentParams().get("page")).toBe("2");
    blocks = paginationBlocks();
    expect(within(blocks[0]).getByText("Page 2 of 3")).toBeTruthy();
    expect(within(blocks[1]).getByText("Page 2 of 3")).toBeTruthy();

    await userEvent.click(within(blocks[0]).getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("Title on page 1")).toBeTruthy();
  });

  it("disables next on the last page", async () => {
    libraryApi(() => ({ items: [title(1, "Last one")], total: 120 }));

    renderAt("/library?view=list&page=3");
    await screen.findByText("Last one");

    const blocks = paginationBlocks();
    expect(blocks).toHaveLength(2);
    expect(within(blocks[0]).getByText("Page 3 of 3")).toBeTruthy();
    expect(within(blocks[1]).getByText("Page 3 of 3")).toBeTruthy();
    expect((within(blocks[0]).getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("library pagination", () => {
  it("renders two pagination blocks in poster and list views", async () => {
    libraryApi(() => ({ items: [title(1, "Arrival")], total: 120 }));

    renderAt("/library?view=posters");
    await screen.findByText("Arrival", { selector: "figcaption" });
    let blocks = paginationBlocks();
    expect(blocks).toHaveLength(2);
    const posters = document.querySelector(".posters.library-posters")!;
    // The first block sits above the results, the second below it.
    expect(blocks[0].compareDocumentPosition(posters) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(blocks[1].compareDocumentPosition(posters) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    // The page-size control lives in the panel header, next to the count.
    expect(screen.getByText("120 titles")).toBeTruthy();
    expect(pageSizeSelect().closest("h2")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "List" }));
    await screen.findByRole("table");
    blocks = paginationBlocks();
    expect(blocks).toHaveLength(2);
    expect(pageSizeSelect().closest("h2")).toBeTruthy();
  });

  it("Next on page 1 of 148 with the default 50 reaches page 2 with the next 50 titles", async () => {
    const { lastList } = libraryApi((s) => {
      const page = Number(s.get("page") ?? "1");
      const size = Number(s.get("page_size") ?? "50");
      const start = (page - 1) * size;
      const count = Math.max(0, Math.min(size, 148 - start));
      return {
        items: Array.from({ length: count }, (_, i) => title(start + i + 1, `Title ${start + i + 1}`)),
        total: 148,
      };
    });

    renderAt("/library");
    await screen.findByText("Title 1", { selector: "figcaption" });
    expect(lastList()?.get("page_size")).toBe("50");
    let blocks = paginationBlocks();
    expect(within(blocks[0]).getByText("Page 1 of 3")).toBeTruthy();

    await userEvent.click(within(blocks[0]).getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Title 51", { selector: "figcaption" })).toBeTruthy();
    expect(screen.queryByText("Title 1", { selector: "figcaption" })).toBeNull();
    expect(document.querySelectorAll(".posters.library-posters figure").length).toBe(50);

    blocks = paginationBlocks();
    await userEvent.click(within(blocks[0]).getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Title 101", { selector: "figcaption" })).toBeTruthy();
    expect(document.querySelectorAll(".posters.library-posters figure").length).toBe(48);
  });

  it("the per-page select sets page_size=100 in the URL, resets page, and the request sends page_size=100", async () => {
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 120 }));

    renderAt("/library?view=list&page=2");
    await screen.findByText("Arrival");
    const blocks = paginationBlocks();
    expect(within(blocks[0]).getByText("Page 2 of 3")).toBeTruthy();

    await userEvent.selectOptions(pageSizeSelect(), "100");

    await waitFor(() => expect(lastList()?.get("page_size")).toBe("100"));
    expect(currentParams().get("page_size")).toBe("100");
    expect(currentParams().get("page")).toBeNull();
    expect(lastList()?.get("page")).toBe("1");
  });

  it("All sends page_size=0, shows all titles on one page, and stores library.page_size=0", async () => {
    const { lastList } = libraryApi(() => ({
      items: [title(1, "Arrival"), title(2, "Severance")],
      total: 120,
    }));

    renderAt("/library?view=list");
    await screen.findByText("Arrival");
    const blocks = paginationBlocks();
    await userEvent.selectOptions(pageSizeSelect(), "0");

    await waitFor(() => expect(lastList()?.get("page_size")).toBe("0"));
    expect(localStorage.getItem("library.page_size")).toBe("0");
    expect(currentParams().get("page_size")).toBe("0");
    const fresh = paginationBlocks();
    expect(pageSizeSelect().value).toBe("0");
    // One page: no pagination strips render at all, and the titles stay.
    expect(fresh).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Previous" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Next" })).toBeNull();
    expect(screen.queryByText(/Page \d+ of \d+/)).toBeNull();
    expect(screen.getByText("Arrival")).toBeTruthy();
    expect(screen.getByText("Severance")).toBeTruthy();
  });

  it("arriving with page=5 when only 3 pages exist lands on page 3", async () => {
    const { lastList } = libraryApi((s) => {
      const page = Number(s.get("page") ?? "1");
      return {
        items: page <= 3 ? [title(page, `Title on page ${page}`)] : [],
        total: 120,
      };
    });

    renderAt("/library?view=list&page=5");
    await screen.findByText("Title on page 3");
    await waitFor(() => expect(currentParams().get("page")).toBe("3"));
    await waitFor(() => expect(lastList()?.get("page")).toBe("3"));
    const blocks = paginationBlocks();
    expect(within(blocks[0]).getByText("Page 3 of 3")).toBeTruthy();
  });

  it("uses the stored page_size when the URL has none or an invalid one", async () => {
    localStorage.setItem("library.page_size", "100");
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 120 }));

    renderAt("/library?view=list&page_size=abc");
    await screen.findByText("Arrival");
    await waitFor(() => expect(lastList()?.get("page_size")).toBe("100"));
    const blocks = paginationBlocks();
    expect(pageSizeSelect().value).toBe("100");
  });

  it("page_size=25 in the URL beats a stored library.page_size=100", async () => {
    localStorage.setItem("library.page_size", "100");
    const { lastList } = libraryApi(() => ({ items: [title(1, "Arrival")], total: 120 }));

    renderAt("/library?view=list&page_size=25");
    await screen.findByText("Arrival");

    await waitFor(() => expect(lastList()?.get("page_size")).toBe("25"));
    const blocks = paginationBlocks();
    expect(pageSizeSelect().value).toBe("25");
  });

  it("shows no pagination block when the library is empty", async () => {
    libraryApi(() => ({ items: [], total: 0 }));

    renderAt("/library?view=list");

    expect(await screen.findByText(/Your library is empty/)).toBeTruthy();
    expect(screen.queryAllByRole("group", { name: "Pagination" })).toHaveLength(0);
    expect(screen.queryByLabelText("Titles per page")).toBeNull();
  });

  it("names the page-size select and the panel heading exactly, without the count", async () => {
    libraryApi(() => ({ items: [title(1, "Arrival")], total: 120 }));

    renderAt("/library?view=list");
    await screen.findByText("Arrival");

    // The select's accessible name is exactly "Titles per page"; the title count
    // is not part of it, and the fix is the explicit aria-label attribute.
    expect(screen.getByRole("combobox", { name: "Titles per page" })).toBe(pageSizeSelect());
    expect(screen.queryByRole("combobox", { name: /120 titles/ })).toBeNull();
    expect(pageSizeSelect().getAttribute("aria-label")).toBe("Titles per page");

    // The panel heading is named exactly "Library". The level filter keeps the
    // query off the Shell topbar h1, which carries the same name.
    const heading = screen.getByRole("heading", { level: 2, name: "Library" });
    expect(screen.queryByRole("heading", { level: 2, name: /120 titles/ })).toBeNull();
    expect(heading).toBe(pageSizeSelect().closest("h2"));

    // The section is named exactly "Library" too, and the count stays its own
    // visible text.
    expect(screen.getByRole("region", { name: "Library" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: /120 titles/ })).toBeNull();
    expect(screen.getByText("120 titles")).toBeTruthy();
  });
});

describe("library posters view", () => {
  it("meta line reads '2016 · Movie' for a movie", async () => {
    libraryApi(() => ({
      items: [title(1, "Arrival", { year: 2016 })],
      total: 1,
    }));

    renderAt("/library");

    expect(await screen.findByText("2016 · Movie")).toBeTruthy();
  });

  it("meta line reads '2022 · Series' for a series", async () => {
    libraryApi(() => ({
      items: [title(1, "Severance", { type: "series", year: 2022 })],
      total: 1,
    }));

    renderAt("/library");

    expect(await screen.findByText("2022 · Series")).toBeTruthy();
  });

  it("default view is posters: figures show names and poster_url images, no table", async () => {
    const arrivalPoster = "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fa.jpg&size=preview";
    const severancePoster = "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fb.jpg&size=preview";
    const api = libraryApi(() => ({
      items: [
        title(1, "Arrival", { poster_path: "/a.jpg", poster_url: arrivalPoster }),
        title(2, "Severance", { type: "series", poster_path: "/b.jpg", poster_url: severancePoster }),
      ],
      total: 2,
    }));

    renderAt("/library?view=posters");

    await screen.findByText("2021 · Movie");
    expect(screen.queryByRole("table")).toBeNull();
    const imgs = document.querySelectorAll<HTMLImageElement>("img.poster");
    expect(imgs.length).toBe(2);
    // Each image must be the exact poster_url from that title's payload,
    // not just any image-proxy endpoint.
    expect(imgs[0].src).toContain(arrivalPoster);
    expect(imgs[1].src).toContain(severancePoster);
    // Sanity: the proxied source decodes to this title's own artwork.
    expect(decodeURIComponent(new URL(imgs[0].src).searchParams.get("src") ?? "")).toContain("/w342/a.jpg");
    expect(decodeURIComponent(new URL(imgs[1].src).searchParams.get("src") ?? "")).toContain("/w342/b.jpg");
    expect(api.calls.some((c) => c.method === "GET" && c.path === "/api/v1/titles")).toBe(true);
  });

  it("a title without a poster shows the name fallback", async () => {
    libraryApi(() => ({
      items: [title(2, "No Poster")],
      total: 1,
    }));

    renderAt("/library?view=posters");

    await screen.findByText("No Poster", { selector: "figcaption" });
    const figcaption = screen.getByText("No Poster", { selector: "figcaption" });
    const figure = figcaption.closest("figure")!;
    const nope = figure.querySelector(".poster-nope span");
    expect(nope?.textContent).toBe("No Poster");
    expect(figure.querySelector("figcaption")?.textContent).toBe("No Poster");
  });

  it("a non-available title shows its stage", async () => {
    libraryApi(() => ({
      items: [title(1, "Arrival", { status: "downloading" })],
      total: 1,
    }));

    renderAt("/library?view=posters");

    await screen.findByText("2021 · Movie");
    const postersDiv = document.querySelector(".posters.library-posters")!;
    const flap = postersDiv.querySelector(".flap");
    expect(flap?.textContent).toContain("Downloading");
  });

  it("an available title does not show the stage", async () => {
    libraryApi(() => ({
      items: [title(1, "Arrival", { status: "available" })],
      total: 1,
    }));

    renderAt("/library?view=posters");

    await screen.findByText("2021 · Movie");
    const postersDiv = document.querySelector(".posters.library-posters")!;
    expect(postersDiv.querySelector(".flap")).toBeNull();
  });

  it("clicking List shows the table, sets view=list in URL, and stores library.view=list", async () => {
    libraryApi(() => ({
      items: [title(1, "Arrival")],
      total: 1,
    }));

    renderAt("/library?view=posters");

    await screen.findByText("2021 · Movie");
    expect(screen.queryByRole("table")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "List" }));

    expect(await screen.findByRole("table")).toBeTruthy();
    expect(currentParams().get("view")).toBe("list");
    expect(localStorage.getItem("library.view")).toBe("list");
  });

  it("with library.view=list stored and no param, the table shows", async () => {
    localStorage.setItem("library.view", "list");
    libraryApi(() => ({
      items: [title(1, "Arrival")],
      total: 1,
    }));

    renderAt("/library");

    expect(await screen.findByRole("table")).toBeTruthy();
  });

  it("view=posters in the URL beats a stored list", async () => {
    localStorage.setItem("library.view", "list");
    libraryApi(() => ({
      items: [title(1, "Arrival", { poster_path: "/p.jpg", poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fp.jpg&size=preview" })],
      total: 1,
    }));

    renderAt("/library?view=posters");

    const imgs = await screen.findByRole("presentation");
    expect(imgs).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("Posters button has aria-pressed=true by default", async () => {
    libraryApi(() => ({
      items: [title(1, "Arrival", { poster_path: "/a.jpg", poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fa.jpg&size=preview" })],
      total: 1,
    }));

    renderAt("/library?view=posters");

    await screen.findByText("2021 · Movie");
    expect(screen.getByRole("button", { name: "Posters" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("switching views preserves the page param", async () => {
    const api = libraryApi(() => ({
      items: [title(1, "Arrival")],
      total: 120,
    }));

    renderAt("/library?page=2&view=list");

    expect(await screen.findByRole("table")).toBeTruthy();
    expect(currentParams().get("page")).toBe("2");
    expect(currentParams().get("view")).toBe("list");

    await userEvent.click(screen.getByRole("button", { name: "Posters" }));

    expect(currentParams().get("view")).toBeNull();
    expect(currentParams().get("page")).toBe("2");
    const titlesCall = api.calls.find((c) => c.method === "GET" && c.path === "/api/v1/titles");
    expect(titlesCall?.search.get("page")).toBe("2");
  });

  it("filters and pagination keep the view param", async () => {
    const { lastList } = libraryApi(() => ({
      items: [title(1, "Arrival")],
      total: 120,
    }));

    renderAt("/library?view=list&type=movie&page=2");
    await screen.findByText("Arrival");
    await userEvent.selectOptions(screen.getByLabelText("Type"), "series");

    await waitFor(() => expect(lastList()?.get("type")).toBe("series"));
    expect(currentParams().get("type")).toBe("series");
    expect(currentParams().get("view")).toBe("list");
  });
});

describe("movies redirect", () => {
  it("/movies?type=series redirects to /library?type=series and the type select shows Series", async () => {
    const api = libraryApi(() => ({
      items: [title(1, "Severance", { type: "series" })],
      total: 1,
    }));

    renderAt("/movies?type=series&view=list");

    await waitFor(() => {
      expect(window.location.pathname).toBe("/library");
    });
    expect(await screen.findByText("Severance")).toBeTruthy();
    expect((screen.getByLabelText("Type") as HTMLSelectElement).value).toBe("series");
    const titlesCall = api.calls.find((c) => c.method === "GET" && c.path === "/api/v1/titles");
    expect(titlesCall?.search.get("type")).toBe("series");
  });
});
