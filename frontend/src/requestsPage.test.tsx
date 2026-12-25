import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import Shell from "./shell/Shell";
import type { RequestItem } from "./requests/useRequests";
import { fakeApi, json, noContent } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

function setViewportWidth(width: number) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => {
      const m = query.match(/max-width:\s*(\d+)px/);
      if (!m) return { matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() };
      const breakpoint = Number(m[1]);
      return { matches: width <= breakpoint, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    }),
  );
}

function desktopView() {
  setViewportWidth(1024);
}

function makeRequestItem(overrides: Partial<RequestItem> = {}): RequestItem {
  return {
    id: 1,
    title_id: 100,
    tmdb_id: 1000,
    type: "movie",
    name: "The Matrix",
    year: 1999,
    poster_path: "/poster-matrix.jpg",
    poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fposter-matrix.jpg&size=preview",
    seasons: null,
    status: "requested",
    stage: "requested",
    user: { id: 1, name: "alice" },
    created_at: "2026-01-15T12:00:00Z",
    available_at: null,
    ...overrides,
  };
}

function renderApp(url: string, role: string, items: RequestItem[], extraApi: Record<string, (...args: any[]) => Response> = {}) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role, auth_source: "local" }),
    "GET /api/v1/requests": () => json({ items, total: items.length, page: 1 }),
    ...extraApi,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  return {
    ...render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    ),
    api,
  };
}

function renderShell(path: string, role?: string | null) {
  window.history.replaceState(null, "", path);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <Shell user={{ name: "alice" }} onLogout={() => {}} role={role}>
            <p>Requests test content</p>
          </Shell>
        </ThemeProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.title = "";
  window.history.replaceState(null, "", "/");
});

describe("Requests page", () => {
  it("requester sees their requests without Remove or User", async () => {
    const items = [
      makeRequestItem({
        id: 1,
        title_id: 100,
        name: "The Matrix",
        stage: "requested",
      }),
      makeRequestItem({
        id: 2,
        title_id: 200,
        type: "series",
        name: "Breaking Bad",
        year: 2008,
        poster_path: "/poster-bb.jpg",
        poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fposter-bb.jpg&size=preview",
        seasons: [1, 2],
        stage: "downloading",
        user: { id: 2, name: "bob" },
      }),
    ];

    renderApp("/requests", "requester", items);

    await screen.findByText("The Matrix");
    expect(screen.getByText("Breaking Bad")).toBeTruthy();
    expect(screen.getByText("S1, S2")).toBeTruthy();
    expect(screen.getByText("Downloading")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByText("User")).toBeNull();
  });

  it("manager sees the User column with requester names", async () => {
    const items = [
      makeRequestItem({
        id: 1,
        name: "The Matrix",
        user: { id: 2, name: "bob" },
      }),
      makeRequestItem({
        id: 2,
        title_id: 200,
        type: "series",
        name: "Breaking Bad",
        seasons: [1, 2],
        user: { id: 3, name: "carol" },
      }),
    ];

    renderApp("/requests", "manager", items);

    await screen.findByText("The Matrix");
    expect(screen.getByText("User")).toBeTruthy();
    expect(screen.getByText("bob")).toBeTruthy();
    expect(screen.getByText("carol")).toBeTruthy();
  });

  it("manager Remove then Confirm sends DELETE /api/v1/requests/{id}", async () => {
    const items = [
      makeRequestItem({
        id: 7,
        title_id: 100,
        name: "The Matrix",
        user: { id: 2, name: "bob" },
      }),
    ];

    const { api } = renderApp("/requests", "manager", items, {
      "DELETE /api/v1/requests/7": () => noContent(),
    });

    await screen.findByText("The Matrix");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Remove" }));
    await user.click(await screen.findByRole("button", { name: "Confirm" }));

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/requests/7")).toBe(true);
    });
  });

  it("manager Remove then Cancel sends no DELETE", async () => {
    const items = [
      makeRequestItem({
        id: 7,
        title_id: 100,
        name: "The Matrix",
        user: { id: 2, name: "bob" },
      }),
    ];

    const { api } = renderApp("/requests", "manager", items, {
      "DELETE /api/v1/requests/7": () => noContent(),
    });

    await screen.findByText("The Matrix");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Remove" }));
    await user.click(await screen.findByRole("button", { name: "Cancel" }));

    expect(screen.getByRole("button", { name: "Remove" })).toBeTruthy();
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
  });

  it("series with null seasons shows All and a null poster renders the empty thumbnail", async () => {
    const items = [
      makeRequestItem({
        id: 3,
        title_id: 300,
        type: "series",
        name: "Severance",
        year: 2022,
        poster_path: null,
        poster_url: null,
        seasons: null,
        stage: "available",
      }),
      makeRequestItem({
        id: 4,
        title_id: 400,
        name: "The Matrix",
        poster_path: "/poster-matrix.jpg",
        poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fposter-matrix.jpg&size=preview",
      }),
    ];

    renderApp("/requests", "requester", items);

    await screen.findByText("Severance");
    expect(screen.getByText("All")).toBeTruthy();
    const emptyRow = screen.getByText("Severance").closest("tr");
    expect(emptyRow).toBeTruthy();
    expect(emptyRow!.querySelector("img")).toBeNull();
    expect(emptyRow!.querySelector(".req-thumb--empty")).toBeTruthy();

    const posterRow = screen.getByText("The Matrix").closest("tr");
    expect(posterRow!.querySelector("img.req-thumb")).toBeTruthy();
  });

  it("empty list shows No requests yet.", async () => {
    renderApp("/requests", "requester", []);

    expect(await screen.findByText("No requests yet.")).toBeTruthy();
  });

  it("manager actions header is screen-reader only with no visible Remove header", async () => {
    const items = [
      makeRequestItem({
        id: 1,
        name: "The Matrix",
        user: { id: 2, name: "bob" },
      }),
    ];

    renderApp("/requests", "manager", items);

    await screen.findByText("The Matrix");
    const actions = screen.getByText("Actions");
    expect(actions.classList.contains("sr-only")).toBe(true);
    expect(screen.queryByText("Remove", { selector: "th" })).toBeNull();
  });
});

describe("Requests rail and route gating", () => {
  it("requester sees Requests in the rail", () => {
    renderShell("/requests", "requester");

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLabels = Array.from(nav.querySelectorAll("a.shell-nav-item")).map((a) => a.textContent?.trim());
    expect(navLabels).toContain("Requests");
  });

  it("manager sees Requests in the rail", () => {
    renderShell("/requests", "manager");

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLabels = Array.from(nav.querySelectorAll("a.shell-nav-item")).map((a) => a.textContent?.trim());
    expect(navLabels).toContain("Requests");
  });

  it("viewer does not see Requests in the rail", () => {
    renderShell("/requests", "viewer");

    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const navLabels = Array.from(nav.querySelectorAll("a.shell-nav-item")).map((a) => a.textContent?.trim());
    expect(navLabels).not.toContain("Requests");
  });

  it("viewer opening /requests sees the gated message and never calls the requests API", async () => {
    const { api } = renderApp("/requests", "viewer", []);

    expect(await screen.findByText("Requests are for household members who can request.")).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/v1/requests")).toBe(false);
  });
});
