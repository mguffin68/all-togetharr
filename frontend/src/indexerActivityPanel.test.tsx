import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IndexerActivityPanel from "./settings/IndexerActivityPanel";
import { fakeApi, json, type Handler } from "./test/fakeApi";

const indexerStatsItem = (
  id: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> => ({
  id,
  name: `Indexer ${id}`,
  enabled: true,
  status: "ok",
  disabled_until: null,
  consecutive_failures: 0,
  last_error_kind: null,
  last_success_at: "2025-01-01T00:00:00Z",
  queries: 100,
  query_failures: 0,
  grabs: 50,
  grab_failures: 0,
  failure_rate: 0.0,
  avg_response_ms: 412,
  queries_last_24h: 3,
  grabs_last_24h: 1,
  query_limit_per_day: null,
  grab_limit_per_day: null,
  kind: "torznab",
  definition_file: null,
  url: null,
  privacy: null,
  protocol: "torrent",
  category_count: 1,
  ...extra,
});

function makeApi(opts: Partial<Record<string, Handler>> = {}) {
  return fakeApi({
    "GET /api/v1/indexers/stats": () =>
      json({ days: 7, items: [] }),
    ...opts,
  });
}

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderPanel() {
  const client = makeClient();
  const rendered = render(
    <QueryClientProvider client={client}>
      <IndexerActivityPanel />
    </QueryClientProvider>,
  );
  return { ...rendered, client };
}

function panel() {
  return screen.getByRole("region", { name: "Indexer activity" });
}

beforeEach(() => {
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

describe("indexer activity panel — rendering", () => {
  it("renders the stats table for the panel", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
    });
    renderPanel();

    expect(await screen.findByText("Indexer 1")).toBeTruthy();
  });

  it("exposes an Indexer activity heading and region with the exact name", async () => {
    makeApi();
    renderPanel();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Indexer activity" })).toBeTruthy();
    });
    expect(screen.getByRole("region", { name: "Indexer activity" })).toBeTruthy();
  });

  it("has exactly 9 column headers", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    expect(screen.getAllByRole("columnheader").length).toBe(9);
  });

  it("renders no checkboxes in the panel", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    expect(within(panel()).queryAllByRole("checkbox").length).toBe(0);
  });

  it("renders no Edit link in the panel", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    expect(within(panel()).queryAllByRole("link", { name: "Edit" }).length).toBe(0);
    expect(within(panel()).queryAllByRole("link").length).toBe(0);
  });
});

describe("indexer activity panel — status badges", () => {
  it("shows OK badge for ok status", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { status: "ok" })] }),
    });
    renderPanel();

    expect(await screen.findByText("OK")).toBeTruthy();
  });

  it("renders OK badge with tag--ok class", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { status: "ok" })] }),
    });
    renderPanel();

    const badge = await screen.findByText("OK");
    expect(badge.closest(".tag")?.className).toContain("tag--ok");
  });

  it("shows Failing badge for failing status", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { status: "failing" })] }),
    });
    renderPanel();

    expect(await screen.findByText("Failing")).toBeTruthy();
  });

  it("shows Paused until with formatted time for backoff status", async () => {
    const backoffTime = "2025-06-15T14:30:00Z";
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { status: "backoff", disabled_until: backoffTime })] }),
    });
    renderPanel();

    const text = await screen.findByText(/Paused until/);
    expect(text.textContent).toContain("6/15/2025");
  });

  it("shows Disabled badge for disabled status", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { status: "disabled" })] }),
    });
    renderPanel();

    expect(await screen.findByText("Disabled")).toBeTruthy();
  });
});

describe("indexer activity panel — data formatting", () => {
  it("shows failure rate with 1 decimal", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { failure_rate: 0.3333 })] }),
    });
    renderPanel();

    expect(await screen.findByText("33.3%")).toBeTruthy();
  });

  it("shows 0.0% for zero failure rate", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { failure_rate: 0.0 })] }),
    });
    renderPanel();

    expect(await screen.findByText("0.0%")).toBeTruthy();
  });

  it("puts the full failure rate in the Failure Rate cell's title", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { failure_rate: 1 })] }),
    });
    renderPanel();

    await screen.findByText("100.0%");
    const cell = screen.getByText("100.0%").closest("td");
    expect(cell?.getAttribute("title")).toBe("100.0%");
  });

  it("shows avg response as ms value", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { avg_response_ms: 412 })] }),
    });
    renderPanel();

    expect(await screen.findByText("412 ms")).toBeTruthy();
  });

  it("shows — when avg_response_ms is null", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { avg_response_ms: null, last_error_kind: null })] }),
    });
    renderPanel();

    // There are two "—" cells (avg_response and last_error)
    await waitFor(() => {
      const cells = screen.getAllByText("—");
      expect(cells.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("shows N failed when query_failures > 0", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { queries: 100, query_failures: 5 })] }),
    });
    renderPanel();

    expect(await screen.findByText("5 failed")).toBeTruthy();
  });

  it("shows N failed when grab_failures > 0", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { grabs: 50, grab_failures: 3 })] }),
    });
    renderPanel();

    expect(await screen.findByText("3 failed")).toBeTruthy();
  });

  it("shows limit usage when query_limit_per_day is set", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { queries_last_24h: 3, query_limit_per_day: 100, grabs_last_24h: 1, grab_limit_per_day: null })] }),
    });
    renderPanel();

    expect(await screen.findByText("3 / 100 queries")).toBeTruthy();
  });

  it("shows grab limit usage when grab_limit_per_day is set", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { queries_last_24h: 3, query_limit_per_day: 100, grabs_last_24h: 1, grab_limit_per_day: 50 })] }),
    });
    renderPanel();

    expect(await screen.findByText("1 / 50 grabs")).toBeTruthy();
  });

  it("shows labeled Today values when no limits are set", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { queries_last_24h: 3, query_limit_per_day: null, grabs_last_24h: 1, grab_limit_per_day: null })] }),
    });
    renderPanel();

    expect(await screen.findByText("3 queries")).toBeTruthy();
    expect(await screen.findByText("1 grabs")).toBeTruthy();
  });
});

describe("indexer activity panel — name cell meta", () => {
  it("shows privacy tag and cardigann meta line in the Name cell", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { name: "1337x", kind: "cardigann", definition_file: "1337x", privacy: "public", category_count: 42 })] }),
    });
    renderPanel();

    const tag = await screen.findByText("public");
    expect(tag.className).toContain("tag");
    expect(tag.className).toContain("tag--ok");

    const meta = screen.getByText("1337x · torrent · 42 categories");
    const td = meta.closest("td");
    expect(td).toBeTruthy();
    expect(within(td as HTMLElement).getByText("public")).toBeTruthy();
  });

  it("shows private privacy with tag--bad", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { privacy: "private" })] }),
    });
    renderPanel();

    const tag = await screen.findByText("private");
    expect(tag.className).toContain("tag");
    expect(tag.className).toContain("tag--bad");
  });

  it("shows semi-private privacy with tag--warn", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { privacy: "semi-private" })] }),
    });
    renderPanel();

    const tag = await screen.findByText("semi-private");
    expect(tag.className).toContain("tag");
    expect(tag.className).toContain("tag--warn");
  });

  it("shows Custom Torznab with singular category and no privacy tag", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { category_count: 1 })] }),
    });
    renderPanel();

    const meta = await screen.findByText("Custom Torznab · torrent · 1 category");
    const td = meta.closest("td");
    expect(td?.querySelector(".tag")).toBeNull();
  });

  it("shows definition failure sentence without a fix link", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { name: "1337x", kind: "cardigann", definition_file: "1337x", last_error_kind: "definition" })] }),
    });
    renderPanel();

    expect(await screen.findByText("The definition 1337x couldn't be loaded.")).toBeTruthy();
    expect(within(panel()).queryByRole("link", { name: "Fix it in Settings > Indexers" })).toBeNull();
    expect(within(panel()).queryAllByRole("link").length).toBe(0);
  });

  it("shows non-definition error kind without the definition sentence", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { kind: "cardigann", definition_file: "1337x", last_error_kind: "timeout" })] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    expect(screen.queryByText(/couldn't be loaded/)).toBeNull();
    expect(await screen.findByText("timeout")).toBeTruthy();
  });

  it("adds the name cell class and title attributes to Today and Last Error cells", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({
          days: 7,
          items: [
            indexerStatsItem(1, {
              queries_last_24h: 3,
              query_limit_per_day: 100,
              grabs_last_24h: 1,
              grab_limit_per_day: 50,
              last_error_kind: "timeout",
            }),
          ],
        }),
    });
    renderPanel();

    const name = await screen.findByText("Indexer 1");
    expect(name.closest("td")?.className).toContain("indexers-name-cell");

    const todayCell = screen.getByText("3 / 100 queries").closest("td");
    expect(todayCell?.getAttribute("title")).toBe("3 / 100 queries · 1 / 50 grabs");

    const lastErrorCell = screen.getByText("timeout").closest("td");
    expect(lastErrorCell?.getAttribute("title")).toBe("timeout");
  });
});

describe("indexer activity panel — test interaction", () => {
  it("Test sends POST and shows Test passed on success", async () => {
    const api = makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, error_kind: null }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");

    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers/1/test")).toBe(true);
    });

    expect(await screen.findByText("Test passed")).toBeTruthy();
  });

  it("Test success invalidates the stats query and refetches it", async () => {
    const api = makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, error_kind: null }),
    });
    const { client } = renderPanel();
    const spy = vi.spyOn(client, "invalidateQueries");

    await screen.findByText("Indexer 1");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith({ queryKey: ["indexers-stats"] });
    });
    await waitFor(() => {
      expect(
        api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/indexers/stats").length,
      ).toBeGreaterThanOrEqual(2);
    });
  });

  it("Test invalidates the indexers query as well as the stats query", async () => {
    const api = makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, error_kind: null }),
    });
    const { client } = renderPanel();
    const spy = vi.spyOn(client, "invalidateQueries");

    await screen.findByText("Indexer 1");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith({ queryKey: ["indexers"] });
    });
    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith({ queryKey: ["indexers-stats"] });
    });
    await waitFor(() => {
      expect(
        api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/indexers/stats").length,
      ).toBeGreaterThanOrEqual(2);
    });
  });

  it("Test shows failure text on error", async () => {
    const api = makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () => json({ ok: false, error_kind: "unauthorized" }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");

    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers/1/test")).toBe(true);
    });

    expect(await screen.findByText("Test failed: unauthorized")).toBeTruthy();
  });

  it("shows the detail when ok is false", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () =>
        json({ ok: false, error_kind: "bad_response", detail: "blocked by a Cloudflare challenge; set up FlareSolverr" }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");

    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    expect(
      await screen.findByText("Test failed: blocked by a Cloudflare challenge; set up FlareSolverr"),
    ).toBeTruthy();
  });

  it("Test shows API error message on 500", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () => json({ detail: "Tracker is unreachable" }, 500),
    });
    renderPanel();

    await screen.findByText("Indexer 1");

    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    expect(await screen.findByText(/Tracker is unreachable/)).toBeTruthy();
  });

  it("shows full detail on a successful test", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () =>
        json({ ok: true, login_ok: true, modes: ["search", "tv-search"], categories: [2000, 5000], result_count: 12, sample: ["A", "B", "C", "D"], error_kind: null, detail: null }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    const status = await screen.findByRole("status");
    expect(within(status).getByText("Login: ok")).toBeTruthy();
    expect(within(status).getByText("Modes: search, tv-search")).toBeTruthy();
    expect(within(status).getByText("Categories: 2")).toBeTruthy();
    expect(within(status).getByText("Results: 12")).toBeTruthy();
    const items = within(status).getAllByRole("listitem");
    expect(items.length).toBe(3);
    expect(items.map((li) => li.textContent)).toEqual(["A", "B", "C"]);
    expect(within(status).getByText("Test passed").className).toContain("tag--ok");
  });

  it("shows no Login line when login_ok is null (torznab)", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { kind: "torznab", definition_file: null })] }),
      "POST /api/v1/indexers/1/test": () =>
        json({ ok: true, login_ok: null, modes: null, categories: null, result_count: null, sample: null, error_kind: null, detail: null }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    const status = await screen.findByRole("status");
    expect(within(status).queryByText(/Login:/)).toBeNull();
  });

  it("test result row spans all 9 columns", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () =>
        json({ ok: true, error_kind: null, detail: null }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    const status = await screen.findByRole("status");
    const td = status.closest("td");
    expect(td?.getAttribute("colSpan")).toBe("9");
  });

  it("shows Testing… on the clicked row and disables other Test buttons while pending", async () => {
    const deferred: { resolve: ((val: Response) => void) | null } = { resolve: null };
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1), indexerStatsItem(2)] }),
      "POST /api/v1/indexers/1/test": () =>
        new Promise<Response>((resolve) => { deferred.resolve = resolve; }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    const row1 = screen.getByText("Indexer 1").closest("tr") as HTMLElement;
    const row2 = screen.getByText("Indexer 2").closest("tr") as HTMLElement;
    await userEvent.click(within(row1).getByRole("button", { name: "Test" }));

    expect(await within(row1).findByRole("button", { name: "Testing…" })).toBeTruthy();
    const otherTest = within(row2).getByRole("button", { name: "Test" });
    expect((otherTest as HTMLButtonElement).disabled).toBe(true);

    (deferred.resolve as (val: Response) => void)(json({ ok: true, error_kind: null, detail: null }));
    await waitFor(() => {
      expect(within(row1).queryByRole("button", { name: "Testing…" })).toBeNull();
    });
  });

  it("shows the result row directly after the tested row", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1), indexerStatsItem(2)] }),
      "POST /api/v1/indexers/2/test": () =>
        json({ ok: true, error_kind: null, detail: null }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    const row1 = screen.getByText("Indexer 1").closest("tr") as HTMLElement;
    const row2 = screen.getByText("Indexer 2").closest("tr") as HTMLElement;
    await userEvent.click(within(row2).getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(row2.nextElementSibling?.className).toContain("indexers-test-row");
    });
    const resultRow = row2.nextElementSibling as HTMLElement;
    expect(within(resultRow).getByRole("status")).toBeTruthy();

    expect(row1.nextElementSibling).toBe(row2);
    expect(row1.nextElementSibling?.className).not.toContain("indexers-test-row");
  });

  it("does not warn about duplicate keys when sample titles repeat", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
      "POST /api/v1/indexers/1/test": () =>
        json({ ok: true, error_kind: null, detail: null, login_ok: true, modes: null, categories: null, result_count: null, sample: ["Same", "Same", "Same"] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    const status = await screen.findByRole("status");
    const items = within(status).getAllByRole("listitem");
    expect(items.length).toBe(3);
    expect(items.map((li) => li.textContent)).toEqual(["Same", "Same", "Same"]);

    const messages = errorSpy.mock.calls.flat().map(String).join(" ");
    expect(messages).not.toContain("same key");
  });
});

describe("indexer activity panel — period select", () => {
  it("requests days=7 by default", async () => {
    const api = makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "GET" && c.path === "/api/v1/indexers/stats" && c.search.get("days") === "7"),
      ).toBe(true);
    });
  });

  it("requests days=30 when Last 30 days is selected", async () => {
    const api = makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1)] }),
    });
    renderPanel();

    await screen.findByText("Indexer 1");

    const select = screen.getByRole("combobox", { name: "Period" });
    await userEvent.selectOptions(select, "30");

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "GET" && c.path === "/api/v1/indexers/stats" && c.search.get("days") === "30"),
      ).toBe(true);
    });
  });
});

describe("indexer activity panel — empty state", () => {
  it("shows empty state with no indexers and no link", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [] }),
    });
    renderPanel();

    expect(await screen.findByText("No indexers yet.")).toBeTruthy();
    expect(within(panel()).queryAllByRole("link").length).toBe(0);
  });
});

describe("indexer activity panel — loading and error", () => {
  it("shows Loading... while stats query is pending, not empty state", async () => {
    let resolveStats: ((val: Response | PromiseLike<Response>) => void) | null = null;
    const api = fakeApi({
      "GET /api/v1/indexers/stats": () =>
        new Promise((resolve) => { resolveStats = resolve; }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <IndexerActivityPanel />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Loading...")).toBeTruthy();
    expect(screen.queryByText("No indexers yet.")).toBeNull();
  });

  it("shows exactly one error alert with Retry on API failure", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () => json({ detail: "Forbidden" }, 403),
    });
    renderPanel();

    await waitFor(() => {
      const alerts = screen.getAllByRole("alert");
      expect(alerts.length).toBe(1);
    });
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });
});

const failureItem = (
  id: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> => ({
  id,
  kind: "rss",
  error_kind: "unreachable",
  error_message: "Indexer is unreachable",
  elapsed_ms: 412,
  created_at: "2025-01-14T10:00:00Z",
  ...extra,
});

function makeFailuresApi(
  items: Record<string, unknown>[],
  opts: { stats?: Record<string, unknown>; limit?: number } = {},
) {
  return makeApi({
    "GET /api/v1/indexers/stats": () =>
      json({
        days: 7,
        items: [indexerStatsItem(1, { query_failures: 2, grab_failures: 3, ...opts.stats })],
      }),
    "GET /api/v1/indexers/1/failures": (req) =>
      json({
        indexer_id: 1,
        days: Number(req.search.get("days")),
        limit: opts.limit ?? Number(req.search.get("limit")),
        items,
      }),
  });
}

async function indexerRow(id = 1): Promise<HTMLElement> {
  return (await screen.findByText(`Indexer ${id}`)).closest("tr") as HTMLElement;
}

async function openFailuresRow(row: HTMLElement, buttonName = "2 failed"): Promise<HTMLElement> {
  await userEvent.click(within(row).getByRole("button", { name: buttonName }));
  await waitFor(() => {
    expect(row.nextElementSibling?.className).toContain("indexers-failures-row");
  });
  return row.nextElementSibling as HTMLElement;
}

describe("indexer activity panel — failure history", () => {
  it("renders a button for each failed count above zero and plain text for zero", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({
          days: 7,
          items: [
            indexerStatsItem(1, { query_failures: 2, grab_failures: 3 }),
            indexerStatsItem(2),
          ],
        }),
    });
    renderPanel();

    const row1 = await indexerRow(1);
    const row2 = await indexerRow(2);

    expect(within(row1).getByRole("button", { name: "2 failed" })).toBeTruthy();
    expect(within(row1).getByRole("button", { name: "3 failed" })).toBeTruthy();
    expect(within(row2).queryByRole("button", { name: /failed/ })).toBeNull();
    expect(within(row2).getByText("100")).toBeTruthy();
  });

  it("opens the failures row from a failed count, requests the API and closes on re-click", async () => {
    const api = makeFailuresApi([failureItem(7)]);
    renderPanel();

    const row = await indexerRow();
    const button = within(row).getByRole("button", { name: "2 failed" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(button.getAttribute("aria-controls")).toBeNull();

    await userEvent.click(button);

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/indexers/1/failures" &&
            c.search.get("days") === "7" &&
            c.search.get("limit") === "50",
        ),
      ).toBe(true);
    });

    await waitFor(() => {
      expect(row.nextElementSibling?.className).toContain("indexers-failures-row");
    });
    const failuresRow = row.nextElementSibling as HTMLElement;
    expect(failuresRow.id).toBe("indexers-failures-1");
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(button.getAttribute("aria-controls")).toBe("indexers-failures-1");

    expect(within(failuresRow).getByText("Time")).toBeTruthy();
    expect(within(failuresRow).getByText("Type")).toBeTruthy();
    expect(within(failuresRow).getByText("Error")).toBeTruthy();
    expect(within(failuresRow).getByText("Response")).toBeTruthy();
    expect(within(failuresRow).getByText("RSS")).toBeTruthy();
    expect(within(failuresRow).getByText("unreachable")).toBeTruthy();
    expect(within(failuresRow).getByText("Indexer is unreachable")).toBeTruthy();
    expect(within(failuresRow).getByText("412 ms")).toBeTruthy();
    expect(
      within(failuresRow).getByText(new Date("2025-01-14T10:00:00Z").toLocaleString()),
    ).toBeTruthy();

    await userEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(button.getAttribute("aria-controls")).toBeNull();
    await waitFor(() => {
      expect(document.getElementById("indexers-failures-1")).toBeNull();
    });
  });

  it("toggles the same row from either failed count", async () => {
    makeFailuresApi([failureItem(7)]);
    renderPanel();

    const row = await indexerRow();
    const queriesButton = within(row).getByRole("button", { name: "2 failed" });
    const grabsButton = within(row).getByRole("button", { name: "3 failed" });

    await userEvent.click(grabsButton);
    await waitFor(() => {
      expect(row.nextElementSibling?.className).toContain("indexers-failures-row");
    });
    expect(queriesButton.getAttribute("aria-expanded")).toBe("true");

    await userEvent.click(queriesButton);
    await waitFor(() => {
      expect(document.getElementById("indexers-failures-1")).toBeNull();
    });
  });

  it("opens the failures row with the Enter key", async () => {
    makeFailuresApi([failureItem(7)]);
    renderPanel();

    const row = await indexerRow();
    const button = within(row).getByRole("button", { name: "2 failed" });
    button.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      expect(row.nextElementSibling?.className).toContain("indexers-failures-row");
    });
  });

  it("shows the empty state when there are no failures in the period", async () => {
    makeFailuresApi([]);
    renderPanel();

    const row = await indexerRow();
    await openFailuresRow(row);

    expect(await screen.findByText("No failures in the selected period.")).toBeTruthy();
  });

  it("renders a null error_message as the error kind plus a dash", async () => {
    makeFailuresApi([failureItem(7, { error_message: null })]);
    renderPanel();

    const row = await indexerRow();
    const failuresRow = await openFailuresRow(row);

    await waitFor(() => {
      expect(within(failuresRow).getByText("unreachable")).toBeTruthy();
    });
    expect(within(failuresRow).getByText("—")).toBeTruthy();
  });

  it("renders long unbroken error text in full in a wrapping cell", async () => {
    const longText = `https://tracker.example/api?apikey=${"a".repeat(320)}`;
    makeFailuresApi([failureItem(7, { error_message: longText })]);
    renderPanel();

    const row = await indexerRow();
    const failuresRow = await openFailuresRow(row);

    const text = within(failuresRow).getByText(longText);
    expect(text.textContent).toBe(longText);
    const cell = text.closest("td") as HTMLElement;
    expect(cell.className).toContain("indexers-failures-error-cell");
  });

  it("refetches with the new period while the failures row is open", async () => {
    const api = makeFailuresApi([failureItem(7)]);
    renderPanel();

    const row = await indexerRow();
    await openFailuresRow(row);
    await waitFor(() => {
      expect(
        api.calls.some(
          (c) => c.path === "/api/v1/indexers/1/failures" && c.search.get("days") === "7",
        ),
      ).toBe(true);
    });

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Period" }), "30");

    await waitFor(() => {
      expect(
        api.calls.some(
          (c) => c.path === "/api/v1/indexers/1/failures" && c.search.get("days") === "30",
        ),
      ).toBe(true);
    });
    expect(document.getElementById("indexers-failures-1")).toBeTruthy();
  });

  it("shows Loading failures… while the failures request is pending", async () => {
    const deferred: { resolve: ((val: Response) => void) | null } = { resolve: null };
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { query_failures: 2 })] }),
      "GET /api/v1/indexers/1/failures": () =>
        new Promise<Response>((resolve) => {
          deferred.resolve = resolve;
        }),
    });
    renderPanel();

    const row = await indexerRow();
    await userEvent.click(within(row).getByRole("button", { name: "2 failed" }));

    expect(await screen.findByText("Loading failures…")).toBeTruthy();

    (deferred.resolve as (val: Response) => void)(
      json({ indexer_id: 1, days: 7, limit: 50, items: [failureItem(7)] }),
    );
    expect(await screen.findByText("RSS")).toBeTruthy();
  });

  it("shows one alert with Retry on failure and retries the request", async () => {
    let attempts = 0;
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { query_failures: 2 })] }),
      "GET /api/v1/indexers/1/failures": () => {
        attempts += 1;
        return attempts === 1
          ? json({ detail: "Failures unavailable" }, 500)
          : json({ indexer_id: 1, days: 7, limit: 50, items: [failureItem(7)] });
      },
    });
    renderPanel();

    const row = await indexerRow();
    await userEvent.click(within(row).getByRole("button", { name: "2 failed" }));

    await waitFor(() => {
      expect(screen.getAllByRole("alert").length).toBe(1);
    });
    expect(screen.getByText(/Failures unavailable/)).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("RSS")).toBeTruthy();
    expect(attempts).toBe(2);
  });

  it("captions the list when it fills the limit", async () => {
    const items = Array.from({ length: 50 }, (_, i) => failureItem(i + 1));
    makeFailuresApi(items);
    renderPanel();

    const row = await indexerRow();
    const failuresRow = await openFailuresRow(row);

    expect(
      await within(failuresRow).findByText("Showing the 50 most recent failures."),
    ).toBeTruthy();
    expect(within(failuresRow).getAllByText("RSS").length).toBe(50);
  });

  it("invalidates the failures query after a Test", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { query_failures: 2 })] }),
      "GET /api/v1/indexers/1/failures": () =>
        json({ indexer_id: 1, days: 7, limit: 50, items: [failureItem(7)] }),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, error_kind: null }),
    });
    const { client } = renderPanel();
    const spy = vi.spyOn(client, "invalidateQueries");

    const row = await indexerRow();
    await openFailuresRow(row);
    await userEvent.click(within(row).getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith({ queryKey: ["indexer-failures"] });
    });
  });

  it("keeps the test result row directly after the indexer row when failures are open", async () => {
    makeApi({
      "GET /api/v1/indexers/stats": () =>
        json({ days: 7, items: [indexerStatsItem(1, { query_failures: 2 })] }),
      "GET /api/v1/indexers/1/failures": () =>
        json({ indexer_id: 1, days: 7, limit: 50, items: [failureItem(7)] }),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, error_kind: null }),
    });
    renderPanel();

    const row = await indexerRow();
    await openFailuresRow(row);
    await userEvent.click(within(row).getByRole("button", { name: "Test" }));

    await waitFor(() => {
      expect(row.nextElementSibling?.className).toContain("indexers-test-row");
    });
    expect(row.nextElementSibling?.nextElementSibling?.className).toContain(
      "indexers-failures-row",
    );
  });
});
