import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SetupChecklist from "./home/SetupChecklist";
import NeedsAttentionPanel from "./home/NeedsAttentionPanel";
import HomePage from "./home/HomePage";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const TMDB_DONE = { key: "tmdb.api_key", value: null, secret: true, is_set: true };
const TMDB_NOT_SET = { key: "tmdb.api_key", value: null, secret: true, is_set: false };
const CLIENT_ENABLED = {
  id: 1,
  kind: "qbittorrent",
  base_url: "http://localhost:8080",
  username: "",
  has_password: false,
  category: "",
  enabled: true,
};
const CLIENT_DISABLED = { ...CLIENT_ENABLED, enabled: false };
const INDEXERS_ENABLED = [{ id: 1, enabled: true }];
const ROOT_ONE = {
  items: [
    { id: 1, path: "/data", accessible: true, free_space: null, total_space: null },
  ],
};
const ROOT_EMPTY = { items: [] };
const MEDIA_DONE = [
  {
    id: 1,
    kind: "jellyfin",
    base_url: "http://localhost:8096",
    has_api_key: true,
    enabled: true,
    path_mappings: [],
    public_url: null,
    is_active: true,
    native_url: null,
  },
];
const MEDIA_INACTIVE = [{ ...MEDIA_DONE[0], is_active: false }];

type SetupOverrides = Record<string, { status?: number; body?: unknown }>;

function setupFetch(
  overrides: SetupOverrides = {},
  putStatus = 200,
  neverResolveSetup = false,
  neverResolvePut = false,
  putBody: unknown = { state: "done" },
) {
  const defaults: Record<string, unknown> = {
    "/api/v1/settings/tmdb.api_key": TMDB_DONE,
    "/api/v1/download-client": CLIENT_ENABLED,
    "/api/v1/indexers": INDEXERS_ENABLED,
    "/api/v1/root-folders": ROOT_ONE,
    "/api/v1/media-server/servers": MEDIA_DONE,
  };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = input instanceof Request ? input.url : String(input);
    const url = new URL(raw, "http://localhost");
    const method = init?.method ?? "GET";
    if (method === "PUT" && url.pathname === "/api/v1/setup") {
      if (neverResolvePut) return new Promise(() => {}) as unknown as Response;
      if (putStatus >= 300) return json({ detail: "boom" }, putStatus);
      return json(putBody);
    }
    if (method === "GET" && url.pathname in defaults) {
      if (neverResolveSetup) return new Promise(() => {}) as unknown as Response;
      const override = overrides[url.pathname];
      if (override) return json(override.body ?? null, override.status ?? 200);
      return json(defaults[url.pathname]);
    }
    return json({ detail: "Not Found" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderWithProviders(component: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{component}</MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, client };
}

function renderChecklist(
  overrides: SetupOverrides = {},
  putStatus = 200,
  neverResolveSetup = false,
  neverResolvePut = false,
  putBody: unknown = { state: "done" },
) {
  const fetchMock = setupFetch(
    overrides,
    putStatus,
    neverResolveSetup,
    neverResolvePut,
    putBody,
  );
  const { client } = renderWithProviders(<SetupChecklist />);
  return { fetchMock, client };
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

// ── SetupChecklist ────────────────────────────────────────────

describe("SetupChecklist", () => {
  it("shows counts, Done/To do/Optional tags and Set up links", async () => {
    renderChecklist({
      "/api/v1/indexers": { body: [] },
      "/api/v1/root-folders": { body: ROOT_EMPTY },
      "/api/v1/media-server/servers": { body: MEDIA_INACTIVE },
    });
    await waitFor(() => {
      return screen.getByText("Finish setting up");
    });
    const section = document.querySelector(".panel-home-setup") as HTMLElement;
    expect(section).toBeTruthy();
    expect(within(section).getByText("2 of 4 done")).toBeTruthy();

    // Done rows: tag--ok, no link.
    const tmdbRow = within(section).getByText("TMDB key").closest(".warn") as HTMLElement;
    expect(within(tmdbRow).getByText("Done").className).toContain("tag--ok");
    expect(within(tmdbRow).queryByRole("link")).toBeNull();
    const clientRow = within(section).getByText("Download client").closest(".warn") as HTMLElement;
    expect(within(clientRow).getByText("Done").className).toContain("tag--ok");
    expect(within(clientRow).queryByRole("link")).toBeNull();

    // Not-done required rows: To do + Set up link to /setup/<id>.
    const indexersRow = within(section).getByText("Indexers").closest(".warn") as HTMLElement;
    expect(within(indexersRow).getByText("To do").className).toContain("tag--neutral");
    const indexersLink = within(indexersRow).getByRole("link", { name: "Set up Indexers" });
    expect(indexersLink.getAttribute("href")).toBe("/setup/indexers");
    expect(indexersLink.getAttribute("aria-label")).toBe("Set up Indexers");
    expect(indexersLink.className).toBe("link");
    expect(indexersLink.textContent).toBe("Set up");

    const rootRow = within(section).getByText("Root folders").closest(".warn") as HTMLElement;
    expect(within(rootRow).getByText("To do").className).toContain("tag--neutral");
    const rootLink = within(rootRow).getByRole("link", { name: "Set up Root folders" });
    expect(rootLink.getAttribute("href")).toBe("/setup/root-folders");
    expect(rootLink.className).toBe("link");

    // Media server is optional.
    const mediaRow = within(section).getByText("Media server").closest(".warn") as HTMLElement;
    expect(within(mediaRow).getByText("Optional").className).toContain("tag--neutral");
    const mediaLink = within(mediaRow).getByRole("link", { name: "Set up Media server" });
    expect(mediaLink.getAttribute("href")).toBe("/setup/media-server");
    expect(mediaLink.className).toBe("link");
  });

  it("shows Done for a configured media server too", async () => {
    renderChecklist({ "/api/v1/indexers": { body: [] } });
    await waitFor(() => {
      return screen.getByText("3 of 4 done");
    });
    const section = document.querySelector(".panel-home-setup") as HTMLElement;
    const mediaRow = within(section).getByText("Media server").closest(".warn") as HTMLElement;
    expect(within(mediaRow).getByText("Done").className).toContain("tag--ok");
    expect(within(mediaRow).queryByRole("link")).toBeNull();
    expect(screen.getAllByText("Done")).toHaveLength(4);
  });

  it("shows All done, the complete message and a Close button when all required steps are done", async () => {
    renderChecklist({
      "/api/v1/media-server/servers": { body: MEDIA_INACTIVE },
    });
    await waitFor(() => {
      return screen.getByText("All done");
    });
    expect(screen.queryByText(/of 4 done/)).toBeNull();
    expect(screen.getByText("Setup is complete. Enjoy the ride.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Close" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Hide this list" })).toBeNull();
    // All five rows still show; media server is still Optional.
    expect(screen.getAllByText("Done")).toHaveLength(4);
    expect(screen.getByText("Optional")).toBeTruthy();
  });

  it("sends PUT /api/v1/setup with \"done\" when Hide this list is clicked", async () => {
    const { fetchMock } = renderChecklist({ "/api/v1/indexers": { body: [] } });
    await waitFor(() => {
      return screen.getByRole("button", { name: "Hide this list" });
    });
    await userEvent.click(screen.getByRole("button", { name: "Hide this list" }));
    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(
        (call) => String(call[0]) === "/api/v1/setup" && call[1]?.method === "PUT",
      );
      expect(putCall).toBeTruthy();
      expect(JSON.parse(String(putCall?.[1]?.body))).toEqual({ state: "done" });
    });
  });

  it("sends PUT /api/v1/setup with \"done\" when Close is clicked", async () => {
    const { fetchMock } = renderChecklist({
      "/api/v1/media-server/servers": { body: MEDIA_INACTIVE },
    });
    await waitFor(() => {
      return screen.getByRole("button", { name: "Close" });
    });
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(
        (call) => String(call[0]) === "/api/v1/setup" && call[1]?.method === "PUT",
      );
      expect(putCall).toBeTruthy();
      expect(JSON.parse(String(putCall?.[1]?.body))).toEqual({ state: "done" });
    });
  });

  it("disables the button while the save is in flight", async () => {
    const { fetchMock } = renderChecklist(
      { "/api/v1/indexers": { body: [] } },
      200,
      false,
      true,
    );
    await waitFor(() => {
      return screen.getByRole("button", { name: "Hide this list" });
    });
    const button = screen.getByRole("button", { name: "Hide this list" }) as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    await userEvent.click(button);
    await waitFor(() => {
      expect(button.disabled).toBe(true);
    });
    const puts = fetchMock.mock.calls.filter(
      (call) => String(call[0]) === "/api/v1/setup" && call[1]?.method === "PUT",
    );
    expect(puts).toHaveLength(1);
  });

  it("shows a save error when the PUT fails", async () => {
    renderChecklist({ "/api/v1/indexers": { body: [] } }, 500);
    await waitFor(() => {
      return screen.getByRole("button", { name: "Hide this list" });
    });
    await userEvent.click(screen.getByRole("button", { name: "Hide this list" }));
    await waitFor(() => {
      return screen.getByText("Couldn't save. Try again.");
    });
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe("Couldn't save. Try again.");
    expect(alert.className).toBe("panel-error");
  });

  it("shows the save error when PUT answers an unexpected state", async () => {
    renderChecklist({ "/api/v1/indexers": { body: [] } }, 200, false, false, {
      state: "guide",
    });
    await screen.findByRole("button", { name: "Hide this list" });
    await userEvent.click(screen.getByRole("button", { name: "Hide this list" }));
    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
  });

  it("shows nothing while loading", () => {
    renderChecklist({}, 200, true);
    expect(screen.queryByText("Finish setting up")).toBeNull();
    expect(document.querySelector(".panel-home-setup")).toBeNull();
  });

  it("shows Couldn't check the setup. in place of the rows on error, keeping the button", async () => {
    renderChecklist({ "/api/v1/settings/tmdb.api_key": { status: 500, body: { detail: "boom" } } });
    await waitFor(() => {
      return screen.getByText("Couldn't check the setup.");
    });
    expect(screen.queryByText("TMDB key")).toBeNull();
    expect(screen.queryByText("Setup is complete. Enjoy the ride.")).toBeNull();
    expect(screen.getByRole("button", { name: "Hide this list" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });

  it("keeps the rows and count when a background refetch fails", async () => {
    const overrides: SetupOverrides = {
      "/api/v1/indexers": { body: [] },
      "/api/v1/root-folders": { body: ROOT_EMPTY },
    };
    const { fetchMock, client } = renderChecklist(overrides);
    await screen.findByText("2 of 4 done");

    overrides["/api/v1/media-server/servers"] = {
      status: 500,
      body: { detail: "boom" },
    };
    await act(async () => {
      await client.invalidateQueries({ queryKey: ["media-server", "servers"] });
    });
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter((call) =>
          String(call[0]).includes("/api/v1/media-server/servers"),
        ).length,
      ).toBeGreaterThan(1),
    );
    await waitFor(() =>
      expect(client.getQueryState(["media-server", "servers"])?.status).toBe("error"),
    );

    expect(screen.getByText("Finish setting up")).toBeTruthy();
    expect(screen.getByText("2 of 4 done")).toBeTruthy();
    expect(screen.queryByText("Couldn't check the setup.")).toBeNull();
    const section = document.querySelector(".panel-home-setup") as HTMLElement;
    for (const title of ["TMDB key", "Download client", "Indexers", "Root folders", "Media server"]) {
      expect(within(section).getByText(title)).toBeTruthy();
    }
    const tmdbRow = within(section).getByText("TMDB key").closest(".warn") as HTMLElement;
    expect(within(tmdbRow).getByText("Done").className).toContain("tag--ok");
    const indexersRow = within(section).getByText("Indexers").closest(".warn") as HTMLElement;
    expect(within(indexersRow).getByText("To do").className).toContain("tag--neutral");
    const mediaRow = within(section).getByText("Media server").closest(".warn") as HTMLElement;
    expect(within(mediaRow).getByText("Done").className).toContain("tag--ok");
  });

  it("keeps the four required rows when only the media server list fails at first load", async () => {
    renderChecklist({
      "/api/v1/media-server/servers": { status: 500, body: { detail: "boom" } },
    });
    await screen.findByText("All done");
    expect(screen.queryByText("Couldn't check the setup.")).toBeNull();
    expect(screen.getByText("Setup is complete. Enjoy the ride.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Close" })).toBeTruthy();

    const section = document.querySelector(".panel-home-setup") as HTMLElement;
    for (const title of ["TMDB key", "Download client", "Indexers", "Root folders"]) {
      const row = within(section).getByText(title).closest(".warn") as HTMLElement;
      expect(within(row).getByText("Done").className).toContain("tag--ok");
      expect(within(row).queryByRole("link")).toBeNull();
    }
    const mediaRow = within(section).getByText("Media server").closest(".warn") as HTMLElement;
    expect(within(mediaRow).getByText("Optional").className).toContain("tag--neutral");
    expect(within(mediaRow).queryByText("Done")).toBeNull();
    expect(within(mediaRow).getByRole("link", { name: "Set up Media server" })).toBeTruthy();
  });
});

// ── HomePage visibility ───────────────────────────────────────

describe("HomePage setup checklist visibility", () => {
  const SETUP_ENDPOINTS = [
    "/api/v1/settings/tmdb.api_key",
    "/api/v1/indexers",
    "/api/v1/media-server/servers",
  ];

  function renderHome(role: string, setupState?: string | null) {
    // The other Home panels 404 in this harness; that is fine, they
    // render their own error states and the checklist still mounts.
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      const method = init?.method ?? "GET";
      if (method === "PUT" && url.pathname === "/api/v1/setup") {
        return json({ state: "done" });
      }
      const setupDefaults: Record<string, unknown> = {
        "/api/v1/settings/tmdb.api_key": TMDB_DONE,
        "/api/v1/download-client": CLIENT_ENABLED,
        "/api/v1/indexers": [],
        "/api/v1/root-folders": ROOT_EMPTY,
        "/api/v1/media-server/servers": MEDIA_DONE,
      };
      if (method === "GET" && url.pathname in setupDefaults) {
        return json(setupDefaults[url.pathname]);
      }
      if (url.pathname === "/api/v1/health/checks") {
        return json({
          items: [
            { source: "requests", level: "warning", message: "Requests are off.", fix: "Turn them on.", todo: true },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    const { client } = renderWithProviders(<HomePage role={role} setupState={setupState} />);
    return { client, fetchMock };
  }

  it("shows the checklist first for an admin in the checklist state", async () => {
    renderHome("admin", "checklist");
    await waitFor(() => {
      return screen.getByText("Finish setting up");
    });
    const main = document.querySelector(".home-main") as HTMLElement;
    expect(main.firstElementChild?.classList.contains("panel-home-setup")).toBe(true);
  });

  it("hides the checklist when setupState is not checklist", async () => {
    const { client, fetchMock } = renderHome("admin", "guide");
    await waitFor(() =>
      expect(client.getQueryState(["health-checks"])?.status).toBe("success"),
    );
    // Waiting for a settled Home panel proves the page has finished
    // rendering its real state, not just its pending placeholders.
    expect(await screen.findByText("Requests are off.")).toBeTruthy();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByText("Finish setting up")).toBeNull();
    for (const path of SETUP_ENDPOINTS) {
      expect(fetchMock.mock.calls.some((c) => String(c[0]).includes(path))).toBe(false);
    }
  });

  it("hides the checklist for a manager even in the checklist state", async () => {
    const { client, fetchMock } = renderHome("manager", "checklist");
    await waitFor(() =>
      expect(client.getQueryState(["health-checks"])?.status).toBe("success"),
    );
    expect(await screen.findByText("Requests are off.")).toBeTruthy();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByText("Finish setting up")).toBeNull();
    for (const path of SETUP_ENDPOINTS) {
      expect(fetchMock.mock.calls.some((c) => String(c[0]).includes(path))).toBe(false);
    }
  });

  it("when the checklist shows, Home's needs-attention panel hides setup todos but keeps requests todos", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const raw = input instanceof Request ? input.url : String(input);
        const url = new URL(raw, "http://localhost");
        const method = init?.method ?? "GET";
        const setupDefaults: Record<string, unknown> = {
          "/api/v1/settings/tmdb.api_key": TMDB_NOT_SET,
          "/api/v1/download-client": CLIENT_DISABLED,
          "/api/v1/indexers": [],
          "/api/v1/root-folders": ROOT_EMPTY,
          "/api/v1/media-server/servers": MEDIA_INACTIVE,
        };
        if (method === "GET" && url.pathname in setupDefaults) {
          return json(setupDefaults[url.pathname]);
        }
        if (url.pathname === "/api/v1/health/checks") {
          return json({
            items: [
              { source: "tmdb", level: "warning", message: "No TMDB key yet.", fix: "Add a key.", todo: true },
              { source: "requests", level: "warning", message: "Requests are off.", fix: "Turn them on.", todo: true },
              { source: "root_folders", level: "error", message: "Root folder is not accessible.", fix: "Fix the path." },
            ],
            checked_at: "2026-01-01T12:00:00Z",
          });
        }
        return json({ detail: "Not Found" }, 404);
      }),
    );
    renderWithProviders(<HomePage role="admin" setupState="checklist" />);
    await waitFor(() => {
      return screen.getByText("Finish setting up");
    });
    await waitFor(() => {
      return screen.getByText("Requests are off.");
    });
    expect(screen.queryByText("No TMDB key yet.")).toBeNull();
    expect(screen.getByText("Root folder is not accessible.")).toBeTruthy();
  });
});

// ── NeedsAttentionPanel hideSetup ─────────────────────────────

describe("NeedsAttentionPanel hideSetup", () => {
  function renderAttention(
    items: unknown[],
    options: { hideSetup?: boolean; role?: string } = {},
  ) {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/health/checks") {
        return json({ items, checked_at: "2026-01-01T12:00:00Z" });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    const { client } = renderWithProviders(
      <NeedsAttentionPanel role={options.role} hideSetup={options.hideSetup} />,
    );
    return { fetchMock, client };
  }

  it("hides setup todos for tmdb, download_client, indexers and root_folders", async () => {
    const { client } = renderAttention(
      [
        { source: "tmdb", level: "warning", message: "No TMDB key yet.", fix: "Add a key.", todo: true },
        { source: "download_client", level: "warning", message: "No download client.", fix: "Add one.", todo: true },
        { source: "indexers", level: "warning", message: "No indexers.", fix: "Add one.", todo: true },
        { source: "root_folders", level: "warning", message: "No root folders yet.", fix: "Add one.", todo: true },
        { source: "requests", level: "warning", message: "Requests are off.", fix: "Turn them on.", todo: true },
      ],
      { hideSetup: true, role: "admin" },
    );
    await waitFor(() =>
      expect(client.getQueryState(["health-checks"])?.status).toBe("success"),
    );
    expect(await screen.findByText("Requests are off.")).toBeTruthy();
    expect(screen.getByText("Needs attention")).toBeTruthy();
    expect(screen.queryByText("No TMDB key yet.")).toBeNull();
    expect(screen.queryByText("No download client.")).toBeNull();
    expect(screen.queryByText("No indexers.")).toBeNull();
    expect(screen.queryByText("No root folders yet.")).toBeNull();
    expect(screen.getAllByText("To do")).toHaveLength(1);
  });

  it("keeps a requests todo when hideSetup is on", async () => {
    renderAttention(
      [
        { source: "tmdb", level: "warning", message: "No TMDB key yet.", fix: "Add a key.", todo: true },
        { source: "requests", level: "warning", message: "Requests are off.", fix: "Turn them on.", todo: true },
      ],
      { hideSetup: true, role: "admin" },
    );
    await waitFor(() => {
      return screen.getByText("Requests are off.");
    });
    expect(screen.queryByText("No TMDB key yet.")).toBeNull();
    expect(screen.getAllByText("To do")).toHaveLength(1);
  });

  it("keeps a real root_folders fault when hideSetup is on", async () => {
    renderAttention(
      [
        { source: "root_folders", level: "error", message: "Root folder is not accessible.", fix: "Fix the path." },
      ],
      { hideSetup: true, role: "admin" },
    );
    await waitFor(() => {
      return screen.getByText("Root folder is not accessible.");
    });
    expect(screen.getByText("Error")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Settings" }).getAttribute("href")).toBe("/settings/media");
  });

  it("filters before slicing: six items, four setup todos, two real faults", async () => {
    renderAttention(
      [
        { source: "tmdb", level: "warning", message: "Todo TMDB", fix: "x", todo: true },
        { source: "download_client", level: "warning", message: "Todo client", fix: "x", todo: true },
        { source: "indexers", level: "warning", message: "Todo indexers", fix: "x", todo: true },
        { source: "root_folders", level: "warning", message: "Todo root", fix: "x", todo: true },
        { source: "indexers", level: "error", message: "Real indexer fault", fix: "x" },
        { source: "media_server", level: "warning", message: "Real media fault", fix: "x" },
      ],
      { hideSetup: true, role: "admin" },
    );
    await waitFor(() => {
      return screen.getByText("Real indexer fault");
    });
    expect(screen.getByText("Real media fault")).toBeTruthy();
    expect(screen.queryByText("Todo TMDB")).toBeNull();
    expect(screen.queryByText("Todo client")).toBeNull();
    expect(screen.queryByText("Todo indexers")).toBeNull();
    expect(screen.queryByText("Todo root")).toBeNull();
    expect(screen.queryByText(/and \d+ more/)).toBeNull();
    expect(screen.queryAllByText("To do")).toHaveLength(0);
  });

  it("shows setup todos when hideSetup is off", async () => {
    renderAttention(
      [
        { source: "tmdb", level: "warning", message: "No TMDB key yet.", fix: "Add a key.", todo: true },
      ],
      { role: "admin" },
    );
    await waitFor(() => {
      return screen.getByText("No TMDB key yet.");
    });
    expect(screen.getByText("To do")).toBeTruthy();
  });
});
