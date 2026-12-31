import { QueryClient, QueryClientProvider, focusManager, onlineManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// Another tab can sign in someone else while a page is still open: a change made on it is not theirs (#156).

const REFUSED = "Someone else is signed in now. Nothing was saved.";
const REQUESTED = "Requested. You'll get it when it's ready.";
const NAMES: Record<number, string> = { 1: "ann", 2: "bob" };

/** Lets everything that is due happen. It counts turns, not time. */
const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });
async function returnToTab() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
}
const enter = (id: string, value: string) =>
  fireEvent.change(document.getElementById(id)!, { target: { value } });
const press = (name: string, within_: HTMLElement = document.body) =>
  fireEvent.click(within(within_).getByRole("button", { name }));
const panel = (name: string) => screen.getByRole("heading", { name }).closest("section")!;

const title = (type: string) => ({
  tmdb_id: 603, type, name: "The Matrix", year: 1999, overview: "", poster_path: null, in_library: null, requested: false,
  origin_country: null, seasons: type === "movie" ? [] : [1, 2].map((n) => ({ season_number: n, episode_count: 8, name: `Season ${n}` })),
});
const link = (kind: string, name: string) => ({
  path: "/account",
  prepare: () => { enter(`${kind}-name`, "typed-by-ann"); enter(`${kind}-password`, "secret-of-ann"); },
  send: () => press("Link", panel(`${name} account`)),
  request: `POST /api/v1/auth/me/${kind}-link`, body: { username: "typed-by-ann", password: "secret-of-ann" } as unknown, done: "Linked.",
});
const unlink = (kind: string, name: string) => ({
  path: "/account", linked: true, prepare: () => {}, send: () => press("Unlink", panel(`${name} account`)),
  request: `DELETE /api/v1/auth/me/${kind}-link`, body: undefined as unknown, done: "Unlinked.",
});
const request = (path: string, type: string, seasons?: number[]) => ({
  path, prepare: () => {}, send: () => press("Request"),
  request: "POST /api/v1/requests", body: { tmdb_id: 603, type, ...(seasons && { seasons }) } as unknown, done: REQUESTED,
});
const searchFirst = { prepare: async () => { enter("search-movie", "matrix"); press("Search"); await settle(); } };
const openSheet = {
  prepare: async () => { fireEvent.click(document.querySelector(".phone-poster-card")!); await settle(); },
};

/** Every page that sends one of the three changes. */
const changes: Record<string, ReturnType<typeof link> & { linked?: boolean; prepare: () => void | Promise<void> }> = {
  "Link Silo": link("silo", "Silo"),
  "Link Jellyfin": link("jellyfin", "Jellyfin"),
  "Unlink Silo": unlink("silo", "Silo"),
  "Unlink Jellyfin": unlink("jellyfin", "Jellyfin"),
  "a movie request": request("/discover/movie/603", "movie"),
  "a series request": { ...request("/discover/series/603", "series", [2]), prepare: () => { fireEvent.click(screen.getByLabelText(/Season 1/)); } },
  "a movie request on the Add page": { ...request("/movies/add", "movie"), ...searchFirst },
  "a series request on the Add page": { ...request("/series/add", "series"), ...searchFirst },
  "a request on the phone": { ...request("/m/discover", "movie"), ...openSheet },
};

/** The whole app on the page of a change. `now.user` is who the server says is signed in, for every tab. */
async function open({ path, prepare, request: changeRoute, linked = false }: (typeof changes)[string]) {
  const now = {
    user: 1 as number | null,
    fail: false,
    /** Holds back the answers of the sign-in check, or of the change. */
    check: undefined as Promise<void> | undefined,
    change: undefined as Promise<void> | undefined,
    /** What was carried out, and for whom. */
    done: [] as { user: string; body: unknown }[],
    answer: () => json({ request: { status: "requested", stage: "approved", name: "The Matrix" }, already_available: false }),
  };
  const me = (id: number) => ({
    id, name: NAMES[id], role: "requester", auth_source: "local", ntfy_topic: null, silo_linked: linked, jellyfin_linked: linked,
    linkable_servers: [{ kind: "silo", name: "Silo", active: true }, { kind: "jellyfin", name: "Jellyfin", active: false }],
  });
  // Like the real server: it knows only the session, which every tab shares, and refuses before it does anything.
  const change: Handler = async (req) => {
    const user = now.user;
    if (user === null) return unauthorized();
    const from = req.headers.get("X-Page-User");
    if (from !== null && from !== String(user)) return json({ detail: REFUSED }, 409);
    const answer = now.answer();
    if (answer.ok) now.done.push({ user: NAMES[user], body: req.body });
    await now.change;
    return answer;
  };
  window.history.replaceState(null, "", path);
  const row = () => json({ items: [title("movie")], page: 1, total_pages: 1 });
  const { calls } = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": async () => {
      const { user, fail } = now;
      await now.check;
      if (fail) return json({ detail: "It broke" }, 500);
      return user === null ? unauthorized() : json(me(user));
    },
    "PATCH /api/v1/auth/me/password": () => new Response(null, { status: 204 }),
    "GET /api/v1/search/metadata": () => json([{ ...title("movie"), in_library: false }]),
    ...Object.fromEntries(["movie", "series"].map((t) => [`GET /api/v1/discover/title/${t}/603`, () => json(title(t))])),
    ...Object.fromEntries(["trending", "popular-movies", "popular-series", "upcoming-movies", "on-the-air"].map((r) => [`GET /api/v1/discover/${r}`, row])),
    [changeRoute]: change,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
  await settle();
  await settle();
  await prepare();
  const sent = () => calls.filter((call) => call.method !== "GET");
  return { now, client, calls, sent };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
  window.history.replaceState(null, "", "/");
});

const typedByAnn = () =>
  [document.body.textContent, ...[...document.querySelectorAll("input")].map((input) => input.value)]
    .some((text) => /typed-by-ann|secret-of-ann/.test(text ?? ""));

describe.each(Object.entries(changes))("%s", (_what, change) => {
  /** The first page of Bob, without anything of Ann. */
  const expectBobsPage = async (client: QueryClient) => {
    expect(client.getQueryData<{ name: string }>(["auth-me"])?.name).toBe("bob");
    expect(window.location.pathname).toBe(change.path.startsWith("/m/") ? "/m/discover" : "/");
    expect(screen.queryByText(change.done)).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(typedByAnn()).toBe(false);
  };

  it("is refused when someone else signed in, says so, and then shows their page", async () => {
    const { now, client } = await open(change);
    now.user = 2;
    let answer = () => {};
    now.check = new Promise((resolve) => (answer = resolve));
    // Twice: the page of Ann is still there.
    for (let i = 0; i < 2; i++) {
      if (change.done === "Linked.") await change.prepare();
      change.send();
      await settle();
      screen.getByText(REFUSED);
      expect(screen.queryByText(change.done)).toBeNull();
      expect([...document.querySelectorAll("input")].map((input) => input.value)).not.toContain("secret-of-ann");
    }
    answer();
    await settle();
    expect(now.done).toEqual([]);
    await expectBobsPage(client);
  });

  it("is refused when it waited for the network and someone else signed in meanwhile", async () => {
    const { now, client, sent } = await open(change);
    act(() => onlineManager.setOnline(false));
    change.send();
    await settle();
    expect(sent()).toEqual([]);
    now.user = 2;
    act(() => onlineManager.setOnline(true));
    await settle();
    expect(sent()).toHaveLength(1);
    expect(now.done).toEqual([]);
    await expectBobsPage(client);
  });

  it("is carried out once when it waited for the network and the user is still the same", async () => {
    const { now } = await open(change);
    act(() => onlineManager.setOnline(false));
    change.send();
    await settle();
    act(() => onlineManager.setOnline(true));
    await settle();
    expect(now.done).toEqual([{ user: "ann", body: change.body }]);
    screen.getByText(change.done);
  });

  it("belongs to the user whose page is on the screen, also when the next one is known already", async () => {
    const { now, client } = await open(change);
    now.user = 2;
    act(() => {
      client.setQueryData(["auth-me"], (old: object) => ({ ...old, id: 2, name: "bob" }));
      // React has not drawn Bob's page yet.
      change.send();
    });
    await settle();
    expect(now.done).toEqual([]);
    await expectBobsPage(client);
  });

  it("leaves the page, and sends nothing more, while nobody can say who is signed in after a refusal", async () => {
    const { now, sent } = await open(change);
    now.user = 2;
    now.fail = true;
    change.send();
    await settle();
    screen.getByText(REFUSED);
    expect(window.location.pathname).toBe(change.path);
    if (change.done === "Linked.") await change.prepare();
    change.send();
    await settle();
    screen.getByText("Couldn't check who is signed in, so nothing was sent. Try again.");
    expect(sent()).toHaveLength(1);
    expect(now.done).toEqual([]);
  });

  it("does not report to the next user that it worked", async () => {
    const { now, client } = await open(change);
    let answer = () => {};
    now.change = new Promise((resolve) => (answer = resolve));
    change.send();
    await settle();
    now.user = 2;
    await returnToTab();
    answer();
    await settle();
    expect(now.done).toEqual([{ user: "ann", body: change.body }]);
    await expectBobsPage(client);
  });

  it("shows the sign-in page when nobody is signed in any more", async () => {
    const { now } = await open(change);
    now.user = null;
    change.send();
    await settle();
    expect(now.done).toEqual([]);
    await returnToTab();
    screen.getByRole("button", { name: "Sign in" });
    expect(typedByAnn()).toBe(false);
  });

  it("keeps the page when it is refused for another reason", async () => {
    const { now } = await open(change);
    now.answer = () => json({ detail: "Ask an admin." }, 409);
    change.send();
    await settle();
    screen.getByText("Ask an admin.");
    expect(window.location.pathname).toBe(change.path);
  });
});

it("names the user for these changes only", async () => {
  const { calls } = await open(changes["Link Silo"]);
  enter("current-password", "old");
  press("Change password");
  await settle();
  changes["Link Silo"].send();
  await settle();
  const named = calls.filter((call) => call.headers.has("X-Page-User")).map((call) => `${call.method} ${call.path}`);
  expect(named).toEqual(["POST /api/v1/auth/me/silo-link"]);
  expect(calls.some((call) => call.path === "/api/v1/auth/me/password")).toBe(true);
});
