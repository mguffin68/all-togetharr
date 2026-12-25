import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import SystemPage from "./system/SystemPage";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const AT = "2026-11-21T08:00:00Z";

function historyItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    title_id: 10 + id,
    title_name: `Title ${id}`,
    type: "added",
    payload: { name: `Title ${id}` },
    created_at: AT,
    ...extra,
  };
}

function blocklistItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    title_id: 20 + id,
    title_name: `Title ${id}`,
    indexer_id: 1,
    release_name: `Rel.${id}`,
    release_guid: null,
    reason: "rejected",
    download_id: null,
    created_at: AT,
    ...extra,
  };
}

function makeApi(opts: Partial<Record<string, Handler>> = {}) {
  return fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/health/checks": () =>
      json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    "GET /api/v1/history": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/blocklist": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    ...opts,
  });
}

function renderActivity(initialPath: string, role: string | null) {
  // The Activity section is closed by default; open it so the tabs render.
  localStorage.setItem(
    "all-togetharr.sections",
    JSON.stringify({ "system-activity": true }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <QueryClientProvider client={client}>
        <SystemPage role={role} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function renderRedirect(
  url: string,
  opts: {
    role?: string;
    handlers?: Partial<Record<string, Handler>>;
    openActivity?: boolean;
  } = {},
) {
  const { role = "admin", handlers = {}, openActivity = false } = opts;
  if (openActivity) {
    // The Activity section is closed by default; open it so the tabs render.
    localStorage.setItem(
      "all-togetharr.sections",
      JSON.stringify({ "system-activity": true }),
    );
  }
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () =>
      json({ id: 1, name: "alice", role, auth_source: "local" }),
    "GET /api/v1/health/checks": () =>
      json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    "GET /api/v1/history": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/blocklist": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    ...handlers,
  });
  render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
  return api;
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("activity history tab", () => {
  it("lists rows newest first with title links", async () => {
    makeApi({
      "GET /api/v1/history": () =>
        json({
          items: [
            historyItem(3, { created_at: "2026-11-21T10:00:00Z" }),
            historyItem(2, { created_at: "2026-11-21T09:00:00Z" }),
            historyItem(1, { created_at: "2026-11-21T08:00:00Z" }),
          ],
          total: 3,
          page: 1,
          page_size: 50,
        }),
    });

    renderActivity("/system/activity/history", "admin");

    const links = await screen.findAllByRole("link", { name: /Title \d+/ });
    expect(links.map((l) => l.getAttribute("href"))).toEqual([
      "/titles/13",
      "/titles/12",
      "/titles/11",
    ]);
  });

  it("sends the type filter as a query parameter", async () => {
    const api = makeApi();
    renderActivity("/system/activity/history", "admin");

    await screen.findByText("No activity yet.");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Event type" }), "grabbed");

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/history" &&
            c.search.get("type") === "grabbed",
        ),
      ).toBe(true);
    });
  });

  it("requests page 2 when Next is clicked", async () => {
    const api = makeApi({
      "GET /api/v1/history": () =>
        json({
          items: [historyItem(1)],
          total: 120,
          page: 1,
          page_size: 50,
        }),
    });

    renderActivity("/system/activity/history", "admin");

    await userEvent.click(await screen.findByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) => c.method === "GET" && c.path === "/api/v1/history" && c.search.get("page") === "2",
        ),
      ).toBe(true);
    });
  });

  it("shows a placeholder for a deleted title", async () => {
    makeApi({
      "GET /api/v1/history": () =>
        json({
          items: [historyItem(1, { title_id: 99, title_name: null })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderActivity("/system/activity/history", "admin");

    expect(await screen.findByText("Deleted title")).toBeTruthy();
  });

  it("shows the empty state when there is no activity", async () => {
    makeApi();
    renderActivity("/system/activity/history", "admin");
    expect(await screen.findByText("No activity yet.")).toBeTruthy();
  });

});

describe("activity blocklist tab", () => {
  it("removes a single entry with DELETE /api/v1/blocklist/{id}", async () => {
    const api = makeApi({
      "GET /api/v1/blocklist": () => json({ items: [blocklistItem(1)], total: 1, page: 1, page_size: 50 }),
      "DELETE /api/v1/blocklist/1": () => noContent(),
    });

    renderActivity("/system/activity/blocklist", "admin");

    await userEvent.click(await screen.findByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/blocklist/1"),
      ).toBe(true);
    });
  });

  it("hides Clear all for a manager", async () => {
    makeApi({
      "GET /api/v1/blocklist": () =>
        json({ items: [blocklistItem(1), blocklistItem(2)], total: 2, page: 1, page_size: 50 }),
    });

    renderActivity("/system/activity/blocklist", "manager");

    await screen.findAllByRole("button", { name: "Remove" });
    expect(screen.queryByRole("button", { name: "Clear all" })).toBeNull();
  });

  it("confirms before clearing all for an admin", async () => {
    const api = makeApi({
      "GET /api/v1/blocklist": () =>
        json({ items: [blocklistItem(1), blocklistItem(2)], total: 2, page: 1, page_size: 50 }),
      "DELETE /api/v1/blocklist": () => json({ deleted: 2 }),
    });

    renderActivity("/system/activity/blocklist", "admin");

    await userEvent.click(await screen.findByRole("button", { name: "Clear all" }));
    expect(await screen.findByText("Clear 2 entries?")).toBeTruthy();

    expect(
      api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/blocklist"),
    ).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/blocklist"),
      ).toBe(true);
    });
  });

  it("shows the empty state when the blocklist is empty", async () => {
    makeApi();
    renderActivity("/system/activity/blocklist", "admin");
    expect(await screen.findByText("Blocklist is empty.")).toBeTruthy();
  });
});

describe("old /activity URLs redirect to the System Activity section", () => {
  it("redirects /activity to /system/activity/history", async () => {
    renderRedirect("/activity");

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/history"));
    expect(await screen.findByRole("heading", { name: "Activity" })).toBeTruthy();
  });

  it("redirects /activity/history to /system/activity/history", async () => {
    renderRedirect("/activity/history");

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/history"));
    expect(await screen.findByRole("heading", { name: "Activity" })).toBeTruthy();
  });

  it("redirects /activity/blocklist to /system/activity/blocklist", async () => {
    renderRedirect("/activity/blocklist");

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/blocklist"));
    expect(await screen.findByRole("heading", { name: "Activity" })).toBeTruthy();
  });

  it("lands bare /activity on the History tab with its content", async () => {
    const api = renderRedirect("/activity", {
      openActivity: true,
      handlers: {
        "GET /api/v1/history": () =>
          json({ items: [historyItem(1)], total: 1, page: 1, page_size: 50 }),
      },
    });

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/history"));
    expect(await screen.findByRole("link", { name: "Title 1" })).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/v1/blocklist")).toBe(false);
  });

  it("lands /activity/history on the History tab with its content", async () => {
    const api = renderRedirect("/activity/history", {
      openActivity: true,
      handlers: {
        "GET /api/v1/history": () =>
          json({ items: [historyItem(1)], total: 1, page: 1, page_size: 50 }),
      },
    });

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/history"));
    expect(await screen.findByRole("link", { name: "Title 1" })).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/v1/blocklist")).toBe(false);
  });

  it("lands /activity/blocklist on the Blocklist tab with its content", async () => {
    const api = renderRedirect("/activity/blocklist", {
      openActivity: true,
      handlers: {
        "GET /api/v1/blocklist": () =>
          json({ items: [blocklistItem(1)], total: 1, page: 1, page_size: 50 }),
      },
    });

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/blocklist"));
    const blocklistTab = await screen.findByRole("tab", { name: "Blocklist" });
    expect(blocklistTab.className).toContain("settings-tab--active");
    expect(await screen.findByRole("button", { name: "Remove" })).toBeTruthy();
    expect(await screen.findByText("Rel.1")).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/v1/history")).toBe(false);
  });

  it("shows ManagersOnly to a viewer opening /activity", async () => {
    const api = renderRedirect("/activity", { role: "viewer" });

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/history"));
    expect(await screen.findByText("This page is for managers.")).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/v1/history")).toBe(false);
    expect(api.calls.some((c) => c.path === "/api/v1/blocklist")).toBe(false);
  });

  it("shows ManagersOnly to a requester opening /activity/blocklist", async () => {
    const api = renderRedirect("/activity/blocklist", { role: "requester" });

    await waitFor(() => expect(window.location.pathname).toBe("/system/activity/blocklist"));
    expect(await screen.findByText("This page is for managers.")).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/v1/history")).toBe(false);
    expect(api.calls.some((c) => c.path === "/api/v1/blocklist")).toBe(false);
  });
});
