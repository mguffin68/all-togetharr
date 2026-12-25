import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import FilesPanel from "./titles/FilesPanel";
import HistoryPanel from "./titles/HistoryPanel";
import { historyTypeLabel } from "./titles/historyEvent";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

const GRABBED_AT = "2026-11-20T12:30:00Z";

function download(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    release_name: `Arrival.2016.1080p.BluRay.x264-GROUP.${id}`,
    indexer_name: "NZBs",
    quality: "Bluray-1080p",
    size_bytes: 8 * 1024 ** 3,
    state: "queued",
    progress: 0,
    error_kind: null,
    manual_override: false,
    grabbed_at: GRABBED_AT,
    imported_at: null,
    ...extra,
  };
}

function file(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    path: `/movies/Arrival 2016/Arrival.2016.1080p.BluRay.x264-GROUP.${id}.mkv`,
    size: 8 * 1024 ** 3,
    quality: "Bluray-1080p",
    video_codec: null,
    resolution: null,
    hdr: null,
    audio: null,
    subtitle_languages: null,
    ...extra,
  };
}

function event(id: number, type: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    type,
    payload: {},
    created_at: "2026-11-20T12:00:00Z",
    ...extra,
  };
}

interface ApiOptions {
  downloads?: Handler;
  files?: Handler;
  history?: Handler;
  deleteDownload?: Handler;
}

function makeApi(opts: ApiOptions = {}) {
  return fakeApi({
    "GET /api/v1/titles/8/downloads": opts.downloads ?? (() => json({ items: [] })),
    "GET /api/v1/titles/8/files": opts.files ?? (() => json({ items: [] })),
    "GET /api/v1/titles/8/history": opts.history ?? (() => json({ items: [], total: 0, page: 1, page_size: 50 })),
    "DELETE /api/v1/downloads/1": opts.deleteDownload ?? (() => noContent()),
  });
}

function renderPanel(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>,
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
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("files panel", () => {
  it("lists files with quality and size", async () => {
    makeApi({
      files: () => json({ items: [file(1, { size: 1.5 * 1024 ** 3, quality: "WEB-DL-1080p" })] }),
    });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByRole("heading", { level: 2, name: "File" })).toBeTruthy();
    expect(
      await screen.findByText("/movies/Arrival 2016/Arrival.2016.1080p.BluRay.x264-GROUP.1.mkv"),
    ).toBeTruthy();
    expect(screen.getByText("WEB-DL-1080p")).toBeTruthy();
    expect(screen.getByText("1.5 GB")).toBeTruthy();
  });

  it("shows 734 MB for a 734 MB file", async () => {
    makeApi({
      files: () => json({ items: [file(1, { size: 734 * 1024 * 1024 })] }),
    });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByText("734 MB")).toBeTruthy();
  });

  it("shows Unknown quality when the file has none", async () => {
    makeApi({ files: () => json({ items: [file(1, { quality: null })] }) });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByText("Unknown quality")).toBeTruthy();
  });

  it("shows the empty state when no files exist", async () => {
    makeApi();

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByRole("heading", { level: 2, name: "File" })).toBeTruthy();
    expect(await screen.findByText("No file yet.")).toBeTruthy();
  });

  it("shows an error with a retry button on failure", async () => {
    makeApi({ files: () => json({ detail: "Boom in files." }, 500) });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByText("Boom in files.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("shows media info when file has probe data", async () => {
    makeApi({
      files: () =>
        json({
          items: [
            file(1, {
              video_codec: "hevc",
              resolution: "2160p",
              hdr: "HDR10",
              audio: [
                { codec: "eac3", channels: 6, language: "eng" },
                { codec: "aac", channels: 2, language: "jpn" },
              ],
              subtitle_languages: ["eng", "fre"],
            }),
          ],
        }),
    });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByRole("heading", { level: 2, name: "File" })).toBeTruthy();
    expect(await screen.findByText("HEVC · 2160p · HDR10")).toBeTruthy();
    expect(await screen.findByText(/English EAC3 5\.1/)).toBeTruthy();
    expect(await screen.findByText(/Japanese AAC 2\.0/)).toBeTruthy();
    expect(await screen.findByText("English, French")).toBeTruthy();
  });

  it("shows no media info row when all five fields are null", async () => {
    makeApi({
      files: () =>
        json({
          items: [
            file(1, {
              video_codec: null,
              resolution: null,
              hdr: null,
              audio: null,
              subtitle_languages: null,
            }),
          ],
        }),
    });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByRole("heading", { level: 2, name: "File" })).toBeTruthy();
    expect(screen.queryByText("Video")).toBeNull();
    expect(screen.queryByText("Audio")).toBeNull();
    expect(screen.queryByText("Subtitles")).toBeNull();
  });

  it("shows audio codec and channels when language is null", async () => {
    makeApi({
      files: () =>
        json({
          items: [
            file(1, {
              video_codec: null,
              resolution: null,
              hdr: null,
              audio: [{ codec: "aac", channels: 2, language: null }],
              subtitle_languages: null,
            }),
          ],
        }),
    });

    renderPanel(<FilesPanel titleId="8" />);

    expect(await screen.findByText("AAC 2.0")).toBeTruthy();
    expect(screen.queryByText("Video")).toBeNull();
  });

  it("shows a Remove button for a file with a linked download", async () => {
    makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1, { download_id: 1 })] }),
    });

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    expect(
      await screen.findByRole("button", { name: /Remove file/ }),
    ).toBeTruthy();
  });

  it("opens the Remove dialog with the release name, id and state", async () => {
    makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1, { download_id: 1 })] }),
    });

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    await userEvent.click(await screen.findByRole("button", { name: /Remove file/ }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Arrival.2016.1080p.BluRay.x264-GROUP.1");
  });

  it("does not show Remove when the file has no download_id", async () => {
    makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1)] }),
    });

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    await screen.findByText("/movies/Arrival 2016/Arrival.2016.1080p.BluRay.x264-GROUP.1.mkv");
    expect(screen.queryByRole("button", { name: /Remove file/ })).toBeNull();
  });

  it("does not show Remove for managers", async () => {
    // Managers cannot delete downloads (the endpoint is admin-only), so
    // the panel must not even look them up.
    const api = makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1, { download_id: 1 })] }),
    });

    renderPanel(<FilesPanel titleId="8" role="manager" />);

    await screen.findByText("/movies/Arrival 2016/Arrival.2016.1080p.BluRay.x264-GROUP.1.mkv");
    expect(screen.queryByRole("button", { name: /Remove file/ })).toBeNull();
    expect(
      api.calls.some((call) => call.path === "/api/v1/titles/8/downloads"),
    ).toBe(false);
  });

  it("does not show Remove for viewers", async () => {
    makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1, { download_id: 1 })] }),
    });

    renderPanel(<FilesPanel titleId="8" role="viewer" />);

    await screen.findByText("/movies/Arrival 2016/Arrival.2016.1080p.BluRay.x264-GROUP.1.mkv");
    expect(screen.queryByRole("button", { name: /Remove file/ })).toBeNull();
  });

  it("refetches the files after a successful removal", async () => {
    const api = makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1, { download_id: 1 })] }),
    });

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    await userEvent.click(await screen.findByRole("button", { name: /Remove file/ }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    const fileCalls = api.calls.filter((c) => c.path === "/api/v1/titles/8/files");
    expect(fileCalls.length).toBeGreaterThan(1);
  });

  it("declares a width on every File table header and the widths sum to 100%", async () => {
    // .panel table is table-layout: fixed, so a header without a declared
    // width (and with no percentage left to take) resolves to 0px and its
    // cell's content draws outside the panel. jsdom cannot measure the
    // layout, so assert the markup that caused the overflow.
    makeApi({
      downloads: () => json({ items: [download(1, { state: "completed", progress: 1 })] }),
      files: () => json({ items: [file(1, { download_id: 1, video_codec: "hevc", resolution: "2160p" })] }),
    });

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    const pathHeader = await screen.findByRole("columnheader", { name: "Path" });
    const table = pathHeader.closest("table")!;
    // The mobile 560px min-width hangs off this modifier on the wrapper, not a
    // :has() match, so a browser without :has() degrades to no min-width
    // instead of a spill.
    expect(table.closest("div")!.className).toBe("table-scroll table-scroll--actions");
    const headers = Array.from(table.querySelectorAll<HTMLTableCellElement>("thead th"));
    // Path, Quality, Size and the admin-only Actions column.
    expect(headers).toHaveLength(4);

    const widths = headers.map((th) => th.style.width);
    expect(widths).toEqual(["50%", "15%", "13%", "22%"]);
    const total = widths.reduce((sum, width) => sum + parseFloat(width), 0);
    expect(total).toBe(100);

    // The media-info row still spans every column of the table.
    await screen.findByText("HEVC · 2160p");
    expect(table.querySelector("td.media-info-row")!.getAttribute("colspan")).toBe("4");
  });

  it("keeps the actions column out of the File table for non-admins, with widths still summing to 100%", async () => {
    makeApi({
      files: () => json({ items: [file(1)] }),
    });

    renderPanel(<FilesPanel titleId="8" role="viewer" />);

    const pathHeader = await screen.findByRole("columnheader", { name: "Path" });
    const table = pathHeader.closest("table")!;
    // No actions modifier either: the non-admin table fits at phone width.
    expect(table.closest("div")!.className).toBe("table-scroll");
    const headers = Array.from(table.querySelectorAll<HTMLTableCellElement>("thead th"));
    // No leftover blank actions column.
    expect(headers).toHaveLength(3);

    const widths = headers.map((th) => th.style.width);
    expect(widths).toEqual(["72%", "15%", "13%"]);
    const total = widths.reduce((sum, width) => sum + parseFloat(width), 0);
    expect(total).toBe(100);
  });
});

describe("history panel", () => {
  it("lists events newest first with readable words", async () => {
    makeApi({
      history: () =>
        json({
          items: [
            event(2, "grabbed", { created_at: "2026-11-20T12:30:00Z" }),
            event(1, "added", { created_at: "2026-11-20T12:00:00Z" }),
          ],
          total: 2,
          page: 1,
          page_size: 50,
        }),
    });

    renderPanel(<HistoryPanel titleId="8" />);

    expect(await screen.findByRole("heading", { level: 2, name: "History" })).toBeTruthy();
    const items = await screen.findAllByRole("listitem");
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain("Grabbed");
    expect(items[1].textContent).toContain("Added");
  });

  it("shows a detail line under the event type", async () => {
    makeApi({
      history: () =>
        json({
          items: [
            event(4, "imported", { payload: { path: "/tv/Severance/S01E01.mkv" } }),
            event(3, "grabbed", {
              payload: { episode_label: "S01E01", release_name: "Severance.S01E01.1080p" },
            }),
            event(2, "download_failed", {
              payload: { episode_label: "S01E02", reason: "client error" },
            }),
            event(1, "import_failed", { payload: { reason: "no video file" } }),
          ],
          total: 4,
          page: 1,
          page_size: 50,
        }),
    });

    renderPanel(<HistoryPanel titleId="8" />);

    expect(await screen.findByText("/tv/Severance/S01E01.mkv")).toBeTruthy();
    expect(screen.getByText("S01E01 · Severance.S01E01.1080p")).toBeTruthy();
    expect(screen.getByText("S01E02 · client error")).toBeTruthy();
    expect(screen.getByText("no video file")).toBeTruthy();
  });

  it("hides the detail line when the payload has nothing to show", async () => {
    makeApi({
      history: () =>
        json({
          items: [event(1, "requested", { payload: { episode_ids: [101] } })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderPanel(<HistoryPanel titleId="8" />);

    const item = await screen.findByRole("listitem");
    expect(item.textContent).toBe(
      `${historyTypeLabel("requested")}${new Date("2026-11-20T12:00:00Z").toLocaleString()}`,
    );
  });

  it("shows the failure wording for failed events", async () => {
    makeApi({
      history: () =>
        json({
          items: [event(3, "download_failed", { created_at: "2026-11-20T12:45:00Z" })],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    renderPanel(<HistoryPanel titleId="8" />);

    expect(await screen.findByText("Download failed")).toBeTruthy();
  });

  it("shows the empty state when no events exist", async () => {
    makeApi();

    renderPanel(<HistoryPanel titleId="8" />);

    expect(await screen.findByRole("heading", { level: 2, name: "History" })).toBeTruthy();
    expect(await screen.findByText("No history yet.")).toBeTruthy();
  });

  it("shows an error with a retry button on failure", async () => {
    makeApi({ history: () => json({ detail: "Boom in history." }, 500) });

    renderPanel(<HistoryPanel titleId="8" />);

    expect(await screen.findByText("Boom in history.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
  });
});
