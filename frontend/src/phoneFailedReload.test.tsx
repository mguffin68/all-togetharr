import { QueryClient, QueryClientProvider, focusManager, onlineManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// Phone app: an open title keeps its request section when loading its details again fails (#161).

const failures: Record<string, Handler> = {
  "the network fails": () => { throw new TypeError("Failed to fetch"); },
  "the server answers 500": () => json({ detail: "It broke" }, 500),
  "a proxy answers 404": () => new Response("<h1>Not found</h1>", { status: 404 }),
  "TMDB is busy": () => json({ detail: "Busy", code: "rate_limited" }, 503),
  "the TMDB key is gone": () => json({ detail: "No key", code: "not_configured" }, 503),
};
const broken = failures["the server answers 500"];

const show = { tmdb_id: 99, type: "series", name: "Made-up Show", year: 2020, overview: "A made-up series.", poster_path: null, in_library: null, requested: false };
const film = { ...show, tmdb_id: 42, type: "movie", name: "Made-up Film" };
const seasons = [1, 2, 3].map((n) => ({ season_number: n, episode_count: 8, name: `Season ${n}` }));

const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });

/** Discover on the phone, with one title opened. While `now.fail` is set, title details cannot be loaded. */
async function open(name: string, fail: Handler | null = null, role = "requester") {
  const now = { fail, loads: 0, sent: [] as unknown[], show: { ...show } as Record<string, unknown>, request: (() => json({ request: { status: "requested", stage: "requested" }, already_available: false }, 201)) as Handler };
  const details = (title: () => object): Handler => (req) => { now.loads++; return now.fail ? now.fail(req) : json({ ...title(), origin_country: null, vote_average: null }); };
  const rows = Object.fromEntries(
    ["popular-movies", "popular-series", "upcoming-movies", "on-the-air"].map((row) => [`GET /api/v1/discover/${row}`, () => json({ items: [], page: 1, total_pages: 1 })]),
  );
  fakeApi({
    ...rows,
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 2, name: "sam", role, auth_source: "local", setup_state: "done" }),
    "GET /api/v1/discover/trending": () => json({ items: [show, film], page: 1, total_pages: 1 }),
    "GET /api/v1/discover/title/series/99": details(() => ({ ...now.show, seasons })),
    "GET /api/v1/discover/title/movie/42": details(() => ({ ...film, seasons: [] })),
    "POST /api/v1/requests": (req) => { now.sent.push(req.body); return now.request(req); },
  });
  window.history.replaceState(null, "", "/m/discover");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
  await settle();
  await settle();
  fireEvent.click(screen.getByRole("button", { name: new RegExp(name) }));
  await settle();
  return now;
}

const sheet = () => within(screen.getByRole("dialog"));
const season = (n: number) => sheet().getByRole<HTMLInputElement>("checkbox", { name: new RegExp(`^Season ${n}`) });
const ticked = () => [1, 2, 3].map((n) => season(n).checked);
const press = async (name: string) => {
  fireEvent.click(sheet().getByRole("button", { name }));
  await settle();
};
/** Leaves the app and returns, which loads the title's details again. */
async function returnToApp(now: { loads: number }) {
  const before = now.loads;
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
  expect(now.loads).toBe(before + 1);
}
const noError = () => {
  expect(sheet().queryByRole("alert")).toBeNull();
  expect(sheet().queryByRole("button", { name: "Retry" })).toBeNull();
  expect(sheet().queryByText(/Retry loading details/)).toBeNull();
};
const REQUESTED = "Requested. You'll get it when it's ready.";

beforeEach(() => {
  localStorage.clear();
  onlineManager.setOnline(true);
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  window.history.replaceState(null, "", "/");
});

describe.each(Object.entries(failures))("when %s", (_how, fail) => {
  it("a reload keeps the seasons and Request, and Request sends the chosen seasons", async () => {
    const now = await open("Made-up Show");
    fireEvent.click(season(1));
    fireEvent.click(season(3));
    season(3).focus();
    const box = season(3);
    for (const answer of [fail, fail, null, fail]) {
      now.fail = answer;
      await returnToApp(now);
      expect(ticked()).toEqual([false, true, false]);
      expect(document.activeElement).toBe(box);
      expect(sheet().getByRole<HTMLButtonElement>("button", { name: "Request" }).disabled).toBe(false);
      noError();
    }
    // Requesting loads the details again. That fails too, and the answer stays.
    await press("Request");
    expect(now.sent).toEqual([{ tmdb_id: 99, type: "series", seasons: [2] }]);
    expect(sheet().getByRole("status").textContent).toBe(REQUESTED);
    await returnToApp(now);
    expect(sheet().getByRole("status").textContent).toBe(REQUESTED);
    noError();
  });

  it("a first load shows the error and no request section, and Retry ends it", async () => {
    const now = await open("Made-up Show", fail);
    for (let failed = 1; failed <= 2; failed++) {
      expect(sheet().getAllByRole("alert")).toHaveLength(1);
      expect(sheet().queryByRole("checkbox")).toBeNull();
      expect(sheet().queryByRole("button", { name: "Request" })).toBeNull();
      if (failed === 2) now.fail = null;
      await press("Retry");
    }
    noError();
    expect(ticked()).toEqual([true, true, true]);
    expect(sheet().getByRole("button", { name: "Request" })).toBeTruthy();
  });
});

it("a movie keeps Request, and its text", async () => {
  const now = await open("Made-up Film");
  now.fail = broken;
  await returnToApp(now);
  expect(sheet().getByText("A made-up series.")).toBeTruthy();
  noError();
  await press("Request");
  expect(now.sent).toEqual([{ tmdb_id: 42, type: "movie" }]);
  expect(sheet().getByRole("status").textContent).toBe(REQUESTED);
});

it("a request that fails while the details cannot be loaded says so and keeps the seasons", async () => {
  const now = await open("Made-up Show");
  fireEvent.click(season(1));
  now.fail = broken;
  now.request = broken;
  await returnToApp(now);
  await press("Request");
  expect(sheet().getByRole("alert").textContent).toBe("It broke");
  expect(ticked()).toEqual([false, true, true]);
  expect(sheet().getByRole("button", { name: "Request" })).toBeTruthy();
});

it("a double press on Request sends one request while a reload fails", async () => {
  const now = await open("Made-up Show");
  now.fail = broken;
  await returnToApp(now);
  let letGo = () => {};
  const wait = new Promise<void>((resolve) => { letGo = resolve; });
  const answer = now.request;
  now.request = async (req) => { await wait; return answer(req); };
  const request = sheet().getByRole("button", { name: "Request" });
  fireEvent.click(request);
  await settle();
  fireEvent.click(request);
  letGo();
  await settle();
  expect(now.sent).toHaveLength(1);
  expect(sheet().getByRole("status").textContent).toBe(REQUESTED);
});

it("a title requested by someone else shows that after a later reload that works", async () => {
  const now = await open("Made-up Show");
  now.fail = broken;
  await returnToApp(now);
  now.fail = null;
  now.show = { ...show, requested: true };
  await returnToApp(now);
  expect(sheet().getByText("Already requested.")).toBeTruthy();
  expect(sheet().queryByRole("button", { name: "Request" })).toBeNull();
});

it("a viewer still cannot request after a failed reload", async () => {
  const now = await open("Made-up Show", null, "viewer");
  now.fail = broken;
  await returnToApp(now);
  expect(sheet().getByText(/cannot submit requests/)).toBeTruthy();
  expect(sheet().queryByRole("button", { name: "Request" })).toBeNull();
  expect(sheet().queryByRole("checkbox")).toBeNull();
});
