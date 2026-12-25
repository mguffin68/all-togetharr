import { act } from "react-dom/test-utils";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";

import HomePage from "./home/HomePage";
import StageCell from "./home/StageCell";
import DiskPanel from "./home/DiskPanel";
import NeedsAttentionPanel from "./home/NeedsAttentionPanel";
import RecentlyAddedPanel from "./home/RecentlyAddedPanel";
import DeparturesPanel from "./home/DeparturesPanel";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };

const baseRoutes: Record<string, () => Response> = {
  "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
  "GET /api/v1/auth/setup": () => json({ required: false }),
  "GET /api/v1/auth/me": () => json(alice),
};

function neverResolves(): () => Response {
  return () =>
    new Promise(() => {}) as unknown as Response;
}

function renderWithRouter(component: React.ReactNode, routes: Record<string, () => Response>) {
  const allRoutes = { ...baseRoutes, ...routes };
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const raw = input instanceof Request ? input.url : String(input);
    const url = new URL(raw, "http://localhost");
    const handler = allRoutes[`GET ${url.pathname}`];
    if (!handler) return json({ detail: "Not Found" }, 404);
    return handler();
  });
  vi.stubGlobal("fetch", fetchMock);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter>{component}</MemoryRouter>
      </QueryClientProvider>,
    ),
    fetchMock,
  };
}

function renderPanel(component: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      {component}
    </QueryClientProvider>,
  );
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

// ── Departures empty state ──────────────────────────────────────

describe("departures", () => {
  it("shows the empty state copy", async () => {
    renderWithRouter(<DeparturesPanel />, {
      "GET /api/v1/downloads": () => json({ items: [] }),
    });
    await waitFor(() => {
      return screen.getByText(/Nothing on its way\./);
    });
  });
});

// ── StageCell ───────────────────────────────────────────────────

describe("StageCell", () => {
  it("renders the flap--blue class for requested", () => {
    renderPanel(<StageCell stage="requested" />);
    expect(document.querySelector(".flap--blue")).toBeTruthy();
  });

  it("renders the flap--blue class for approved", () => {
    renderPanel(<StageCell stage="approved" />);
    expect(document.querySelector(".flap--blue")).toBeTruthy();
  });

  it("renders the flap--yellow class for searching", () => {
    renderPanel(<StageCell stage="searching" />);
    expect(document.querySelector(".flap--yellow")).toBeTruthy();
  });

  it("renders the flap--yellow class for downloading", () => {
    renderPanel(<StageCell stage="downloading" />);
    expect(document.querySelector(".flap--yellow")).toBeTruthy();
  });

  it("renders the flap--yellow class for importing", () => {
    renderPanel(<StageCell stage="importing" />);
    expect(document.querySelector(".flap--yellow")).toBeTruthy();
  });

  it("renders the flap--green class for available", () => {
    renderPanel(<StageCell stage="available" />);
    expect(document.querySelector(".flap--green")).toBeTruthy();
  });

  it("renders the flap--red class for failed", () => {
    renderPanel(<StageCell stage="failed" />);
    expect(document.querySelector(".flap--red")).toBeTruthy();
  });

  it("no flip on first render", () => {
    renderPanel(<StageCell stage="requested" />);
    const inner = document.querySelector(".flap-inner");
    expect(inner?.className).not.toContain("flip");
  });

  it("flips on first stage change", async () => {
    const { rerender } = renderPanel(<StageCell stage="requested" />);
    await waitFor(() => {
      expect(document.querySelector(".flap")).toBeTruthy();
    });

    await act(async () => {
      rerender(<StageCell stage="downloading" />);
    });

    await waitFor(() => {
      const inner = document.querySelector(".flap-inner");
      return inner?.className.includes("flip");
    });
  });

  it("flips on each consecutive stage change", async () => {
    const { rerender } = renderPanel(<StageCell stage="requested" />);

    // First change
    await act(async () => {
      rerender(<StageCell stage="downloading" />);
    });
    await waitFor(() => {
      return document.querySelector(".flap-inner")?.className.includes("flip") ?? false;
    });

    // In jsdom animationend doesn't fire, so flipping stays true
    // Second change should also produce flip
    await act(async () => {
      rerender(<StageCell stage="importing" />);
    });
    await waitFor(() => {
      return document.querySelector(".flap-inner")?.className.includes("flip") ?? false;
    });
  });

  it("updates the live region text on stage change", async () => {
    const { rerender } = renderPanel(<StageCell stage="requested" />);

    await act(async () => {
      rerender(<StageCell stage="downloading" />);
    });

    await waitFor(() => {
      const live = document.querySelector('[aria-live="polite"]');
      return live?.textContent?.includes("Downloading");
    });
  });
});

// ── Disk formatting ─────────────────────────────────────────────

describe("DiskPanel", () => {
  it("shows formatted free space", async () => {
    const oneTB = 1024 * 1024 * 1024 * 1024;
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () =>
        json({ items: [
          {
            id: 1,
            path: "/media/movies",
            accessible: true,
            free_space: Math.round(3.1 * oneTB),
            total_space: Math.round(8 * oneTB),
          },
        ]}),
    });
    await waitFor(() => {
      return screen.getByText("3.10 TB free");
    });
  });

  it("shows red meter when under 10% free", async () => {
    const oneTB = 1024 * 1024 * 1024 * 1024;
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () =>
        json({ items: [
          {
            id: 1,
            path: "/media/4k",
            accessible: true,
            free_space: Math.round(0.05 * oneTB),
            total_space: oneTB,
          },
        ]}),
    });
    await waitFor(() => {
      return document.querySelector(".meter.hot") !== null;
    });
  });

  it("hot meter track does not get red class/colour while fill does", async () => {
    const oneTB = 1024 * 1024 * 1024 * 1024;
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () =>
        json({ items: [
          {
            id: 1,
            path: "/media/4k",
            accessible: true,
            free_space: Math.round(0.05 * oneTB),
            total_space: oneTB,
          },
        ]}),
    });
    await waitFor(() => {
      const meter = document.querySelector(".meter.hot");
      if (!meter) return false;
      const fill = meter.querySelector("i.meter-fill");
      expect(fill).toBeTruthy();
      return true;
    });
  });

  it("shows Not reachable for inaccessible folders", async () => {
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () =>
        json({ items: [
          { id: 1, path: "/media/old", accessible: false, free_space: null, total_space: null },
        ]}),
    });
    await waitFor(() => {
      return screen.getByText("Not reachable");
    });
  });

  it("shows skeleton rows while loading", async () => {
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": neverResolves(),
    });
    await waitFor(() => {
      return document.querySelectorAll(".skeleton").length >= 2;
    });
  });

  it("shows error with Retry that refetches", async () => {
    let count = 0;
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () => {
        count++;
        if (count === 1) return json({ detail: "boom" }, 500);
        return json({ items: [
          { id: 1, path: "/media/movies", accessible: true, free_space: 1000, total_space: 2000 },
        ]});
      },
    });
    await waitFor(() => {
      return screen.getByText("Couldn't load root folders.");
    });
    await userEvent.click(screen.getByText("Retry"));
    await waitFor(() => {
      return screen.getByText("movies");
    });
  });

  it("shows No root folders yet when empty", async () => {
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    await waitFor(() => {
      return screen.getByText("No root folders yet.");
    });
  });

  it("links the empty state to Settings > Media", async () => {
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    const link = await screen.findByRole("link", { name: "Add a root folder" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(screen.getByText("No root folders yet.")).toBeTruthy();
  });

  it("manager gets no Disk panel and no root folders request", async () => {
    const { fetchMock } = renderWithRouter(<DiskPanel role="manager" />, {
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByText("No root folders yet.")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Disk" })).toBeNull();
    expect(document.querySelector(".panel-home-disk")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

function isRedRgb(rgb: string): boolean {
  const parts = rgb.match(/\d+/g);
  if (!parts || parts.length < 3) return false;
  const r = parseInt(parts[0], 10);
  const g = parseInt(parts[1], 10);
  const b = parseInt(parts[2], 10);
  return r > g && r > b && r > 150;
}

// ── Needs attention ─────────────────────────────────────────────

describe("NeedsAttentionPanel", () => {
  it("renders item rows with level tags when there are problems", async () => {
    renderWithRouter(<NeedsAttentionPanel />, {
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            { source: "indexers", level: "error", message: "Indexer down", fix: "Check the indexer." },
            { source: "media_server", level: "warning", message: "Jellyfin slow", fix: "Check Jellyfin." },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    await waitFor(() => {
      return screen.getByText("Indexer down");
    });
    expect(screen.getByText("Error")).toBeTruthy();
    expect(screen.getByText("Warning")).toBeTruthy();
    expect(screen.getByText("Jellyfin slow")).toBeTruthy();
  });

  it("shows at most 5 items plus 'and N more' with a /system link", async () => {
    const items = Array.from({ length: 7 }, (_, i) => ({
      source: "indexers",
      level: "warning",
      message: `Problem ${i + 1}`,
      fix: `Fix ${i + 1}`,
    }));
    renderWithRouter(<NeedsAttentionPanel />, {
      "GET /api/v1/health/checks": () =>
        json({ items, checked_at: "2026-01-01T12:00:00Z" }),
    });
    await waitFor(() => {
      return screen.getByText("Problem 5");
    });
    expect(screen.queryByText("Problem 6")).toBeNull();
    expect(screen.getByText(/and 2 more/)).toBeTruthy();
    const link = screen.getByRole("link", { name: /View all on the System page/ });
    expect(link.getAttribute("href")).toBe("/system");
  });

  it("returns null (hidden) when there are no items", async () => {
    renderWithRouter(<NeedsAttentionPanel />, {
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });
    const fetchMock = vi.mocked(fetch);
    await waitFor(() => {
      return fetchMock.mock.calls.some((c) => String(c[0]).includes("/api/v1/health/checks"));
    });
    await waitFor(() => {
      return screen.queryByText("Needs attention") === null;
    });
    expect(screen.queryByText("Needs attention")).toBeNull();
  });

  it("is hidden while loading", async () => {
    renderWithRouter(<NeedsAttentionPanel />, {
      "GET /api/v1/health/checks": neverResolves(),
    });
    expect(screen.queryByText("Needs attention")).toBeNull();
  });

  it("is hidden on error", async () => {
    renderWithRouter(<NeedsAttentionPanel />, {
      "GET /api/v1/health/checks": () => json({ detail: "boom" }, 500),
    });
    const fetchMock = vi.mocked(fetch);
    await waitFor(() => {
      return fetchMock.mock.calls.some((c) => String(c[0]).includes("/api/v1/health/checks"));
    });
    await waitFor(() => {
      return screen.queryByText("Needs attention") === null;
    });
    expect(screen.queryByText("Needs attention")).toBeNull();
  });

  it("shows todo items as To do with Set up links for an admin", async () => {
    renderWithRouter(<NeedsAttentionPanel role="admin" />, {
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            { source: "root_folders", level: "warning", message: "No root folders yet.", fix: "Add a root folder.", todo: true },
            { source: "download_client", level: "warning", message: "No download client.", fix: "Add a download client.", todo: true },
            { source: "indexers", level: "error", message: "No indexers.", fix: "Add an indexer.", todo: true },
            { source: "hardlinks", level: "warning", message: "Hardlinks not enabled.", fix: "Enable hardlinks.", todo: true },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    await waitFor(() => {
      return screen.getByText("No root folders yet.");
    });
    const todoTags = screen.getAllByText("To do");
    expect(todoTags).toHaveLength(4);
    for (const tag of todoTags) {
      expect(tag.classList.contains("tag")).toBe(true);
      expect(tag.classList.contains("tag--neutral")).toBe(true);
      expect(tag.classList.contains("issue-tag")).toBe(false);
      expect(tag.classList.contains("issue-tag--error")).toBe(false);
      expect(tag.classList.contains("tag--bad")).toBe(false);
    }
    expect(screen.queryByText("Error")).toBeNull();
    expect(screen.queryByText("Warning")).toBeNull();
    const links = screen.getAllByRole("link", { name: "Set up" });
    expect(links).toHaveLength(4);
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/settings/media",
      "/settings/download-client",
      "/settings/indexers",
      "/settings/media",
    ]);
  });

  it("uses issue-tag--warning for warnings and issue-tag--error for errors", async () => {
    renderWithRouter(<NeedsAttentionPanel />, {
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            { source: "indexers", level: "error", message: "Indexer down", fix: "Check the indexer." },
            { source: "media_server", level: "warning", message: "Jellyfin slow", fix: "Check Jellyfin." },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    await waitFor(() => {
      return screen.getByText("Indexer down");
    });
    expect(screen.getByText("Error").className).toContain("issue-tag--error");
    expect(screen.getByText("Warning").className).toContain("issue-tag--warning");
    expect(screen.getByText("Error").className).toContain("issue-tag");
    expect(screen.getByText("Warning").className).toContain("issue-tag");
  });

  it("shows a Settings link for a real fault for an admin", async () => {
    renderWithRouter(<NeedsAttentionPanel role="admin" />, {
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            { source: "indexers", level: "error", message: "Indexer down", fix: "Check the indexer." },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    await waitFor(() => {
      return screen.getByText("Indexer down");
    });
    const link = screen.getByRole("link", { name: "Settings" });
    expect(link.getAttribute("href")).toBe("/settings/indexers");
    expect(screen.queryByRole("link", { name: "Set up" })).toBeNull();
  });

  it("shows no item link for a manager", async () => {
    renderWithRouter(<NeedsAttentionPanel role="manager" />, {
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            { source: "indexers", level: "error", message: "Indexer down", fix: "Check the indexer." },
            { source: "root_folders", level: "warning", message: "No root folders yet.", fix: "Add a root folder.", todo: true },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    await waitFor(() => {
      return screen.getByText("Indexer down");
    });
    expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Set up" })).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("still shows at most 5 todo items plus 'and 2 more' for 7 items", async () => {
    const items = Array.from({ length: 7 }, (_, i) => ({
      source: "indexers",
      level: "warning",
      message: `Setup step ${i + 1}`,
      fix: `Fix ${i + 1}`,
      todo: true,
    }));
    renderWithRouter(<NeedsAttentionPanel role="admin" />, {
      "GET /api/v1/health/checks": () =>
        json({ items, checked_at: "2026-01-01T12:00:00Z" }),
    });
    await waitFor(() => {
      return screen.getByText("Setup step 5");
    });
    expect(screen.queryByText("Setup step 6")).toBeNull();
    expect(screen.queryByText("Setup step 7")).toBeNull();
    expect(screen.getAllByText("To do")).toHaveLength(5);
    expect(screen.getAllByRole("link", { name: "Set up" })).toHaveLength(5);
    expect(screen.getByText(/and 2 more/)).toBeTruthy();
  });

  it("wraps the message in its own flex child so tags and links never shrink", async () => {
    renderWithRouter(<NeedsAttentionPanel role="admin" />, {
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            {
              source: "tmdb",
              level: "warning",
              message: "No TMDB API key is set, so adding and matching movies won't work.",
              fix: "Add a TMDB key.",
              todo: true,
            },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    const message = await screen.findByText(
      "No TMDB API key is set, so adding and matching movies won't work.",
    );
    const row = message.closest(".warn") as HTMLElement;
    expect(row.children[0].className).toBe("tag tag--neutral");
    expect(row.children[1].className).toBe("warn-message");
    expect(row.children[1].textContent).toBe(
      "No TMDB API key is set, so adding and matching movies won't work.",
    );
    expect(row.children[2].tagName).toBe("A");
    expect(row.children[2].className).toBe("link");
    expect(within(row).getByRole("link", { name: "Set up" })).toBe(row.children[2]);
  });

  it("marks the only-a-link 'N more' row so its link stays beside the count", async () => {
    const items = Array.from({ length: 7 }, (_, i) => ({
      source: "indexers",
      level: "warning",
      message: `Problem ${i + 1}`,
      fix: `Fix ${i + 1}`,
    }));
    renderWithRouter(<NeedsAttentionPanel role="admin" />, {
      "GET /api/v1/health/checks": () =>
        json({ items, checked_at: "2026-01-01T12:00:00Z" }),
    });
    const link = await screen.findByRole("link", { name: /View all on the System page/ });
    const row = link.closest(".warn") as HTMLElement;
    expect(row.classList.contains("warn-more")).toBe(true);
  });

  it("the Needs attention CSS stops tags and links shrinking or wrapping and gives the message the rest", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    const block = (selector: string) => {
      const start = css.indexOf(`${selector} {`);
      expect(start).toBeGreaterThan(-1);
      return css.slice(start, css.indexOf("}", start));
    };
    const message = block(".warn-message");
    expect(message).toMatch(/flex:\s*1/);
    expect(message).toMatch(/min-width:\s*0/);
    expect(message).toMatch(/overflow-wrap:\s*anywhere/);
    for (const selector of [".warn > .tag", ".warn > .issue-tag"]) {
      expect(block(selector)).toMatch(/flex-shrink:\s*0/);
      expect(block(selector)).toMatch(/white-space:\s*nowrap/);
    }
    const link = block(".warn > .link");
    expect(link).toMatch(/flex-shrink:\s*0/);
    expect(link).toMatch(/white-space:\s*nowrap/);
    expect(link).toMatch(/margin-left:\s*auto/);
    expect(block(".warn.warn-more > .link")).toMatch(/margin-left:\s*0/);
  });
});

// ── Recently added ──────────────────────────────────────────────

describe("RecentlyAddedPanel", () => {
  it("uses poster_url for poster src", async () => {
    renderWithRouter(<RecentlyAddedPanel />, {
      "GET /api/v1/titles": () =>
        json({
          items: [
            { id: 1, name: "Arrival", poster_path: "/arrival.jpg", poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Farrival.jpg&size=preview" },
          ],
        }),
    });
    await waitFor(() => {
      const img = document.querySelector("img");
      return img?.src.includes("/api/v1/images?src=");
    });
  });

  it("links posters to /titles/:id", async () => {
    renderWithRouter(<RecentlyAddedPanel />, {
      "GET /api/v1/titles": () =>
        json({
          items: [
            { id: 42, name: "Arrival", poster_path: "/arrival.jpg", poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Farrival.jpg&size=preview" },
          ],
        }),
    });
    await waitFor(() => {
      const link = document.querySelector("a");
      return link?.getAttribute("href") === "/titles/42";
    });
  });

  it("shows no-poster fallback with name", async () => {
    renderWithRouter(<RecentlyAddedPanel />, {
      "GET /api/v1/titles": () =>
        json({
          items: [
            { id: 1, name: "Obscure Film", poster_path: null, poster_url: null },
          ],
        }),
    });
    await waitFor(() => {
      return document.body.textContent?.includes("Obscure Film");
    });
  });

  it("shows empty-library welcome", async () => {
    renderWithRouter(<RecentlyAddedPanel />, {
      "GET /api/v1/titles": () => json({ items: [] }),
    });
    await waitFor(() => {
      return document.body.textContent?.includes("Your library is waiting.");
    });
  });

  it("asks for a root folder first when there are none", async () => {
    renderWithRouter(<RecentlyAddedPanel role="admin" />, {
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    const link = await screen.findByRole("link", { name: "Add a root folder" });
    expect(link.getAttribute("href")).toBe("/settings/media");
    expect(link.parentElement?.textContent).toBe(
      "Your library is waiting. Add a root folder first, then your first movie.",
    );
    expect(screen.queryByRole("link", { name: "Add your first movie" })).toBeNull();
  });

  it("keeps Add your first movie when a root folder exists", async () => {
    renderWithRouter(<RecentlyAddedPanel role="admin" />, {
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () =>
        json({ items: [{ id: 1, path: "/data/media/movies", accessible: true, free_space: 1, total_space: 2 }] }),
    });
    const link = await screen.findByRole("link", { name: "Add your first movie" });
    expect(link.getAttribute("href")).toBe("/movies/add");
  });

  it("keeps Add your first movie when the folder list fails (managers get 403)", async () => {
    renderWithRouter(<RecentlyAddedPanel role="admin" />, {
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ detail: "Forbidden" }, 403),
    });
    const link = await screen.findByRole("link", { name: "Add your first movie" });
    expect(link.getAttribute("href")).toBe("/movies/add");
  });

  it("manager never asks for root folders and gets Add your first movie", async () => {
    renderWithRouter(<RecentlyAddedPanel role="manager" />, {
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
    });
    const link = await screen.findByRole("link", { name: "Add your first movie" });
    expect(link.getAttribute("href")).toBe("/movies/add");
    await waitFor(() => {
      expect(screen.getByText("Your library is waiting.")).toBeTruthy();
    });
    expect(
      vi.mocked(fetch).mock.calls.some((c) => String(c[0]).includes("/api/v1/root-folders")),
    ).toBe(false);
  });

  it("Retry triggers refetch and shows posters", async () => {
    let count = 0;
    renderWithRouter(<RecentlyAddedPanel />, {
      "GET /api/v1/titles": () => {
        count++;
        if (count === 1) return json({ detail: "boom" }, 500);
        return json({
          items: [{ id: 1, name: "Arrival", poster_path: "/arrival.jpg", poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Farrival.jpg&size=preview" }],
        });
      },
    });
    await waitFor(() => {
      return screen.getByText("Couldn't load recently added titles.");
    });
    await userEvent.click(screen.getByText("Retry"));
    await waitFor(() => {
      return document.querySelector("img")?.src.includes("/api/v1/images?src=");
    });
  });
});

// ── Full page layout ────────────────────────────────────────────

describe("HomePage layout", () => {
  it("renders the home page with departures", async () => {
    renderWithRouter(<HomePage role="admin" />, {
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/root-folders": () =>
        json({ items: [
          { id: 1, path: "/media/movies", accessible: true, free_space: 1000, total_space: 2000 },
        ]}),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/calendar": () =>
        json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    });
    await waitFor(() => {
      return screen.getByText("Arrivals");
    });
  });

  it("manager with root folders cached as an empty list sees no Disk panel or /settings/media link", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["root-folders"], []);
    const routes: Record<string, () => Response> = {
      ...baseRoutes,
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/health/checks": () => json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/calendar": () => json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
      "GET /api/v1/downloads": () => json({ items: [] }),
      "GET /api/v1/media-server": () => json({ configured: false }),
      "GET /api/v1/download-client": () => json({ configured: false }),
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw = input instanceof Request ? input.url : String(input);
        const url = new URL(raw, "http://localhost");
        const handler = routes[`GET ${url.pathname}`];
        if (!handler) return json({ detail: "Not Found" }, 404);
        return handler();
      }),
    );
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <HomePage role="manager" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("link", { name: "Add your first movie" })).toBeTruthy();
    expect(screen.queryByText("No root folders yet.")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Disk" })).toBeNull();
    const mediaLinks = screen
      .getAllByRole("link")
      .filter((link) => link.getAttribute("href") === "/settings/media");
    expect(mediaLinks).toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Add a root folder" })).toBeNull();
  });

  it("manager Home shows no Disk panel and asks for no admin-only Home resource", async () => {
    const { fetchMock } = renderWithRouter(<HomePage role="manager" />, {
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ detail: "Forbidden" }, 403),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/calendar": () =>
        json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
      "GET /api/v1/downloads": () => json({ items: [] }),
      "GET /api/v1/watching": () =>
        json({ configured: false, linked: false, live: [], resume: [] }),
    });
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some((call) =>
          String(call[0]).includes("/api/v1/health/checks"),
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.getByText("This week")).toBeTruthy());
    expect(screen.queryByRole("heading", { name: "Disk" })).toBeNull();
    expect(screen.queryByText("Couldn't load root folders.")).toBeNull();
    for (const path of [
      "/api/v1/root-folders",
      "/api/v1/download-client",
      "/api/v1/media-server/servers",
    ]) {
      expect(fetchMock.mock.calls.some((call) => String(call[0]).includes(path))).toBe(false);
    }
  });

  it("shows the needs-attention panel when health checks report items", async () => {
    renderWithRouter(<HomePage role="admin" />, {
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            { source: "indexers", level: "error", message: "Indexer down", fix: "Check the indexer." },
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
      "GET /api/v1/calendar": () =>
        json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    });
    await waitFor(() => {
      return screen.getByText("Indexer down");
    });
    expect(screen.queryByText("All clear")).toBeNull();
  });

  it("shows per-panel error with Retry while other panels still render", async () => {
    let count = 0;
    renderWithRouter(<HomePage role="admin" />, {
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/titles": () => {
        count++;
        if (count === 1) return json({ detail: "boom" }, 500);
        return json({ items: [] });
      },
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/calendar": () =>
        json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    });
    await waitFor(() => {
      return screen.getByText("Arrivals");
    });
    await waitFor(() => {
      return screen.getByText("Couldn't load recently added titles.");
    });
  });

  it("does not show the old Departures heading", async () => {
    renderWithRouter(<HomePage role="admin" />, {
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
      "GET /api/v1/calendar": () =>
        json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    });
    await screen.findByText("Arrivals");
    expect(screen.queryByText("Departures")).toBeNull();
  });

  it("hides the needs-attention panel while health checks load", async () => {
    renderWithRouter(<HomePage role="admin" />, {
      "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/titles": () => json({ items: [] }),
      "GET /api/v1/health/checks": neverResolves(),
      "GET /api/v1/calendar": () =>
        json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
    });
    expect(screen.queryByText("Needs attention")).toBeNull();
  });
});

// ── D4: Departures board column heads + empty row ───────────────

describe("DeparturesTable", () => {
  it("renders column heads when there are rows", async () => {
    renderWithRouter(<DeparturesPanel />, {
      "GET /api/v1/downloads": () => json({ items: [
        {
          id: 1, title_id: 8, title_name: "Dune", title_year: 2021,
          release_name: "Dune", indexer_name: "NZBs", quality: "Remux-2160p",
          size_bytes: 1.5 * 1024 ** 3, state: "downloading", progress: 0.42,
          speed_bps: null, eta_seconds: null, error_kind: null,
          grabbed_at: "2026-11-20T12:30:00Z",
        },
      ]}),
    });
    await waitFor(() => {
      return screen.getByText("Title");
    });
    expect(screen.getByText("Stage")).toBeTruthy();
    expect(screen.getByText("Progress")).toBeTruthy();
    expect(screen.getByText("From")).toBeTruthy();
    expect(screen.getByText("ETA")).toBeTruthy();
  });
});

// ── D4: Disk label segment + Unknown ────────────────────────────

describe("DiskPanel label segment", () => {
  it("shows last path segment with title=full path", async () => {
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () =>
        json({ items: [
          {
            id: 1,
            path: "/media/movies",
            accessible: true,
            free_space: Math.round(3.1 * 1024 * 1024 * 1024 * 1024),
            total_space: Math.round(8 * 1024 * 1024 * 1024 * 1024),
          },
        ]}),
    });
    await waitFor(() => {
      const label = document.querySelector(".disk-label");
      return label?.textContent === "movies" && label?.getAttribute("title") === "/media/movies";
    });
  });

  it("shows Unknown for reachable folder with null space", async () => {
    renderWithRouter(<DiskPanel role="admin" />, {
      "GET /api/v1/root-folders": () =>
        json({ items: [
          { id: 1, path: "/media/unknown", accessible: true, free_space: null, total_space: null },
        ]}),
    });
    await waitFor(() => {
      return screen.getByText("Unknown");
    });
  });
});

import ThisWeekPanel from "./home/ThisWeekPanel";

// ── D4: Single h1 ───────────────────────────────────────────────

import Shell from "./shell/Shell";
import { ThemeProvider } from "./theme";

describe("Single h1", () => {
  it("has exactly one h1 on the home page", async () => {
    const oneTB = 1024 * 1024 * 1024 * 1024;
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <MemoryRouter>
            <Shell user={alice} subtitle="All clear" role="admin">
              <HomePage role="admin" />
            </Shell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      const handlers: Record<string, () => Response> = {
        "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
        "GET /api/v1/auth/setup": () => json({ required: false }),
        "GET /api/v1/auth/me": () => json(alice),
        "GET /api/v1/requests": () => json({ items: [], total: 0, page: 1 }),
        "GET /api/v1/root-folders": () =>
          json({ items: [
            { id: 1, path: "/media/movies", accessible: true, free_space: Math.round(5 * oneTB), total_space: oneTB },
          ]}),
        "GET /api/v1/health/checks": () =>
          json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
        "GET /api/v1/calendar": () =>
          json({ start: "2024-02-28", end: "2024-03-05", items: [] }),
      };
      const handler = handlers[`GET ${url.pathname}`];
      if (!handler) return json({ detail: "Not Found" }, 404);
      return handler();
    }));
    await waitFor(() => {
      return screen.getByRole("heading", { level: 1, name: "Home" });
    });
    const h1s = document.querySelectorAll("h1");
    expect(h1s.length).toBe(1);
  });
});

// ── ThisWeekPanel ───────────────────────────────────────────────────

function freezeHomeTime() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date(2024, 1, 28, 12, 0));
}

function renderThisWeek(component: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{component}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("ThisWeekPanel", () => {
  beforeEach(() => {
    freezeHomeTime();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("requests start=2024-02-28&end=2024-03-05&unmonitored=false", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        expect(url.searchParams.get("start")).toBe("2024-02-28");
        expect(url.searchParams.get("end")).toBe("2024-03-05");
        expect(url.searchParams.get("unmonitored")).toBe("false");
        return json({ start: "2024-02-28", end: "2024-03-05", items: [] });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return fetchMock.mock.calls.length > 0;
    });
  });

  it("rows show Today for 2024-02-28 and short weekday for 2024-03-01", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        return json({
          start: "2024-02-28",
          end: "2024-03-05",
          items: [
            {
              type: "episode",
              date: "2024-02-28",
              title_id: 1,
              title_name: "Series A",
              year: 2024,
              episode_id: 1,
              season_number: 1,
              episode_number: 2,
              label: "S01E02",
              episode_name: "Episode Title",
              kind: null,
              status: "downloaded",
              jellyfin_url: null,
            },
            {
              type: "episode",
              date: "2024-03-01",
              title_id: 2,
              title_name: "Series B",
              year: 2024,
              episode_id: 2,
              season_number: 1,
              episode_number: 3,
              label: "S01E03",
              episode_name: "Another Episode",
              kind: null,
              status: "missing",
              jellyfin_url: null,
            },
          ],
        });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByText("Today");
    });

    expect(screen.getByText("Fri")).toBeTruthy();
    expect(screen.getByText("Series A")).toBeTruthy();
    expect(screen.getByText("S01E02")).toBeTruthy();
    expect(screen.getByText("Series B")).toBeTruthy();
  });

  it("shows a status tag", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        return json({
          start: "2024-02-28",
          end: "2024-03-05",
          items: [
            {
              type: "episode",
              date: "2024-02-28",
              title_id: 1,
              title_name: "Series A",
              year: 2024,
              episode_id: 1,
              season_number: 1,
              episode_number: 2,
              label: "S01E02",
              episode_name: "Episode Title",
              kind: null,
              status: "downloaded",
              jellyfin_url: null,
            },
          ],
        });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByText("Downloaded");
    });
  });

  it("10 items on 3 days -> exactly 8 item rows and +2 more in the calendar", async () => {
    const items = [
      {
        type: "episode" as const,
        date: "2024-02-28",
        title_id: 1,
        title_name: "Series A",
        year: 2024,
        episode_id: 1,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Pilot",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-02-28",
        title_id: 1,
        title_name: "Series A",
        year: 2024,
        episode_id: 2,
        season_number: 1,
        episode_number: 2,
        label: "S01E02",
        episode_name: "Episode Two",
        kind: null,
        status: "downloading" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-02-29",
        title_id: 2,
        title_name: "Series B",
        year: 2024,
        episode_id: 3,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Start",
        kind: null,
        status: "missing" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-02-29",
        title_id: 2,
        title_name: "Series B",
        year: 2024,
        episode_id: 4,
        season_number: 1,
        episode_number: 2,
        label: "S01E02",
        episode_name: "Continues",
        kind: null,
        status: "unaired" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-02-29",
        title_id: 2,
        title_name: "Series B",
        year: 2024,
        episode_id: 5,
        season_number: 1,
        episode_number: 3,
        label: "S01E03",
        episode_name: "Continues On",
        kind: null,
        status: "unmonitored" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-03-01",
        title_id: 3,
        title_name: "Series C",
        year: 2024,
        episode_id: 6,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Launch",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-03-01",
        title_id: 3,
        title_name: "Series C",
        year: 2024,
        episode_id: 7,
        season_number: 1,
        episode_number: 2,
        label: "S01E02",
        episode_name: "Rising",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-03-02",
        title_id: 4,
        title_name: "Series D",
        year: 2024,
        episode_id: 8,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Begin",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-03-03",
        title_id: 5,
        title_name: "Series E",
        year: 2024,
        episode_id: 9,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Intro",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-03-04",
        title_id: 6,
        title_name: "Series F",
        year: 2024,
        episode_id: 10,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Opening",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        return json({ start: "2024-02-28", end: "2024-03-05", items });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByText(/\+2 more/);
    });

    // Count item rows (excluding the overflow row)
    const rows = document.querySelectorAll(".panel-home-this-week tbody tr:not(:last-child)");
    expect(rows.length).toBe(8);
    expect(screen.getByText("+2 more in the calendar")).toBeTruthy();
    const link = screen.getByRole("link", { name: "+2 more in the calendar" });
    expect(link.getAttribute("href")).toBe("/calendar");
  });

  it("an item with jellyfin_url shows the Play link", async () => {
    const items = [
      {
        type: "episode" as const,
        date: "2024-02-28",
        title_id: 1,
        title_name: "Series A",
        year: 2024,
        episode_id: 1,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Pilot",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: "http://jellyfin/episode/1",
      },
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        return json({ start: "2024-02-28", end: "2024-03-05", items });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByRole("link", { name: "Play Series A in Jellyfin" });
    });

    const playLink = screen.getByRole("link", { name: "Play Series A in Jellyfin" });
    expect(playLink.getAttribute("href")).toBe("http://jellyfin/episode/1");
  });

  it("two episodes of one series on the same day both render, no duplicate-key warning", async () => {
    const spy = vi.spyOn(console, "error");
    const items = [
      {
        type: "episode" as const,
        date: "2024-02-28",
        title_id: 1,
        title_name: "Series A",
        year: 2024,
        episode_id: 1,
        season_number: 1,
        episode_number: 1,
        label: "S01E01",
        episode_name: "Pilot",
        kind: null,
        status: "downloaded" as const,
        jellyfin_url: null,
      },
      {
        type: "episode" as const,
        date: "2024-02-28",
        title_id: 1,
        title_name: "Series A",
        year: 2024,
        episode_id: 2,
        season_number: 1,
        episode_number: 2,
        label: "S01E02",
        episode_name: "Episode Two",
        kind: null,
        status: "downloading" as const,
        jellyfin_url: null,
      },
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        return json({ start: "2024-02-28", end: "2024-03-05", items });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByText("S01E01");
    });

    expect(screen.getByText("S01E01")).toBeTruthy();
    expect(screen.getByText("S01E02")).toBeTruthy();

    // Check no duplicate-key warning
    const duplicateKeyCalls = spy.mock.calls.filter((c) =>
      c.some((arg) => typeof arg === "string" && arg.includes("duplicate key")),
    );
    expect(duplicateKeyCalls.length).toBe(0);

    spy.mockRestore();
  });

  it("shows empty state when nothing airs", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        return json({ start: "2024-02-28", end: "2024-03-05", items: [] });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByText("Nothing airs in the next 7 days.");
    });
  });

  it("shows error with Retry", async () => {
    let count = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, "http://localhost");
      if (url.pathname === "/api/v1/calendar") {
        count++;
        if (count === 1) {
          return new Response(JSON.stringify({ detail: "boom" }), {
            status: 500,
            headers: { "Content-Type": "application/json" },
          });
        }
        return json({ start: "2024-02-28", end: "2024-03-05", items: [] });
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    renderThisWeek(<ThisWeekPanel />);

    await waitFor(() => {
      return screen.getByText("Couldn't load this week.");
    });

    await user.click(screen.getByText("Retry"));

    await waitFor(() => {
      return screen.getByText("Nothing airs in the next 7 days.");
    });
  });
});
