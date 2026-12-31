import { QueryClient, QueryClientProvider, focusManager, onlineManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fetchApi } from "./api";
import { type Handler, fakeApi, healthy, json, noContent, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// What a failed sign-in check does to the page that is open (#148).

const ann = { id: 1, name: "ann", role: "admin", auth_source: "local", ntfy_topic: "topic-of-ann", setup_state: "done" };
const bob = { ...ann, id: 2, name: "bob", ntfy_topic: "topic-of-bob" };
const NOT_CHECKED = "Couldn't check who is signed in, so nothing was sent. Try again.";
const NO_SERVER = "Can't reach the server. Check that the backend is running.";

const passing: Record<string, [Handler, string]> = {
  "the network fails": [() => { throw new TypeError("Failed to fetch"); }, NO_SERVER],
  "it answers 500": [() => json({ detail: "It broke" }, 500), "It broke"],
  "a proxy answers 503": [() => new Response("<h1>Unavailable</h1>", { status: 503 }), "API error"],
};
const other: Record<string, Handler> = {
  "403": () => json({ detail: "Not for you" }, 403),
  "404": () => json({ detail: "Not for you" }, 404),
  "a page instead of data": () => new Response("<h1>Not for you</h1>"),
};
const checks = ["/api/v1/auth/me", "/api/v1/auth/setup"];

/** Lets everything that is due happen. It counts turns, not time: on a busy machine a short wait is over too early. */
const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });
/** Lets the time run out for the checks that have a limit. */
let timeUp = async () => {};
/** A check that gets no answer, until `answer` is called. */
function silent(body: object) {
  let answer = async () => {};
  const handler: Handler = () =>
    new Promise((resolve) => {
      const before = answer;
      answer = async () => { await before(); resolve(json(body)); await settle(); };
    });
  return { handler, answer: () => answer() };
}
const field = (id: string) => document.getElementById(id) as HTMLInputElement;
const bar = () => document.querySelector(".sign-out-notice")?.textContent ?? null;
const menu = () => screen.queryByRole("navigation", { name: "Main navigation" });

async function returnToTab() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
}

/** The whole app. `now.fail` replaces the answers of single requests. */
async function open(path: string, user: object | null = ann, fail: Record<string, Handler> = {}, required = false) {
  const now = { user, fail, sent: () => [] as string[] };
  const answer = (route: string, normal: () => Response): Handler => (req) => (now.fail[route] ?? normal)(req);
  window.history.replaceState(null, "", path);
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": answer(checks[1], () => json({ required })),
    "GET /api/v1/auth/me": answer(checks[0], () => (now.user ? json(now.user) : unauthorized())),
    "POST /api/v1/auth/logout": () => noContent(),
    "PATCH /api/v1/auth/me/ntfy-topic": answer("PATCH /api/v1/auth/me/ntfy-topic", () => json(now.user)),
    "PUT /api/v1/setup": answer("PUT /api/v1/setup", () => json({ state: "checklist" })),
    "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    "GET /api/v1/quality-profiles": () => json({ items: [{ id: 1, name: "HD" }] }),
    "GET /api/v1/root-folders": () => json({ items: [{ id: 1, path: "/movies", accessible: true }] }),
    "GET /api/v1/indexers": () => json([]),
    "GET /api/v1/media-server/servers": () => json([]),
    "GET /api/v1/delay-profile": answer("/api/v1/delay-profile", () => json({ delay_minutes: 5, bypass_if_highest_quality: false })),
  });
  now.sent = () => api.calls.filter((call) => call.method !== "GET").map((call) => `${call.method} ${call.path}`);
  // Like a browser: a request that is given up ends at once.
  vi.stubGlobal("fetch", (input: string, init?: RequestInit) => {
    const { signal } = init ?? {};
    const givenUp = new Promise<never>((_, reject) => signal?.addEventListener("abort", () => reject(signal.reason)));
    return Promise.race([api.fetchMock(input, init), givenUp]);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
  await settle();
  await settle();
  return now;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  const limits: AbortController[] = [];
  vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
    expect(ms).toBe(10_000);
    const limit = new AbortController();
    limits.push(limit);
    return limit.signal;
  });
  timeUp = async () => {
    for (const limit of limits.splice(0)) limit.abort(new DOMException("Too late", "TimeoutError"));
    await settle();
  };
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
  window.history.replaceState(null, "", "/");
});

/** Every kind of page a check can hit: its address, a text field on it, who is signed in, first run or not. */
const pages: Record<string, [string, string, object | null, boolean]> = {
  "Add movie": ["/movies/add", "search-movie", ann, false],
  "a settings form": ["/settings/profiles", "dp-delay", ann, false],
  "the password form": ["/account", "current-password", ann, false],
  "a setup step": ["/setup/tmdb", "tmdb-api-key", { ...ann, setup_state: "guide" }, false],
  "the sign-in page": ["/", "name", null, false],
  "the sign-in page of setup": ["/setup", "name", null, false],
  "the first-run page": ["/", "name", null, true],
};

describe.each(Object.entries(pages))("%s", (_page, [path, id, user, required]) => {
  // The first-run page only asks whether setup is needed.
  const asked = required ? [checks[1]] : checks;
  const cases = asked.flatMap((check) => Object.keys(passing).map((how) => [check, how] as const));

  it.each(cases)("stays as it is when %s is asked again and %s", async (check, how) => {
    const [handler, message] = passing[how];
    const now = await open(path, user, {}, required);
    const input = field(id);
    const typed = input.type === "number" ? "42" : "typed";
    fireEvent.change(input, { target: { value: typed } });
    input.focus();
    const title = document.title;

    now.fail = { [check]: handler };
    for (let i = 0; i < 2; i++) {
      await returnToTab();
      expect(bar()).toBe(message);
      expect(screen.getByText(message).getAttribute("role")).toBe("alert");
      expect(field(id)).toBe(input);
      expect(document.activeElement).toBe(input);
      expect(input.value).toBe(typed);
      expect(document.title).toBe(title);
      expect(menu() !== null).toBe(user !== null && !path.startsWith("/setup"));
    }

    now.fail = {};
    await returnToTab();
    expect(bar()).toBeNull();
    expect(field(id)).toBe(input);
    expect(document.activeElement).toBe(input);
    expect(input.value).toBe(typed);
  });
});

describe("someone who is signed out", () => {
  it.each(["at once", "after a failed check"])("gets the sign-in page %s, and nothing of the page before it", async (when) => {
    const now = await open("/account");
    fireEvent.change(field("current-password"), { target: { value: "secret" } });
    if (when !== "at once") {
      now.fail = { [checks[0]]: passing["the network fails"][0] };
      await returnToTab();
      expect(field("current-password").value).toBe("secret");
    }
    now.fail = {};
    now.user = null;
    await returnToTab();
    screen.getByRole("heading", { name: "Sign in" });
    expect([bar(), menu(), field("current-password"), field("ntfy-topic")]).toEqual([null, null, null, null]);

    // A check that fails now must not bring the page back.
    now.fail = { [checks[0]]: passing["the network fails"][0] };
    await returnToTab();
    screen.getByRole("heading", { name: "Sign in" });
    expect([bar(), menu(), field("current-password"), field("ntfy-topic")]).toEqual([NO_SERVER, null, null, null]);
  });

  it("is not shown the page of the next user with anything of the last one", async () => {
    const now = await open("/account");
    fireEvent.change(field("current-password"), { target: { value: "secret" } });
    now.fail = { [checks[0]]: passing["the network fails"][0] };
    await returnToTab();
    now.fail = {};
    now.user = bob;
    await returnToTab();
    expect(window.location.pathname).toBe("/");
    fireEvent.click(screen.getByRole("link", { name: /Signed in as/ }));
    await settle();
    expect([bar(), field("current-password").value, field("ntfy-topic").value]).toEqual([null, "", "topic-of-bob"]);
  });
});

/** What a page can send: its address, what is typed first, the button, the request. */
const changes: Record<string, [string, Record<string, string>, string, string]> = {
  "the ntfy topic": ["/account", { "ntfy-topic": "typed" }, "Save", "PATCH /api/v1/auth/me/ntfy-topic"],
  "a linked account": ["/account", { "silo-password": "typed", "silo-name": "typed" }, "Link", "POST /api/v1/auth/me/silo-link"],
  "a password": ["/account", { "current-password": "typed" }, "Change password", "PATCH /api/v1/auth/me/password"],
  "a setting": ["/settings/profiles", { "dp-delay": "42" }, "Save", "PUT /api/v1/delay-profile"],
};

describe.each(Object.entries(changes))("changing %s while the check fails", (_what, [path, typed, name, request]) => {
  const noAnswer = { [checks[0]]: passing["it answers 500"][0] };
  const [id] = Object.keys(typed);
  async function openAndFail() {
    const now = await open(path, { ...ann, linkable_servers: [{ kind: "silo", name: "Silo", active: true }] });
    for (const [key, value] of Object.entries(typed)) fireEvent.change(field(key), { target: { value } });
    now.fail = noAnswer;
    await returnToTab();
    const press = async () => {
      fireEvent.click(within(field(id).closest("section")!).getByRole("button", { name }));
      await settle();
    };
    return { now, press };
  }

  it("sends nothing as long as nobody knows who is signed in", async () => {
    const { now, press } = await openAndFail();
    now.user = bob;
    for (let i = 0; i < 2; i++) {
      await press();
      expect(now.sent()).toEqual([]);
      screen.getByText(NOT_CHECKED);
      for (const [key, value] of Object.entries(typed)) expect(field(key).value).toBe(value);
    }
  });

  it("does not wait for ever for a check without an answer, and works when the server is back", async () => {
    const { now, press } = await openAndFail();
    const check = silent(ann);
    now.fail = { [checks[0]]: check.handler };
    for (let i = 0; i < 2; i++) {
      await press();
      expect(screen.queryByText(NOT_CHECKED)).toBeNull();
      await timeUp();
      screen.getByText(NOT_CHECKED);
      expect(bar()).toBe(NO_SERVER);
      for (const [key, value] of Object.entries(typed)) expect(field(key).value).toBe(value);
    }
    // The checks that were given up answer after all.
    await check.answer();
    expect(now.sent()).toEqual([]);
    expect(bar()).toBe(NO_SERVER);
    now.fail = {};
    await press();
    expect(now.sent()).toEqual([request]);
    expect(bar()).toBeNull();
  });

  it("sends nothing when someone else signed in while it waited", async () => {
    const { now, press } = await openAndFail();
    const check = silent(bob);
    now.fail = { [checks[0]]: check.handler };
    await press();
    await check.answer();
    expect(now.sent()).toEqual([]);
    screen.getByRole("link", { name: "Signed in as bob" });
    await timeUp();
    screen.getByRole("link", { name: "Signed in as bob" });
    expect(bar()).toBeNull();
  });

  it("asks again, and sends it once when it is still the same user", async () => {
    const { now, press } = await openAndFail();
    now.fail = {};
    await press();
    expect(now.sent()).toEqual([request]);
    expect(bar()).toBeNull();
  });

  it.each([["someone else", bob], ["nobody", null]])("asks again, and sends nothing when it is %s", async (_who, user) => {
    const { now, press } = await openAndFail();
    now.fail = {};
    now.user = user;
    await press();
    expect(now.sent()).toEqual([]);
    expect(field(id)).toBeNull();
    expect(screen.queryByRole("link", { name: user ? "Signed in as bob" : /Signed in as/ }) !== null).toBe(user !== null);
  });

  it("does not rely on a check that started before someone else signed in", async () => {
    const { now, press } = await openAndFail();
    let answer = () => {};
    const before = json(now.user);
    now.fail = { [checks[0]]: () => new Promise((resolve) => (answer = () => resolve(before))) };
    await returnToTab();
    now.fail = {};
    now.user = bob;
    await press();
    answer();
    await settle();
    expect(now.sent()).toEqual([]);
    screen.getByRole("link", { name: "Signed in as bob" });
  });
});

it("still loads while the check fails", async () => {
  const now = await open("/settings/profiles");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  now.fail["/api/v1/delay-profile"] = () => json({ delay_minutes: 7, bypass_if_highest_quality: false });
  await returnToTab();
  expect(field("dp-delay").value).toBe("7");
});

it("still signs out while the check fails", async () => {
  const now = await open("/account");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  fireEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "Sign out" }));
  await settle();
  expect(now.sent()).toEqual(["POST /api/v1/auth/logout"]);
});

it("sends two changes that are made at once after one failed check", async () => {
  const now = await open("/account");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  now.fail = {};
  fireEvent.click(within(field("ntfy-topic").closest("section")!).getByRole("button", { name: "Save" }));
  fireEvent.click(screen.getByRole("button", { name: "Change password" }));
  await settle();
  // In the order they were made: the last one must win when both are about the same thing.
  expect(now.sent()).toEqual([changes["the ntfy topic"][3], changes["a password"][3]]);
});

describe("an answer that is written into the signed-in user while the check fails", () => {
  /** Someone else signs in in another tab and the check fails, while a save is still running. */
  async function saveAndFail(now: Awaited<ReturnType<typeof open>>, route: string, body: object) {
    const save = silent(body);
    now.fail = { [route]: save.handler };
    const finish = async () => {
      now.fail = { [checks[0]]: silent(bob).handler };
      await save.answer();
    };
    return {
      finish,
      failCheck: async () => {
        now.user = bob;
        now.fail[checks[0]] = passing["it answers 500"][0];
        await returnToTab();
        expect(bar()).toBe("It broke");
      },
    };
  }

  const linkable = { ...ann, linkable_servers: [{ kind: "silo", name: "Silo", active: true }] };
  it.each([["someone else", bob], ["the same user", linkable]])("does not count as a check: a saved topic, then it is %s", async (_who, user) => {
    const now = await open("/account", linkable);
    const topic = field("ntfy-topic");
    const { failCheck, finish } = await saveAndFail(now, "PATCH /api/v1/auth/me/ntfy-topic", { ...ann, ntfy_topic: "typed-on-server" });
    fireEvent.change(topic, { target: { value: "typed" } });
    fireEvent.click(within(topic.closest("section")!).getByRole("button", { name: "Save" }));
    await settle();
    await failCheck();
    const notice = document.querySelector(".sign-out-notice");
    await finish();
    // Shown at once, on the same page, and the message stays: it is not read out again.
    expect(document.querySelector(".sign-out-notice")).toBe(notice);
    expect(field("ntfy-topic")).toBe(topic);
    expect(topic.value).toBe("typed-on-server");
    within(topic.closest("section")!).getByText("Saved.");
    expect(bar()).toBe("It broke");

    for (const id of ["silo-name", "silo-password"]) fireEvent.change(field(id), { target: { value: "typed" } });
    const link = async () => {
      fireEvent.click(within(field("silo-name").closest("section")!).getByRole("button", { name: "Link" }));
      await settle();
    };
    await link();
    await timeUp();
    screen.getByText(NOT_CHECKED);
    expect(now.sent()).toEqual([changes["the ntfy topic"][3]]);
    now.fail = {};
    now.user = user;
    await link();
    expect(now.sent()).toEqual([changes["the ntfy topic"][3], ...(user === linkable ? [changes["a linked account"][3]] : [])]);
    expect(field("silo-name") !== null).toBe(user === linkable);
    expect(bar()).toBeNull();
  });

  it("does not count as a check: a setup step", async () => {
    const now = await open("/setup/tmdb", { ...ann, setup_state: "guide" });
    const { failCheck, finish } = await saveAndFail(now, "PUT /api/v1/setup", { state: "checklist" });
    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await settle();
    await failCheck();
    await finish();
    expect(window.location.pathname).toBe("/");
    expect(bar()).toBe("It broke");
    const change = fetchApi("/api/v1/delay-profile", { method: "PUT" }).catch((err: Error) => err.message);
    await settle();
    await timeUp();
    expect(await change).toBe(NOT_CHECKED);
    expect(now.sent()).toEqual(["PUT /api/v1/setup"]);
  });
});

it("refuses two changes that wait for the same check without an answer", async () => {
  const now = await open("/account");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  now.fail = { [checks[0]]: silent(ann).handler };
  fireEvent.click(within(field("ntfy-topic").closest("section")!).getByRole("button", { name: "Save" }));
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "Change password" }));
  await settle();
  await timeUp();
  expect(screen.getAllByText(NOT_CHECKED)).toHaveLength(2);
  expect(now.sent()).toEqual([]);
});

it("refuses everything that waits when the network goes and a new check cannot start", async () => {
  const now = await open("/settings/profiles");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  now.fail = { [checks[0]]: silent(ann).handler };
  const refused: string[] = [];
  // Like the player, which also reports its position while offline.
  const report = (path: string) => void fetchApi(path, { method: "POST" }).catch((err: Error) => refused.push(err.message));
  report("/api/v1/play/1/progress");
  await settle();
  act(() => onlineManager.setOnline(false));
  report("/api/v1/play/1/stop");
  await settle();
  expect(refused).toEqual([NOT_CHECKED, NOT_CHECKED]);
  expect(now.sent()).toEqual([]);
});

it.each([["the same user", ann], ["someone else", bob]])("asks before it sends what was saved offline after a failed check: %s", async (_who, user) => {
  const now = await open("/settings/profiles");
  now.fail = { [checks[0]]: passing["the network fails"][0] };
  await returnToTab();
  act(() => onlineManager.setOnline(false));
  fireEvent.click(within(field("dp-delay").closest("section")!).getByRole("button", { name: "Save" }));
  await settle();
  now.fail = {};
  now.user = user;
  expect(now.sent()).toEqual([]);
  act(() => onlineManager.setOnline(true));
  await settle();
  expect(now.sent()).toEqual(user === ann ? [changes["a setting"][3]] : []);
  expect(bar()).toBeNull();
});

it("signs out while a change waits for a check, and does not send the change", async () => {
  const now = await open("/settings/profiles");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  const check = silent(ann);
  now.fail = { [checks[0]]: check.handler };
  fireEvent.click(within(field("dp-delay").closest("section")!).getByRole("button", { name: "Save" }));
  await settle();
  now.user = null;
  fireEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "Sign out" }));
  await settle();
  await check.answer();
  await timeUp();
  expect(now.sent()).toEqual(["POST /api/v1/auth/logout"]);
  expect(field("name")).not.toBeNull();
});

it("takes the message away on returning to the tab, also when the check before that got no answer", async () => {
  const now = await open("/settings/profiles");
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  now.fail = { [checks[0]]: silent(ann).handler };
  await returnToTab();
  await timeUp();
  expect(bar()).toBe(NO_SERVER);
  now.fail = {};
  await returnToTab();
  expect(bar()).toBeNull();
});

it.each([["nothing has failed", false], ["the first check failed", true]])("sets no limit for a check when %s", async (_when, failed) => {
  const now = await open("/settings/profiles", ann, failed ? { [checks[0]]: passing["the network fails"][0] } : {});
  const check = silent(ann);
  now.fail = { [checks[0]]: check.handler };
  await returnToTab();
  await timeUp();
  expect([bar(), screen.queryByText(NO_SERVER)]).toEqual([null, null]);
  await check.answer();
  expect(field("dp-delay")).not.toBeNull();
});

it("keeps the settings of an admin who was made a member until a check is answered, and then takes them away", async () => {
  const now = await open("/settings/profiles");
  now.user = { ...ann, role: "requester" };
  now.fail = { [checks[0]]: passing["it answers 500"][0] };
  await returnToTab();
  expect(field("dp-delay")).not.toBeNull();
  now.fail = {};
  await returnToTab();
  expect(field("dp-delay")).toBeNull();
});

describe("a check that did get another answer", () => {
  it.each(checks.flatMap((check) => Object.keys(other).map((how) => [check, how] as const)))(
    "takes the page away as before: %s, %s",
    async (check, how) => {
      const now = await open("/account");
      now.fail = { [check]: other[how] };
      await returnToTab();
      expect(field("current-password")).toBeNull();
      expect(bar()).toBeNull();
      expect(document.querySelectorAll('.shell-outlet > [role="alert"]')).toHaveLength(1);
    },
  );
});

describe("a first check that fails", () => {
  it.each(["/account", "/setup/tmdb"].flatMap((path) => checks.map((check) => [path, check])))(
    "shows only the message on %s: %s",
    async (path, check) => {
      await open(path, ann, { [check]: passing["the network fails"][0] });
      expect(screen.getAllByText(NO_SERVER)).toHaveLength(1);
      expect([bar(), menu()]).toEqual([null, null]);
      expect(document.querySelectorAll("input, form")).toHaveLength(0);
    },
  );
});

it("gives a member no settings while the check fails", async () => {
  const now = await open("/settings/profiles", { ...ann, role: "requester" });
  const before = document.querySelector(".shell-outlet")!.textContent;
  now.fail = { [checks[0]]: passing["the network fails"][0] };
  await returnToTab();
  expect(bar()).toBe(NO_SERVER);
  expect(field("dp-delay")).toBeNull();
  expect(document.querySelector(".shell-outlet")!.textContent).toBe(before);
});
