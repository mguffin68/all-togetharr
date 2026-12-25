import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import DiscoverRowPanel from "./discover/DiscoverRowPanel";
import { type FakeRequest, fakeApi, json } from "./test/fakeApi";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const item = (id: number) => ({ tmdb_id: id, type: "movie", name: `T${id}`, year: 2020, overview: "",
  poster_path: "/p.jpg", in_library: null, requested: false });
function renderRow(paged: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter><QueryClientProvider client={client}>
    <DiscoverRowPanel row="trending" title="Trending this week" paged={paged} />
  </QueryClientProvider></MemoryRouter>);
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
const forwardBtn = () =>
  within(section()).getByRole("button", { name: "Scroll Trending this week forward" });
const backBtn = () =>
  within(section()).getByRole("button", { name: "Scroll Trending this week back" });

describe("DiscoverRowPanel paging", () => {
  it("forward appends the next page and disables at the last", async () => {
    const api = rowApi({ 1: [1, 2, 3], 2: [4, 5, 6], 3: [7] }, 3);
    renderRow(true);
    await screen.findByText("T1");
    expect(within(section()).getAllByRole("figure")).toHaveLength(3);
    fireEvent.click(forwardBtn());
    await screen.findByText("T4");
    expect(within(section()).getAllByRole("figure")).toHaveLength(6);
    fireEvent.click(forwardBtn());
    await screen.findByText("T7");
    expect(within(section()).getAllByRole("figure")).toHaveLength(7);
    expect((forwardBtn() as HTMLButtonElement).disabled).toBe(true);
    expect(pagesAsked(api)).toEqual(["1", "2", "3"]);
  });

  it("drops a repeated poster", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const api = rowApi({ 1: [1, 2, 3], 2: [3, 4] }, 2);
    renderRow(true);
    await screen.findByText("T1");
    fireEvent.click(forwardBtn());
    await screen.findByText("T4");
    expect(within(section()).getAllByRole("figure")).toHaveLength(4);
    expect(screen.getAllByText("T3")).toHaveLength(1);
    const keyWarning = errorSpy.mock.calls.some(
      (call) => typeof call[0] === "string" && call[0].includes("same key"),
    );
    expect(keyWarning).toBe(false);
    expect(api.calls.length).toBeGreaterThan(0);
  });

  it("scrolling near the end loads the next page", async () => {
    const api = rowApi({ 1: [1, 2, 3], 2: [4] }, 2);
    renderRow(true);
    await screen.findByText("T1");
    const rail = section().querySelector(".discover-rail") as HTMLElement;
    Object.defineProperty(rail, "scrollWidth", { configurable: true, value: 1000 });
    Object.defineProperty(rail, "clientWidth", { configurable: true, value: 500 });
    rail.scrollLeft = 0;
    fireEvent.scroll(rail);
    await new Promise((r) => setTimeout(r, 50));
    expect(pagesAsked(api)).toEqual(["1"]);
    rail.scrollLeft = 300;
    fireEvent.scroll(rail);
    await screen.findByText("T4");
  });

  it("a failed later page keeps the posters and offers Try again", async () => {
    const spec: Record<number, number[] | number> = { 1: [1, 2], 2: 502 };
    rowApi(spec, 2);
    renderRow(true);
    await screen.findByText("T1");
    fireEvent.click(forwardBtn());
    await screen.findByText("Couldn't load more.");
    expect(within(section()).getAllByRole("figure")).toHaveLength(2);
    expect(within(section()).queryByText("T1")).not.toBeNull();
    spec[2] = [3];
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText("T3");
    expect(within(section()).getAllByRole("figure")).toHaveLength(3);
  });

  it("back is disabled at the start and forward slides the rail", async () => {
    const api = rowApi({ 1: [1, 2, 3], 2: [4], 3: [5] }, 3);
    renderRow(true);
    await screen.findByText("T1");
    const rail = section().querySelector(".discover-rail") as HTMLElement;
    Object.defineProperty(rail, "scrollWidth", { configurable: true, value: 1000 });
    Object.defineProperty(rail, "clientWidth", { configurable: true, value: 500 });
    rail.scrollLeft = 0;
    rail.scrollBy = vi.fn();
    fireEvent.scroll(rail);
    expect((backBtn() as HTMLButtonElement).disabled).toBe(true);
    expect((forwardBtn() as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(forwardBtn());
    expect(rail.scrollBy).toHaveBeenCalledTimes(1);
    expect(rail.scrollBy).toHaveBeenCalledWith({ left: 360, behavior: "smooth" });
    expect(pagesAsked(api)).toEqual(["1"]);
  });

  it("back stays disabled at the snapped start", async () => {
    rowApi({ 1: [1, 2, 3], 2: [4], 3: [5] }, 3);
    renderRow(true);
    await screen.findByText("T1");
    const rail = section().querySelector(".discover-rail") as HTMLElement;
    Object.defineProperty(rail, "scrollWidth", { configurable: true, value: 1000 });
    Object.defineProperty(rail, "clientWidth", { configurable: true, value: 500 });
    rail.scrollLeft = 14;
    fireEvent.scroll(rail);
    const back = within(section()).getByRole("button", { name: "Scroll Trending this week back" });
    const forward = within(section()).getByRole("button", { name: "Scroll Trending this week forward" });
    expect((back as HTMLButtonElement).disabled).toBe(true);
    expect((forward as HTMLButtonElement).disabled).toBe(false);
  });

  it("back slides left once scrolled", async () => {
    const api = rowApi({ 1: [1, 2, 3], 2: [4], 3: [5] }, 3);
    renderRow(true);
    await screen.findByText("T1");
    const rail = section().querySelector(".discover-rail") as HTMLElement;
    Object.defineProperty(rail, "scrollWidth", { configurable: true, value: 1000 });
    Object.defineProperty(rail, "clientWidth", { configurable: true, value: 500 });
    rail.scrollLeft = 300;
    rail.scrollBy = vi.fn();
    fireEvent.scroll(rail);
    await screen.findByText("T4");
    expect((backBtn() as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(backBtn());
    expect(rail.scrollBy).toHaveBeenCalledWith({ left: -360, behavior: "smooth" });
  });

  it("forward at the end of the last page is disabled", async () => {
    rowApi({ 1: [1, 2, 3] }, 1);
    renderRow(true);
    await screen.findByText("T1");
    expect((forwardBtn() as HTMLButtonElement).disabled).toBe(true);
    expect(section().querySelector(".discover-rail-end")).toBeNull();
  });

  it("a paged row title links to its full page", async () => {
    rowApi({ 1: [1, 2, 3] }, 1);
    renderRow(true);
    await screen.findByText("T1");
    const link = within(section()).getByRole("link", { name: "Trending this week" });
    expect(link.getAttribute("href")).toBe("/discover/trending");
    expect(screen.getByRole("heading", { name: "Trending this week" })).toBeTruthy();
  });

  it("a non-paged row title is not a link", async () => {
    rowApi({ 1: [1, 2] }, 5);
    renderRow(false);
    await screen.findByText("T1");
    expect(within(section()).queryByRole("link", { name: "Trending this week" })).toBeNull();
  });

  it("non-paged row asks for page 1 only and has no rail controls", async () => {
    const api = rowApi({ 1: [1, 2] }, 5);
    renderRow(false);
    await screen.findByText("T1");
    expect(pagesAsked(api)).toEqual(["1"]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Scroll Trending this week/ })).toBeNull();
    expect(section().querySelector(".discover-rail")).toBeNull();
  });

  it("first-page error in paged mode shows Retry", async () => {
    rowApi({ 1: 500 }, 1);
    renderRow(true);
    await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryAllByRole("figure")).toHaveLength(0);
  });
});