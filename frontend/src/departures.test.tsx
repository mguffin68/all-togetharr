import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import DeparturesPanel from "./home/DeparturesPanel";
import { fakeApi, json, type Handler } from "./test/fakeApi";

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

function makeApi(opts: { downloads?: Handler; downloadClient?: Handler } = {}) {
  return fakeApi({
    "GET /api/v1/downloads": opts.downloads ?? (() => json({ items: [] })),
    ...(opts.downloadClient
      ? { "GET /api/v1/download-client": opts.downloadClient }
      : {}),
  });
}

function renderPanel(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  );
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

describe("DeparturesPanel", () => {
  it("renders rows from the queue response with title link, flap, progress, indexer and ETA", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { eta_seconds: 3900 })] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    const link = await screen.findByRole("link", { name: "Dune" });
    expect(link.getAttribute("href")).toBe("/titles/8");
    expect(await screen.findByText("Downloading")).toBeTruthy();
    expect(screen.getByText("42%")).toBeTruthy();
    expect(screen.getByText("NZBs")).toBeTruthy();
    expect(screen.getByText("1h 05m")).toBeTruthy();
  });

  it("shows · Paused for a paused item", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "paused" })] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("42% · Paused")).toBeTruthy();
  });

  it("shows Download failed for an error item", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "error", progress: 1 })] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("Download failed")).toBeTruthy();
  });

  it("shows the error_kind in red instead of the percentage for an error item", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "error", progress: 1, error_kind: "disk full" })] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("disk full")).toBeTruthy();
    expect(screen.queryByText("100%")).toBeNull();
  });

  it("shows Error when an error item has no error_kind", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1, { state: "error", progress: 1, error_kind: null })] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("Error")).toBeTruthy();
    expect(screen.queryByText("100%")).toBeNull();
  });

  it("shows the newest grab first", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, { title_name: "Old Film", grabbed_at: "2026-11-20T10:00:00Z" }),
            queueItem(2, { title_name: "New Film", grabbed_at: "2026-11-20T12:00:00Z" }),
          ],
        }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    const links = await screen.findAllByRole("link", { name: /Film/ });
    const names = links.map((l) => l.textContent);
    expect(names.indexOf("New Film")).toBeLessThan(names.indexOf("Old Film"));
  });

  it("shows 8 rows and a View all link when there are 10 items", async () => {
    const items = Array.from({ length: 10 }, (_, i) =>
      queueItem(i + 1, {
        title_name: `Film ${String.fromCharCode(65 + i)}`,
        grabbed_at: `2026-11-20T12:${String(i).padStart(2, "0")}:00Z`,
      }),
    );
    makeApi({ downloads: () => json({ items }) });

    renderPanel(<DeparturesPanel role="viewer" />);

    await screen.findByText("Film J");
    expect(screen.queryByText("Film A")).toBeNull();
    expect(screen.queryByText("Film B")).toBeNull();
    expect(screen.getByText("Film C")).toBeTruthy();
    const link = screen.getByRole("link", { name: "View all 10 in the Queue" });
    expect(link.getAttribute("href")).toBe("/queue");
  });

  it("counts active downloads in the caption", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1), queueItem(2), queueItem(3)] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("3 on the way")).toBeTruthy();
  });

  it("shows 1 on the way for a single item", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("1 on the way")).toBeTruthy();
  });

  it("shows Nothing moving when there are no items", async () => {
    makeApi();

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("Nothing moving")).toBeTruthy();
  });

  it("shows the empty state copy", async () => {
    makeApi();

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText(/Nothing on its way\./)).toBeTruthy();
  });

  it("shows the first body line under the head", async () => {
    makeApi();

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("Downloads on their way to your library.")).toBeTruthy();
  });

  it("shows the add-download-client copy with a Settings link for an admin with no client", async () => {
    makeApi({
      downloadClient: () => json({ detail: "Not found" }, 404),
    });

    renderPanel(<DeparturesPanel role="admin" />);

    expect(
      await screen.findByText(/Add a download client to start downloading/),
    ).toBeTruthy();
    const link = screen.getByRole("link", { name: "Settings" });
    expect(link.getAttribute("href")).toBe("/settings/download-client");
  });

  it("does not show the add-download-client copy for a non-admin", async () => {
    makeApi({
      downloadClient: () => json({ detail: "Not found" }, 404),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText(/Nothing on its way\./)).toBeTruthy();
    expect(screen.queryByText(/Add a download client/)).toBeNull();
  });

  it("shows the plain empty state for an admin with a configured client", async () => {
    makeApi({
      downloadClient: () =>
        json({
          id: 1,
          kind: "qBittorrent",
          base_url: "http://x",
          username: "a",
          has_password: false,
          category: "a",
          enabled: true,
        }),
    });

    renderPanel(<DeparturesPanel role="admin" />);

    expect(await screen.findByText(/Nothing on its way\./)).toBeTruthy();
    expect(screen.queryByText(/Add a download client/)).toBeNull();
  });

  it("shows a skeleton row while loading", async () => {
    makeApi({
      downloads: () => new Promise(() => {}) as unknown as Response,
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    await waitFor(() => {
      expect(document.querySelectorAll(".skeleton").length).toBe(1);
    });
  });

  it("shows an error with a Retry button that refetches", async () => {
    let count = 0;
    makeApi({
      downloads: () => {
        count++;
        if (count === 1) return json({ detail: "boom" }, 500);
        return json({ items: [queueItem(1)] });
      },
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    expect(await screen.findByText("Couldn't load the queue.")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(screen.queryByText("Couldn't load the queue.")).toBeNull();
    });
    expect(await screen.findByText("Downloading")).toBeTruthy();
  });

  it("shows episode_label in the Departures title cell for a series", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, {
              title_name: "Breaking Bad",
              title_year: null,
              episode_label: "Season 1",
            }),
          ],
        }),
    });

    renderPanel(<DeparturesPanel role="viewer" />);

    await screen.findByRole("link", { name: "Breaking Bad" });
    const titleCell = document.querySelector(".title-cell") as HTMLElement;
    expect(titleCell).toBeTruthy();
    expect(within(titleCell).getByText("Breaking Bad")).toBeTruthy();
    expect(within(titleCell).getByText("Season 1")).toBeTruthy();
  });
});
