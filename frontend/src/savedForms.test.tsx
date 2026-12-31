import { QueryClient, QueryClientProvider, focusManager, onlineManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import AccountPage from "./account/AccountPage";
import DelayProfileSection from "./settings/DelayProfileSection";
import IndexersSection from "./settings/IndexersSection";
import NotificationsSection from "./settings/NotificationsSection";
import RequestsSection from "./settings/RequestsSection";
import { type FakeRequest, type Handler, fakeApi, healthy, json, noContent, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// The five forms that show saved values (#152). Each one is described once, and every rule is checked for all.

type Values = Record<string, string | boolean>;
type Saved = Record<string, unknown>;

interface Form {
  page: ReactElement;
  /** Where the values come from, and where they are saved. */
  get: string;
  save: string;
  /** Saved record number n. No two numbers have a value in common. */
  record: (n: number) => Saved;
  /** What the form shows for a record: the id of each field and its value. */
  shows: (saved: Saved) => Values;
  /** Something a user could enter in a field. */
  entry: (id: string, n: number) => string | boolean;
  /** What Save sends for what is on the screen. */
  body: (shown: Values) => unknown;
  /** What the server makes of it. */
  stores: (saved: Saved, body: never) => Saved;
  /** True when Save must send nothing. */
  refuses?: (shown: Values) => boolean;
  /** The request of the Clear button, and what it does. */
  clear?: { request: string; body: unknown; stores: (saved: Saved) => Saved };
}

const tidy = (url: string) => url.trim().replace(/\/+$/, "");
const me = { id: 1, name: "ann", role: "admin", auth_source: "local", linkable_servers: [{ kind: "silo", name: "Silo", active: true }] };
const numbers = ["movie_quality_profile_id", "movie_root_folder_id", "series_quality_profile_id", "series_root_folder_id"];
const idOf = (key: string) => key.replace(/_id$/, "").replace(/_/g, "-");

const forms: Record<string, Form> = {
  "Delay profile": {
    page: <DelayProfileSection />,
    get: "/api/v1/delay-profile",
    save: "PUT /api/v1/delay-profile",
    record: (n) => ({ delay_minutes: n, bypass_if_highest_quality: n % 2 === 0, updated_at: "2026-01-01T00:00:00Z" }),
    shows: (s) => ({ "dp-delay": String(s.delay_minutes), "dp-bypass": s.bypass_if_highest_quality as boolean }),
    entry: (id, n) => (id === "dp-bypass" ? n % 2 === 0 : n % 7 === 0 ? "" : `0${n}`),
    body: (v) => ({ delay_minutes: Number(v["dp-delay"]), bypass_if_highest_quality: v["dp-bypass"] }),
    stores: (saved, body) => ({ ...saved, ...(body as Saved) }),
    refuses: (v) => v["dp-delay"] === "",
  },
  "FlareSolverr address": {
    page: <IndexersSection />,
    get: "/api/v1/settings/indexers.flaresolverr_url",
    save: "PUT /api/v1/settings/indexers.flaresolverr_url",
    record: (n) => ({ key: "indexers.flaresolverr_url", value: n % 5 === 0 ? null : `http://saved-${n}`, secret: false, is_set: n % 5 !== 0 }),
    shows: (s) => ({ "flaresolverr-url": (s.value as string | null) ?? "" }),
    entry: (_id, n) => (n % 7 === 0 ? `typed-${n}` : `http://typed-${n}`),
    body: (v) => ({ value: String(v["flaresolverr-url"]).trim() }),
    stores: (saved, body: { value: string }) => ({ ...saved, value: body.value, is_set: true }),
    refuses: (v) => !String(v["flaresolverr-url"]).trim().startsWith("http://"),
    clear: {
      request: "DELETE /api/v1/settings/indexers.flaresolverr_url",
      body: undefined,
      stores: (saved) => ({ ...saved, value: null, is_set: false }),
    },
  },
  "ntfy server and App URL": {
    page: <NotificationsSection />,
    get: "/api/v1/notifications/settings",
    save: "PUT /api/v1/notifications/settings",
    record: (n) => ({ ntfy_base_url: `http://ntfy-${n}`, app_url: `http://app-${n}` }),
    shows: (s) => ({ "ntfy-base-url": s.ntfy_base_url as string, "app-url": s.app_url as string }),
    entry: (id, n) => (id === "app-url" && n % 7 === 0 ? "" : `http://${id}-typed-${n}/`),
    body: (v) => ({ ntfy_base_url: v["ntfy-base-url"], app_url: v["app-url"] }),
    stores: (_saved, body: { ntfy_base_url: string; app_url: string }) => ({
      ntfy_base_url: tidy(body.ntfy_base_url), app_url: tidy(body.app_url),
    }),
  },
  "Requests defaults": {
    page: <RequestsSection />,
    get: "/api/v1/requests/settings",
    save: "PUT /api/v1/requests/settings",
    record: (n) => ({ ...Object.fromEntries(numbers.map((key) => [key, n])), series_monitor: ["future", "pilot"][n % 2] }),
    shows: (s) => ({
      ...Object.fromEntries(numbers.map((key) => [idOf(key), String(s[key] ?? "")])),
      "series-monitor": s.series_monitor as string,
    }),
    entry: (id, n) => (id === "series-monitor" ? ["all", "missing", "none"][n % 3] : n % 7 === 0 ? "" : String(20 + (n % 9))),
    body: (v) => ({
      ...Object.fromEntries(numbers.map((key) => [key, v[idOf(key)] === "" ? null : Number(v[idOf(key)])])),
      series_monitor: v["series-monitor"],
    }),
    stores: (_saved, body) => body as Saved,
  },
  "ntfy topic": {
    page: <AccountPage />,
    get: "/api/v1/auth/me",
    save: "PATCH /api/v1/auth/me/ntfy-topic",
    record: (n) => ({ ...me, ntfy_topic: n % 5 === 0 ? null : `saved-${n}` }),
    shows: (s) => ({ "ntfy-topic": (s.ntfy_topic as string | null) ?? "" }),
    entry: (_id, n) => (n % 7 === 0 ? `not good ${n}` : ` typed-${n}`),
    body: (v) => ({ ntfy_topic: String(v["ntfy-topic"]).trim(), user_id: me.id }),
    stores: (saved, body: { ntfy_topic: string }) => ({ ...saved, ntfy_topic: body.ntfy_topic }),
    refuses: (v) => !/^[\w-]{1,64}$/.test(String(v["ntfy-topic"]).trim()),
    clear: {
      request: "PATCH /api/v1/auth/me/ntfy-topic",
      body: { ntfy_topic: null, user_id: me.id },
      stores: (saved) => ({ ...saved, ntfy_topic: null }),
    },
  },
};

const REFUSED = "The made-up server does not accept this.";
const OTHER_USER = "Someone else is signed in now. Nothing was saved.";
const el = (id: string) => document.getElementById(id) as HTMLInputElement;
/** Lets everything that is due happen. It counts turns, not time: on a busy machine a short wait is over too early. */
const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

async function returnToTab() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
}

function enter(id: string, value: string | boolean) {
  if (typeof value === "string") fireEvent.change(el(id), { target: { value } });
  else if (el(id).checked !== value) fireEvent.click(el(id));
}

/** A server that saves what it gets. `hold` makes the next answer wait. */
function server(form: Form) {
  const now = { saved: form.record(1), reachable: true, refuse: false, lists: Array.from({ length: 30 }, (_, i) => i + 1) };
  const gates: Partial<Record<"get" | "save", Promise<void>>> = {};
  const pass = async (which: "get" | "save") => {
    const gate = gates[which];
    delete gates[which];
    await gate;
  };
  const hold = (which: "get" | "save") => {
    let release = () => {};
    gates[which] = new Promise((resolve) => (release = resolve));
    return async () => {
      release();
      await settle();
    };
  };
  /** Every save that arrives, also one that is refused or still waits for its answer. */
  const received: unknown[] = [];
  const write = async (req: FakeRequest, store: () => Saved) => {
    received.push(req.body);
    await pass("save");
    if (now.refuse) return json({ detail: REFUSED }, 422);
    now.saved = store();
    if (req.method === "DELETE") return noContent();
    if (req.path !== "/api/v1/auth/me/ntfy-topic") return json(now.saved);
    // The real answer is the user without the servers.
    const { linkable_servers: _, ...user } = now.saved;
    return json(user);
  };
  const isClear = (req: FakeRequest) => JSON.stringify(req.body) === JSON.stringify(form.clear?.body);
  const routes: Record<string, Handler> = {
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(me),
    "GET /api/v1/indexers": () => json([]),
    "GET /api/v1/notifications/channels": () => json({ items: [] }),
    "GET /api/v1/quality-profiles": () => json({ items: now.lists.map((id) => ({ id, name: `Profile ${id}` })) }),
    "GET /api/v1/root-folders": () => json({ items: now.lists.map((id) => ({ id, path: `/folder-${id}` })) }),
    [`GET ${form.get}`]: async () => {
      // What the server knew when it was asked, also if the answer is slow.
      const answer = now.saved;
      await pass("get");
      if (!now.reachable) throw new TypeError("Failed to fetch");
      return json(answer);
    },
    ...(form.clear && { [form.clear.request]: (req: FakeRequest) => write(req, () => form.clear!.stores(now.saved)) }),
    [form.save]: (req) =>
      write(req, () => (form.clear && isClear(req) ? form.clear.stores(now.saved) : form.stores(now.saved, req.body as never))),
  };
  return { now, hold, received, routes };
}

async function open(form: Form, extra: Record<string, Handler> = {}) {
  const made = server(form);
  const api = fakeApi({ ...made.routes, ...extra });
  const queries = newClient();
  const app = (page: ReactElement | null) => (
    <QueryClientProvider client={queries}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(app(form.page));
  await settle();
  const leaveAndReturn = async () => {
    rerender(app(null));
    rerender(app(form.page));
    await settle();
  };
  const ids = Object.keys(form.shows(form.record(1)));
  const panel = () => within(el(ids[0]).closest("section")!);
  const button = (name: string) => panel().queryByRole<HTMLButtonElement>("button", { name });
  const press = async (name: string) => {
    fireEvent.click(button(name)!);
    await settle();
  };
  const shown = () => Object.fromEntries(ids.map((id) => [id, el(id).type === "checkbox" ? el(id).checked : el(id).value]));
  return { ...made, api, queries, ids, panel, button, press, shown, leaveAndReturn };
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
});

describe.each(Object.entries(forms))("%s", (_name, form) => {
  const { record, shows } = form;
  const everyId = Object.keys(shows(record(1)));

  it("shows the newest saved values while nobody has changed the form", async () => {
    const { now, ids, shown } = await open(form);
    expect(shown()).toEqual(shows(record(1)));
    await userEvent.click(document.querySelector(`label[for="${ids[0]}"]`)!);
    expect(document.activeElement).toBe(el(ids[0]));
    now.saved = record(2);
    await returnToTab();
    expect(shown()).toEqual(shows(record(2)));
  });

  it.each(everyId)("keeps what is entered in %s, and the rest as it was, when other values load", async (id) => {
    const { now, queries, shown } = await open(form);
    enter(id, form.entry(id, 2));
    const mine = { ...shows(record(1)), [id]: form.entry(id, 2) };
    expect(shown()).toEqual(mine);
    now.saved = record(3);
    await returnToTab();
    expect(shown()).toEqual(mine);
    now.saved = record(4);
    await act(() => queries.invalidateQueries());
    expect(shown()).toEqual(mine);
  });

  it("stays the user's when a value is changed and changed back", async () => {
    const { now, ids, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    enter(ids[0], shows(record(1))[ids[0]]);
    now.saved = record(2);
    await returnToTab();
    expect(shown()).toEqual(shows(record(1)));
  });

  it("sends what is on the screen, shows what was saved and then follows the server again", async () => {
    const { now, ids, panel, press, received, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    now.saved = record(3);
    await returnToTab();
    const before = shown();
    await press("Save");
    expect(received).toEqual([form.body(before)]);
    expect(shown()).toEqual(shows(form.stores(record(3), form.body(before) as never)));
    panel().getByText("Saved.");

    now.saved = record(4);
    await returnToTab();
    expect(shown()).toEqual(shows(record(4)));
    enter(ids[0], form.entry(ids[0], 5));
    expect(panel().queryByText("Saved.")).toBeNull();
  });

  it("shows what was saved at once, while the values still load again", async () => {
    const { ids, hold, press, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    const before = shown();
    hold("get");
    await press("Save");
    expect(shown()).toEqual(shows(form.stores(record(1), form.body(before) as never)));
  });

  it("shows what was saved, also when the values cannot be loaded again", async () => {
    const { now, ids, press, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    const before = shown();
    now.reachable = false;
    await press("Save");
    expect(shown()).toEqual(shows(form.stores(record(1), form.body(before) as never)));
  });

  it("does not go back to an older answer that comes after the save", async () => {
    const { ids, hold, press, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    const release = hold("get");
    await returnToTab();
    const before = shown();
    await press("Save");
    await release();
    expect(shown()).toEqual(shows(form.stores(record(1), form.body(before) as never)));
  });

  it("keeps everything after a save that fails", async () => {
    const { now, ids, panel, press, shown } = await open(form);
    for (const id of ids) enter(id, form.entry(id, 2));
    const before = shown();
    now.refuse = true;
    await press("Save");
    panel().getByText(REFUSED);
    expect(panel().queryByText("Saved.")).toBeNull();
    now.saved = record(3);
    await returnToTab();
    expect(shown()).toEqual(before);
  });

  it("does not change while a save of the untouched form runs, nor when it then fails", async () => {
    const { now, hold, press, received, shown } = await open(form);
    const release = hold("save");
    await press("Save");
    now.saved = record(2);
    await returnToTab();
    expect(shown()).toEqual(shows(record(1)));
    now.refuse = true;
    await release();
    expect(shown()).toEqual(shows(record(1)));
    expect(received).toEqual([form.body(shows(record(1)))]);
  });

  it("shows what was saved when the user left and came back while the save was running", async () => {
    const { ids, hold, press, leaveAndReturn, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    const before = shown();
    const release = hold("save");
    await press("Save");
    await leaveAndReturn();
    expect(shown()).toEqual(shows(record(1)));
    await release();
    expect(shown()).toEqual(shows(form.stores(record(1), form.body(before) as never)));
  });

  it("takes Saved. away when the next save fails", async () => {
    const { now, panel, press } = await open(form);
    await press("Save");
    panel().getByText("Saved.");
    now.refuse = true;
    await press("Save");
    expect(panel().queryByText("Saved.")).toBeNull();
  });

  it("stays on the page, with the cursor in it, when loading again fails", async () => {
    const { now, ids, shown } = await open(form);
    const field = el(ids[0]);
    field.focus();
    enter(ids[0], form.entry(ids[0], 2));
    const before = shown();
    now.reachable = false;
    await returnToTab();
    expect(shown()).toEqual(before);
    expect(document.activeElement).toBe(field);
  });

  it("is not shown before anything was loaded", async () => {
    const { routes } = server(form);
    fakeApi({ ...routes, [`GET ${form.get}`]: () => json({ detail: "Broken" }, 500) });
    render(<QueryClientProvider client={newClient()}><MemoryRouter>{form.page}</MemoryRouter></QueryClientProvider>);
    await settle();
    expect(everyId.filter((id) => el(id))).toEqual([]);
  });

  // Walks through random orders of everything that can happen. `mine` is what the form must show: it changes
  // only by what the user does and by a save, and follows the loaded values only while the form is untouched.
  it.each(Array.from({ length: 15 }, (_, i) => i + 1))("shows what the user left and sends what it shows, order %i", async (seed) => {
    let state = seed * 7919;
    const pick = <T,>(from: readonly T[]): T => {
      state = (state * 48271) % 2147483647;
      return from[state % from.length];
    };
    const { now, hold, ids, button, press, received, shown, leaveAndReturn } = await open(form);
    let count = 10;
    let loaded = now.saved;
    let mine = shows(loaded);
    let touched = false;
    let slow: { answer: Saved; release: () => Promise<void> } | null = null;
    let running: { sent: Values; release: () => Promise<void>; left?: boolean } | null = null;
    const sends: unknown[] = [];
    const steps: string[] = [];

    const reload = async () => {
      await returnToTab();
      // While a slow answer is on its way, nothing new is asked.
      if (!slow && now.reachable) loaded = now.saved;
    };
    /** The answer to a save: what was changed since it was sent stays, the rest is what was saved. */
    const finish = (sent: Values, left = false) => {
      if (now.refuse) return;
      loaded = now.saved;
      slow = null;
      // The page was opened again since: this is another form, which only gets the new saved values.
      if (left) return;
      const later = ids.filter((id) => mine[id] !== sent[id]);
      mine = { ...shows(loaded), ...Object.fromEntries(later.map((id) => [id, mine[id]])) };
      touched = later.length > 0;
    };
    const submit = async (name: "Save" | "Clear") => {
      if (running) {
        now.refuse = pick([true, false]);
        await running.release();
        finish(running.sent, running.left);
        running = null;
        return;
      }
      if (!button(name) || button(name)!.disabled) return;
      const how = pick(["works", "fails", "waits"]);
      now.refuse = how === "fails";
      const sent = { ...mine };
      touched = true;
      if (name === "Save" && form.refuses?.(sent)) return press(name);
      const release = how === "waits" ? hold("save") : null;
      sends.push(name === "Save" ? form.body(shown()) : form.clear!.body);
      await press(name);
      if (release) running = { sent, release };
      else finish(sent);
    };
    const actions: Record<string, () => Promise<unknown> | void> = {
      enter: () => {
        const id = pick(ids);
        if (el(id).disabled) return;
        const value = form.entry(id, ++count);
        if (value === mine[id]) return;
        touched = true;
        mine = { ...mine, [id]: value };
        enter(id, value);
      },
      changeBack: () => {
        const id = pick(ids);
        const value = shows(loaded)[id];
        if (el(id).disabled || value === mine[id]) return;
        touched = true;
        mine = { ...mine, [id]: value };
        enter(id, value);
      },
      focus: () => el(pick(ids)).focus(),
      reload,
      elsewhere: () => {
        now.saved = record((++count % 9) + 1);
        return reload();
      },
      failedReload: async () => {
        if (slow) return;
        now.reachable = false;
        await reload();
        now.reachable = true;
      },
      slowReload: async () => {
        if (slow) {
          const { answer, release } = slow;
          await release();
          loaded = answer;
          slow = null;
          return;
        }
        const release = hold("get");
        slow = { answer: now.saved, release };
        await returnToTab();
      },
      leaveAndReturn: async () => {
        touched = false;
        if (running) running.left = true;
        await leaveAndReturn();
        if (!slow) loaded = now.saved;
      },
      save: () => submit("Save"),
      clear: () => (form.clear ? submit("Clear") : undefined),
    };
    for (let step = 0; step < 16; step++) {
      const name = pick([...Object.keys(actions), "enter", "save", "save"]);
      steps.push(name);
      await actions[name]();
      if (!touched) mine = shows(loaded);
      expect(shown(), steps.join(", ")).toEqual(mine);
      expect(received, steps.join(", ")).toEqual(sends);
    }
  }, 20_000);
});

describe("changes while a save runs", () => {
  it.each(["Delay profile", "FlareSolverr address"])("%s: keeps what is entered meanwhile", async (name) => {
    const form = forms[name];
    const { hold, ids, panel, press, received, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    const before = shown();
    const release = hold("save");
    await press("Save");
    enter(ids[0], form.entry(ids[0], 3));
    await release();
    expect(shown()[ids[0]]).toBe(form.entry(ids[0], 3));
    expect(panel().queryByText("Saved.")).toBeNull();
    expect(received).toEqual([form.body(before)]);
  });

  it("Delay profile: takes the rest from the server, and counts as untouched when it is changed back", async () => {
    const form = forms["Delay profile"];
    const { now, hold, press, shown } = await open(form);
    enter("dp-delay", "007");
    let release = hold("save");
    await press("Save");
    enter("dp-bypass", true);
    await release();
    expect(shown()).toEqual({ "dp-delay": "7", "dp-bypass": true });

    release = hold("save");
    await press("Save");
    enter("dp-bypass", false);
    enter("dp-bypass", true);
    await release();
    now.saved = form.record(3);
    await returnToTab();
    expect(shown()).toEqual(form.shows(form.record(3)));
  });

  it.each(["Delay profile", "FlareSolverr address"])("%s: sends what was there when Save was pressed, also when it waits for the network", async (name) => {
    const form = forms[name];
    const { ids, press, received, shown } = await open(form);
    enter(ids[0], form.entry(ids[0], 2));
    const before = shown();
    act(() => onlineManager.setOnline(false));
    await press("Save");
    enter(ids[0], form.entry(ids[0], 3));
    act(() => onlineManager.setOnline(true));
    await settle();
    expect(received).toEqual([form.body(before)]);
    expect(shown()[ids[0]]).toBe(form.entry(ids[0], 3));
  });
});

describe.each(["FlareSolverr address", "ntfy topic"])("Clear: %s", (name) => {
  const form = forms[name];
  const [id] = Object.keys(form.shows(form.record(1)));

  it("leaves nothing, also while the values still load again", async () => {
    const { hold, panel, press, received, shown } = await open(form);
    enter(id, form.entry(id, 2));
    hold("get");
    await press("Clear");
    expect(shown()).toEqual({ [id]: "" });
    expect(received).toEqual([form.clear!.body]);
    panel().getByText(name === "ntfy topic" ? "Saved." : "Cleared.");
  });

  it("does not change the form while it runs, nor when it then fails", async () => {
    const { now, hold, press, shown } = await open(form);
    const release = hold("save");
    await press("Clear");
    now.saved = form.record(2);
    await returnToTab();
    expect(shown()).toEqual(form.shows(form.record(1)));
    now.refuse = true;
    await release();
    expect(shown()).toEqual(form.shows(form.record(1)));
  });
});

describe("Delay profile", () => {
  it("does not save an empty delay as 0", async () => {
    const { received, press } = await open(forms["Delay profile"]);
    enter("dp-delay", "");
    await press("Save");
    expect(el("dp-delay").validity.valueMissing).toBe(true);
    expect(received).toEqual([]);
  });
});

describe("FlareSolverr address", () => {
  const form = forms["FlareSolverr address"];
  const tests = "POST /api/v1/indexers/flaresolverr/test";

  it("shows a test result only next to the address that was tested", async () => {
    let answer = (_: Response) => {};
    const { now, api, button, press, panel } = await open(form, { [tests]: () => new Promise((resolve) => (answer = resolve)) });
    await press("Test");
    panel().getByText("Testing…");
    now.saved = form.record(2);
    await returnToTab();
    expect(panel().queryByText("Testing…")).toBeNull();
    answer(json({ ok: true, version: "3.3.21", detail: null }));
    await settle();
    expect(panel().queryByText(/3\.3\.21/)).toBeNull();
    expect(api.calls.filter((call) => call.method === "POST").map((call) => call.body)).toEqual([{ url: "http://saved-1" }]);

    now.saved = form.record(1);
    await returnToTab();
    panel().getByText("FlareSolverr 3.3.21");
    now.reachable = false;
    await press("Clear");
    expect(panel().queryByText(/3\.3\.21/)).toBeNull();
    expect(button("Clear")).toBeNull();
  });

  it("does not save and clear at the same time", async () => {
    const { button, hold, press, received } = await open(form);
    const release = hold("save");
    await press("Save");
    expect([button("Save")!.disabled, button("Clear")!.disabled]).toEqual([true, true]);
    await press("Clear");
    expect(received).toHaveLength(1);
    await release();
    expect([button("Save")!.disabled, button("Clear")!.disabled]).toEqual([false, false]);
  });

  it("keeps the address when Clear fails, and what is typed while it runs", async () => {
    const { now, hold, press, panel, shown } = await open(form);
    now.refuse = true;
    await press("Clear");
    panel().getByText(REFUSED);
    expect(shown()).toEqual({ "flaresolverr-url": "http://saved-1" });

    now.refuse = false;
    const release = hold("save");
    await press("Clear");
    enter("flaresolverr-url", "http://typed");
    await release();
    expect(shown()).toEqual({ "flaresolverr-url": "http://typed" });
    expect(panel().queryByText("Cleared.")).toBeNull();
    expect(panel().queryByText(REFUSED)).toBeNull();
  });
});

describe("ntfy server and App URL", () => {
  it("leaves a new channel alone when the address is saved, and the other way round", async () => {
    const { press, shown } = await open(forms["ntfy server and App URL"], {
      "POST /api/v1/notifications/channels": () => json({ id: 1 }),
    });
    fireEvent.click(screen.getByRole("button", { name: "Add channel" }));
    enter("channel-name", "Phone");
    enter("ntfy-base-url", "http://typed/");
    await press("Save");
    expect(el("channel-name").value).toBe("Phone");
    enter("app-url", "http://app-typed");
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await settle();
    expect(el("channel-name")).toBeNull();
    expect(shown()).toEqual({ "ntfy-base-url": "http://typed", "app-url": "http://app-typed" });
  });

  it("can be loaded again when the first load failed", async () => {
    const { routes } = server(forms["ntfy server and App URL"]);
    let broken = true;
    const get = routes["GET /api/v1/notifications/settings"];
    fakeApi({ ...routes, "GET /api/v1/notifications/settings": (req) => (broken ? json({}, 500) : get(req)) });
    render(<QueryClientProvider client={newClient()}><NotificationsSection /></QueryClientProvider>);
    await screen.findByText(/Couldn't load the ntfy server settings\./);
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await settle();
    expect(el("ntfy-base-url").value).toBe("http://ntfy-1");
  });
});

describe("Requests defaults", () => {
  it.each(numbers.map(idOf))("does not show a %s that is gone as Not set", async (id) => {
    const form = forms["Requests defaults"];
    const { now, press, received, shown } = await open(form);
    enter(id, "25");
    now.lists = now.lists.filter((n) => n !== 25);
    await returnToTab();
    const select = document.getElementById(id) as HTMLSelectElement;
    expect(select.selectedOptions[0].text).toBe("No longer available");
    const before = shown();
    expect(before[id]).toBe("25");
    await press("Save");
    expect(received).toEqual([form.body(before)]);
  });

  it("stays when the profiles or the folders cannot be loaded again", async () => {
    let broken = false;
    const { routes } = server(forms["Requests defaults"]);
    const list = (path: string): Handler => (req) => (broken ? json({}, 500) : routes[path](req));
    const { shown } = await open(forms["Requests defaults"], {
      "GET /api/v1/quality-profiles": list("GET /api/v1/quality-profiles"),
      "GET /api/v1/root-folders": list("GET /api/v1/root-folders"),
    });
    enter("movie-root-folder", "25");
    const before = shown();
    broken = true;
    await returnToTab();
    expect(shown()).toEqual(before);
  });
});

describe("Account page", () => {
  const form = forms["ntfy topic"];

  it("does not change after a Save that fails its own check", async () => {
    const { now, received, panel, press, shown } = await open({ ...form, record: (n) => form.record(n === 1 ? 5 : n) });
    await press("Save");
    panel().getByText("Use 1 to 64 letters, numbers, - or _.");
    now.saved = form.record(2);
    await returnToTab();
    expect(shown()).toEqual({ "ntfy-topic": "" });
    expect(received).toEqual([]);
  });

  it("keeps what is typed in the other forms when the topic is saved, and the topic when an account is linked", async () => {
    const { hold, press, shown } = await open(form, { "POST /api/v1/auth/me/silo-link": () => noContent() });
    enter("silo-name", "ann#Kids");
    enter("silo-password", "secret");
    enter("current-password", "old");
    enter("new-password", "new");
    enter("ntfy-topic", "typed");
    // The user loads slowly after the save: the page must not miss anything meanwhile.
    const release = hold("get");
    await press("Save");
    await release();
    expect(["silo-name", "silo-password", "current-password", "new-password"].map((id) => el(id).value)).toEqual(["ann#Kids", "secret", "old", "new"]);

    enter("ntfy-topic", "typed-again");
    fireEvent.click(screen.getByRole("button", { name: "Link" }));
    await settle();
    expect(el("silo-password").value).toBe("");
    expect(shown()).toEqual({ "ntfy-topic": "typed-again" });
  });

  it.each([
    ["ntfy-topic", "Save", "PATCH /api/v1/auth/me/ntfy-topic"],
    ["silo-password", "Link", "POST /api/v1/auth/me/silo-link"],
    ["current-password", "Change password", "PATCH /api/v1/auth/me/password"],
  ])("does not keep what was sent from %s in memory", async (id, name, request) => {
    let send: () => void = () => {};
    let status = 422;
    const { queries } = await open(form, {
      [request]: () => new Promise((resolve) => (send = () => resolve(json({ detail: REFUSED, ntfy_topic: "x" }, status)))),
    });
    const kept = () => JSON.stringify(queries.getMutationCache().getAll().map((m) => m.state));
    for (status of [422, 200]) {
      enter("silo-name", "ann");
      enter(id, "private-text");
      fireEvent.click(within(el(id).closest("section")!).getByRole("button", { name }));
      await settle();
      expect(kept()).toContain("private-text");
      send();
      await settle();
      expect(kept()).not.toContain("private-text");
    }
  });

  /** The whole app on the Account page. `now.user` is who the server says is signed in. */
  async function openApp() {
    const made = server(form);
    const topics: Record<number, string> = { 1: "topic-of-ann", 2: "topic-of-bob" };
    const now = { user: 1 as number | null, slow: undefined as Promise<void> | undefined, reachable: true };
    const userOf = (id: number) => ({ ...me, id, name: `user-${id}`, ntfy_topic: topics[id] });
    window.history.replaceState(null, "", "/account");
    fakeApi({
      ...made.routes,
      "GET /api/v1/auth/me": async () => {
        const user = now.user;
        await now.slow;
        if (!now.reachable) throw new TypeError("Failed to fetch");
        return user === null ? unauthorized() : json(userOf(user));
      },
      "POST /api/v1/auth/logout": () => noContent(),
      "POST /api/v1/auth/login": () => json(userOf(now.user!)),
      "PATCH /api/v1/auth/me/ntfy-topic": async (req) => {
        const user = now.user!;
        // Like the real server: it knows only the session, which every tab shares, and accepts a topic without a user.
        const { user_id: typedBy = user } = req.body as { user_id?: number };
        if (typedBy !== user) return json({ detail: OTHER_USER }, 409);
        const answer = await made.routes[form.save](req);
        if (answer.ok) topics[user] = (req.body as { ntfy_topic: string }).ntfy_topic;
        return json(userOf(user), answer.status);
      },
    });
    render(<QueryClientProvider client={newClient()}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
    await screen.findByLabelText("ntfy topic");
    await settle();
    const save = async (name = "Save") => {
      fireEvent.click(within(el("ntfy-topic").closest("section")!).getByRole("button", { name }));
      await settle();
    };
    return { now, topics, hold: made.hold, save };
  }
  const goToAccount = async () => {
    fireEvent.click(screen.getByRole("link", { name: /Signed in as/ }));
    await screen.findByLabelText("ntfy topic");
    await settle();
  };

  it("shows the saved topic, also when the user cannot be loaded again", async () => {
    const { now, save } = await openApp();
    enter("ntfy-topic", " typed ");
    now.reachable = false;
    await save();
    screen.getByText(/Can't reach the server/);
    expect(el("ntfy-topic").value).toBe("typed");
    screen.getByText("Saved.");
  });

  describe("someone else signed in in another tab", () => {
    const bobOnly = async (topics: Record<number, string>) => {
      expect(topics).toEqual({ 1: "topic-of-ann", 2: "topic-of-bob" });
      await goToAccount();
      expect(el("ntfy-topic").value).toBe("topic-of-bob");
      expect(document.body.textContent).not.toContain("secret-of-ann");
    };

    it("does not get a topic whose save waited for the network", async () => {
      const { now, topics, save } = await openApp();
      enter("ntfy-topic", "secret-of-ann");
      act(() => onlineManager.setOnline(false));
      await save();
      now.user = 2;
      act(() => onlineManager.setOnline(true));
      await settle();
      await bobOnly(topics);
    });

    it.each(["Save", "Clear"])("is not touched by %s while the check still runs", async (name) => {
      const { now, topics, save } = await openApp();
      enter("ntfy-topic", "secret-of-ann");
      let answer = () => {};
      now.slow = new Promise((resolve) => (answer = resolve));
      now.user = 2;
      await returnToTab();
      await save(name);
      screen.getByText(OTHER_USER);
      expect(el("ntfy-topic").value).toBe("secret-of-ann");
      answer();
      await settle();
      await bobOnly(topics);
    });

    it("is shown their own page when a save is refused", async () => {
      const { now, topics, save } = await openApp();
      enter("ntfy-topic", "secret-of-ann");
      now.user = 2;
      await save();
      expect(el("ntfy-topic")).toBeNull();
      await bobOnly(topics);
    });

    it("leaves the text on the page when the check fails after the refusal", async () => {
      const { now, topics, save } = await openApp();
      enter("ntfy-topic", "secret-of-ann");
      now.user = 2;
      now.reachable = false;
      await save();
      screen.getByText(OTHER_USER);
      screen.getByText(/Can't reach the server/);
      expect(el("ntfy-topic").value).toBe("secret-of-ann");
      expect(topics).toEqual({ 1: "topic-of-ann", 2: "topic-of-bob" });
    });
  });

  it("saves a topic that waited for the network when the user is still the same", async () => {
    const { topics, save } = await openApp();
    enter("ntfy-topic", "typed");
    act(() => onlineManager.setOnline(false));
    await save();
    expect(topics[1]).toBe("topic-of-ann");
    act(() => onlineManager.setOnline(true));
    await settle();
    expect(topics[1]).toBe("typed");
    screen.getByText("Saved.");
  });

  it("does not show the last user's topic when their check answers after someone else signed in here", async () => {
    const { now } = await openApp();
    let answer = () => {};
    now.slow = new Promise((resolve) => (answer = resolve));
    await returnToTab();
    now.slow = undefined;
    fireEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "Sign out" }));
    await settle();
    now.user = 2;
    enter("name", "bob");
    enter("password", "pw");
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await settle();
    now.slow = new Promise(() => {});
    answer();
    await settle();
    await goToAccount();
    expect(el("ntfy-topic").value).toBe("topic-of-bob");
  });

  it.each([
    ["directly", false],
    ["after a sign-out", true],
  ])("never shows one user's topic to the next, who signs in %s while a save runs", async (_how, signOut) => {
    const { now, topics, hold, save } = await openApp();
    enter("ntfy-topic", "secret-of-ann");
    const release = hold("save");
    await save();
    if (signOut) {
      now.user = null;
      await returnToTab();
      expect(el("ntfy-topic")).toBeNull();
    }
    now.user = 2;
    await returnToTab();
    await goToAccount();
    expect(el("ntfy-topic").value).toBe("topic-of-bob");
    // Nothing may be put right by loading again.
    now.slow = new Promise(() => {});
    await release();
    expect(el("ntfy-topic").value).toBe("topic-of-bob");
    expect(document.body.textContent).not.toContain("secret-of-ann");
    expect(topics).toEqual({ 1: "secret-of-ann", 2: "topic-of-bob" });
  });
});
