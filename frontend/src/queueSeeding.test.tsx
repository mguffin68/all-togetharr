import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import QueuePage from "./queue/QueuePage";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

const GRABBED_AT = "2026-11-20T12:30:00Z";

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
    error_kind: null,
    grabbed_at: GRABBED_AT,
    speed_bps: null,
    eta_seconds: null,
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

function detailResponse(extra: Record<string, unknown> = {}) {
  return {
    files: [
      { index: 0, path: "Movie (2020)/Movie.mkv", size: 1048576, progress: 0.5, priority: 4 },
    ],
    trackers: [],
    peers: [],
    ...extra,
  };
}

interface ApiOptions {
  downloads?: Handler;
  seeding?: Handler;
  actions1?: Handler;
  detail1?: Handler;
}

function makeApi(opts: ApiOptions = {}) {
  return fakeApi({
    // fakeApi keys by path only, so branch on the state query param: the merged
    // page fires both the active and the seeding query, and each must get its
    // own fixture.
    "GET /api/v1/downloads": (req) =>
      req.search.get("state") === "seeding"
        ? (opts.seeding ?? (() => json({ items: [], client_kind: "embedded" })))(req)
        : (opts.downloads ?? (() => json({ items: [] })))(req),
    "POST /api/v1/downloads/1/actions": opts.actions1 ?? (() => noContent()),
    "GET /api/v1/downloads/1/detail": opts.detail1 ?? (() => json(detailResponse())),
  });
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

/** The detail expansion row of item `id`, or null when it is closed. */
function detailRow(id: number): HTMLElement | null {
  return document.getElementById(`queue-detail-${id}`);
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

describe("seeding rows in the queue table", () => {
  it("requests the seeding list with state=seeding", async () => {
    const api = makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    await waitFor(() => {
      expect(api.calls.some((c) => c.search.get("state") === "seeding")).toBeTruthy();
    });
  });

  it("lists a seeding row with title and size; release and quality live in the detail", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Dune")).toBeTruthy();
    expect(within(row).getByText("(2021)")).toBeTruthy();
    expect(within(row).getByText("1.5 GB")).toBeTruthy();
    // Release and quality are no longer row columns; they moved to the detail
    // panel's General tab.
    expect(
      within(row).queryByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1"),
    ).toBeNull();
    expect(within(row).queryByText("Remux-2160p")).toBeNull();

    await userEvent.click(row);
    const panel = detailRow(1)!;
    expect(within(panel).getByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1")).toBeTruthy();
    expect(within(panel).getByText("Remux-2160p")).toBeTruthy();
  });

  it("shows the Seeding status word for an unpaused completed row", async () => {
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Seeding")).toBeTruthy();
    expect(within(row).queryByText("Paused")).toBeNull();
  });

  it("shows the Paused status word for a paused row, not the state", async () => {
    // paused is an independent boolean: a completed+paused row reads Paused.
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { state: "completed", paused: true })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Paused")).toBeTruthy();
    expect(within(row).queryByText("Seeding")).toBeNull();
  });

  it("shows the Error status word with the error_kind text for a row with an error", async () => {
    // error_kind takes precedence over the paused flag for the status word.
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { error_kind: "client_error" })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByText("Error")).toBeTruthy();
    expect(within(row).getByText("client_error")).toBeTruthy();
    expect(within(row).queryByText("Paused")).toBeNull();
    expect(within(row).queryByText("Seeding")).toBeNull();
  });

  it("keeps ratio and seeding time in the row; the moved fields live in the detail", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [
            seedingItem(1, {
              ratio: 1.25,
              upload_bps: 2048, // 2.0 KiB/s
              uploaded_bytes: 5 * 1024 ** 3, // 5.0 GB
              num_peers: 5,
              seeding_seconds: 3725, // 1h 02m
              inactive_seconds: 3661, // 1h 01m
            }),
          ],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // The row keeps the Ratio and Seeding time columns.
    expect(within(row).getByText("1.25")).toBeTruthy();
    expect(within(row).getByText("1h 02m")).toBeTruthy();
    // The moved fields are not in the row.
    expect(within(row).queryByText("2.0 KiB/s")).toBeNull();
    expect(within(row).queryByText("5.0 GB")).toBeNull();
    expect(within(row).queryByText("5")).toBeNull();
    expect(within(row).queryByText("1h 01m")).toBeNull();

    await userEvent.click(row);
    const panel = detailRow(1)!;
    expect(within(panel).getByText("2.0 KiB/s")).toBeTruthy();
    expect(within(panel).getByText("5.0 GB")).toBeTruthy();
    expect(within(panel).getByText("5")).toBeTruthy();
    expect(within(panel).getByText("1h 01m")).toBeTruthy();
  });

  it("renders an em dash for missing ratio, speed, uploaded, peers and times", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [
            seedingItem(1, {
              ratio: null,
              upload_bps: null,
              uploaded_bytes: null,
              num_peers: null,
              seeding_seconds: null,
              inactive_seconds: null,
            }),
          ],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // The row shows an em dash for Progress, Speed, ETA, Ratio and Seeding time
    // (five cells); hidden columns are still in the DOM.
    expect(within(row).getAllByText("—").length).toBe(5);

    await userEvent.click(row);
    const panel = detailRow(1)!;
    // General shows an em dash for Inactive time, Upload speed, Uploaded, Peers
    // and Rule (five entries); quality is non-null in the fixture.
    expect(within(panel).getAllByText("—").length).toBe(5);
  });

  it("shows the rule progress with current / limit and the action in the detail", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [
            seedingItem(1, {
              ratio: 1.25,
              seeding_seconds: 3725,
              inactive_seconds: 3661,
              rule: {
                ratio: { reached: false, remaining: 0.75 },
                seeding_time: { reached: false, remaining: 3835 },
                inactive_time: { reached: false, remaining: 3661 },
                reached: false,
                action: "remove",
                ratio_limit: 2.0,
                time_limit_minutes: 90,
                inactive_time_limit_minutes: 120,
              },
            }),
          ],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = detailRow(1)!;
    expect(within(panel).getByText("Ratio: 1.25 / 2.00")).toBeTruthy();
    expect(within(panel).getByText("Seeding time: 1h 02m / 1h 30m")).toBeTruthy();
    expect(within(panel).getByText("Inactive time: 1h 01m / 2h 00m")).toBeTruthy();
    expect(within(panel).getByText("Then: Remove torrent")).toBeTruthy();
    expect(within(panel).queryByText("Rule reached")).toBeNull();
  });

  it("shows the rule reached state and the pause action wording in the detail", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [
            seedingItem(1, {
              ratio: 2.5,
              rule: {
                ratio: { reached: true, remaining: 0 },
                seeding_time: null,
                inactive_time: null,
                reached: true,
                action: "pause",
                ratio_limit: 2.0,
                time_limit_minutes: null,
                inactive_time_limit_minutes: null,
              },
            }),
          ],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = detailRow(1)!;
    expect(within(panel).getByText("Rule reached")).toBeTruthy();
    expect(within(panel).getByText("Then: Stop torrent")).toBeTruthy();
  });

  it("shows the remove-with-files action wording in the detail", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [
            seedingItem(1, {
              ratio: 1.25,
              rule: {
                ratio: { reached: false, remaining: 0.75 },
                seeding_time: null,
                inactive_time: null,
                reached: false,
                action: "remove_with_files",
                ratio_limit: 2.0,
                time_limit_minutes: null,
                inactive_time_limit_minutes: null,
              },
            }),
          ],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const panel = detailRow(1)!;
    expect(within(panel).getByText("Then: Remove torrent and its files")).toBeTruthy();
  });

  it("shows an em dash for the Rule value when no rule limits are configured", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [
            seedingItem(1, {
              ratio: 1.0,
              seeding_seconds: 3600,
              inactive_seconds: 1800,
              uploaded_bytes: 1024 ** 2,
              upload_bps: 1024,
              num_peers: 3,
              // The backend always returns a rule block for a configured client;
              // with no limits saved every limit entry is null.
              rule: {
                ratio: null,
                seeding_time: null,
                inactive_time: null,
                reached: false,
                action: "pause",
                ratio_limit: null,
                time_limit_minutes: null,
                inactive_time_limit_minutes: null,
              },
            }),
          ],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    // The row keeps Progress/Speed/ETA as em dashes; Ratio and Seeding time
    // carry the fixture's values.
    expect(within(row).getAllByText("—").length).toBe(3);

    await userEvent.click(row);
    const panel = detailRow(1)!;
    // Rule is a single em-dash value when no limits are configured, and there
    // is no "Then:" action wording.
    expect(within(panel).getAllByText("—").length).toBe(1);
    expect(within(panel).queryByText(/^Then:/)).toBeNull();
  });

  it("shows the merged empty state when a client is configured with no rows", async () => {
    makeApi({
      seeding: () => json({ items: [], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Nothing downloading or seeding.")).toBeTruthy();
  });

  it("shows the no-client message when client_kind is null, not the empty copy", async () => {
    makeApi({
      seeding: () => json({ items: [], client_kind: null }),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("No download client configured.")).toBeTruthy();
    expect(screen.queryByText("Nothing downloading or seeding.")).toBeNull();
  });

  it("shows a loading message while the queue queries are pending", async () => {
    let release: (r: Response) => void = () => {};
    makeApi({
      seeding: () =>
        new Promise<Response>((res) => {
          release = res;
        }),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("Loading queue…")).toBeTruthy();
    release(json({ items: [], client_kind: "embedded" }));
  });

  it("shows the error message and a Retry button when the seeding query fails", async () => {
    let fail = true;
    makeApi({
      seeding: () =>
        fail
          ? json({ detail: "engine unreachable" }, 502)
          : json({ items: [], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    expect(await screen.findByText("engine unreachable")).toBeTruthy();
    const retry = screen.getByRole("button", { name: "Retry" });
    expect(retry).toBeTruthy();

    fail = false;
    await userEvent.click(retry);
    await waitFor(() => {
      expect(screen.queryByText("engine unreachable")).toBeNull();
    });
  });

  it("links the title cell to the title page", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const link = await screen.findByRole("link", { name: "Dune" });
    expect(link.getAttribute("href")).toBe("/titles/8");
  });

  it("clicking the title link does not toggle the row detail", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [seedingItem(1)],
          client_kind: "embedded",
        }),
      detail1: () => json(detailResponse()),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(row.getAttribute("aria-expanded")).toBe("false");

    const link = within(row).getByRole("link", { name: "Dune" });
    await userEvent.click(link);

    // stopPropagation on the link must keep the row collapsed.
    expect(row.getAttribute("aria-expanded")).toBe("false");
    expect(detailRow(1)).toBeNull();
  });

  it("expanding a seeding row opens a read-only detail panel without priority selects", async () => {
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1)], client_kind: "embedded" }),
      detail1: () => json(detailResponse()),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    // General is the default tab and shows the seeding summary.
    const panel = detailRow(1)!;
    expect(within(panel).getByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1")).toBeTruthy();

    // The Files tab holds the file table; a seeding row is read-only, so there
    // is no Priority header and no priority combobox.
    await userEvent.click(within(panel).getByRole("tab", { name: "Files" }));
    expect(await within(panel).findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    expect(within(panel).queryByText("Priority")).toBeNull();
    expect(panel.querySelector("select")).toBeNull();
  });

  it("aria-expanded toggles and points at the panel", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(row.getAttribute("aria-expanded")).toBe("false");
    expect(row.getAttribute("aria-controls")).toBe("queue-detail-1");

    await userEvent.click(row);
    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("true");
    });
    expect(detailRow(1)).toBeTruthy();

    await userEvent.click(row);
    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("false");
    });
    expect(detailRow(1)).toBeNull();
  });

  it("an episode label is appended to the row label", async () => {
    makeApi({
      seeding: () =>
        json({
          items: [seedingItem(1, { episode_label: "S01E02" })],
          client_kind: "embedded",
        }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune S01E02" });
    expect(within(row).getByText("S01E02")).toBeTruthy();
  });
});

describe("seeding row actions", () => {
  it("shows a Pause button for an unpaused row and no Resume", async () => {
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByRole("button", { name: "Pause Dune" })).toBeTruthy();
    expect(within(row).queryByRole("button", { name: "Resume Dune" })).toBeNull();
  });

  it("shows a Resume button for a paused row and no Pause", async () => {
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: true })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const row = await screen.findByRole("row", { name: "Dune" });
    expect(within(row).getByRole("button", { name: "Resume Dune" })).toBeTruthy();
    expect(within(row).queryByRole("button", { name: "Pause Dune" })).toBeNull();
  });

  it("places the Pause/Resume button in the Actions column, not the Status cell", async () => {
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    // The table has an "Actions" column header.
    expect(await screen.findByRole("columnheader", { name: "Actions" })).toBeTruthy();

    const row = (await screen.findByRole("row", { name: "Dune" })) as HTMLTableRowElement;
    const button = within(row).getByRole("button", { name: "Pause Dune" });
    const cell = button.closest("td") as HTMLTableCellElement;

    // The Actions column is the last column, so the button's cell is the last
    // cell of the row.
    expect(row.cells[row.cells.length - 1]).toBe(cell);

    // The status word lives in its own Status cell, which is a different cell
    // from the one holding the button.
    const statusCell = within(row).getByText("Seeding").closest("td");
    expect(statusCell).not.toBe(cell);
  });

  it("clicking Pause POSTs the pause action", async () => {
    const api = makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));

    await waitFor(() => {
      const call = api.calls.find(
        (c) => c.path === "/api/v1/downloads/1/actions" && c.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(call!.body).toEqual({ action: "pause" });
    });
  });

  it("clicking Resume POSTs the resume action", async () => {
    const api = makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: true })], client_kind: "embedded" }),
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

  it("the button is disabled while its POST is held", async () => {
    let release: (r: Response) => void = () => {};
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
      actions1: () =>
        new Promise<Response>((res) => {
          release = res;
        }),
    });

    renderPage(<QueuePage />);

    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));

    await waitFor(() => {
      const held = within(screen.getByRole("row", { name: "Dune" })).getByRole(
        "button",
        { name: "Pause Dune" },
      ) as HTMLButtonElement;
      expect(held.disabled).toBe(true);
    });

    release(noContent());

    await waitFor(() => {
      const free = within(screen.getByRole("row", { name: "Dune" })).getByRole(
        "button",
        { name: "Pause Dune" },
      ) as HTMLButtonElement;
      expect(free.disabled).toBe(false);
    });
  });

  it("an action error renders in its own row with role=alert", async () => {
    makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
      actions1: () => json({ detail: "The client is unavailable" }, 502),
    });

    renderPage(<QueuePage />);

    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("The client is unavailable");
    expect(document.querySelector(".queue-row-error-row")).toBeTruthy();
  });

  it("after an action the seeding GET is called again", async () => {
    const api = makeApi({
      seeding: () =>
        json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
    });

    renderPage(<QueuePage />);

    const callsBefore = api.calls.filter((c) => c.method === "GET").length;

    await userEvent.click(await screen.findByRole("button", { name: "Pause Dune" }));

    await waitFor(() => {
      const callsAfter = api.calls.filter((c) => c.method === "GET").length;
      expect(callsAfter).toBeGreaterThan(callsBefore);
    });
  });
});

describe("seeding detail and error row spans", () => {
  /** Stubs matchMedia so the given queries match and every other query does not. */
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

  /** Header cells that the CSS shows for the stubbed width. */
  function renderedHeaderCount(mobile: boolean): number {
    const ths = Array.from(document.querySelectorAll("thead th"));
    return ths.filter((th) => !(mobile && th.classList.contains("hide-mobile"))).length;
  }

  const cases: { name: string; matching: string[]; mobile: boolean; expected: number }[] = [
    { name: "wide (≥768)", matching: [], mobile: false, expected: 9 },
    { name: "mobile (<768)", matching: ["(max-width: 767px)"], mobile: true, expected: 3 },
  ];

  for (const c of cases) {
    it(`detail and error rows span exactly the rendered columns at ${c.name}`, async () => {
      stubMedia(c.matching);
      makeApi({
        seeding: () =>
          json({ items: [seedingItem(1, { paused: false })], client_kind: "embedded" }),
        actions1: () => json({ detail: "The client is unavailable" }, 502),
        detail1: () => json(detailResponse()),
      });

      renderPage(<QueuePage />);

      const row = await screen.findByRole("row", { name: "Dune" });
      expect(renderedHeaderCount(c.mobile)).toBe(c.expected);
      // Every body row has exactly one cell per header cell.
      expect(row.querySelectorAll("td").length).toBe(9);

      await userEvent.click(row);
      const detailCell = document.querySelector<HTMLTableCellElement>(
        "#queue-detail-1 > td",
      )!;
      expect(detailCell.colSpan).toBe(c.expected);

      await userEvent.click(within(row).getByRole("button", { name: "Pause Dune" }));
      await screen.findByRole("alert");
      const errorCell = document.querySelector<HTMLTableCellElement>(
        ".queue-row-error-row > td",
      )!;
      expect(errorCell.colSpan).toBe(c.expected);
    });
  }

  it("the body cells carry the same hide classes as their header cells", async () => {
    makeApi({
      seeding: () => json({ items: [seedingItem(1)], client_kind: "embedded" }),
    });
    renderPage(<QueuePage />);
    const row = await screen.findByRole("row", { name: "Dune" });
    const ths = Array.from(document.querySelectorAll("thead th"));
    const tds = Array.from(row.querySelectorAll("td"));
    expect(tds.length).toBe(ths.length);
    ths.forEach((th, i) => {
      expect(tds[i].classList.contains("hide-mobile")).toBe(
        th.classList.contains("hide-mobile"),
      );
    });
  });
});
