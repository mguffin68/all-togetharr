import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SystemPage from "./system/SystemPage";
import { fakeApi, json, type Handler } from "./test/fakeApi";
import type { Session } from "./sessions/NowPlaying";

function makeApi(opts: Partial<Record<string, Handler>> = {}) {
  return fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/health/checks": () =>
      json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    "GET /api/v1/logs": () =>
      json({ components: ["indexers"], entries: [] }),
    "GET /api/v1/history": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/blocklist": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/sessions": () =>
      json({ configured: true, items: [] }),
    ...opts,
  });
}

function renderSystem(role: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <SystemPage role={role} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function transcodeSession(over: Partial<Session> = {}): Session {
  return {
    id: over.id ?? "s1",
    user: over.user ?? "mike",
    client: over.client ?? "Jellyfin Web",
    device: over.device ?? "Firefox",
    kind: over.kind ?? "episode",
    title: over.title ?? "Severance S01E02",
    position_seconds: over.position_seconds ?? 990,
    runtime_seconds: over.runtime_seconds ?? 3300,
    paused: over.paused ?? false,
    play_method: over.play_method ?? "transcode",
    transcode_reasons: over.transcode_reasons ?? ["VideoCodecNotSupported"],
    video_codec: over.video_codec ?? "h264",
    audio_codec: over.audio_codec ?? "aac",
  };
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

describe("SystemPage now playing section", () => {
  it("shows the Now playing heading and the session title inside the section", async () => {
    makeApi({
      "GET /api/v1/sessions": () =>
        json({ configured: true, items: [transcodeSession()] }),
    });
    renderSystem("manager");

    const heading = await screen.findByRole("heading", { name: "Now playing" });
    const panel = heading.closest(".panel")! as HTMLElement;
    expect(panel).toBeTruthy();
    expect(await within(panel).findByText("Severance S01E02")).toBeTruthy();
  });

  it("orders the sections Health, Now playing, About", async () => {
    makeApi();
    renderSystem("manager");

    await screen.findByRole("heading", { name: "Health" });
    const grid = screen
      .getByRole("heading", { name: "Health" })
      .closest(".system-grid")! as HTMLElement;
    const titles = within(grid)
      .getAllByRole("heading")
      .map((h) => h.textContent?.trim());
    expect(titles.slice(0, 3)).toEqual(["Health", "Now playing", "About"]);
  });

  it("says Jellyfin isn't connected when configured is false", async () => {
    makeApi({
      "GET /api/v1/sessions": () => json({ configured: false, items: [] }),
    });
    renderSystem("manager");

    const heading = await screen.findByRole("heading", { name: "Now playing" });
    const panel = heading.closest(".panel")! as HTMLElement;
    expect(await within(panel).findByText("Jellyfin isn't connected.")).toBeTruthy();
  });
});