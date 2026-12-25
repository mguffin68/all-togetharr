import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { type FakeRequest, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };
function title(id: number, name: string, extra: Record<string, unknown> = {}) {
  return { id, type: "movie", tmdb_id: 1000 + id, tvdb_id: null, imdb_id: null, name, year: 2021,
    overview: null, poster_path: null, poster_url: null, status: "available", monitored: true,
    tags: [], added_at: "2026-01-01T00:00:00Z", ...extra };
}
function libraryApi(items: unknown[]) {
  return fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(alice),
    "GET /api/v1/titles": (req: FakeRequest) => json({ items, total: items.length,
      page: Number(req.search.get("page") ?? "1"), page_size: Number(req.search.get("page_size") ?? "50") }),
  });
}
function renderAt(url: string) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
}
beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); window.history.replaceState(null, "", "/"); });

async function posterCard(name: string): Promise<HTMLElement> {
  const caption = await screen.findByText(name, { selector: "figcaption" });
  return caption.closest("figure") as HTMLElement;
}

describe("library series cards", () => {
  it("shows status badge and episode bar on a series card", async () => {
    libraryApi([title(1, "Morning", { type: "series", series_status: "continuing", episode_count: 40, episode_file_count: 20 })]);
    renderAt("/library?view=posters");
    const card = await posterCard("Morning");
    const link = within(card).getByRole("link");
    expect(within(link).getByText("Continuing")).toBeTruthy();
    const bar = within(card).getByRole("progressbar", { name: "Episodes downloaded" });
    expect(bar.textContent).toContain("20 / 40");
  });

  it("ended complete series", async () => {
    libraryApi([title(1, "Ending", { type: "series", series_status: "ended", episode_count: 10, episode_file_count: 10 })]);
    renderAt("/library?view=posters");
    const card = await posterCard("Ending");
    expect(within(card).getByText("Ended")).toBeTruthy();
    const bar = within(card).getByRole("progressbar", { name: "Episodes downloaded" });
    expect(bar.textContent).toContain("10 / 10");
    expect(bar.className).toContain("episode-progress--complete-ended");
  });

  it("movie card has neither", async () => {
    libraryApi([title(2, "Arrival", { series_status: "ended" })]);
    renderAt("/library?view=posters");
    const card = await posterCard("Arrival");
    expect(within(card).queryByText("Continuing")).toBeNull();
    expect(within(card).queryByText("Ended")).toBeNull();
    expect(within(card).queryByText("Upcoming")).toBeNull();
    expect(within(card).queryByRole("progressbar")).toBeNull();
  });

  it("series without counts shows no bar", async () => {
    libraryApi([title(3, "Pending", { type: "series", series_status: null, episode_count: null })]);
    renderAt("/library?view=posters");
    const card = await posterCard("Pending");
    expect(within(card).queryByRole("progressbar")).toBeNull();
    expect(within(card).queryByText("Continuing")).toBeNull();
    expect(within(card).queryByText("Ended")).toBeNull();
    expect(within(card).queryByText("Upcoming")).toBeNull();
  });

  it("names each poster link after its title", async () => {
    libraryApi([
      title(1, "Morning", { type: "series", series_status: "continuing", episode_count: 40, episode_file_count: 20 }),
      title(2, "Arrival", { poster_url: "/p.jpg" }),
    ]);
    renderAt("/library?view=posters");
    expect(await screen.findByRole("link", { name: "Morning" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Arrival" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Continuing" })).toBeNull();
  });

  it("list view unchanged", async () => {
    libraryApi([title(1, "Morning", { type: "series", series_status: "continuing", episode_count: 40, episode_file_count: 20 })]);
    renderAt("/library?view=list");
    await screen.findByText("Morning");
    expect(screen.queryByRole("progressbar")).toBeNull();
  });
});