import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import { useTitleDownloads } from "./titles/downloads";
import { fakeApi, json } from "./test/fakeApi";

const GRABBED_AT = "2026-11-20T12:30:00Z";

function download(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    release_name: `Arrival.2016.1080p.BluRay.x264-GROUP.${id}`,
    indexer_name: "NZBs",
    quality: "Bluray-1080p",
    size_bytes: 8 * 1024 ** 3,
    state: "completed",
    progress: 1,
    error_kind: null,
    manual_override: false,
    grabbed_at: GRABBED_AT,
    imported_at: GRABBED_AT,
    ...extra,
  };
}

/** Renders the hook's result so tests assert on what callers observe. */
function HookProbe({ titleId, enabled = true }: { titleId: string; enabled?: boolean }) {
  const query = useTitleDownloads(titleId, enabled);
  const count = query.data?.items.length;
  return <div>{count == null ? "loading" : `${count} download${count === 1 ? "" : "s"}`}</div>;
}

function renderHookProbe(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function downloadCount(calls: { method: string; path: string }[]) {
  return calls.filter(
    (call) => call.method === "GET" && call.path === "/api/v1/titles/8/downloads",
  ).length;
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("useTitleDownloads", () => {
  it("polls every 5 seconds while any download is active", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi({
      "GET /api/v1/titles/8/downloads": () =>
        json({
          items: [
            download(2, { state: "completed", progress: 1 }),
            download(1, { state: "stalled", progress: 0.2 }),
          ],
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderHookProbe(<HookProbe titleId="8" />);

    expect(await screen.findByText("2 downloads")).toBeTruthy();
    expect(downloadCount(api.calls)).toBe(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });

    await vi.waitFor(() => expect(downloadCount(api.calls)).toBeGreaterThan(1));
  });

  it("does not poll once every download has settled", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi({
      "GET /api/v1/titles/8/downloads": () =>
        json({ items: [download(1, { state: "completed", progress: 1 })] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderHookProbe(<HookProbe titleId="8" />);

    expect(await screen.findByText("1 download")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12000);
    });
    expect(downloadCount(api.calls)).toBe(1);
  });

  it("does not fetch while disabled", async () => {
    const api = fakeApi({
      "GET /api/v1/titles/8/downloads": () => json({ items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderHookProbe(<HookProbe titleId="8" enabled={false} />);

    // Give any wrongly-enabled query time to fire.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(screen.getByText("loading")).toBeTruthy();
    expect(downloadCount(api.calls)).toBe(0);
  });
});
