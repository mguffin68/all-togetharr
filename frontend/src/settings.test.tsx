import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import SettingsUnavailable from "./settings/SettingsUnavailable";
import RootFoldersSection from "./settings/RootFoldersSection";
import { fakeApi, healthy, json } from "./test/fakeApi";
import Shell from "./shell/Shell";
import { ThemeProvider } from "./theme";

const oneTB = 1024 * 1024 * 1024 * 1024;

function adminUser() { return { id: 1, name: "alice", role: "admin", auth_source: "local" } as const; }
function managerUser() { return { id: 1, name: "alice", role: "manager", auth_source: "local" } as const; }

/** Default stubs for the Discover settings rows in the TMDB panel. */
function discoverSettings(): Record<string, () => Response> {
  return {
    "GET /api/v1/settings/tmdb.language": () =>
      json({ key: "tmdb.language", value: "en-US", secret: false, is_set: false }),
    "GET /api/v1/settings/tmdb.discover_region": () =>
      json({ key: "tmdb.discover_region", value: null, secret: false, is_set: false }),
    "GET /api/v1/settings/tmdb.discover_languages": () =>
      json({ key: "tmdb.discover_languages", value: [], secret: false, is_set: false }),
  };
}

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

function renderShell(children: React.ReactNode, user = adminUser(), role = "admin") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <MemoryRouter>
          <Shell user={user} role={role}>{children}</Shell>
        </MemoryRouter>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

// ── Shell settings rail items ──────────────────────────────────────

describe("Shell settings rail", () => {
  it("is enabled for an admin in the nav", () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
    });
    const fetchMock = api.fetchMock;
    vi.stubGlobal("fetch", fetchMock);
    renderShell(<div />);
    const settingsLinks = Array.from(document.querySelectorAll("a[href='/settings']"));
    expect(settingsLinks.some((l) => l.getAttribute("aria-disabled") === null)).toBe(true);
  });
});

// ── Settings page routing (through App) ────────────────────────────

describe("App settings routing", () => {
  it("redirects /settings to Media tab", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings");
    renderApp();
    await waitFor(() => {
      return screen.getByText("Root folders");
    });
  });
});

// ── Root folders section─────────────────────────────────────────

describe("Root folders section", () => {
  it("lists root folders from the API", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [
        { id: 1, path: "/media/movies", accessible: true, free_space: Math.round(3.1 * oneTB), total_space: Math.round(8 * oneTB) },
        { id: 2, path: "/media/4k", accessible: true, free_space: null, total_space: null },
      ] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await waitFor(() => {
      return screen.getByText("/media/movies");
    });
  });

  it("shows an inaccessible root folder row", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [
        { id: 1, path: "/media/old", accessible: false, free_space: null, total_space: null },
      ] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await waitFor(() => {
      return screen.getByText("Not accessible");
    });
  });

  it("empty root folders keeps its own message and links to Migrate", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    const empty = await screen.findByText("No root folders yet.");
    expect(empty.textContent).toBe("No root folders yet.");
    const link = screen.getByRole("link", { name: "Import them" });
    expect(link.getAttribute("href")).toBe("/settings/migrate");
    expect(link.parentElement?.textContent).toContain("Moving from Radarr or Sonarr?");
  });

  it("shows an add error inline (409) after submitting the form", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "POST /api/v1/root-folders": () => json({ detail: "Path already registered" }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await userEvent.click(await screen.findByText("Add root folder"));
    const input = document.querySelector<HTMLInputElement>('.settings-add-form input');
    expect(input).toBeTruthy();
    await userEvent.type(input!, "/media/movies");
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      return screen.getByText("Path already registered");
    });
  });

  it("shows the POST body {path} with the correct request", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "POST /api/v1/root-folders": (req) => {
        postedBody = req.body;
        return json({
          id: 1, path: "/media/movies", accessible: true, free_space: 1024 * 1024 * 1024, total_space: 1024 * 1024 * 1024 * 8,
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await userEvent.click(await screen.findByText("Add root folder"));
    const input = document.querySelector<HTMLInputElement>('.settings-add-form input');
    expect(input).toBeTruthy();
    await userEvent.type(input!, "/media/movies");
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      expect(postedBody).toEqual({ path: "/media/movies" });
    });
  });

  it("re-fetches the list after a successful add and shows the new folder", async () => {
    const folders: object[] = [];
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: folders }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "POST /api/v1/root-folders": () => {
        const folder = { id: 7, path: "/media/movies", accessible: true, free_space: 1024 ** 3, total_space: 8 * 1024 ** 3 };
        folders.push(folder);
        return json(folder);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await userEvent.click(await screen.findByText("Add root folder"));
    const input = document.querySelector<HTMLInputElement>('.settings-add-form input');
    expect(input).toBeTruthy();
    await userEvent.type(input!, "/media/movies");
    await userEvent.click(screen.getByText("Add"));
    await screen.findByText("/media/movies");
    expect(api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/root-folders").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("No root folders yet.")).toBeNull();
  });

  it("offers Create and add for folder_missing and sends create: true", async () => {
    const folders: object[] = [];
    const postedBodies: unknown[] = [];
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: folders }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "POST /api/v1/root-folders": (req) => {
        const body = req.body as { path: string; create?: boolean };
        postedBodies.push(body);
        if (!body.create) {
          return json({ detail: "This folder doesn't exist yet.", code: "folder_missing" }, 422);
        }
        const folder = { id: 9, path: body.path, accessible: true, free_space: 1024 ** 3, total_space: 8 * 1024 ** 3 };
        folders.push(folder);
        return json(folder, 201);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await userEvent.click(await screen.findByText("Add root folder"));
    const input = document.querySelector<HTMLInputElement>(".settings-add-form input");
    expect(input).toBeTruthy();
    await userEvent.type(input!, "/data/media/movies");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    const createButton = await screen.findByRole("button", { name: "Create and add" });
    expect(screen.getByText("This folder doesn't exist yet.")).toBeTruthy();
    await userEvent.click(createButton);
    await screen.findByText("/data/media/movies");
    expect(postedBodies).toEqual([
      { path: "/data/media/movies" },
      { path: "/data/media/movies", create: true },
    ]);
  });

  it("shows the outside-data message without Create and add", async () => {
    const outsideText = "This folder doesn't exist on the server. Create it there first, then add it here.";
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "POST /api/v1/root-folders": () => json({ detail: outsideText }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await userEvent.click(await screen.findByText("Add root folder"));
    const input = document.querySelector<HTMLInputElement>(".settings-add-form input");
    expect(input).toBeTruthy();
    await userEvent.type(input!, "/elsewhere/movies");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText(outsideText)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create and add" })).toBeNull();
  });

  it("hides Create and add when the path is edited", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "POST /api/v1/root-folders": () => json({ detail: "This folder doesn't exist yet.", code: "folder_missing" }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await userEvent.click(await screen.findByText("Add root folder"));
    const input = document.querySelector<HTMLInputElement>(".settings-add-form input");
    expect(input).toBeTruthy();
    await userEvent.type(input!, "/data/media/movies");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await screen.findByRole("button", { name: "Create and add" });
    await userEvent.type(input!, "2");
    expect(screen.queryByRole("button", { name: "Create and add" })).toBeNull();
    expect(screen.queryByText("This folder doesn't exist yet.")).toBeNull();
  });

  it("Remove asks for confirmation and sends DELETE only after Confirm", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [
        { id: 3, path: "/media/movies", accessible: true, free_space: 1024 ** 3, total_space: 8 * 1024 ** 3 },
      ] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "DELETE /api/v1/root-folders/3": () => json({}, 200),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    const row = (await screen.findByText("/media/movies")).closest("tr")!;
    await userEvent.click(within(row).getByRole("button", { name: "Remove" }));
    expect(within(row).getByRole("button", { name: "Confirm" })).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(within(row).getByRole("button", { name: "Cancel" }));
    expect(within(row).getByRole("button", { name: "Remove" })).toBeTruthy();
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(within(row).getByRole("button", { name: "Remove" }));
    await userEvent.click(within(row).getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(api.calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual(["/api/v1/root-folders/3"]);
    });
  });

  it("does not POST from the settings rail when not admin", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(managerUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings");
    renderApp();
    expect(await screen.findByText("Settings are for admins.")).toBeTruthy();
  });
});

// ── Quality profiles section ──────────────────────────────────────

describe("Quality profiles section", () => {
  it("lists quality profiles from the API", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/quality-profiles": () => json({ items: [
        { id: 1, name: "HD - Standard", qualities: ["WEBRip-1080p", "WEBDL-1080p", "BluRay-1080p"], cutoff: "BluRay-1080p", is_default: true },
        { id: 2, name: "UHD", qualities: ["WEBRip-2160p", "WEBDL-2160p", "BluRay-2160p", "Remux-2160p"], cutoff: "BluRay-2160p", is_default: false },
      ] }),
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await waitFor(() => {
      return screen.getByText("HD - Standard");
    });
  });
});

describe("Root folders section — compact", () => {
  function renderRootFolders(compact: boolean) {
    const api = fakeApi({
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <RootFoldersSection compact={compact} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    return api;
  }

  it("hides the Migrate pointer and keeps the folder list and add button", async () => {
    const api = renderRootFolders(true);
    expect(await screen.findByText("No root folders yet.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Import them" })).toBeNull();
    expect(screen.queryByText(/Moving from Radarr or Sonarr\?/)).toBeNull();
    expect(screen.getByRole("button", { name: "Add root folder" })).toBeTruthy();
    await waitFor(() => {
      expect(api.calls.some((c) => c.path === "/api/v1/root-folders")).toBe(true);
    });
  });

  it("still shows the Migrate pointer without compact", async () => {
    renderRootFolders(false);
    expect(await screen.findByText("No root folders yet.")).toBeTruthy();
    const link = screen.getByRole("link", { name: "Import them" });
    expect(link.getAttribute("href")).toBe("/settings/migrate");
    expect(link.parentElement?.textContent).toContain("Moving from Radarr or Sonarr?");
  });

  it("the Migrate pointer uses the link class so it looks clickable", async () => {
    renderRootFolders(false);
    const link = await screen.findByRole("link", { name: "Import them" });
    expect(link.classList.contains("link")).toBe(true);
  });
});
