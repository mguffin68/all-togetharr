import { StrictMode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json, noContent, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };
const bob = { id: 2, name: "bob", role: "admin", auth_source: "local" };
const guideAlice = { ...alice, setup_state: "guide" };
const guideBob = { ...bob, setup_state: "guide" };
const MARKER = "alice-secret";
const SIGN_OUT_MESSAGE = "Couldn't sign out. You're still signed in.";

function calendarItem(name: string) {
  return {
    type: "movie",
    date: "2026-12-25",
    title_id: 1,
    title_name: name,
    year: 2026,
    episode_id: null,
    season_number: null,
    episode_number: null,
    label: null,
    episode_name: null,
    kind: null,
    status: "downloaded",
    jellyfin_url: null,
  };
}

function searchTitle(name: string, id: number) {
  return {
    id,
    type: "movie",
    name,
    year: 2026,
    poster_path: null,
    status: "available",
  };
}

function phoneTitle(name: string, id = 1) {
  return {
    id,
    type: "movie",
    tmdb_id: 100 + id,
    name,
    year: 2026,
    overview: null,
    poster_path: null,
    poster_url: null,
    status: "available",
    added_at: "2026-01-01T00:00:00Z",
    origin_country: null,
    jellyfin_url: null,
    series_status: null,
    episode_count: null,
    episode_file_count: null,
  };
}

function calendarRoutes(itemName: string, feedPath: string): Record<string, Handler> {
  return {
    "GET /api/v1/calendar": () =>
      json({ start: "2026-12-21", end: "2026-12-27", items: [calendarItem(itemName)] }),
    "GET /api/v1/calendar/feed": () => json({ path: feedPath }),
    "GET /api/v1/health/checks": () =>
      json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
  };
}

function setupRoutes(): Record<string, Handler> {
  return {
    "GET /api/v1/settings/tmdb.api_key": () =>
      json({ key: "tmdb.api_key", value: null, secret: true, is_set: true }),
    "GET /api/v1/download-client": () =>
      json({
        id: 1,
        kind: "qbittorrent",
        base_url: "http://localhost:8080",
        username: "admin",
        has_password: true,
        category: "all-togetharr",
        enabled: true,
      }),
    "GET /api/v1/download-client/engine-token": () => json({ available: false }),
    "GET /api/v1/remote-path-mappings": () => json([]),
    "GET /api/v1/indexers": () => json([]),
    "GET /api/v1/root-folders": () => json({ items: [] }),
    "GET /api/v1/media-server/servers": () => json([]),
    "GET /api/v1/quality-profiles": () => json({ items: [] }),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
  };
}

function renderApp(url: string, routes: Record<string, Handler>) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    ...routes,
  });
  return {
    ...render(
      <StrictMode>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <App />
          </ThemeProvider>
        </QueryClientProvider>
      </StrictMode>,
    ),
    client,
    api,
  };
}

function cacheText(client: QueryClient): string {
  return JSON.stringify({
    queries: client.getQueryCache().getAll().map((query) => ({
      data: query.state.data,
      status: query.state.status,
      error: query.state.error instanceof Error ? query.state.error.message : query.state.error,
    })),
    mutations: client.getMutationCache().getAll().map((mutation) => ({
      variables: mutation.state.variables,
      data: mutation.state.data,
      status: mutation.state.status,
      error: mutation.state.error instanceof Error ? mutation.state.error.message : mutation.state.error,
    })),
  });
}

function expectNoMarker(client: QueryClient, marker = MARKER) {
  expect(cacheText(client)).not.toContain(marker);
}

async function settle() {
  await act(async () => {
    await Promise.resolve();
    await new Promise((resolve) => setTimeout(resolve, 0));
    await Promise.resolve();
  });
}

function signOutButton() {
  return within(screen.getByRole("banner")).getByRole("button", { name: "Sign out" });
}

async function clickDesktopSignOut(user: ReturnType<typeof userEvent.setup>) {
  await user.click(signOutButton());
}

async function phoneSignOut(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Account menu" }));
  const dialog = screen.getByRole("dialog", { name: "Account menu" });
  await user.click(within(dialog).getByRole("button", { name: "Sign out" }));
}

async function fillLogin(user: ReturnType<typeof userEvent.setup>, name: string, password: string) {
  await user.type(screen.getByLabelText("Name"), name);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

/** Opens a page by its address, the way Back and Forward do. */
async function goTo(url: string) {
  await act(async () => {
    window.history.pushState(null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
}

function logoutCalls(api: { calls: Array<{ method: string; path: string }> }) {
  return api.calls.filter((c) => c.method === "POST" && c.path === "/api/v1/auth/logout");
}

beforeEach(() => {
  localStorage.clear();
  onlineManager.setOnline(true);
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.title = "";
  window.history.replaceState(null, "", "/");
});

describe("signing out in the whole app", () => {
  it("removes everything the first person loaded and changed when they sign out", async () => {
    // Criterion 1.
    const user = userEvent.setup();
    let signedIn = true;
    const { client, api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/calendar/feed/rotate": () => json({ path: `${MARKER}-rotated.ics` }),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
    });

    expect(await screen.findByText(`${MARKER} movie`)).toBeTruthy();
    await waitFor(() =>
      expect((screen.getByLabelText("Feed address") as HTMLInputElement).value).toContain(MARKER),
    );
    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("New address created. Update your calendar apps.")).toBeTruthy();
    expect(cacheText(client)).toContain(MARKER);

    await clickDesktopSignOut(user);

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/logout")).toBe(true);
    expectNoMarker(client);
  });

  it("does not show or keep a load that answers after the next person signed in", async () => {
    // Criterion 2.
    const user = userEvent.setup();
    let signedIn = true;
    let titleCalls = 0;
    let resolveAliceLoad!: (response: Response) => void;
    const aliceLoad = new Promise<Response>((resolve) => {
      resolveAliceLoad = resolve;
    });
    const { client } = renderApp("/search?q=alice-secret", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "GET /api/v1/titles": () => {
        titleCalls += 1;
        if (titleCalls === 1) return aliceLoad;
        return json({
          items: [searchTitle("bob's fresh title", 2)],
          total: 1,
          page: 1,
          page_size: 20,
        });
      },
      "GET /api/v1/search/metadata": () => json([]),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(bob);
      },
    });

    await waitFor(() => expect(titleCalls).toBe(1));
    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    await fillLogin(user, "bob", "correct horse");
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    await goTo("/search?q=alice-secret");
    expect(await screen.findByText("bob's fresh title")).toBeTruthy();

    await act(async () => {
      resolveAliceLoad(
        json({
          items: [searchTitle(`${MARKER} late title`, 1)],
          total: 1,
          page: 1,
          page_size: 20,
        }),
      );
    });
    await settle();

    expect(screen.queryByText(`${MARKER} late title`)).toBeNull();
    expectNoMarker(client);
  });

  it("does not show or keep a change that answers after the next person signed in", async () => {
    // Criterion 3 (200 answer).
    const user = userEvent.setup();
    let signedIn = true;
    let currentUser = alice;
    let resolveRotate!: (response: Response) => void;
    const rotateGate = new Promise<Response>((resolve) => {
      resolveRotate = resolve;
    });
    const { client, api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(currentUser) : unauthorized()),
      "GET /api/v1/calendar": () =>
        json({
          start: "2026-12-21",
          end: "2026-12-27",
          items: [calendarItem(currentUser === alice ? `${MARKER} movie` : "bob's movie")],
        }),
      "GET /api/v1/calendar/feed": () =>
        json({ path: currentUser === alice ? `${MARKER}-feed.ics` : "bob-feed.ics" }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "POST /api/v1/calendar/feed/rotate": () => rotateGate,
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        currentUser = bob;
        return json(bob);
      },
    });

    expect(await screen.findByText(`${MARKER} movie`)).toBeTruthy();
    await waitFor(() =>
      expect((screen.getByLabelText("Feed address") as HTMLInputElement).value).toContain(MARKER),
    );
    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/calendar/feed/rotate")).toBe(
        true,
      ),
    );

    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    await fillLogin(user, "bob", "correct horse");
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    await goTo("/calendar?view=agenda");
    expect(await screen.findByText("bob's movie")).toBeTruthy();
    await waitFor(() =>
      expect((screen.getByLabelText("Feed address") as HTMLInputElement).value).toContain(
        "bob-feed.ics",
      ),
    );

    await act(async () => {
      resolveRotate(json({ path: `${MARKER}-rotated.ics` }));
    });
    await settle();

    expect((screen.getByLabelText("Feed address") as HTMLInputElement).value).not.toContain(MARKER);
    expectNoMarker(client);
  });

  it("does not keep a 204 change that answers after sign-out", async () => {
    // Criterion 3 (204 answer).
    const user = userEvent.setup();
    let signedIn = true;
    let resolveDelete!: (response: Response) => void;
    const deleteGate = new Promise<Response>((resolve) => {
      resolveDelete = resolve;
    });
    const { client, api } = renderApp("/settings/media", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: true }),
      "GET /api/v1/settings/tmdb.language": () =>
        json({ key: "tmdb.language", value: "en-US", secret: false, is_set: true }),
      "GET /api/v1/settings/tmdb.discover_region": () =>
        json({ key: "tmdb.discover_region", value: "US", secret: false, is_set: true }),
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ key: "tmdb.discover_languages", value: [], secret: false, is_set: true }),
      "GET /api/v1/settings/fanart.api_key": () =>
        json({ key: "fanart.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/quality-profiles": () => json({ items: [] }),
      "GET /api/v1/custom-formats": () => json({ items: [] }),
      "DELETE /api/v1/settings/tmdb.discover_region": () => deleteGate,
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
    });

    const select = await screen.findByLabelText("Discover Region");
    await user.selectOptions(select, "");
    await waitFor(() =>
      expect(
        api.calls.some(
          (c) => c.method === "DELETE" && c.path === "/api/v1/settings/tmdb.discover_region",
        ),
      ).toBe(true),
    );

    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();

    await act(async () => {
      resolveDelete(noContent());
    });
    await settle();

    expect(
      client.getQueryCache().find({ queryKey: ["settings", "tmdb.discover_region"] }),
    ).toBeUndefined();
  });

  it("does not sign the first person back in when a late session check answers after sign-out", async () => {
    // Criterion 4.
    const user = userEvent.setup();
    let meCalls = 0;
    let resolveMe!: (response: Response) => void;
    const lateMe = new Promise<Response>((resolve) => {
      resolveMe = resolve;
    });
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => {
        meCalls += 1;
        if (meCalls === 1) return json(alice);
        return lateMe;
      },
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => noContent(),
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    void client.refetchQueries({ queryKey: ["auth-me"] }).catch(() => {});
    await waitFor(() => expect(meCalls).toBe(2));

    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(client.getQueryData(["auth-me"])).toBeNull();

    await act(async () => {
      resolveMe(json(alice));
    });
    await settle();

    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(client.getQueryData(["auth-me"])).toBeNull();
    expectNoMarker(client);
  });

  it("clears loaded data and shows sign-in when the session ends by itself", async () => {
    // Criterion 5 (session check gives 401).
    let signedIn = true;
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
    });

    expect(await screen.findByText(`${MARKER} movie`)).toBeTruthy();
    signedIn = false;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText(`${MARKER} movie`)).toBeNull();
    expectNoMarker(client);
  });

  it("clears loaded data when an ended session is found by opening the account page", async () => {
    // Criterion 5 (opening /account).
    const user = userEvent.setup();
    let meCalls = 0;
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => {
        meCalls += 1;
        return meCalls === 1 ? json(alice) : unauthorized();
      },
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
    });

    expect(await screen.findByText(`${MARKER} movie`)).toBeTruthy();
    await user.click(screen.getByRole("link", { name: "Signed in as alice" }));
    await waitFor(() => expect(window.location.pathname).toBe("/account"));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expectNoMarker(client);
  });

  it("clears loaded data when an ended session is found by opening Settings > Users", async () => {
    // Criterion 5 (opening /settings/users).
    const user = userEvent.setup();
    let meCalls = 0;
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => {
        meCalls += 1;
        return meCalls === 1 ? json(alice) : unauthorized();
      },
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "GET /api/v1/users": () => json({ items: [] }),
      "GET /api/v1/import-lists/jellyfin-users": () => json({ items: [] }),
    });

    expect(await screen.findByText(`${MARKER} movie`)).toBeTruthy();
    await user.click(
      within(screen.getByRole("navigation", { name: "Main navigation" })).getByRole("link", {
        name: "Settings",
      }),
    );
    await waitFor(() => expect(window.location.pathname).toBe("/settings/media"));
    const tabs = await screen.findByRole("tablist", { name: "Settings tabs" });
    await user.click(within(tabs).getByRole("tab", { name: "Users" }));
    await waitFor(() => expect(window.location.pathname).toBe("/settings/users"));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expectNoMarker(client);
  });

  it("gives the next person their own data and forgets what the first person typed", async () => {
    // Criterion 6 (admin direct change, search box and data).
    const user = userEvent.setup();
    let currentUser = alice;
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(currentUser),
      "GET /api/v1/calendar": () =>
        json({
          start: "2026-12-21",
          end: "2026-12-27",
          items: [calendarItem(currentUser === alice ? `${MARKER} movie` : "bob's own movie")],
        }),
      "GET /api/v1/calendar/feed": () =>
        json({ path: currentUser === alice ? `${MARKER}-feed.ics` : "bob-feed.ics" }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });

    expect(await screen.findByText(`${MARKER} movie`)).toBeTruthy();
    const search = screen.getByLabelText("Search library and TMDB") as HTMLInputElement;
    await user.type(search, "alice-secret-typed");
    expect(search.value).toBe("alice-secret-typed");

    currentUser = bob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });

    expect(await screen.findByText("bob's own movie")).toBeTruthy();
    expect((screen.getByLabelText("Search library and TMDB") as HTMLInputElement).value).toBe("");
    expect(screen.queryByText(`${MARKER} movie`)).toBeNull();
    expectNoMarker(client);
  });

  it("starts a setup step fresh when the person changes directly", async () => {
    // Criterion 6 (direct change on a setup page).
    const user = userEvent.setup();
    let currentUser = guideAlice;
    const { client } = renderApp("/setup/tmdb", {
      ...setupRoutes(),
      "GET /api/v1/auth/me": () => json(currentUser),
      "POST /api/v1/settings/tmdb/test": () => json({ ok: false, error: "unauthorized" }),
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(
      await screen.findByText("TMDB rejected this key. Save another key, or skip this step for now."),
    ).toBeTruthy();

    currentUser = guideBob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
    await waitFor(() => expect(client.getQueryData(["auth-me"])).toEqual(guideBob));
    await goTo("/setup/tmdb");

    await waitFor(() =>
      expect(
        screen.queryByText("TMDB rejected this key. Save another key, or skip this step for now."),
      ).toBeNull(),
    );
    expect(
      screen.getByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
  });

  it("lets the same person sign in again after signing out and loads their data fresh", async () => {
    // Criterion 7.
    const user = userEvent.setup();
    let signedIn = true;
    let calendarCalls = 0;
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "GET /api/v1/calendar": () => {
        calendarCalls += 1;
        return json({
          start: "2026-12-21",
          end: "2026-12-27",
          items: [
            calendarItem(calendarCalls === 1 ? `${MARKER} old movie` : "alice fresh movie"),
          ],
        });
      },
      "GET /api/v1/calendar/feed": () => json({ path: "alice-feed.ics" }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
    });

    expect(await screen.findByText(`${MARKER} old movie`)).toBeTruthy();
    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expectNoMarker(client);

    await fillLogin(user, "alice", "correct horse");

    expect(await screen.findByText("alice fresh movie")).toBeTruthy();
    expect(calendarCalls).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(`${MARKER} old movie`)).toBeNull();
    expectNoMarker(client);
  });

  it("keeps the sign-in form and typed text when a late answer arrives", async () => {
    // Criterion 8.
    const user = userEvent.setup();
    let signedIn = true;
    let resolveCalendar!: (response: Response) => void;
    const calendarGate = new Promise<Response>((resolve) => {
      resolveCalendar = resolve;
    });
    const { client, api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "GET /api/v1/calendar": () => calendarGate,
      "GET /api/v1/calendar/feed": () => json({ path: `${MARKER}-feed.ics` }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
    });

    await waitFor(() =>
      expect(api.calls.some((c) => c.path === "/api/v1/calendar")).toBe(true),
    );
    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();

    await user.type(screen.getByLabelText("Name"), "bob");
    await user.type(screen.getByLabelText("Password"), "typed secret");
    const setupCallsBefore = api.calls.filter((c) => c.path === "/api/v1/auth/setup").length;

    await act(async () => {
      resolveCalendar(
        json({
          start: "2026-12-21",
          end: "2026-12-27",
          items: [calendarItem(`${MARKER} late movie`)],
        }),
      );
    });
    await settle();

    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("bob");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("typed secret");
    expect(screen.queryByRole("heading", { name: "Create the admin account" })).toBeNull();
    expect(api.calls.filter((c) => c.path === "/api/v1/auth/setup").length).toBe(setupCallsBefore);
    expectNoMarker(client);
  });

  it.each<[string, Handler]>([
    ["a network error", () => {
      throw new TypeError("Failed to fetch");
    }],
    ["a 500", () => json({ detail: "Server error" }, 500)],
    ["a 502", () => json({ detail: "Bad gateway" }, 502)],
  ])("shows the sign-out message on the calendar page after %s", async (_label, logout) => {
    // Criterion 13 (desktop page and each cause).
    const user = userEvent.setup();
    const { api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(alice),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": logout,
    });

    await screen.findByRole("navigation", { name: "Main navigation" });
    await clickDesktopSignOut(user);

    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(SIGN_OUT_MESSAGE);
    expect(window.location.pathname).toBe("/calendar");
    expect(screen.getByRole("link", { name: "Signed in as alice" })).toBeTruthy();
    expect(logoutCalls(api)).toHaveLength(1);
  });

  it("shows the sign-out message on a guided setup step and stays there", async () => {
    // Criterion 13 (setup step page).
    const user = userEvent.setup();
    renderApp("/setup/tmdb", {
      ...setupRoutes(),
      "GET /api/v1/auth/me": () => json(guideAlice),
      "POST /api/v1/auth/logout": () => {
        throw new TypeError("Failed to fetch");
      },
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    await clickDesktopSignOut(user);

    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(SIGN_OUT_MESSAGE);
    expect(window.location.pathname).toBe("/setup/tmdb");
    expect(
      screen.getByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
  });

  it("shows the sign-out message on the setup last page and stays there", async () => {
    // Criterion 13 (/setup/ready).
    const user = userEvent.setup();
    renderApp("/setup/ready", {
      ...setupRoutes(),
      "GET /api/v1/auth/me": () => json(guideAlice),
      "POST /api/v1/auth/logout": () => json({ detail: "Bad gateway" }, 502),
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Almost there" }),
    ).toBeTruthy();
    await clickDesktopSignOut(user);

    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(SIGN_OUT_MESSAGE);
    expect(window.location.pathname).toBe("/setup/ready");
    expect(
      screen.getByRole("heading", { level: 2, name: "Almost there" }),
    ).toBeTruthy();
  });

  it("shows the sign-out message on the phone and stays on the library", async () => {
    // Criterion 13 (/m/library).
    const user = userEvent.setup();
    const { api } = renderApp("/m/library", {
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(alice),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 48 }),
      "POST /api/v1/auth/logout": () => json({ detail: "Server error" }, 500),
    });

    expect(await screen.findByRole("heading", { level: 2, name: "Library" })).toBeTruthy();
    await phoneSignOut(user);

    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(SIGN_OUT_MESSAGE);
    expect(window.location.pathname).toBe("/m/library");
    expect(screen.getByRole("navigation", { name: "Phone navigation" })).toBeTruthy();
    expect(logoutCalls(api)).toHaveLength(1);
  });

  it("announces a second failed sign-out and signs out on a successful Try again", async () => {
    // Criteria 14 and 15 (Try again).
    const user = userEvent.setup();
    let signedIn = true;
    let calls = 0;
    const { client, api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        calls += 1;
        if (calls <= 2) return json({ detail: "Server error" }, 500);
        signedIn = false;
        return noContent();
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    const firstAlert = await screen.findByRole("alert");
    expect(firstAlert.textContent).toBe(SIGN_OUT_MESSAGE);

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByRole("alert")).not.toBe(firstAlert));
    const secondAlert = screen.getByRole("alert");
    expect(secondAlert.textContent).toBe(SIGN_OUT_MESSAGE);

    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText(SIGN_OUT_MESSAGE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(logoutCalls(api)).toHaveLength(3);
    expectNoMarker(client);
  });

  it("signs out with the normal Sign out button after a failure", async () => {
    // Criterion 15 (normal Sign out).
    const user = userEvent.setup();
    let signedIn = true;
    let calls = 0;
    const { api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        calls += 1;
        if (calls === 1) return json({ detail: "Server error" }, 500);
        signedIn = false;
        return noContent();
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();

    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText(SIGN_OUT_MESSAGE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(logoutCalls(api)).toHaveLength(2);
  });

  it("keeps the message and focus on Signing out while a retry runs", async () => {
    // Criterion 16.
    const user = userEvent.setup();
    let signedIn = true;
    let calls = 0;
    let resolveRetry!: (response: Response) => void;
    const retryGate = new Promise<Response>((resolve) => {
      resolveRetry = resolve;
    });
    renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        calls += 1;
        if (calls === 1) return json({ detail: "Server error" }, 500);
        return retryGate;
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();

    const retry = screen.getByRole("button", { name: "Try again" });
    retry.focus();
    await user.click(retry);

    expect(screen.getByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    const pending = screen.getByRole("button", { name: "Signing out…" });
    expect(pending).toBe(retry);
    expect(pending.getAttribute("aria-disabled")).toBe("true");
    expect(document.activeElement).toBe(retry);

    await act(async () => {
      signedIn = false;
      resolveRetry(noContent());
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("sends only one sign-out when Sign out is clicked twice", async () => {
    // Criterion 17 (Sign out).
    let resolveLogout!: (response: Response) => void;
    const logoutGate = new Promise<Response>((resolve) => {
      resolveLogout = resolve;
    });
    const { api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(alice),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => logoutGate,
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    const button = signOutButton();
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(logoutCalls(api)).toHaveLength(1));
    await settle();
    expect(logoutCalls(api)).toHaveLength(1);

    await act(async () => {
      resolveLogout(noContent());
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(logoutCalls(api)).toHaveLength(1);
  });

  it("sends only one sign-out when Try again is clicked twice", async () => {
    // Criterion 17 (Try again).
    const user = userEvent.setup();
    let signedIn = true;
    let calls = 0;
    let resolveRetry!: (response: Response) => void;
    const retryGate = new Promise<Response>((resolve) => {
      resolveRetry = resolve;
    });
    const { api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        calls += 1;
        if (calls === 1) return json({ detail: "Server error" }, 500);
        return retryGate;
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    const retry = screen.getByRole("button", { name: "Try again" });
    fireEvent.click(retry);
    fireEvent.click(retry);
    await waitFor(() => expect(logoutCalls(api)).toHaveLength(2));
    await settle();
    expect(logoutCalls(api)).toHaveLength(2);

    await act(async () => {
      signedIn = false;
      resolveRetry(noContent());
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(logoutCalls(api)).toHaveLength(2);
  });

  it("keeps the calendar usable while a slow sign-out runs and opens sign-in when it answers", async () => {
    // Criterion 18.
    const user = userEvent.setup();
    let signedIn = true;
    let resolveLogout!: (response: Response) => void;
    const logoutGate = new Promise<Response>((resolve) => {
      resolveLogout = resolve;
    });
    renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      ...calendarRoutes("Alice movie", `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => logoutGate,
    });

    expect(await screen.findByText("Alice movie")).toBeTruthy();
    await clickDesktopSignOut(user);

    const month = screen.getByRole("button", { name: "Month" });
    await user.click(month);
    expect(month.getAttribute("aria-pressed")).toBe("true");
    expect(window.location.search).toContain("view=month");

    await act(async () => {
      signedIn = false;
      resolveLogout(noContent());
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("treats a 401 from sign-out as signed out with no message", async () => {
    // Criterion 19.
    const user = userEvent.setup();
    const { client, api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(alice),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": unauthorized,
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText(SIGN_OUT_MESSAGE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(logoutCalls(api)).toHaveLength(1);
    expectNoMarker(client);
  });

  it("fails offline at once and does not send the sign-out later", async () => {
    // Criterion 20.
    const user = userEvent.setup();
    let offlinePhase = true;
    const { api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(alice),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        if (offlinePhase) throw new TypeError("Failed to fetch");
        return noContent();
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    try {
      await act(async () => {
        window.dispatchEvent(new Event("offline"));
      });
      await clickDesktopSignOut(user);

      expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
      expect(logoutCalls(api)).toHaveLength(1);

      offlinePhase = false;
      await act(async () => {
        window.dispatchEvent(new Event("online"));
        await new Promise((resolve) => setTimeout(resolve, 25));
      });

      expect(logoutCalls(api)).toHaveLength(1);
      expect(screen.getByText(SIGN_OUT_MESSAGE)).toBeTruthy();
      expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    } finally {
      window.dispatchEvent(new Event("online"));
      onlineManager.setOnline(true);
    }
  });

  it("clears the sign-out message when the person opens another page", async () => {
    // Criterion 21 (page change).
    const user = userEvent.setup();
    renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(alice),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => json({ detail: "Server error" }, 500),
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();

    await user.click(screen.getByRole("link", { name: "Signed in as alice" }));
    await waitFor(() => expect(window.location.pathname).toBe("/account"));

    expect(await screen.findByRole("heading", { level: 2, name: "Your details" })).toBeTruthy();
    expect(screen.queryByText(SIGN_OUT_MESSAGE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not show the first person's failed sign-out to the next person", async () => {
    // Criteria 21 and 22 (old failure answering after the next person signed in).
    const user = userEvent.setup();
    let currentUser = alice;
    let resolveLogout!: (response: Response) => void;
    const logoutGate = new Promise<Response>((resolve) => {
      resolveLogout = resolve;
    });
    const { client, api } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(currentUser),
      "GET /api/v1/calendar": () =>
        json({
          start: "2026-12-21",
          end: "2026-12-27",
          items: [calendarItem(currentUser === alice ? `${MARKER} movie` : "bob's movie")],
        }),
      "GET /api/v1/calendar/feed": () =>
        json({ path: currentUser === alice ? `${MARKER}-feed.ics` : "bob-feed.ics" }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "POST /api/v1/auth/logout": () => logoutGate,
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    await waitFor(() => expect(logoutCalls(api)).toHaveLength(1));

    currentUser = bob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    await goTo("/calendar?view=agenda");

    await act(async () => {
      resolveLogout(json({ detail: "Server error" }, 500));
    });
    await settle();

    expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(screen.queryByText(SIGN_OUT_MESSAGE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the next person signed in and asks the server again when an old sign-out answers", async () => {
    // Criterion 22 (old success answering after the next person signed in).
    const user = userEvent.setup();
    let currentUser = alice;
    let meCalls = 0;
    let resolveLogout!: (response: Response) => void;
    const logoutGate = new Promise<Response>((resolve) => {
      resolveLogout = resolve;
    });
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => {
        meCalls += 1;
        return json(currentUser);
      },
      "GET /api/v1/calendar": () =>
        json({
          start: "2026-12-21",
          end: "2026-12-27",
          items: [calendarItem(currentUser === alice ? `${MARKER} movie` : "bob's movie")],
        }),
      "GET /api/v1/calendar/feed": () =>
        json({ path: currentUser === alice ? `${MARKER}-feed.ics` : "bob-feed.ics" }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "POST /api/v1/auth/logout": () => logoutGate,
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);

    currentUser = bob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    const callsBefore = meCalls;

    await act(async () => {
      resolveLogout(noContent());
    });
    await settle();
    await waitFor(() => expect(meCalls).toBeGreaterThan(callsBefore));

    expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    expect(screen.queryByText(SIGN_OUT_MESSAGE)).toBeNull();
  });

  it("clears the first person's library on the phone and loads it fresh when they sign in again", async () => {
    // Criterion 11 (criteria 1 and 7 on /m/library).
    const user = userEvent.setup();
    let signedIn = true;
    let libraryCalls = 0;
    const { client } = renderApp("/m/library", {
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "GET /api/v1/titles": () => {
        libraryCalls += 1;
        return json({
          items: [
            phoneTitle(libraryCalls === 1 ? `${MARKER} phone title` : "alice phone fresh"),
          ],
          total: 1,
          page: 1,
          page_size: 48,
        });
      },
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
    });

    expect((await screen.findAllByText(`${MARKER} phone title`)).length).toBeGreaterThan(0);
    await phoneSignOut(user);
    expect(await screen.findByRole("heading", { level: 2, name: "Sign in" })).toBeTruthy();
    expectNoMarker(client);

    await fillLogin(user, "alice", "correct horse");
    expect(await screen.findByRole("navigation", { name: "Phone navigation" })).toBeTruthy();
    await goTo("/m/library");

    expect((await screen.findAllByText("alice phone fresh")).length).toBeGreaterThan(0);
    expect(libraryCalls).toBeGreaterThanOrEqual(2);
    expect(screen.queryAllByText(`${MARKER} phone title`)).toHaveLength(0);
  });

  it("does not show or keep a phone library load that answers after the next person signed in", async () => {
    // Criterion 11 (criterion 2 on /m/library).
    const user = userEvent.setup();
    let signedIn = true;
    let titleCalls = 0;
    let resolveAlice!: (response: Response) => void;
    const aliceGate = new Promise<Response>((resolve) => {
      resolveAlice = resolve;
    });
    const { client } = renderApp("/m/library", {
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "GET /api/v1/titles": () => {
        titleCalls += 1;
        if (titleCalls === 1) return aliceGate;
        return json({
          items: [phoneTitle("bob phone title", 2)],
          total: 1,
          page: 1,
          page_size: 48,
        });
      },
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(bob);
      },
    });

    await waitFor(() => expect(titleCalls).toBe(1));
    await phoneSignOut(user);
    expect(await screen.findByRole("heading", { level: 2, name: "Sign in" })).toBeTruthy();
    await fillLogin(user, "bob", "correct horse");
    expect(await screen.findByRole("navigation", { name: "Phone navigation" })).toBeTruthy();
    await goTo("/m/library");
    expect((await screen.findAllByText("bob phone title")).length).toBeGreaterThan(0);

    await act(async () => {
      resolveAlice(
        json({
          items: [phoneTitle(`${MARKER} late phone title`, 1)],
          total: 1,
          page: 1,
          page_size: 48,
        }),
      );
    });
    await settle();

    expect(screen.queryAllByText(`${MARKER} late phone title`)).toHaveLength(0);
    expectNoMarker(client);
  });
});

describe("user changes during follow-up requests and sign-in", () => {
  function importScanItem(id: number) {
    return {
      folder: `/movies/Movie ${id} (2024)`,
      name: `Movie ${id}`,
      parsed_title: `Movie ${id}`,
      parsed_year: 2024,
      tmdb_id: null,
      tvdb_id: null,
      imdb_id: null,
      video_count: 1,
      size: 2_147_483_648,
      video_path: `/movies/Movie ${id} (2024)/movie${id}.mkv`,
      quality: "WEBDL-1080p",
      status: "new",
    };
  }

  function confidentMatch(req: { body: unknown }) {
    const body = req.body as { items: { folder: string }[] };
    return json({
      items: body.items.map((i) => ({
        folder: i.folder,
        candidates: [{ tmdb_id: 1, name: "Matched", year: 2024, poster_path: null }],
        confident: true,
        error: null,
      })),
    });
  }

  function importRoutes(scanItems: ReturnType<typeof importScanItem>[], extra: Record<string, Handler>) {
    return {
      "GET /api/v1/root-folders": () =>
        json({ items: [{ id: 7, path: "/movies", accessible: true }] }),
      "GET /api/v1/quality-profiles": () =>
        json({ items: [{ id: 1, name: "Default", is_default: true }] }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/library-import/scan": () => json({ items: scanItems, loose_files: 0 }),
      "POST /api/v1/library-import/match": confidentMatch,
      ...extra,
    };
  }

  it.each<["200" | "502" | "network", "a 200" | "a 502" | "a network error"]>([
    ["200", "a 200"],
    ["502", "a 502"],
    ["network", "a network error"],
  ])(
    "stops importing 120 folders when the user changes and the first answer is %s",
    async (answer) => {
      const user = userEvent.setup();
      let signedIn = true;
      let importCalls = 0;
      let releaseFirst!: (response: Response) => void;
      let failFirst!: (error: unknown) => void;
      const firstImport = new Promise<Response>((resolve, reject) => {
        releaseFirst = resolve;
        failFirst = reject;
      });
      const { api } = renderApp(
        "/movies/import",
        importRoutes(
          Array.from({ length: 120 }, (_, i) => importScanItem(i + 1)),
          {
            "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
            "POST /api/v1/auth/logout": () => {
              signedIn = false;
              return noContent();
            },
            "POST /api/v1/auth/login": () => {
              signedIn = true;
              return json(bob);
            },
            "POST /api/v1/library-import": () => {
              importCalls += 1;
              if (importCalls === 1) return firstImport;
              return json({ items: [], imported: 0, failed: 0 });
            },
          },
        ),
      );

      await screen.findByRole("option", { name: "/movies" });
      await user.selectOptions(screen.getByLabelText("Root folder"), "7");
      await user.click(screen.getByRole("button", { name: "Scan" }));
      await user.click(await screen.findByRole("button", { name: "Import 120 movies" }));
      await waitFor(() => expect(importCalls).toBe(1));

      await clickDesktopSignOut(user);
      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
      await fillLogin(user, "bob", "correct horse");
      expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
      await goTo("/movies/import");

      await act(async () => {
        if (answer === "network") failFirst(new TypeError("Failed to fetch"));
        else if (answer === "502") releaseFirst(json({ detail: "Bad gateway" }, 502));
        else releaseFirst(json({ items: [], imported: 0, failed: 0 }));
      });
      await settle();

      expect(importCalls).toBe(1);
      expect(
        api.calls.filter((c) => c.method === "POST" && c.path === "/api/v1/library-import"),
      ).toHaveLength(1);
      expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );

  it("stops matching folders when the user changes during the first match request", async () => {
    const user = userEvent.setup();
    let signedIn = true;
    let matchCalls = 0;
    let releaseFirst!: (response: Response) => void;
    const firstMatch = new Promise<Response>((resolve) => {
      releaseFirst = resolve;
    });
    const { api } = renderApp(
      "/movies/import",
      importRoutes(
        Array.from({ length: 120 }, (_, i) => importScanItem(i + 1)),
        {
          "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
          "POST /api/v1/auth/logout": () => {
            signedIn = false;
            return noContent();
          },
          "POST /api/v1/auth/login": () => {
            signedIn = true;
            return json(bob);
          },
          "POST /api/v1/library-import/match": (req) => {
            matchCalls += 1;
            if (matchCalls === 1) return firstMatch;
            return confidentMatch(req);
          },
        },
      ),
    );

    await screen.findByRole("option", { name: "/movies" });
    await user.selectOptions(screen.getByLabelText("Root folder"), "7");
    await user.click(screen.getByRole("button", { name: "Scan" }));
    await waitFor(() => expect(matchCalls).toBe(1));

    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    await fillLogin(user, "bob", "correct horse");
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    await goTo("/movies/import");

    await act(async () => {
      releaseFirst(json({ items: [] }));
    });
    await settle();

    expect(matchCalls).toBe(1);
    expect(
      api.calls.filter((c) => c.method === "POST" && c.path === "/api/v1/library-import/match"),
    ).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not send the second queued Discover change after the user changes", async () => {
    const user = userEvent.setup();
    let signedIn = true;
    let regionPuts = 0;
    let releasePut!: (response: Response) => void;
    const firstPut = new Promise<Response>((resolve) => {
      releasePut = resolve;
    });
    const { client, api } = renderApp("/settings/media", {
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(bob);
      },
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: true }),
      "GET /api/v1/settings/tmdb.language": () =>
        json({ key: "tmdb.language", value: "en-US", secret: false, is_set: true }),
      "GET /api/v1/settings/tmdb.discover_region": () =>
        json({ key: "tmdb.discover_region", value: "US", secret: false, is_set: true }),
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ key: "tmdb.discover_languages", value: [], secret: false, is_set: true }),
      "GET /api/v1/settings/fanart.api_key": () =>
        json({ key: "fanart.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/quality-profiles": () => json({ items: [] }),
      "GET /api/v1/custom-formats": () => json({ items: [] }),
      "PUT /api/v1/settings/tmdb.discover_region": () => {
        regionPuts += 1;
        if (regionPuts === 1) return firstPut;
        return json({
          key: "tmdb.discover_region",
          value: "DE",
          secret: false,
          is_set: true,
        });
      },
    });

    const region = await screen.findByLabelText("Discover Region");
    await user.selectOptions(region, "GB");
    await waitFor(() => expect(regionPuts).toBe(1));
    await user.selectOptions(region, "DE");
    expect(
      api.calls.filter(
        (c) => c.method === "PUT" && c.path === "/api/v1/settings/tmdb.discover_region",
      ),
    ).toHaveLength(1);

    await clickDesktopSignOut(user);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    await fillLogin(user, "bob", "correct horse");
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    await goTo("/settings/media");
    await waitFor(() =>
      expect((screen.getByLabelText("Discover Region") as HTMLSelectElement).value).toBe("US"),
    );

    await act(async () => {
      releasePut(
        json({ key: "tmdb.discover_region", value: "GB", secret: false, is_set: true }),
      );
    });
    await settle();

    expect(regionPuts).toBe(1);
    expect(
      api.calls.filter(
        (c) => c.method === "PUT" && c.path === "/api/v1/settings/tmdb.discover_region",
      ),
    ).toHaveLength(1);
    expect((screen.getByLabelText("Discover Region") as HTMLSelectElement).value).toBe("US");
    expect(
      (client.getQueryData(["settings", "tmdb.discover_region"]) as { value?: unknown } | undefined)
        ?.value,
    ).toBe("US");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("lets the next person sign out after an earlier sign-out hangs and ignores that old answer", async () => {
    const user = userEvent.setup();
    let currentUser = alice;
    let meCalls = 0;
    let logoutCalls = 0;
    let releaseAliceLogout!: (response: Response) => void;
    const aliceLogout = new Promise<Response>((resolve) => {
      releaseAliceLogout = resolve;
    });
    let releaseBobRetry!: (response: Response) => void;
    const bobRetry = new Promise<Response>((resolve) => {
      releaseBobRetry = resolve;
    });
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => {
        meCalls += 1;
        return json(currentUser);
      },
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        logoutCalls += 1;
        if (logoutCalls === 1) return aliceLogout;
        if (logoutCalls === 2) return json({ detail: "Server error" }, 500);
        if (logoutCalls === 3) return bobRetry;
        return json({ detail: "Unexpected sign-out" }, 500);
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    await waitFor(() => expect(logoutCalls).toBe(1));

    currentUser = bob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(screen.queryByText("Signing out…")).toBeNull();
    const bobButton = signOutButton();
    expect(bobButton.textContent).toBe("Sign out");
    expect(bobButton.getAttribute("aria-disabled")).toBeNull();

    await clickDesktopSignOut(user);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(logoutCalls).toBe(2);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText("Signing out…")).toBeNull();
    expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(logoutCalls).toBe(3));
    expect(screen.getByRole("button", { name: "Signing out…" })).toBeTruthy();
    const meCallsBefore = meCalls;

    await act(async () => {
      releaseAliceLogout(noContent());
    });
    await settle();
    await waitFor(() => expect(meCalls).toBeGreaterThan(meCallsBefore));

    expect(logoutCalls).toBe(3);
    expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(screen.getByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    const pendingButton = screen.getByRole("button", { name: "Signing out…" });
    expect(pendingButton.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(pendingButton);
    await settle();
    expect(logoutCalls).toBe(3);

    await act(async () => {
      releaseBobRetry(noContent());
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("does not let an old sign-out failure replace the next person's message", async () => {
    const user = userEvent.setup();
    let currentUser = alice;
    let logoutCalls = 0;
    let releaseAliceLogout!: (response: Response) => void;
    const aliceLogout = new Promise<Response>((resolve) => {
      releaseAliceLogout = resolve;
    });
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => json(currentUser),
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/logout": () => {
        logoutCalls += 1;
        if (logoutCalls === 1) return aliceLogout;
        return json({ detail: "Server error" }, 500);
      },
    });

    await screen.findByRole("link", { name: "Signed in as alice" });
    await clickDesktopSignOut(user);
    await waitFor(() => expect(logoutCalls).toBe(1));

    currentUser = bob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    await clickDesktopSignOut(user);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(logoutCalls).toBe(2);

    await act(async () => {
      releaseAliceLogout(json({ detail: "Bad gateway" }, 502));
    });
    await settle();

    expect(logoutCalls).toBe(2);
    expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(screen.getByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText("Signing out…")).toBeNull();
  });

  it("does not sign the new person out when a session check running during sign-in answers 401 later", async () => {
    const user = userEvent.setup();
    let meCalls = 0;
    let releaseLateMe!: (response: Response) => void;
    const lateMe = new Promise<Response>((resolve) => {
      releaseLateMe = resolve;
    });
    const { client } = renderApp("/calendar?view=agenda", {
      "GET /api/v1/auth/me": () => {
        meCalls += 1;
        if (meCalls === 1) return unauthorized();
        return lateMe;
      },
      ...calendarRoutes(`${MARKER} movie`, `${MARKER}-feed.ics`),
      "POST /api/v1/auth/login": () => json(bob),
    });

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    void client.refetchQueries({ queryKey: ["auth-me"] }).catch(() => {});
    await waitFor(() => expect(meCalls).toBe(2));

    await fillLogin(user, "bob", "correct horse");
    expect(await screen.findByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(client.getQueryData(["auth-me"])).toEqual(bob);

    await act(async () => {
      releaseLateMe(unauthorized());
    });
    await settle();

    expect(client.getQueryData(["auth-me"])).toEqual(bob);
    expect(screen.getByRole("link", { name: "Signed in as bob" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });

  it("clears the phone library search when the person changes directly", async () => {
    const user = userEvent.setup();
    let currentUser = alice;
    const { client } = renderApp("/m/library", {
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(currentUser),
      "GET /api/v1/titles": () =>
        json({
          items: [
            phoneTitle(
              currentUser === alice ? `${MARKER} phone title` : "bob's phone title",
              currentUser === alice ? 1 : 2,
            ),
          ],
          total: 1,
          page: 1,
          page_size: 48,
        }),
    });

    expect((await screen.findAllByText(`${MARKER} phone title`)).length).toBeGreaterThan(0);
    const search = screen.getByRole("searchbox", { name: "Search library" }) as HTMLInputElement;
    fireEvent.change(search, { target: { value: "Arrival" } });
    expect(search.value).toBe("Arrival");

    currentUser = bob;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
    await waitFor(() => expect(window.location.pathname).toBe("/m/discover"));
    await goTo("/m/library");

    expect((await screen.findAllByText("bob's phone title")).length).toBeGreaterThan(0);
    const freshSearch = screen.getByRole("searchbox", { name: "Search library" }) as HTMLInputElement;
    expect(freshSearch.value).toBe("");
    expect(screen.queryAllByText(`${MARKER} phone title`)).toHaveLength(0);
    expect(window.location.search).not.toContain("q=");

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 350));
    });
    expect(
      (screen.getByRole("searchbox", { name: "Search library" }) as HTMLInputElement).value,
    ).toBe("");
    expect(window.location.search).not.toContain("q=");
    expect((await screen.findAllByText("bob's phone title")).length).toBeGreaterThan(0);
  });
});
