import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import DiscoverRowPage from "./discover/DiscoverRowPage";
import { type FakeRequest, fakeApi, json } from "./test/fakeApi";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const item = (id: number) => ({ tmdb_id: id, type: "movie", name: `T${id}`, year: 2020, overview: "",
  poster_path: "/p.jpg", in_library: null, requested: false });

function renderPage(entry = "/discover/trending", role?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter initialEntries={[entry]}>
    <QueryClientProvider client={client}>
      <Routes>
        <Route path="/discover/:row" element={<DiscoverRowPage role={role} />} />
      </Routes>
    </QueryClientProvider>
  </MemoryRouter>);
}

/** pagesById: page number -> item ids, or a status code to fail with. */
function rowApi(pagesById: Record<number, number[] | number>, totalPages: number) {
  return fakeApi({
    "GET /api/v1/discover/trending": (req: FakeRequest) => {
      const page = Number(req.search.get("page"));
      const spec = pagesById[page];
      if (typeof spec === "number") return json({ detail: "boom" }, spec);
      return json({ items: (spec ?? []).map(item), page, total_pages: totalPages });
    },
  });
}

const pagesAsked = (api: { calls: FakeRequest[] }) => api.calls.map((c) => c.search.get("page"));
const section = () => screen.getByRole("heading", { name: "Trending this week" }).closest("section") as HTMLElement;

describe("DiscoverRowPage without a TMDB key", () => {
  const notConfigured = () =>
    json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503);

  it("admin sees the This text and the Settings > Media link, no Retry", async () => {
    const api = fakeApi({ "GET /api/v1/discover/trending": notConfigured });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("/discover/trending", "admin");

    await screen.findByText(/This needs a TMDB API key\. It's free\./);
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("requester sees the This isn't set up yet text, no link, no Retry", async () => {
    const api = fakeApi({ "GET /api/v1/discover/trending": notConfigured });
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("/discover/trending", "requester");

    await screen.findByText("This isn't set up yet. Ask your admin to add a TMDB API key.");
    expect(screen.queryByRole("link", { name: "Add your TMDB key" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("a 500 still shows Retry", async () => {
    const api = rowApi({ 1: 500 }, 1);
    vi.stubGlobal("fetch", api.fetchMock);
    renderPage("/discover/trending", "admin");

    await screen.findByText(/Couldn't load trending this week/);
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });
});

describe("DiscoverRowPage", () => {
  it("shows the row title and page 1 as a grid", async () => {
    const api = rowApi({ 1: [1, 2, 3] }, 2);
    renderPage();
    await screen.findByText("T1");
    const sec = section();
    expect(within(sec).getAllByRole("figure")).toHaveLength(3);
    const back = within(sec).getByRole("link", { name: "All of Discover" });
    expect(back.getAttribute("href")).toBe("/discover");
    expect(pagesAsked(api)).toEqual(["1"]);
  });

  it("Load more appends the next page and stops at the last", async () => {
    const api = rowApi({ 1: [1, 2], 2: [3] }, 2);
    renderPage();
    await screen.findByText("T1");
    const loadMore = within(section()).getByRole("button", { name: "Load more" });
    fireEvent.click(loadMore);
    await screen.findByText("T3");
    expect(within(section()).getAllByRole("figure")).toHaveLength(3);
    expect(within(section()).queryByRole("button", { name: "Load more" })).toBeNull();
    expect(pagesAsked(api)).toEqual(["1", "2"]);
  });

  it("reaching the sentinel loads the next page", async () => {
    const observers: { cb: (entries: { isIntersecting: boolean }[]) => void }[] = [];
    vi.stubGlobal("IntersectionObserver", class {
      cb: (entries: { isIntersecting: boolean }[]) => void;
      constructor(cb: (entries: { isIntersecting: boolean }[]) => void) {
        this.cb = cb;
        observers.push(this);
      }
      observe() {}
      disconnect() {}
    });
    const api = rowApi({ 1: [1, 2], 2: [3] }, 2);
    renderPage();
    await screen.findByText("T1");
    const observer = observers[observers.length - 1];
    act(() => { observer.cb([{ isIntersecting: true }]); });
    await screen.findByText("T3");
    expect(pagesAsked(api)).toEqual(["1", "2"]);
  });

  it("a failed later page keeps the posters and offers Try again", async () => {
    const api = rowApi({ 1: [1, 2], 2: 500 }, 2);
    renderPage();
    await screen.findByText("T1");
    fireEvent.click(within(section()).getByRole("button", { name: "Load more" }));
    await screen.findByText("Couldn't load more.");
    expect(screen.getByText("T1")).toBeTruthy();
    const retry = within(section()).getByRole("button", { name: "Try again" });
    fireEvent.click(retry);
    await waitFor(() => expect(pagesAsked(api)).toEqual(["1", "2", "2"]));
  });

  it("unknown row says not found and asks nothing", async () => {
    const api = fakeApi({});
    renderPage("/discover/bogus");
    await screen.findByText(/Discover row not found\./);
    const back = screen.getByRole("link", { name: "Back to Discover" });
    expect(back.getAttribute("href")).toBe("/discover");
    expect(api.calls).toEqual([]);
  });

  it("links each poster to its preview", async () => {
    rowApi({ 1: [1, 2] }, 1);
    renderPage();
    await screen.findByText("T1");
    const link = within(section()).getByRole("link", { name: "T1" });
    expect(link.getAttribute("href")).toBe("/discover/movie/1");
  });
});