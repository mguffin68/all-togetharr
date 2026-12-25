import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, cleanup, waitFor, fireEvent, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import type { ReactElement } from "react";
import PlayerDialog from "./titles/PlayerDialog";

const ITEM_ID = "a".repeat(32);
const TITLE = "Some Movie";

const INFO = {
  playable: true,
  reason: null,
  stream_url: "/api/v1/play/aaaa/stream?media_source_id=src-1",
  fallback_url: "http://jf/web/#/details?id=aaaa",
  position_seconds: 5400,
  runtime_seconds: 7200,
  play_session_id: "sess-1",
  media_source_id: "src-1",
  can_report: true,
};

const fetchMock = vi.fn();

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    })
  );
}

function infoResponse(overrides: Record<string, unknown> = {}) {
  return jsonResponse({ ...INFO, ...overrides });
}

function callsTo(suffix: string) {
  return fetchMock.mock.calls.filter(([url]) => String(url).endsWith(suffix));
}

function lastBody(suffix: string) {
  const calls = callsTo(suffix);
  const init = calls[calls.length - 1][1] as RequestInit;
  return JSON.parse(String(init.body));
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    if (String(url).endsWith("/info")) return infoResponse();
    if (init?.method === "POST") return Promise.resolve(new Response(null, { status: 204 }));
    return Promise.reject(new TypeError("unexpected call " + String(url)));
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderPlayer(ui: ReactElement) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

function renderDialog(onClose = vi.fn()) {
  const result = renderPlayer(<PlayerDialog itemId={ITEM_ID} title={TITLE} onClose={onClose} />);
  return { onClose, result };
}

async function videoReady() {
  await waitFor(() => expect(screen.getByRole("dialog", { name: TITLE })).toBeTruthy());
  const dialog = screen.getByRole("dialog", { name: TITLE });
  await waitFor(() => expect(dialog.querySelector("video")).toBeTruthy());
  return dialog.querySelector("video") as HTMLVideoElement;
}

describe("PlayerDialog", () => {
  it("shows preparing, then a video whose src contains /stream", async () => {
    renderDialog();
    const dialog = screen.getByRole("dialog", { name: TITLE });
    expect(within(dialog).getByText("Preparing playback…")).toBeTruthy();
    const video = await videoReady();
    expect(video.getAttribute("src")).toContain("/stream");
  });

  it("seeks to position_seconds on loadedmetadata", async () => {
    const video = await (renderDialog(), videoReady());
    video.currentTime = 0;
    fireEvent(video, new Event("loadedmetadata"));
    expect(video.currentTime).toBe(5400);
  });

  it("does not seek when near the end of the runtime", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info")) return infoResponse({ position_seconds: 7195 });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    const video = await (renderDialog(), videoReady());
    video.currentTime = 0;
    fireEvent(video, new Event("loadedmetadata"));
    expect(video.currentTime).toBe(0);
  });

  it("posts /start once on first playing with session ids", async () => {
    const video = await (renderDialog(), videoReady());
    video.currentTime = 0;
    fireEvent(video, new Event("playing"));
    fireEvent(video, new Event("playing"));
    const starts = callsTo("/start");
    expect(starts).toHaveLength(1);
    const body = lastBody("/start");
    expect(body.position_seconds).toBe(0);
    expect(body.play_session_id).toBe("sess-1");
    expect(body.media_source_id).toBe("src-1");
  });

  it("reports progress every 10 seconds", async () => {
    const video = await (renderDialog(), videoReady());
    fireEvent(video, new Event("playing"));
    video.currentTime = 12;
    fireEvent(video, new Event("timeupdate"));
    expect(callsTo("/progress")).toHaveLength(1);
    video.currentTime = 15;
    fireEvent(video, new Event("timeupdate"));
    expect(callsTo("/progress")).toHaveLength(1);
    video.currentTime = 25;
    fireEvent(video, new Event("timeupdate"));
    expect(callsTo("/progress")).toHaveLength(2);
  });

  it("posts progress with is_paused on pause", async () => {
    const video = await (renderDialog(), videoReady());
    fireEvent(video, new Event("playing"));
    fireEvent.pause(video);
    const progresses = callsTo("/progress");
    expect(progresses).toHaveLength(1);
    expect(lastBody("/progress").is_paused).toBe(true);
  });

  it("stops once on close, Escape, and ended", async () => {
    const { onClose } = renderDialog();
    const video = await videoReady();
    fireEvent(video, new Event("playing"));

    const closeBtn = within(screen.getByRole("dialog", { name: TITLE })).getByRole("button", {
      name: "Close player",
    });
    fireEvent.click(closeBtn);
    expect(onClose).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(callsTo("/stop")).toHaveLength(1));
    const stopCall = callsTo("/stop")[0];
    expect((stopCall[1] as RequestInit).keepalive).toBe(true);

    // Escape on a fresh dialog
    cleanup();
    const second = renderDialog();
    await videoReady();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(second.onClose).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(callsTo("/stop")).toHaveLength(2));

    // ended then close does not post a second stop
    cleanup();
    const third = renderDialog();
    const v3 = await videoReady();
    fireEvent.ended(v3);
    await waitFor(() => expect(callsTo("/stop")).toHaveLength(3));
    const closeBtn3 = within(screen.getByRole("dialog", { name: TITLE })).getByRole("button", {
      name: "Close player",
    });
    fireEvent.click(closeBtn3);
    expect(callsTo("/stop")).toHaveLength(3);
  });

  it("shows the reason and a Jellyfin link when unplayable", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info")) return infoResponse({ playable: false, reason: "MKV not supported" });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    await waitFor(() => expect(within(dialog).getByText("MKV not supported")).toBeTruthy());
    const link = within(dialog).getByRole("link", { name: "Open in Jellyfin" });
    expect(link.getAttribute("href")).toBe(INFO.fallback_url);
    expect(dialog.querySelector("video")).toBeNull();
  });

  it("shows an Open in Silo link when serverName is Silo and unplayable", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info")) return infoResponse({ playable: false, reason: "MKV not supported" });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    renderPlayer(<PlayerDialog itemId={ITEM_ID} title={TITLE} onClose={vi.fn()} serverName="Silo" />);
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    await waitFor(() => expect(within(dialog).getByText("MKV not supported")).toBeTruthy());
    const link = within(dialog).getByRole("link", { name: "Open in Silo" });
    expect(link.getAttribute("href")).toBe(INFO.fallback_url);
  });

  it("hides the Open link when fallback_url is null", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info"))
        return infoResponse({
          playable: false,
          reason: "MKV files can't play in the browser. Open it in Silo.",
          stream_url: null,
          fallback_url: null,
        });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    await waitFor(() =>
      expect(within(dialog).getByText("MKV files can't play in the browser. Open it in Silo.")).toBeTruthy(),
    );
    expect(within(dialog).queryByRole("link", { name: "Open in Jellyfin" })).toBeNull();
    expect(within(dialog).queryByRole("link")).toBeNull();
  });

  it("shows the browser message instead of a video when playable is true but stream_url is null", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info"))
        return infoResponse({ playable: true, reason: null, stream_url: null, fallback_url: null });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    await waitFor(() =>
      expect(within(dialog).getByText("This file can't be played in the browser.")).toBeTruthy(),
    );
    expect(dialog.querySelector("video")).toBeNull();
    expect(within(dialog).queryByRole("link")).toBeNull();
  });

  it("shows the fallback link when playable is true but stream_url is null", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info"))
        return infoResponse({ playable: true, reason: null, stream_url: null });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    await waitFor(() =>
      expect(within(dialog).getByText("This file can't be played in the browser.")).toBeTruthy(),
    );
    const link = within(dialog).getByRole("link", { name: "Open in Jellyfin" });
    expect(link.getAttribute("href")).toBe(INFO.fallback_url);
    expect(dialog.querySelector("video")).toBeNull();
  });

  it.each([
    "Link your Silo account to play this.",
    "Reconnect your Silo account.",
    "Reconnect your Jellyfin account.",
  ])("shows an Account link when playback info is refused with 409: %s", async (detail) => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info")) return jsonResponse({ detail }, 409);
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    const { onClose } = renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    const alert = await waitFor(() => within(dialog).getByRole("alert"));
    expect(alert.textContent).toContain(detail);
    const link = within(dialog).getByRole("link", { name: "Account" });
    expect(link.getAttribute("href")).toBe("/account");
    fireEvent.click(link);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("does not show the Account link for a non-account 409 answer", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info")) return jsonResponse({ detail: "Conflict" }, 409);
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("Conflict");
    expect(within(dialog).queryByRole("link", { name: "Account" })).toBeNull();
  });

  it("shows an alert when the info call fails", async () => {
    fetchMock.mockImplementation(() => Promise.reject(new TypeError("fail")));
    renderDialog();
    const dialog = await waitFor(() => screen.getByRole("dialog", { name: TITLE }));
    const alert = await waitFor(() => within(dialog).getByRole("alert"));
    expect(alert.textContent).toBe("Can't reach the server. Check that the backend is running.");
  });

  it("posts nothing when can_report is false", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith("/info")) return infoResponse({ can_report: false });
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    const { onClose } = renderDialog();
    const video = await videoReady();
    fireEvent(video, new Event("playing"));
    video.currentTime = 30;
    fireEvent(video, new Event("timeupdate"));
    fireEvent.click(within(screen.getByRole("dialog", { name: TITLE })).getByRole("button", {
      name: "Close player",
    }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls).toHaveLength(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/info");
  });

  it("keeps the video mounted when /start returns 409", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (String(url).endsWith("/info")) return infoResponse();
      if (String(url).endsWith("/start")) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "No linked account" }), { status: 409 })
        );
      }
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    const video = await (renderDialog(), videoReady());
    fireEvent(video, new Event("playing"));
    await waitFor(() => expect(callsTo("/start")).toHaveLength(1));
    expect(screen.getByRole("dialog", { name: TITLE }).querySelector("video")).toBe(video);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("focuses the close button on mount", async () => {
    renderDialog();
    const closeBtn = within(screen.getByRole("dialog", { name: TITLE })).getByRole("button", {
      name: "Close player",
    });
    expect(document.activeElement).toBe(closeBtn);
  });

  it("the overlay click stops and closes", async () => {
    const { onClose } = renderDialog();
    const video = await videoReady();
    fireEvent.playing(video);
    const dialog = screen.getByRole("dialog", { name: TITLE });
    const overlay = dialog.parentElement!;
    expect(overlay.className).toContain("player-overlay");
    fireEvent.click(overlay);
    expect(onClose).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(callsTo("/stop")).toHaveLength(1));
    expect(callsTo("/stop")).toHaveLength(1);
  });

  it("unmount after playback posts one stop", async () => {
    const { result } = renderDialog();
    const video = await videoReady();
    fireEvent.playing(video);
    result.unmount();
    expect(callsTo("/stop")).toHaveLength(1);
  });

  it("a video error shows the browser message and the Jellyfin link", async () => {
    renderDialog();
    const video = await videoReady();
    fireEvent.error(video);
    const dialog = screen.getByRole("dialog", { name: TITLE });
    expect(within(dialog).getByText("This file can't be played in the browser.")).toBeTruthy();
    const link = within(dialog).getByRole("link", { name: "Open in Jellyfin" });
    expect(link.getAttribute("href")).toBe(INFO.fallback_url);
    expect(dialog.querySelector("video")).toBeNull();
  });

  it("a pause before the first playing posts nothing", async () => {
    renderDialog();
    const video = await videoReady();
    fireEvent.pause(video);
    expect(callsTo("/progress")).toHaveLength(0);
    expect(callsTo("/start")).toHaveLength(0);
  });
});