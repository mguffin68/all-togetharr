import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";

import QueuePage, { formatEta, formatSpeed } from "./queue/QueuePage";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

const GRABBED_AT = "2026-11-20T12:30:00Z";

function queueItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    title_id: 8,
    title_name: "Dune",
    title_year: 2021,
    release_name: `Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.${id}`,
    indexer_name: "NZBs",
    quality: "Remux-2160p",
    size_bytes: 1.5 * 1024 ** 3,
    state: "downloading",
    progress: 0.42,
    speed_bps: null,
    eta_seconds: null,
    error_kind: null,
    grabbed_at: GRABBED_AT,
    ...extra,
  };
}

/** A row shaped like the seeding-list response, for the wiring tests below. */
function seedingItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    title_id: 8,
    title_name: "Dune",
    title_year: 2021,
    episode_label: null,
    release_name: `Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.${id}`,
    indexer_name: "NZBs",
    quality: "Remux-2160p",
    size_bytes: 1.5 * 1024 ** 3,
    state: "completed",
    progress: 1,
    speed_bps: null,
    eta_seconds: null,
    error_kind: null,
    grabbed_at: GRABBED_AT,
    ratio: null,
    seeding_seconds: null,
    inactive_seconds: null,
    uploaded_bytes: null,
    upload_bps: null,
    num_peers: null,
    paused: false,
    client_kind: "embedded",
    rule: null,
    ...extra,
  };
}

interface ApiOptions {
  downloads?: Handler;
  seeding?: Handler;
  actions1?: Handler;
  actions2?: Handler;
  detail1?: Handler;
}

function makeApi(opts: ApiOptions = {}) {
  return fakeApi({
    // fakeApi keys by path only, so branch on the state query param to keep
    // the active and seeding fixtures from double-rendering in both sections.
    "GET /api/v1/downloads": (req) =>
      req.search.get("state") === "seeding"
        ? (opts.seeding ?? (() => json({ items: [], client_kind: "embedded" })))(req)
        : (opts.downloads ?? (() => json({ items: [] })))(req),
    "POST /api/v1/downloads/1/actions": opts.actions1 ?? (() => noContent()),
    "POST /api/v1/downloads/2/actions": opts.actions2 ?? (() => noContent()),
    // Detail stays pending so the "Loading details…" state is observable;
    // individual tests may override it with a resolvable handler.
    "GET /api/v1/downloads/1/detail":
      opts.detail1 ?? (() => new Promise<Response>(() => {})),
  });
}

/** A detail handler whose response the test resolves manually. */
function deferredDetail() {
  let resolve!: (r: Response) => void;
  const promise = new Promise<Response>((res) => {
    resolve = res;
  });
  return { handler: () => promise, resolve };
}

function renderPage(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <MemoryRouter>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...view, client };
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
});

describe("queue page", () => {
  it("lists rows with title, state and size; release and quality live in the detail", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByRole("heading", { level: 2, name: "Queue" })).toBeTruthy();
    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Dune")).toBeTruthy();
    expect(within(row).getByText("(2021)")).toBeTruthy();
    expect(within(row).getByText("Downloading")).toBeTruthy();
    expect(within(row).getByText("1.5 GB")).toBeTruthy();
    // Release and quality are no longer row columns; they moved to the detail
    // panel's General tab.
    expect(within(row).queryByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1")).toBeNull();
    expect(within(row).queryByText("Remux-2160p")).toBeNull();
  });

  it("links the title cell to the title page", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const link = await screen.findByRole("link", { name: "Dune" });
    expect(link.getAttribute("href")).toBe("/titles/8");
  });

  it("shows progress as a percentage of the 0..1 fraction", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { progress: 0.42 })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const bar = await screen.findByRole("progressbar", { name: "Dune progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("42");
    expect(await screen.findByText("42%")).toBeTruthy();
  });

  it("shows the error kind next to the Error state", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [queueItem(1, { state: "error", progress: 1, error_kind: "client-unavailable" })],
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Error")).toBeTruthy();
    expect(within(row).getByText("client-unavailable")).toBeTruthy();
  });

  it("shows the empty state when nothing is downloading", async () => {
    makeApi();

    renderPage(<QueuePage />);

    expect(await screen.findByRole("heading", { level: 2, name: "Queue" })).toBeTruthy();
    expect(await screen.findByText("Nothing downloading or seeding.")).toBeTruthy();
  });

  it("shows an error with a retry button, and refetches on retry", async () => {
    const api = makeApi({ downloads: () => json({ detail: "Queue unavailable." }, 500) });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Queue unavailable.")).toBeTruthy();
    const retry = screen.getByRole("button", { name: "Retry" });
    const callsBefore = api.calls.length;

    await userEvent.click(retry);

    await waitFor(() => {
      expect(api.calls.length).toBeGreaterThan(callsBefore);
    });
  });

  it("shows speed and eta in each row", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { speed_bps: 2621440, eta_seconds: 3900 })] }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("2.5 MiB/s")).toBeTruthy();
    expect(within(row).getByText("1h 05m")).toBeTruthy();
  });

  it("shows a dash for missing speed and eta", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { speed_bps: null, eta_seconds: null })] }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // Speed, ETA, Ratio and Seeding time all render a dash for a downloading
    // row with no values.
    expect(within(row).getAllByText("—")).toHaveLength(4);
  });

  it("shows the nine column headers and no State header", async () => {
    makeApi();

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const headers = [
      "Title",
      "Status",
      "Progress",
      "Size",
      "Speed",
      "ETA",
      "Ratio",
      "Seeding time",
      "Actions",
    ];
    for (const name of headers) {
      expect(screen.getByRole("columnheader", { name })).toBeTruthy();
    }
    // "State" was renamed to "Status"; the old header must be gone.
    expect(screen.queryByRole("columnheader", { name: "State" })).toBeNull();
  });

  it("shows episode_label for a series item and includes it in aria-label", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, {
              title_name: "Breaking Bad",
              title_year: null,
              episode_label: "S01E02",
            }),
          ],
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Breaking Bad S01E02" });
    const titleCell = row.querySelector(".title-cell");
    expect(titleCell).toBeTruthy();
    expect(titleCell!.textContent).toContain("Breaking Bad");
    expect(titleCell!.textContent).toContain("S01E02");
    expect(within(row).queryByText("(2021)")).toBeNull();
    const bar = await screen.findByRole("progressbar", { name: "Breaking Bad S01E02 progress" });
    expect(bar).toBeTruthy();
  });

  it("does not show episode_label for a movie row", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Dune")).toBeTruthy();
    expect(within(row).getByText("(2021)")).toBeTruthy();
    expect(row.querySelector(".title-cell")).toBeNull();
    expect(within(row).queryByText("S01E02")).toBeNull();
  });

  /* ── Actions cell ── */

  it("shows Pause button for downloading state", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    // The actions cell has a Pause button with aria-label "Pause Dune"
    expect(within(row).getByRole("button", { name: "Pause Dune" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Resume Dune" })).toBeNull();
  });

  it("shows Resume button for paused state, not Pause", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    expect(await screen.findByRole("button", { name: "Resume Dune" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Pause Dune" })).toBeNull();
  });

  it("shows neither Pause nor Resume for completed state, only overflow", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "completed", progress: 1 })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    expect(screen.queryByRole("button", { name: "Pause Dune" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Resume Dune" })).toBeNull();
    // Should have the overflow button
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    expect(overflow).toBeTruthy();
  });

  it("actions cell has at most two buttons", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    const buttons = within(row).getAllByRole("button");
    // Pause + overflow = 2 buttons
    expect(buttons.length).toBeLessThanOrEqual(2);
  });

  it("clicking Pause POSTs the action endpoint", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });

    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));

    await waitFor(() => {
      const call = api.calls.find(
        (c) => c.path === "/api/v1/downloads/1/actions" && c.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(call!.body).toEqual({ action: "pause" });
    });
  });

  it("clicking Resume POSTs resume", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await userEvent.click(await screen.findByRole("button", { name: "Resume Dune" }));

    await waitFor(() => {
      const posts = api.calls.filter((c) => c.method === "POST");
      expect(posts).toHaveLength(1);
      expect(posts[0].path).toBe("/api/v1/downloads/1/actions");
      expect(posts[0].body).toEqual({ action: "resume" });
    });
  });

  it("shows Pause for queued and stalled states", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, { title_name: "Queued Movie", state: "queued" }),
            queueItem(2, { title_name: "Stalled Movie", state: "stalled" }),
          ],
        }),
    });

    renderPage(<QueuePage />);

    const queued = await screen.findByRole("row", { name: "Queued Movie" });
    const stalled = await screen.findByRole("row", { name: "Stalled Movie" });
    expect(within(queued).getByRole("button", { name: "Pause Queued Movie" })).toBeTruthy();
    expect(within(stalled).getByRole("button", { name: "Pause Stalled Movie" })).toBeTruthy();
  });

  /* ── Overflow menu ── */

  it("opens the overflow menu when ⋯ is clicked", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    await userEvent.click(overflow);

    // Menu should be visible
    expect(await screen.findByRole("menu", { name: "Actions for Dune" })).toBeTruthy();
  });

  it("every action is reachable and calls the right API", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });

    // Test each action
    const actions = [
      { name: "Force start", body: { action: "force_start" } },
      { name: "Recheck", body: { action: "recheck" } },
      { name: "Reannounce", body: { action: "reannounce" } },
      { name: "Move to top", body: { action: "queue_top" } },
      { name: "Move up", body: { action: "queue_up" } },
      { name: "Move down", body: { action: "queue_down" } },
      { name: "Move to bottom", body: { action: "queue_bottom" } },
    ];

    for (const { name, body } of actions) {
      // Re-open the menu fresh each round: choosing an item unmounts it,
      // so the items are new DOM nodes every time.
      await userEvent.click(overflow);
      const menu = await screen.findByRole("menu", { name: "Actions for Dune" });
      await userEvent.click(within(menu).getByRole("menuitem", { name }));
      await waitFor(() => {
        const call = api.calls.find(
          (c) => c.path === "/api/v1/downloads/1/actions" && c.method === "POST",
        );
        expect(call).toBeTruthy();
        expect(call!.body).toEqual(body);
      });
      // Reset for next action
      api.calls.length = 0;
    }
  });

  it("keyboard: Tab to ⋯, Enter opens, focus on first item, ArrowDown moves, Enter runs, Esc closes", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });

    // Focus the overflow button
    overflow.focus();
    expect(document.activeElement).toBe(overflow);

    // Press Enter to open
    await userEvent.keyboard("{Enter}");

    // Menu should be open
    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });
    expect(menu).toBeTruthy();

    // First item should be focused
    const firstItem = within(menu).getByRole("menuitem", { name: "Force start" });
    await waitFor(() => {
      expect(document.activeElement).toBe(firstItem);
    });

    // ArrowDown moves to next item
    await userEvent.keyboard("{ArrowDown}");
    await waitFor(() => {
      expect(document.activeElement).toBe(within(menu).getByRole("menuitem", { name: "Recheck" }));
    });

    // Enter runs the action
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      const call = api.calls.find(
        (c) => c.path === "/api/v1/downloads/1/actions" && c.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(call!.body).toEqual({ action: "recheck" });
    });

    // Menu should be closed
    await waitFor(() => {
      expect(screen.queryByRole("menu", { name: "Actions for Dune" })).toBeNull();
    });

    // Focus should be back on the overflow button
    expect(document.activeElement).toBe(overflow);
  });

  it("keyboard: ⋯ keeps focus and stays shut while its action is running", async () => {
    let answer!: (response: Response) => void;
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
      actions1: () => new Promise<Response>((resolve) => { answer = resolve; }),
    });

    renderPage(<QueuePage />);

    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    overflow.focus();
    await userEvent.keyboard("{Enter}");
    await userEvent.click(await screen.findByRole("menuitem", { name: "Recheck" }));

    await waitFor(() => expect(overflow.getAttribute("aria-disabled")).toBe("true"));
    expect(document.activeElement).toBe(overflow);
    await userEvent.keyboard("{Enter}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(1);

    await act(async () => answer(noContent()));
    await waitFor(() => expect(overflow.getAttribute("aria-disabled")).toBeNull());
    expect(document.activeElement).toBe(overflow);
  });

  it("keyboard: Esc closes menu and returns focus to ⋯", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });

    overflow.focus();
    await userEvent.keyboard("{Enter}");

    await screen.findByRole("menu", { name: "Actions for Dune" });

    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(screen.queryByRole("menu", { name: "Actions for Dune" })).toBeNull();
    });
    expect(document.activeElement).toBe(overflow);
  });

  it("keyboard: Home and End navigate to first and last items", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });

    overflow.focus();
    await userEvent.keyboard("{Enter}");

    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });

    // Navigate to last item
    await userEvent.keyboard("{End}");
    await waitFor(() => {
      expect(document.activeElement).toBe(within(menu).getByRole("menuitem", { name: "Move to bottom" }));
    });

    // Navigate to first item
    await userEvent.keyboard("{Home}");
    await waitFor(() => {
      expect(document.activeElement).toBe(within(menu).getByRole("menuitem", { name: "Force start" }));
    });
  });

  it("clicking outside the menu closes it", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });

    await userEvent.click(overflow);
    await screen.findByRole("menu", { name: "Actions for Dune" });

    // Click outside
    await userEvent.click(screen.getByRole("heading", { level: 2, name: "Queue" }));

    await waitFor(() => {
      expect(screen.queryByRole("menu", { name: "Actions for Dune" })).toBeNull();
    });
  });

  /* ── Desktop menu clamping in short viewports ── */

  // 1280×500-ish window, ⋯ near the top: the menu fits neither below nor
  // above, so it must be clamped inside the viewport.
  function mockShortViewport(button: HTMLElement, menuHeight: number) {
    vi.stubGlobal("innerHeight", 500);
    vi.stubGlobal("innerWidth", 1280);
    vi.spyOn(button, "getBoundingClientRect").mockReturnValue({
      top: 60,
      bottom: 92,
      left: 1232,
      right: 1264,
      width: 32,
      height: 32,
      x: 1232,
      y: 60,
      toJSON: () => ({}),
    } as DOMRect);
    vi.spyOn(HTMLDivElement.prototype, "getBoundingClientRect").mockReturnValue({
      top: 0,
      left: 1064,
      right: 1264,
      bottom: menuHeight,
      width: 200,
      height: menuHeight,
      x: 1064,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect);
    return button;
  }

  it("clamps the desktop menu inside a short viewport when neither side fits", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    mockShortViewport(overflow, 420);

    await userEvent.click(overflow);
    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });

    // Below would overflow (96 + 420 > 492) and there is less room above
    // (60 px) than below (408 px), so it stays below but is pushed up so
    // its bottom edge lands 8 px above the viewport bottom.
    expect(menu.style.top).toBe("72px");
    expect(menu.style.maxHeight).toBe("");
    expect(menu.style.overflowY).toBe("");
  });

  it("scrolls the desktop menu when it is taller than a short viewport", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPage(<QueuePage role="admin" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    mockShortViewport(overflow, 520);

    await userEvent.click(overflow);
    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });

    // 520 px of menu cannot fit in 500 px at all: pin near the top and
    // make it scroll so "Remove…" stays reachable.
    expect(menu.style.top).toBe("8px");
    // jsdom normalizes calc() operand order; assert the semantics instead.
    expect(menu.style.maxHeight.startsWith("calc(")).toBe(true);
    expect(menu.style.maxHeight).toContain("100vh");
    expect(menu.style.maxHeight).toContain("16px");
    expect(menu.style.overflowY).toBe("auto");
    expect(within(menu).getByRole("menuitem", { name: "Remove…" })).toBeTruthy();
  });

  /* ── Remove… (admin only) ── */

  it("Remove… only for admin, opens the dialog", async () => {
    // The seeding endpoint must come back empty so the row renders as the
    // downloading copy (the only kind whose actions cell carries the ⋯ menu
    // with Remove…); fakeApi keys by path only, so branch on the state param.
    const api = fakeApi({
      "GET /api/v1/downloads": (req) =>
        req.search.get("state") === "seeding"
          ? json({ items: [], client_kind: "embedded" })
          : json({ items: [queueItem(1)] }),
      "DELETE /api/v1/downloads/1": () => noContent(),
    });

    renderPage(<QueuePage role="admin" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    await userEvent.click(overflow);

    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });
    const removeBtn = within(menu).getByRole("menuitem", { name: "Remove…" });
    expect(removeBtn).toBeTruthy();

    await userEvent.click(removeBtn);

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeTruthy();

    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  it("does not offer Remove… for non-admin users", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage role="manager" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    await userEvent.click(overflow);

    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });
    expect(screen.queryByRole("menuitem", { name: "Remove…" })).toBeNull();
  });

  /* ── Row click opens detail ── */

  it("row click opens the detail panel", async () => {
    const detail = deferredDetail();
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: detail.handler,
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    expect(screen.queryByRole("heading", { name: "Dune", hidden: true })).toBeNull();

    await userEvent.click(row);

    // The detail panel opens on its General tab, which shows the moved fields
    // (Release, Quality) rather than a "Loading details…" placeholder.
    expect(await screen.findByText("Release")).toBeTruthy();
    expect(screen.getByText("Quality")).toBeTruthy();

    // Row should have aria-expanded="true"
    expect(row.getAttribute("aria-expanded")).toBe("true");

    // Switching to the Files tab shows the file list once the detail lands.
    await act(async () => {
      detail.resolve(
        json({
          files: [{ index: 0, path: "Movie (2020)/Movie.mkv", size: 1048576, progress: 0.5, priority: 4 }],
          trackers: [],
          peers: [],
        }),
      );
    });
    await userEvent.click(screen.getByRole("tab", { name: "Files" }));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
  });

  it("clicking the row again closes the detail", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    await userEvent.click(row);
    expect(await screen.findByText("Release")).toBeTruthy();

    await userEvent.click(row);

    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("false");
    });
  });

  it("Enter on a focused row opens the detail", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    row.focus();
    await userEvent.keyboard("{Enter}");

    expect(await screen.findByText("Release")).toBeTruthy();
    expect(row.getAttribute("aria-expanded")).toBe("true");
  });

  it("Space on a focused row opens the detail", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    row.focus();
    await userEvent.keyboard(" "); // real spacebar: key " ", code "Space"

    expect(await screen.findByText("Release")).toBeTruthy();
    expect(row.getAttribute("aria-expanded")).toBe("true");
  });

  it("the title link does not toggle the row", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    const link = within(row).getByRole("link", { name: "Dune" });

    await userEvent.click(link);

    // Row should NOT be expanded
    expect(row.getAttribute("aria-expanded")).toBe("false");
  });

  it("× button closes the detail", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    await userEvent.click(row);
    expect(await screen.findByText("Release")).toBeTruthy();

    // Close button should be in the detail panel
    const closeBtn = await screen.findByRole("button", { name: "Close details" });
    await userEvent.click(closeBtn);

    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("false");
    });
  });

  it("Esc while focus is inside the detail closes it", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    await userEvent.click(row);
    expect(await screen.findByText("Release")).toBeTruthy();

    // The brief closes the detail when focus is *inside* it: move focus to
    // the panel's close button, then press Esc.
    const closeBtn = screen.getByRole("button", { name: "Close details" });
    closeBtn.focus();
    expect(closeBtn.closest(".queue-detail")).not.toBeNull();

    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("false");
    });
    // Esc also returns focus to the row (per the brief).
    expect(document.activeElement).toBe(row);
  });

  /* ── Row error ── */

  it("the row error renders in its own row with role=alert", async () => {
    let attempts = 0;
    makeApi({
      downloads: () =>
        json({ items: [queueItem(1, { title_name: "First Movie", state: "downloading" })] }),
      actions1: () => {
        attempts += 1;
        return attempts === 1
          ? json({ detail: "This download is no longer in the download client" }, 409)
          : noContent();
      },
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "First Movie" });

    await userEvent.click(await screen.findByRole("button", { name: "Pause First Movie" }));

    // Error row should appear
    await waitFor(() => {
      const errorRow = document.querySelector(".queue-row-error-row");
      expect(errorRow).toBeTruthy();
    });

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("This download is no longer in the download client");
  });

  it("shows a 409 detail in one row only, and clears it on a successful action", async () => {
    let attempts = 0;
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, { title_name: "First Movie", state: "downloading" }),
            queueItem(2, { title_name: "Second Movie", state: "downloading" }),
          ],
        }),
      actions1: () => {
        attempts += 1;
        return attempts === 1
          ? json({ detail: "This download is no longer in the download client" }, 409)
          : noContent();
      },
    });

    renderPage(<QueuePage />);

    const first = await screen.findByRole("row", { name: "First Movie" });
    const second = screen.getByRole("row", { name: "Second Movie" });

    await userEvent.click(await screen.findByRole("button", { name: "Pause First Movie" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("This download is no longer in the download client");
    expect(within(second).queryByRole("alert")).toBeNull();

    await userEvent.click(await screen.findByRole("button", { name: "Pause First Movie" }));

    await waitFor(() => {
      expect(screen.queryAllByRole("alert").length).toBe(0);
    });
    expect(attempts).toBe(2);
  });

  it("clears a row's error when a refetch shows the row's state changed", async () => {
    let state = "downloading";
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state })] }),
      actions1: () => json({ detail: "The client is unavailable" }, 502),
    });

    const { client } = renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));
    expect(await screen.findByRole("alert")).toBeTruthy();

    state = "paused";
    await act(async () => {
      await client.refetchQueries({ queryKey: ["queue"] });
    });

    await waitFor(() => {
      expect(screen.queryAllByRole("alert").length).toBe(0);
    });
  });

  it("clears a row's error when the row leaves the list and returns in the same state", async () => {
    let present = true;
    makeApi({
      downloads: () =>
        json({ items: present ? [queueItem(1, { state: "downloading" })] : [] }),
      actions1: () => json({ detail: "The client is unavailable" }, 502),
    });

    const { client } = renderPage(<QueuePage />);

    await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));
    expect(await screen.findByRole("alert")).toBeTruthy();

    // The row leaves the list; the clear-on-leave loop must drop its error.
    present = false;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["queue"] });
    });
    // Wait for the row to actually leave the rendered list before it returns.
    await waitFor(() => {
      expect(screen.queryAllByRole("row", { name: "Dune" })).toHaveLength(0);
    });

    // The row returns in the same state; the stale error must not reappear.
    present = true;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["queue"] });
    });
    // The row's return must commit too, so the assertion below inspects
    // the re-rendered row rather than the still-empty table.
    await screen.findByRole("row", { name: "Dune" });

    await waitFor(() => {
      expect(screen.queryAllByRole("alert").length).toBe(0);
    });
  });

  it("only the clicked row's controls are disabled while its POST is held", async () => {
    let release: (r: Response) => void = () => {};
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, { title_name: "First Movie", state: "downloading" }),
            queueItem(2, { title_name: "Second Movie", state: "downloading" }),
          ],
        }),
      actions1: () => new Promise<Response>((res) => { release = res; }),
    });

    renderPage(<QueuePage />);

    const first = await screen.findByRole("row", { name: "First Movie" });
    const second = screen.getByRole("row", { name: "Second Movie" });

    await userEvent.click(await screen.findByRole("button", { name: "Pause First Movie" }));

    await waitFor(() => {
      const held = within(first).getByRole("button", { name: "Pause First Movie" }) as HTMLButtonElement;
      expect(held.disabled).toBe(true);
    });

    const otherButton = within(second).getByRole("button", { name: "Pause Second Movie" }) as HTMLButtonElement;
    expect(otherButton.disabled).toBe(false);

    release(noContent());

    await waitFor(() => {
      const free = within(first).getByRole("button", { name: "Pause First Movie" }) as HTMLButtonElement;
      expect(free.disabled).toBe(false);
    });
  });

  it("after success the queue GET is called again", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    const callsBefore = api.calls.filter((c) => c.method === "GET").length;

    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));

    await waitFor(() => {
      const callsAfter = api.calls.filter((c) => c.method === "GET").length;
      expect(callsAfter).toBeGreaterThan(callsBefore);
    });
  });
});

describe("queue page merged table", () => {
  it("renders downloading and seeding rows in one table, downloading first", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
      seeding: () =>
        json({ items: [seedingItem(2, { title_name: "Inception" })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const activeRow = await screen.findByRole("row", { name: "Dune" });
    const seedingRow = await screen.findByRole("row", { name: "Inception" });

    // Both rows live in the same single table.
    const tables = screen.getAllByRole("table");
    expect(tables).toHaveLength(1);
    const table = tables[0];
    expect(table.contains(activeRow)).toBeTruthy();
    expect(table.contains(seedingRow)).toBeTruthy();

    // The downloading row comes before the seeding row in document order.
    expect(
      activeRow.compareDocumentPosition(seedingRow) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // There is no separate "Seeding" heading: the old two-table layout is gone.
    expect(screen.queryByRole("heading", { name: "Seeding" })).toBeNull();
  });

  it("shows the Torrent settings link to admins", async () => {
    makeApi();

    renderPage(<QueuePage role="admin" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const head = document.querySelector<HTMLElement>(".queue-head")!;
    expect(head).toBeTruthy();
    const link = within(head).getByRole("link", { name: "Torrent settings" });
    expect(link.getAttribute("href")).toContain("/settings/download-client");
  });

  it("does not show the Torrent settings link to non-admin users", async () => {
    makeApi();

    renderPage(<QueuePage role="manager" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    expect(screen.queryByRole("link", { name: "Torrent settings" })).toBeNull();
  });

  it("shows the Seeding status word for an unpaused seeding row", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Seeding")).toBeTruthy();
    expect(within(row).queryByText("Downloading")).toBeNull();
  });

  it("shows the Paused status word and a Resume button for a paused seeding row", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1, { paused: true })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Paused")).toBeTruthy();
    // The seeding-row action button is driven by the paused flag, never by state.
    expect(within(row).getByRole("button", { name: "Resume Dune" })).toBeTruthy();
    expect(within(row).queryByRole("button", { name: "Pause Dune" })).toBeNull();
  });

  it("formats the ratio and seeding time of a seeding row", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [seedingItem(1, { ratio: 1.25, seeding_seconds: 3900 })],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("1.25")).toBeTruthy();
    expect(within(row).getByText("1h 05m")).toBeTruthy();
  });

  it("shows a dash for a seeding row's speed even when the client reports an upload speed", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [seedingItem(1, { upload_bps: 500 * 1024 })],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // A seeding row never shows the client-reported upload speed: the Speed
    // column (5th cell) is a dash even when upload_bps is set, so the
    // formatted speed must not appear anywhere in the row.
    const speedCell = row.querySelectorAll("td")[4];
    expect(within(speedCell).getByText("—")).toBeTruthy();
    expect(within(row).queryByText(formatSpeed(500 * 1024))).toBeNull();
  });

  it("shows dashes for a seeding row with no ratio, speed, eta or seeding time", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // Progress, Speed, ETA, Ratio and Seeding time all render a dash for a
    // seeding row with no values (Size still shows the file size).
    expect(within(row).getAllByText("—")).toHaveLength(5);
    expect(within(row).getByText("1.5 GB")).toBeTruthy();
  });

  it("renders an id present in both lists once, as the seeding copy", async () => {
    // The same id in both payloads renders a single row; the seeding copy wins
    // and the active copy is dropped by mergeQueueRows.
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
      seeding: () =>
        json({ items: [seedingItem(1, { title_name: "Inception", paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    // Only one row for id 1, and it carries the seeding copy's status word.
    const rows = await screen.findAllByRole("row", { name: "Inception" });
    expect(rows).toHaveLength(1);
    expect(within(rows[0]).getByText("Seeding")).toBeTruthy();
    expect(within(rows[0]).queryByText("Downloading")).toBeNull();
  });

  it("opens a read-only detail panel from a seeding row", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
      detail1: () =>
        json({
          files: [
            { index: 0, path: "Movie (2020)/Movie.mkv", size: 1048576, progress: 0.5, priority: 4 },
          ],
          trackers: [],
          peers: [],
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    // The detail panel opens on its General tab; the file list (and the
    // Priority combobox that marks a panel read-only or editable) lives on the
    // Files tab, so switch to it before asserting.
    await userEvent.click(screen.getByRole("tab", { name: "Files" }));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    const detailRow = document.getElementById("queue-detail-1");
    expect(detailRow).toBeTruthy();
    expect(within(detailRow!).queryByText("Priority")).toBeNull();
    expect(detailRow!.querySelector("select")).toBeNull();
  });

  it("the active row's detail panel stays editable", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "downloading" })] }),
      seeding: () => json({ items: [], client_kind: "embedded" }),
      detail1: () =>
        json({
          files: [
            { index: 0, path: "Movie (2020)/Movie.mkv", size: 1048576, progress: 0.5, priority: 4 },
          ],
          trackers: [],
          peers: [],
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    await userEvent.click(screen.getByRole("tab", { name: "Files" }));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    const detailRow = document.getElementById("queue-detail-1");
    expect(detailRow).toBeTruthy();
    // The active row's detail panel keeps the Priority header and the priority
    // combobox (editable), the counterpart to the read-only seeding row above.
    expect(within(detailRow!).getByText("Priority")).toBeTruthy();
    expect(detailRow!.querySelector("select")).toBeTruthy();
  });

  /* ── Moved fields (findings §4) ── */

  // A seeding fixture carrying every moved field with a distinctive value, so
  // the absence/presence assertions below cannot collide with each other.
  function richSeedingItem() {
    return seedingItem(1, {
      release_name: "Seeding.Release.Name",
      quality: "1080p",
      inactive_seconds: 7200,
      upload_bps: 524288,
      uploaded_bytes: 3 * 1024 ** 3,
      num_peers: 12,
      ratio: 1.5,
      rule: {
        ratio: { reached: false, remaining: null },
        seeding_time: null,
        inactive_time: null,
        reached: false,
        action: "pause",
        ratio_limit: 2,
        time_limit_minutes: null,
        inactive_time_limit_minutes: null,
      },
    });
  }

  it("keeps the seven moved fields out of the seeding row", async () => {
    makeApi({
      seeding: () => json({ items: [richSeedingItem()], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // None of the moved fields renders in the row itself: neither the labels nor
    // their formatted values. Hidden columns still exist in the DOM, so
    // queryByText is the check (never visibility).
    for (const label of [
      "Release",
      "Quality",
      "Inactive time",
      "Upload speed",
      "Uploaded",
      "Peers",
      "Rule",
    ]) {
      expect(within(row).queryByText(label)).toBeNull();
    }
    expect(within(row).queryByText("Seeding.Release.Name")).toBeNull();
    expect(within(row).queryByText("1080p")).toBeNull();
    expect(within(row).queryByText("2h 00m")).toBeNull();
    expect(within(row).queryByText("512.0 KiB/s")).toBeNull();
    expect(within(row).queryByText("3.0 GB")).toBeNull();
    expect(within(row).queryByText("Ratio: 1.50 / 2.00")).toBeNull();
    expect(within(row).queryByText("Then: Stop torrent")).toBeNull();
  });

  it("renders rows in payload order: downloading first, then seeding, each in input order", async () => {
    const api = makeApi({
      downloads: () =>
        json({
          items: [queueItem(5, { title_name: "Alpha" }), queueItem(2, { title_name: "Beta" })],
        }),
      seeding: () =>
        json({
          items: [seedingItem(9, { title_name: "Gamma" }), seedingItem(1, { title_name: "Delta" })],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    // The merged table lists the downloading rows first (payload order 5, 2),
    // then the seeding rows (payload order 9, 1). Both queries resolve
    // asynchronously, so retry until the rows are on screen.
    await waitFor(() => {
      const tbody = document.querySelector("tbody")!;
      const dataRows = Array.from(tbody.querySelectorAll("tr[aria-label]"));
      expect(dataRows.map((r) => r.getAttribute("aria-label"))).toEqual([
        "Alpha",
        "Beta",
        "Gamma",
        "Delta",
      ]);
    });

    // The seeding query is still requested with ?state=seeding.
    const seedingCall = api.calls.find(
      (c) =>
        c.method === "GET" &&
        c.path === "/api/v1/downloads" &&
        c.search.get("state") === "seeding",
    );
    expect(seedingCall).toBeTruthy();
  });

  /** The General tabpanel of the detail row for the given download id. */
  function generalPanel(id: number): HTMLElement {
    return document.getElementById(`queue-detail-${id}-panel-general`)!;
  }

  /** The text of a labelled General entry's value (labels are scoped out). */
  function entryValue(panel: HTMLElement, label: string): string {
    const entry = panel.querySelector(`.queue-detail-entry[data-label="${label}"]`);
    return entry?.querySelector(".queue-detail-entry-value")?.textContent ?? "";
  }

  it("the downloading row's General tab shows only Release and Quality", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [queueItem(1, { release_name: "Downloading.Release.Name", quality: "720p" })],
        }),
      seeding: () => json({ items: [], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = generalPanel(1);
    const labels = Array.from(panel.querySelectorAll(".queue-detail-entry-label")).map(
      (el) => el.textContent,
    );
    // A downloading row's General tab carries only the moved fields it has:
    // Release and Quality. The seeding-only fields are absent.
    expect(labels).toEqual(["Release", "Quality"]);
    expect(entryValue(panel, "Release")).toBe("Downloading.Release.Name");
    expect(entryValue(panel, "Quality")).toBe("720p");
    for (const label of ["Inactive time", "Upload speed", "Uploaded", "Peers", "Rule"]) {
      expect(panel.querySelector(`.queue-detail-entry[data-label="${label}"]`)).toBeNull();
    }
  });

  it("the seeding row's General tab shows all seven moved fields, formatted", async () => {
    makeApi({
      seeding: () => json({ items: [richSeedingItem()], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = generalPanel(1);
    const labels = Array.from(panel.querySelectorAll(".queue-detail-entry-label")).map(
      (el) => el.textContent,
    );
    expect(labels).toEqual([
      "Release",
      "Quality",
      "Inactive time",
      "Upload speed",
      "Uploaded",
      "Peers",
      "Rule",
    ]);
    expect(entryValue(panel, "Release")).toBe("Seeding.Release.Name");
    expect(entryValue(panel, "Quality")).toBe("1080p");
    expect(entryValue(panel, "Inactive time")).toBe("2h 00m");
    expect(entryValue(panel, "Upload speed")).toBe("512.0 KiB/s");
    expect(entryValue(panel, "Uploaded")).toBe("3.0 GB");
    expect(entryValue(panel, "Peers")).toBe("12");
    // The rule value joins its lines with newlines, each rendered as its own
    // .queue-detail-entry-line span.
    const ruleEntry = panel.querySelector('.queue-detail-entry[data-label="Rule"]')!;
    const ruleLines = Array.from(ruleEntry.querySelectorAll(".queue-detail-entry-line")).map(
      (el) => el.textContent,
    );
    expect(ruleLines).toEqual(["Ratio: 1.50 / 2.00", "Then: Stop torrent"]);
  });

  it("the General tab is a dl of stacked dt/dd pairs that the td span rule cannot reach", async () => {
    makeApi({
      seeding: () => json({ items: [richSeedingItem()], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = generalPanel(1);
    const list = panel.querySelector(".queue-detail-general")!;
    // The detail sits in a `.panel td`, whose `td span { display: inline-flex }`
    // rule put labels beside values and let long Release names overflow
    // (fix round 4). No span may appear in the General list.
    expect(list.tagName).toBe("DL");
    expect(list.querySelectorAll("span")).toHaveLength(0);
    const entries = Array.from(list.querySelectorAll(":scope > .queue-detail-entry"));
    expect(entries).toHaveLength(7);
    for (const entry of entries) {
      const kids = Array.from(entry.children).map((el) => `${el.tagName}.${el.className}`);
      expect(kids).toEqual(["DT.queue-detail-entry-label", "DD.queue-detail-entry-value"]);
    }
    const release = list.querySelector('[data-label="Release"] dd')!;
    expect(release.getAttribute("title")).toBe("Seeding.Release.Name");
    const ruleLines = list.querySelectorAll('[data-label="Rule"] dd > div.queue-detail-entry-line');
    expect(ruleLines).toHaveLength(2);
  });

  it("the General tab CSS undoes the td nowrap and lets values wrap", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    const block = (selector: string) => {
      const start = css.indexOf(`${selector} {`);
      expect(start).toBeGreaterThan(-1);
      return css.slice(start, css.indexOf("}", start));
    };
    expect(block(".queue-detail-general")).toMatch(/white-space:\s*normal/);
    const value = block(".queue-detail-general .queue-detail-entry-value");
    expect(value).toMatch(/display:\s*block/);
    expect(value).toMatch(/overflow-wrap:\s*anywhere/);
    expect(value).not.toMatch(/nowrap|ellipsis/);
    expect(block(".queue-detail-general .queue-detail-entry-label")).toMatch(/display:\s*block/);
    expect(block(".queue-detail-general .queue-detail-entry-line")).toMatch(/display:\s*block/);
  });

  it("the Peers table CSS gives Address and Client the room, from 768px up only", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    const rules = [...css.matchAll(/\.queue-peers-col-(\w+) \{\s*width:\s*(\d+)%;\s*\}/g)];
    expect(rules.map((rule) => [rule[1], Number(rule[2])])).toEqual([
      ["address", 32],
      ["client", 32],
      ["progress", 10],
      ["down", 13],
      ["up", 13],
    ]);
    // Every rule sits in one min-width: 768px block, so phones are unchanged.
    const first = css.indexOf(".queue-peers-col-");
    const media = css.lastIndexOf("@media", first);
    expect(css.slice(media, first)).toMatch(/^@media \(min-width: 768px\) \{\s*$/);
    const blockEnd = css.indexOf("\n}", media);
    expect(css.lastIndexOf(".queue-peers-col-")).toBeLessThan(blockEnd);
  });

  it("a pending detail query still shows the General summary", async () => {
    // makeApi's default detail1 handler is a never-resolving promise, so the
    // detail query stays pending while the General tab still renders the summary.
    makeApi({
      downloads: () =>
        json({ items: [queueItem(1, { release_name: "Pending.Release.Name" })] }),
      seeding: () => json({ items: [], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = generalPanel(1);
    expect(within(panel).getByText("Release")).toBeTruthy();
    expect(within(panel).getByText("Pending.Release.Name")).toBeTruthy();
    expect(within(panel).getByText("Quality")).toBeTruthy();
    // The General tab never shows a "Loading details…" placeholder; that copy
    // belongs to the other tabs.
    expect(within(panel).queryByText("Loading details…")).toBeNull();
  });

  /* ── Page states ── */

  it("shows the loading row while both queue queries are pending", async () => {
    makeApi({
      downloads: () => new Promise<Response>(() => {}),
      seeding: () => new Promise<Response>(() => {}),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Loading queue…")).toBeTruthy();
  });

  it("shows the no-client empty row when the seeding client is unconfigured", async () => {
    makeApi({
      downloads: () => json({ items: [] }),
      seeding: () => json({ items: [], client_kind: null }),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("No download client configured.")).toBeTruthy();
  });

  it("shows the error banner above the table while the other query's rows still render", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      seeding: () => json({ detail: "Seeding unavailable." }, 500),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Seeding unavailable.")).toBeTruthy();
    const banner = screen.getByText("Seeding unavailable.");
    const table = screen.getByRole("table");
    // The error banner sits above the table, and the active rows still render.
    expect(banner.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("row", { name: "Dune" })).toBeTruthy();
    expect(within(banner).getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("replaces the table with the error banner when neither query loads", async () => {
    makeApi({
      downloads: () => json({ detail: "Queue unavailable." }, 500),
      seeding: () => json({ detail: "Seeding unavailable." }, 500),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Queue unavailable.")).toBeTruthy();
    expect(screen.getByText("Seeding unavailable.")).toBeTruthy();
    // Neither query loaded, so the table is not rendered at all.
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("refetches the errored query on retry", async () => {
    const api = makeApi({
      seeding: () => json({ detail: "Seeding unavailable." }, 500),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Seeding unavailable.")).toBeTruthy();
    const retry = screen.getByRole("button", { name: "Retry" });
    const callsBefore = api.calls.length;

    await userEvent.click(retry);

    await waitFor(() => {
      expect(api.calls.length).toBeGreaterThan(callsBefore);
    });
  });

  /* ── Responsive column spans (findings §4) ── */

  // The queue page mirrors the CSS @media (max-width: 767px) hide rule with a
  // single media query, so there is no 1600px tier: 9 columns at >=768, 3 at
  // <=767.
  function stubMedia(matching: string[]) {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => ({
        matches: matching.includes(query),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
  }

  it("spans detail, error, loading and empty rows across 9 columns at wide", async () => {
    // beforeEach stubs matchMedia with matches:false, i.e. the wide layout.
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      actions1: () => json({ detail: "The client is unavailable" }, 502),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // 9 data cells and 9 headers, and the hide classes match between them.
    const tds = Array.from(row.querySelectorAll("td"));
    const ths = Array.from(document.querySelectorAll("thead th"));
    expect(tds.length).toBe(9);
    expect(ths.length).toBe(9);
    ths.forEach((th, i) => {
      expect(tds[i].classList.contains("hide-mobile")).toBe(th.classList.contains("hide-mobile"));
    });

    // Opening the detail adds a detail row whose cell spans all 9 columns.
    await userEvent.click(row);
    const detailRow = document.getElementById("queue-detail-1")!;
    expect(detailRow.querySelector("td")!.getAttribute("colspan")).toBe("9");

    // A failed action adds an error row whose cell also spans all 9 columns.
    await userEvent.click(within(row).getByRole("button", { name: "Pause Dune" }));
    await waitFor(() => {
      const errorRow = document.querySelector(".queue-row-error-row");
      expect(errorRow).toBeTruthy();
    });
    expect(
      document.querySelector(".queue-row-error-row td")!.getAttribute("colspan"),
    ).toBe("9");
  });

  it("spans detail, error, loading and empty rows across 3 columns at mobile", async () => {
    stubMedia(["(max-width: 767px)"]);
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      actions1: () => json({ detail: "The client is unavailable" }, 502),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    const detailRow = document.getElementById("queue-detail-1")!;
    expect(detailRow.querySelector("td")!.getAttribute("colspan")).toBe("3");

    await userEvent.click(within(row).getByRole("button", { name: "Pause Dune" }));
    await waitFor(() => {
      expect(document.querySelector(".queue-row-error-row")).toBeTruthy();
    });
    expect(
      document.querySelector(".queue-row-error-row td")!.getAttribute("colspan"),
    ).toBe("3");
  });

  it("spans the loading and empty rows across the active column count", async () => {
    // Loading: both queries pending, so the loading cell spans the active width.
    stubMedia([]);
    makeApi({
      downloads: () => new Promise<Response>(() => {}),
      seeding: () => new Promise<Response>(() => {}),
    });
    renderPage(<QueuePage />);
    expect(await screen.findByText("Loading queue…")).toBeTruthy();
    const loadingTd = document.querySelector("tbody td.panel-off")!;
    expect(loadingTd.getAttribute("colspan")).toBe("9");

    // Empty: the empty cell spans the active width at mobile too.
    cleanup();
    stubMedia(["(max-width: 767px)"]);
    makeApi({
      downloads: () => json({ items: [] }),
      seeding: () => json({ items: [], client_kind: "embedded" }),
    });
    renderPage(<QueuePage />);
    expect(await screen.findByText("Nothing downloading or seeding.")).toBeTruthy();
    const emptyTd = document.querySelector("tbody td.panel-off")!;
    expect(emptyTd.getAttribute("colspan")).toBe("3");
  });
});

describe("formatSpeed", () => {
  it("returns a dash for null, zero or negative values", () => {
    expect(formatSpeed(null)).toBe("—");
    expect(formatSpeed(0)).toBe("—");
    expect(formatSpeed(-128)).toBe("—");
  });

  it("formats bytes per second as an integer", () => {
    expect(formatSpeed(800)).toBe("800 B/s");
  });

  it("formats kibibytes per second with one decimal", () => {
    expect(formatSpeed(524288)).toBe("512.0 KiB/s");
  });

  it("formats mebibytes per second with one decimal", () => {
    expect(formatSpeed(2621440)).toBe("2.5 MiB/s");
  });

  it("formats gibibytes per second with one decimal", () => {
    expect(formatSpeed(1288490189)).toBe("1.2 GiB/s");
  });
});

describe("formatEta", () => {
  it("returns a dash for null or negative values", () => {
    expect(formatEta(null)).toBe("—");
    expect(formatEta(-5)).toBe("—");
  });

  it("formats seconds under a minute", () => {
    expect(formatEta(45)).toBe("45s");
  });

  it("floors minutes under an hour", () => {
    expect(formatEta(720)).toBe("12m");
  });

  it("formats hours with two-digit minutes", () => {
    expect(formatEta(3900)).toBe("1h 05m");
  });

  it("formats days plus hours", () => {
    expect(formatEta(183600)).toBe("2d 3h");
  });
});
