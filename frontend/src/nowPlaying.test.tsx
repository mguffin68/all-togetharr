import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  SessionsTable,
  formatClock,
  playMethodLabel,
  progressPercent,
  type Session,
} from "./sessions/NowPlaying";
import { fakeApi, json } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function makeSession(over: Partial<Session> = {}): Session {
  return {
    id: over.id ?? "s1",
    user: over.user ?? "mike",
    client: over.client ?? "Jellyfin Web",
    device: over.device ?? "Firefox",
    kind: over.kind ?? "movie",
    title: over.title ?? "Big Buck Bunny",
    position_seconds: over.position_seconds ?? 0,
    runtime_seconds: over.runtime_seconds ?? null,
    paused: over.paused ?? false,
    play_method: over.play_method ?? "direct_play",
    transcode_reasons: over.transcode_reasons ?? [],
    video_codec: over.video_codec ?? null,
    audio_codec: over.audio_codec ?? null,
  };
}

function stubSessions(body: unknown, status = 200) {
  // fakeApi stubs global fetch itself.
  return fakeApi({ "GET /api/v1/sessions": () => json(body, status) });
}

function renderWith(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

function rowOf(el: Element): HTMLElement {
  const row = el.closest("tr");
  if (!row) throw new Error("element is not inside a table row");
  return row as HTMLElement;
}

// ── Helpers ────────────────────────────────────────────────────────

describe("formatClock", () => {
  it("formats m:ss under an hour with zero padding", () => {
    expect(formatClock(245)).toBe("4:05");
    expect(formatClock(0)).toBe("0:00");
  });

  it("formats h:mm:ss from an hour", () => {
    expect(formatClock(3723)).toBe("1:02:03");
  });
});

describe("progressPercent", () => {
  it("is null when runtime is unknown", () => {
    expect(progressPercent(makeSession({ runtime_seconds: null }))).toBeNull();
  });

  it("rounds the percentage", () => {
    expect(
      progressPercent(makeSession({ position_seconds: 990, runtime_seconds: 3300 })),
    ).toBe(30);
  });

  it("caps at 100 when position exceeds runtime", () => {
    expect(
      progressPercent(makeSession({ position_seconds: 4000, runtime_seconds: 3300 })),
    ).toBe(100);
  });
});

describe("playMethodLabel", () => {
  it("maps the three play methods", () => {
    expect(playMethodLabel(makeSession({ play_method: "direct_play" }))).toBe("Direct play");
    expect(playMethodLabel(makeSession({ play_method: "direct_stream" }))).toBe("Direct stream");
    expect(playMethodLabel(makeSession({ play_method: "transcode" }))).toBe("Transcode");
  });
});

// ── SessionsTable ──────────────────────────────────────────────────

describe("SessionsTable", () => {
  it("shows a transcoding episode row with mapped reasons and codecs", async () => {
    stubSessions({
      configured: true,
      items: [
        makeSession({
          id: "e1",
          user: "mike",
          title: "Severance S01E02",
          kind: "episode",
          device: "Firefox",
          client: "Jellyfin Web",
          position_seconds: 990,
          runtime_seconds: 3300,
          play_method: "transcode",
          transcode_reasons: ["VideoCodecNotSupported", "AudioCodecNotSupported"],
          video_codec: "h264",
          audio_codec: "aac",
        }),
      ],
    });
    renderWith(<SessionsTable />);
    const row = rowOf(await screen.findByText("Severance S01E02"));
    expect(within(row).getByText("mike")).toBeTruthy();
    expect(within(row).getByText("Firefox · Jellyfin Web")).toBeTruthy();
    expect(within(row).getByText("16:30 / 55:00")).toBeTruthy();
    const bar = within(row).getByRole("progressbar");
    expect(bar.getAttribute("aria-valuenow")).toBe("30");
    expect(within(row).getByText("Transcode")).toBeTruthy();
    expect(
      within(row).getByText("Video codec not supported, Audio codec not supported"),
    ).toBeTruthy();
    expect(within(row).getByText("→ h264 / aac")).toBeTruthy();
  });

  it("shows no codecs line when a transcode has neither codec", async () => {
    stubSessions({
      configured: true,
      items: [
        makeSession({
          id: "n1",
          title: "Silent Streams",
          play_method: "transcode",
          transcode_reasons: ["ContainerNotSupported"],
          video_codec: null,
          audio_codec: null,
        }),
      ],
    });
    renderWith(<SessionsTable />);
    const row = rowOf(await screen.findByText("Silent Streams"));
    expect(within(row).getByText("Transcode")).toBeTruthy();
    expect(
      within(row).getByText("Container not supported"),
    ).toBeTruthy();
    expect(within(row).queryByText(/→/)).toBeNull();
    expect(within(row).queryByText(/null/)).toBeNull();
  });

  it("polls the sessions endpoint every 10 seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = stubSessions({
        configured: true,
        items: [makeSession({ id: "p1", title: "Poll Tick" })],
      });
      const sessionCalls = () =>
        api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/sessions");
      renderWith(<SessionsTable />);
      await screen.findByText("Poll Tick");
      expect(sessionCalls()).toHaveLength(1);

      await vi.advanceTimersByTimeAsync(10_000);
      await waitFor(() => expect(sessionCalls()).toHaveLength(2));
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows a paused direct-play movie row without Transcode", async () => {
    stubSessions({
      configured: true,
      items: [
        makeSession({
          id: "m1",
          title: "Arrival",
          play_method: "direct_play",
          paused: true,
          runtime_seconds: null,
        }),
      ],
    });
    renderWith(<SessionsTable />);
    const row = rowOf(await screen.findByText("Arrival"));
    expect(within(row).getByText("Direct play")).toBeTruthy();
    expect(within(row).getByText(/Paused/)).toBeTruthy();
    expect(within(row).queryByText("Transcode")).toBeNull();
    expect(within(row).queryByRole("progressbar")).toBeNull();
  });

  it("shows no stray separator when the client is empty", async () => {
    stubSessions({
      configured: true,
      items: [makeSession({ device: "Firefox", client: "" })],
    });
    renderWith(<SessionsTable />);
    const row = rowOf(await screen.findByText("Big Buck Bunny"));
    expect(within(row).getByText("Firefox")).toBeTruthy();
    expect(within(row).queryByText(/·/)).toBeNull();
  });

  it("says Jellyfin isn't connected when configured is false", async () => {
    stubSessions({ configured: false, items: [] });
    renderWith(<SessionsTable />);
    expect(await screen.findByText("Jellyfin isn't connected.")).toBeTruthy();
    expect(screen.queryByText("Nobody is watching right now.")).toBeNull();
  });

  it("says nobody is watching when there are no items", async () => {
    stubSessions({ configured: true, items: [] });
    renderWith(<SessionsTable />);
    expect(await screen.findByText("Nobody is watching right now.")).toBeTruthy();
  });

  it("shows the 502 detail in an alert", async () => {
    stubSessions({ detail: "Jellyfin: unreachable" }, 502);
    renderWith(<SessionsTable />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Jellyfin: unreachable");
  });
});

// ── server name ────────────────────────────────────────────────────

describe("SessionsTable server name", () => {
  it("says no media server is connected when configured is false and media_server is null", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: null }),
      "GET /api/v1/sessions": () => json({ configured: false, items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderWith(<SessionsTable />);
    expect(await screen.findByText("No media server is connected.")).toBeTruthy();
    expect(screen.queryByText(/Jellyfin isn't connected/)).toBeNull();
  });

  it("uses the setup server name when configured is false", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
      "GET /api/v1/sessions": () => json({ configured: false, items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderWith(<SessionsTable />);
    expect(await screen.findByText("Silo isn't connected.")).toBeTruthy();
    expect(screen.queryByText("Jellyfin isn't connected.")).toBeNull();
  });
});
