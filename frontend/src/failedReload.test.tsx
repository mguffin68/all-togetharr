import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// What was typed or chosen stays when loading a page's data again fails (#157, #150).

const failures: Record<string, Handler> = {
  "the network fails": () => { throw new TypeError("Failed to fetch"); },
  "the server answers 500": () => json({ detail: "It broke" }, 500),
  "a proxy answers 404": () => new Response("<h1>Not found</h1>", { status: 404 }),
};

const setting = (key: string) => ({ key, value: null, secret: true, is_set: false });
const indexer = {
  id: 7, name: "Demo", kind: "cardigann", definition_file: "demo", url: "https://a.example/", base_url: null,
  categories: [2000], priority: 10, enabled: true, query_limit_per_day: null, grab_limit_per_day: null,
  last_success_at: null, last_error_kind: null, consecutive_failures: 0, disabled_until: null,
  settings: [{ name: "username", secret: false, has_value: true, value: "ann" }, { name: "password", secret: true, has_value: true, value: null }],
};
const definition = {
  file: "demo", id: "demo", name: "Demo", description: "", type: "private", language: "en-US", links: ["https://a.example/"], custom: false,
  settings: [
    { name: "username", type: "text", label: "Username", default: null, options: null },
    { name: "password", type: "password", label: "Password", default: null, options: null },
  ],
  caps: { categories: [{ id: "1", cat: "Movies", desc: "", newznab: 2000 }], modes: ["search"] },
};
const series = {
  tmdb_id: 99, type: "series", name: "Made-up Show", year: 2020, overview: "", poster_path: null, in_library: null, requested: false, origin_country: null,
  seasons: [1, 2, 3].map((n) => ({ season_number: n, episode_count: 8, name: `Season ${n}` })),
};
/** Everything the pages load, besides the sign-in checks. */
const data: Record<string, unknown> = {
  "/api/v1/settings/tmdb.api_key": setting("tmdb.api_key"),
  "/api/v1/download-client": { id: 1, kind: "qbittorrent", base_url: "http://qb:8080", username: "admin", has_password: true, category: "tv", enabled: true },
  "/api/v1/remote-path-mappings": [],
  "/api/v1/indexers": [indexer],
  "/api/v1/indexers/7": indexer,
  "/api/v1/indexer-definitions": { items: [definition], total: 1, updated_at: null },
  "/api/v1/indexer-definitions/demo": definition,
  "/api/v1/indexer-definitions/custom": { items: [] },
  "/api/v1/root-folders": { items: [] },
  "/api/v1/media-server/servers": [],
  "/api/v1/notifications/channels": { items: [{ id: 1, type: "discord", name: "Household", enabled: true, events: [], settings: { username: "bot" }, secrets_set: ["webhook_url"], created_at: "2026-01-01T00:00:00Z" }] },
  "/api/v1/notifications/settings": { ntfy_base_url: "https://ntfy.example", app_url: "" },
  "/api/v1/discover/title/series/99": series,
};

const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });

/** The whole app. While `now.fail` is set, nothing but the sign-in checks can be loaded. */
async function open(path: string, fail: Handler | null = null) {
  const now = { fail, loads: 0, sent: [] as unknown[], user: { id: 1, name: "ann", role: "admin", auth_source: "local", setup_state: path.startsWith("/setup") ? "guide" : "done" } };
  const routes: Record<string, Handler> = {
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(now.user),
    "POST /api/v1/requests": (req) => { now.sent.push(req.body); return json({ request: { status: "requested" }, already_available: false }); },
  };
  for (const [url, answer] of Object.entries(data)) {
    routes[`GET ${url}`] = (req) => { now.loads++; return now.fail ? now.fail(req) : json(answer); };
  }
  window.history.replaceState(null, "", path);
  fakeApi(routes);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
  await settle();
  await settle();
  return now;
}

async function returnToTab() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
}

const press = async (name: string | RegExp) => {
  fireEvent.click(screen.getByRole("button", { name }));
  await settle();
};
const choose = async (id: string, value: string) => {
  fireEvent.change(document.getElementById(id)!, { target: { value } });
  await settle();
};
/** Every field on the page that takes typed text. */
const fields = () =>
  [...document.querySelectorAll<HTMLInputElement>("main input, main textarea")].filter(
    (el) => !["checkbox", "radio"].includes(el.type) && !el.readOnly,
  );

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  window.history.replaceState(null, "", "/");
});

/** Where it is, how to get to the form, and how many text fields it has. */
const forms: Record<string, [string, () => Promise<void>, number]> = {
  "Setup, TMDB key": ["/setup/tmdb", async () => {}, 1],
  "Setup, download client and path mapping": ["/setup/download-client", async () => {}, 6],
  "Setup, download client, built-in engine": ["/setup/download-client", () => choose("dc-type", "embedded"), 2],
  "Setup, custom Torznab indexer": ["/setup/indexers", () => press("Add custom Torznab"), 7],
  "Setup, new indexer from the catalogue": ["/setup/indexers", async () => { await press("Add indexer"); await press("Add Demo"); }, 6],
  "Setup, saved indexer from the catalogue": ["/setup/indexers", async () => { await press("Edit"); await press("Replace Password"); }, 6],
  "Setup, search in the catalogue": ["/setup/indexers", () => press("Add indexer"), 2],
  "Setup, own indexer definition": ["/setup/indexers", async () => { await press("Add indexer"); await press("Custom definitions"); }, 3],
  "Setup, root folder": ["/setup/root-folders", () => press("Add root folder"), 1],
  "Setup, move from Prowlarr": ["/setup/indexers", () => press(/Moving from Prowlarr/), 2],
  "Setup, move from Radarr or Sonarr": ["/setup/root-folders", () => press(/Moving from Radarr/), 4],
  "Setup, Jellyfin": ["/setup/media-server", async () => {}, 3],
  "Setup, Silo": ["/setup/media-server", () => choose("ms-kind", "silo"), 4],
  "Notifications, new channel": ["/settings/notifications", () => press("Add channel"), 6],
  "Notifications, saved channel": ["/settings/notifications", () => press("Edit"), 6],
};

describe.each(Object.entries(forms))("%s", (_name, [path, openForm, count]) => {
  it.each(Object.entries(failures))("keeps every typed text when %s", async (_how, fail) => {
    const now = await open(path);
    await openForm();
    const typed = fields();
    expect(typed.map((el) => el.id || el.placeholder)).toHaveLength(count);
    typed.forEach((el, i) => fireEvent.change(el, { target: { value: el.type === "number" ? `${i + 1}` : el.type === "url" ? `http://typed-${i}` : `typed-${i}` } }));
    await settle();
    const values = typed.map((el) => el.value);
    typed[count - 1].focus();

    for (const answer of [fail, fail, null]) {
      now.fail = answer;
      now.loads = 0;
      await returnToTab();
      expect(now.loads).toBeGreaterThan(0);
      expect(typed.every((el) => el.isConnected)).toBe(true);
      expect(typed.map((el) => el.value)).toEqual(values);
      expect(document.activeElement).toBe(typed[count - 1]);
    }
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).not.toContain("typed-");
  });
});

describe("Notifications, the list of channels", () => {
  const panel = () => within(screen.getByRole("heading", { name: "Channels" }).closest("section")!);

  it.each(Object.entries(failures))("a first load that fails shows only the error when %s", async (_how, fail) => {
    const now = await open("/settings/notifications", fail);
    expect(panel().getByText(/Couldn't load channels/)).toBeTruthy();
    expect(panel().getAllByRole("button").map((b) => b.textContent)).toEqual(["Retry"]);
    now.fail = null;
    fireEvent.click(panel().getByRole("button", { name: "Retry" }));
    await settle();
    expect(panel().queryByText(/Couldn't load channels/)).toBeNull();
    expect(panel().getByText("Household")).toBeTruthy();
  });

  it("a reload that fails keeps the list, says so, and Retry ends it", async () => {
    const now = await open("/settings/notifications");
    now.fail = failures["the server answers 500"];
    await returnToTab();
    expect(panel().getByText("Household")).toBeTruthy();
    expect(panel().getByText(/Couldn't load channels/)).toBeTruthy();
    expect(panel().getByRole("button", { name: "Add channel" })).toBeTruthy();
    now.fail = null;
    fireEvent.click(panel().getByRole("button", { name: "Retry" }));
    await settle();
    expect(panel().queryByText(/Couldn't load channels/)).toBeNull();
    expect(panel().getByText("Household")).toBeTruthy();
  });
});

describe("Setup, indexer forms from the catalogue", () => {
  it.each(["Edit", "Add"])("%s: a first load that fails shows the error and no field", async (button) => {
    const now = await open("/setup/indexers");
    if (button === "Add") await press("Add indexer");
    now.fail = failures["the server answers 500"];
    await press(button === "Add" ? "Add Demo" : "Edit");
    expect(screen.getByRole("alert").textContent).toBe("It broke");
    expect(fields()).toEqual([]);
  });
});

describe("another person signs in", () => {
  it.each(["Notifications, new channel", "Setup, saved indexer from the catalogue"])("%s: nothing typed is left", async (name) => {
    const [path, openForm] = forms[name];
    const now = await open(path);
    await openForm();
    for (const el of fields()) fireEvent.change(el, { target: { value: el.type === "number" ? "9" : "typed-by-ann" } });
    now.fail = failures["the server answers 500"];
    await returnToTab();
    now.fail = null;
    now.user = { ...now.user, id: 2, name: "bob" };
    await returnToTab();
    await settle();
    expect(document.body.innerHTML).not.toContain("typed-by-ann");
    expect(fields().map((el) => el.value)).not.toContain("typed-by-ann");
  });
});

describe("Discover preview of a series", () => {
  const season = (n: number) => screen.getByRole<HTMLInputElement>("checkbox", { name: new RegExp(`^Season ${n} `) });

  it.each(Object.entries(failures))("keeps the content and the seasons when %s", async (_how, fail) => {
    const now = await open("/discover/series/99");
    fireEvent.click(season(1));
    fireEvent.click(season(3));
    for (const answer of [fail, fail, null]) {
      now.fail = answer;
      now.loads = 0;
      await returnToTab();
      expect(now.loads).toBe(1);
      expect(screen.queryByText(/Couldn't load this title/)).toBeNull();
      expect(screen.getByRole("heading", { level: 2, name: "Made-up Show" })).toBeTruthy();
      expect([1, 2, 3].map((n) => season(n).checked)).toEqual([false, true, false]);
    }
    now.fail = fail;
    await returnToTab();
    await press("Request");
    expect(now.sent).toEqual([{ tmdb_id: 99, type: "series", seasons: [2] }]);
    // Requesting loads the preview again. That fails too, and the answer stays.
    expect(screen.getByText("Requested. You'll get it when it's ready.")).toBeTruthy();
  });

  it.each(Object.entries(failures))("a first request that fails shows the error when %s", async (_how, fail) => {
    const now = await open("/discover/series/99", fail);
    expect(screen.getByText(/Couldn't load this title/)).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    now.fail = null;
    await press("Retry");
    expect([1, 2, 3].map((n) => season(n).checked)).toEqual([true, true, true]);
  });
});
