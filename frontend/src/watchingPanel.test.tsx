import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  WatchingPanel,
  remainingText,
  type ResumeItem,
  type WatchingLiveItem,
} from "./sessions/NowPlaying";
import { fakeApi, json } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function makeSession(over: Partial<WatchingLiveItem> = {}): WatchingLiveItem {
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
    poster_url: over.poster_url ?? null,
  };
}

function makeResume(over: Partial<ResumeItem> = {}): ResumeItem {
  const item: ResumeItem = {
    id: over.id ?? "r1",
    kind: over.kind ?? "movie",
    title: over.title ?? "Heat (1995)",
    position_seconds: over.position_seconds ?? 5400,
    runtime_seconds: over.runtime_seconds === undefined ? 10200 : over.runtime_seconds,
    jellyfin_url:
      over.jellyfin_url === undefined
        ? "http://jf.test/web/#/details?id=r1"
        : over.jellyfin_url,
    poster_url: over.poster_url ?? null,
  };
  if (over.next_up !== undefined) {
    item.next_up = over.next_up;
  }
  return item;
}

function railAfter(panel: HTMLElement, headingName: string): HTMLElement {
  const heading = within(panel).getByRole("heading", { name: headingName });
  return (heading.closest(".watching-sub-head") ?? heading).nextElementSibling as HTMLElement;
}

function stubWatching(body: unknown, status = 200) {
  // fakeApi stubs global fetch itself.
  return fakeApi({ "GET /api/v1/watching": () => json(body, status) });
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

async function renderWatchingPanel(ui: ReactElement): Promise<HTMLElement> {
  renderWith(ui);
  const heading = await screen.findByRole("heading", { name: /^Watching/ });
  return heading.closest("section") as HTMLElement;
}

// ── WatchingPanel ──────────────────────────────────────────────────

describe("WatchingPanel", () => {
  it("shows Now playing then Continue watching for a manager, without a System link", async () => {
    stubWatching({
      configured: true,
      linked: true,
      live: [makeSession({ id: "s1", title: "Severance S01E02", user: "mike" })],
      resume: [makeResume()],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByRole("link", { name: "Resume Heat (1995) in Jellyfin" });

    const subs = within(panel).getAllByRole("heading", { level: 3 });
    expect(subs.map((h) => h.textContent)).toEqual(["Now playing", "Continue watching"]);

    const link = within(panel).getByRole("link", { name: "Resume Heat (1995) in Jellyfin" });
    expect(link.getAttribute("href")).toBe("http://jf.test/web/#/details?id=r1");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");

    expect(within(panel).getByText("80 min left")).toBeTruthy();
    expect(within(panel).getByText("mike · Direct play")).toBeTruthy();

    expect(within(panel).queryByRole("link", { name: "System" })).toBeNull();
  });

  it("prompts to link the account for an unlinked requester, hiding resume and System", async () => {
    stubWatching({
      configured: true,
      linked: false,
      live: [],
      resume: [makeResume()],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByText(/Link your Jellyfin account/);

    const account = within(panel).getByRole("link", { name: "Account" });
    expect(account.getAttribute("href")).toBe("/account");
    expect(within(panel).getByText(/Link your Jellyfin account/)).toBeTruthy();

    expect(within(panel).queryByRole("heading", { name: "Continue watching" })).toBeNull();
    expect(within(panel).queryByText("Heat (1995)")).toBeNull();
    expect(within(panel).queryByRole("link", { name: "System" })).toBeNull();
  });

  it("says Nothing in progress. when linked with nothing live or resumable", async () => {
    stubWatching({ configured: true, linked: true, live: [], resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    expect(await within(panel).findByText("Nothing in progress.")).toBeTruthy();
  });

  it("says Jellyfin isn't connected. and gives admins a Settings link", async () => {
    stubWatching({ configured: false, linked: false, live: [], resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="admin" />);
    await within(panel).findByRole("link", { name: "Settings" });
    expect(within(panel).getByText("Jellyfin isn't connected.")).toBeTruthy();
    const settings = within(panel).getByRole("link", { name: "Settings" });
    expect(settings.getAttribute("href")).toBe("/settings/media-server");
  });

  it("hides the Settings link from requesters when Jellyfin isn't connected", async () => {
    stubWatching({ configured: false, linked: false, live: [], resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByText("Jellyfin isn't connected.");
    expect(within(panel).queryByRole("link", { name: "Settings" })).toBeNull();
  });

  it("shows the 502 detail in an alert", async () => {
    stubWatching({ detail: "Jellyfin: unreachable" }, 502);
    renderWith(<WatchingPanel role="manager" />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Jellyfin: unreachable");
  });

  it("caps live sessions at 5 with a '+2 more' overflow", async () => {
    const live = Array.from({ length: 7 }, (_, i) =>
      makeSession({ id: `s${i}`, title: `Show ${i + 1}`, user: `user${i}` }),
    );
    stubWatching({ configured: true, linked: true, live, resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByRole("heading", { name: "Now playing" });

    const rail = railAfter(panel, "Now playing");
    const figures = within(rail).getAllByRole("figure");
    expect(figures).toHaveLength(5);
    for (let i = 0; i < 5; i++) {
      expect(figures[i].querySelector("figcaption")!.textContent).toBe(`Show ${i + 1}`);
    }
    expect(within(panel).getByText("+2 more")).toBeTruthy();
    expect(within(panel).queryByText("Show 6")).toBeNull();
    expect(within(panel).queryByText("Show 7")).toBeNull();
  });
});

// ── poster cards ─────────────────────────────────────────────────

describe("poster cards", () => {
  it("renders a live poster img with the poster_url src, or the title placeholder when null", async () => {
    const posterUrl = "/api/v1/watching/posters/" + "c".repeat(32);
    stubWatching({
      configured: true,
      linked: true,
      live: [
        makeSession({ id: "s1", title: "With Poster", poster_url: posterUrl }),
        makeSession({ id: "s2", title: "No Poster", poster_url: null }),
      ],
      resume: [],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByText("Now playing");

    const rail = railAfter(panel, "Now playing");
    const img = rail.querySelector("img");
    expect(img).toBeTruthy();
    expect(img!.getAttribute("src")).toBe(posterUrl);
    expect(img!.getAttribute("alt")).toBe("");

    const nope = rail.querySelector(".poster-nope");
    expect(nope).toBeTruthy();
    expect(nope!.querySelector("span")!.textContent).toBe("No Poster");
  });

  it("wraps a resume poster in a link to its jellyfin_url opening in a new tab", async () => {
    stubWatching({
      configured: true,
      linked: true,
      live: [],
      resume: [makeResume({ poster_url: "/api/v1/watching/posters/" + "d".repeat(32) })],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);

    const link = await within(panel).findByRole("link", {
      name: "Resume Heat (1995) in Jellyfin",
    });
    expect(link.getAttribute("href")).toBe("http://jf.test/web/#/details?id=r1");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.querySelector("img.poster")).toBeTruthy();
  });

  it("swaps a resume poster for the title placeholder when the img fails to load", async () => {
    stubWatching({
      configured: true,
      linked: true,
      live: [],
      resume: [makeResume({ poster_url: "/api/v1/watching/posters/" + "e".repeat(32) })],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);

    const link = await within(panel).findByRole("link", {
      name: "Resume Heat (1995) in Jellyfin",
    });
    const img = link.querySelector("img.poster");
    expect(img).toBeTruthy();

    fireEvent.error(img!);

    expect(link.querySelector("img")).toBeNull();
    const nope = link.querySelector(".poster-nope");
    expect(nope).toBeTruthy();
    expect(nope!.querySelector("span")!.textContent).toBe("Heat (1995)");
  });

  it("retries a new poster_url for the same session id after a failure", async () => {
    const urlA = "/api/v1/watching/posters/" + "a".repeat(32);
    const urlB = "/api/v1/watching/posters/" + "b".repeat(32);
    stubWatching({
      configured: true,
      linked: true,
      live: [makeSession({ id: "s1", title: "Live Show", poster_url: urlA })],
      resume: [],
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <WatchingPanel role="manager" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const heading = await screen.findByRole("heading", { name: /^Watching/ });
    const panel = heading.closest("section") as HTMLElement;
    await within(panel).findByRole("heading", { name: "Now playing" });

    const rail = railAfter(panel, "Now playing");
    const img = rail.querySelector("img");
    expect(img).toBeTruthy();
    expect(img!.getAttribute("src")).toBe(urlA);

    fireEvent.error(img!);
    expect(rail.querySelector("img")).toBeNull();
    const nope = within(panel).getByText("Live Show", { selector: ".poster-nope span" });
    expect(nope.textContent).toBe("Live Show");

    stubWatching({
      configured: true,
      linked: true,
      live: [makeSession({ id: "s1", title: "Live Show", poster_url: urlB })],
      resume: [],
    });
    await client.refetchQueries({ queryKey: ["watching"] });

    await waitFor(() => {
      const next = railAfter(panel, "Now playing").querySelector("img");
      expect(next).toBeTruthy();
      expect(next!.getAttribute("src")).toBe(urlB);
    });
  });

  it("caps the poster row at 5 live figures with a '+2 more' line", async () => {
    const live = Array.from({ length: 7 }, (_, i) =>
      makeSession({ id: `s${i}`, title: `Show ${i + 1}`, user: `user${i}` }),
    );
    stubWatching({ configured: true, linked: true, live, resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByRole("heading", { name: "Now playing" });

    const rail = railAfter(panel, "Now playing");
    expect(within(rail).getAllByRole("figure")).toHaveLength(5);
    const more = within(panel).getByText("+2 more");
    expect(more.className).toContain("watching-more");
    expect(rail.contains(more)).toBe(false);
  });

  it("shows each card's title in a figcaption and its meta line", async () => {
    stubWatching({
      configured: true,
      linked: true,
      live: [makeSession({ id: "s1", title: "Severance S01E02", user: "bob" })],
      resume: [makeResume()],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByText("Continue watching");

    const liveRail = railAfter(panel, "Now playing");
    const liveCard = liveRail.querySelector("figure")!;
    const liveCaption = liveCard.querySelector("figcaption")!;
    expect(liveCaption.textContent).toBe("Severance S01E02");
    const liveMeta = liveCard.querySelector(".watching-meta")!;
    expect(liveMeta.textContent).toBe("bob · Direct play");
    expect(liveMeta.className).toContain("watching-meta");

    const resumeRail = railAfter(panel, "Continue watching");
    const resumeCard = resumeRail.querySelector("figure")!;
    const resumeCaption = resumeCard.querySelector("figcaption")!;
    expect(resumeCaption.textContent).toBe("Heat (1995)");
    const resumeMeta = resumeCard.querySelector(".watching-meta")!;
    expect(resumeMeta.textContent).toBe("80 min left");
    expect(resumeMeta.className).toContain("watching-meta");
  });
});

// ── header link ───────────────────────────────────────────────────

describe("header link", () => {
  it("gives an unlinked admin exactly one heading link: Link account, no System", async () => {
    stubWatching({ configured: true, linked: false, live: [], resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="admin" />);
    await within(panel).findByText(/Link your Jellyfin account/);
    const heading = within(panel).getByRole("heading", { level: 2 });
    const links = within(heading).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0].textContent).toBe("Link account");
    expect(links[0].getAttribute("href")).toBe("/account");
    expect(within(heading).queryByRole("link", { name: "System" })).toBeNull();
  });

  it("gives an unlinked requester the Link account heading link too", async () => {
    stubWatching({ configured: true, linked: false, live: [], resume: [] });
    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByText(/Link your Jellyfin account/);
    const heading = within(panel).getByRole("heading", { level: 2 });
    const link = within(heading).getByRole("link", { name: "Link account" });
    expect(link.getAttribute("href")).toBe("/account");
  });

  it("gives an unconfigured admin a Set up heading link and a manager none", async () => {
    stubWatching({ configured: false, linked: false, live: [], resume: [] });
    const adminPanel = await renderWatchingPanel(<WatchingPanel role="admin" />);
    await within(adminPanel).findByText("Jellyfin isn't connected.");
    const adminHeading = within(adminPanel).getByRole("heading", { level: 2 });
    const setup = within(adminHeading).getByRole("link", { name: "Set up" });
    expect(setup.getAttribute("href")).toBe("/settings/media-server");

    cleanup();
    stubWatching({ configured: false, linked: false, live: [], resume: [] });
    const managerPanel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(managerPanel).findByText("Jellyfin isn't connected.");
    const managerHeading = within(managerPanel).getByRole("heading", { level: 2 });
    expect(within(managerHeading).queryByRole("link")).toBeNull();
  });

  it.each(["admin", "manager", "requester", "viewer"])(
    "shows no heading link for a linked %s (including when reconnect is true)",
    async (role) => {
      stubWatching({ configured: true, linked: true, live: [], resume: [] });
      const panel = await renderWatchingPanel(<WatchingPanel role={role} />);
      await within(panel).findByText("Nothing in progress.");
      const heading = within(panel).getByRole("heading", { level: 2 });
      expect(within(heading).queryByRole("link")).toBeNull();

      cleanup();
      stubWatching({ configured: true, linked: true, reconnect: true, live: [], resume: [] });
      const reconnectPanel = await renderWatchingPanel(<WatchingPanel role={role} />);
      await within(reconnectPanel).findByText(/Reconnect your/);
      const reconnectHeading = within(reconnectPanel).getByRole("heading", { level: 2 });
      expect(within(reconnectHeading).queryByRole("link")).toBeNull();
    },
  );

  it.each(["admin", "manager"])(
    "shows no heading link for %s while loading or when the request errors",
    async (role) => {
      vi.stubGlobal(
        "fetch",
        vi.fn(() => new Promise<Response>(() => {})),
      );
      const loadingPanel = await renderWatchingPanel(<WatchingPanel role={role} />);
      expect(within(loadingPanel).getByText("Loading…")).toBeTruthy();
      const loadingHeading = within(loadingPanel).getByRole("heading", { level: 2 });
      expect(within(loadingHeading).queryByRole("link")).toBeNull();

      cleanup();
      stubWatching({ detail: "Jellyfin: unreachable" }, 502);
      const errorPanel = await renderWatchingPanel(<WatchingPanel role={role} />);
      await screen.findByRole("alert");
      const errorHeading = within(errorPanel).getByRole("heading", { level: 2 });
      expect(within(errorHeading).queryByRole("link")).toBeNull();
    },
  );

  it("styles the inline Account and Settings links with the link class", async () => {
    stubWatching({ configured: false, linked: false, live: [], resume: [] });
    const adminPanel = await renderWatchingPanel(<WatchingPanel role="admin" />);
    await within(adminPanel).findByText("Jellyfin isn't connected.");
    const adminHeading = within(adminPanel).getByRole("heading", { level: 2 });
    const settings = within(adminPanel).getByRole("link", { name: "Settings" });
    expect(settings.className).toContain("link");
    expect(adminHeading.contains(settings)).toBe(false);

    cleanup();
    stubWatching({ configured: true, linked: false, live: [], resume: [] });
    const requesterPanel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(requesterPanel).findByText(/Link your Jellyfin account/);
    const requesterHeading = within(requesterPanel).getByRole("heading", { level: 2 });
    const account = within(requesterPanel).getByRole("link", { name: "Account" });
    expect(account.className).toContain("link");
    expect(requesterHeading.contains(account)).toBe(false);
  });
});

// ── remainingText ──────────────────────────────────────────────────

describe("remainingText", () => {
  it("says Stopped at the position when the runtime is unknown", () => {
    expect(
      remainingText(makeResume({ runtime_seconds: null, position_seconds: 5400 })),
    ).toBe("Stopped at 1:30:00");
  });

  it("clamps a few seconds left to 1 min left", () => {
    expect(
      remainingText(makeResume({ position_seconds: 5400, runtime_seconds: 5410 })),
    ).toBe("1 min left");
  });

  it("rounds minutes to the nearest whole minute", () => {
    // 4830 s = 80.5 min → 81, not 80 (floor).
    expect(
      remainingText(makeResume({ position_seconds: 5400, runtime_seconds: 10230 })),
    ).toBe("81 min left");
    // 4810 s = 80.17 min → 80, not 81 (ceil).
    expect(
      remainingText(makeResume({ position_seconds: 5400, runtime_seconds: 10210 })),
    ).toBe("80 min left");
  });
});
// ── server names, reconnect, live_unavailable and null links ───────

describe("WatchingPanel — server name and Silo states", () => {
  it("uses the response server name for links and prompts", async () => {
    stubWatching({
      configured: true,
      linked: false,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    expect(await within(panel).findByText(/Link your Silo account/)).toBeTruthy();
    expect(within(panel).queryByText(/Link your Jellyfin account/)).toBeNull();
  });

  it("uses the response server name in resume links", async () => {
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [makeResume()],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    const link = await within(panel).findByRole("link", {
      name: "Resume Heat (1995) in Silo",
    });
    expect(link.getAttribute("href")).toBe("http://jf.test/web/#/details?id=r1");
  });

  it("says no media server is connected when configured is false and media_server is null", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: null }),
      "GET /api/v1/watching": () =>
        json({ configured: false, linked: false, server: null, live: [], resume: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const panel = await renderWatchingPanel(<WatchingPanel role="admin" />);
    expect(await within(panel).findByText("No media server is connected.")).toBeTruthy();
    expect(within(panel).queryByText(/Jellyfin isn't connected/)).toBeNull();
    expect(within(panel).getByRole("link", { name: "Settings" }).getAttribute("href")).toBe(
      "/settings/media-server",
    );
  });

  it("prefers the response server name over the setup name", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } }),
      "GET /api/v1/watching": () =>
        json({
          configured: true,
          linked: false,
          server: { kind: "silo", name: "Silo" },
          live: [],
          resume: [],
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    expect(await within(panel).findByText(/Link your Silo account/)).toBeTruthy();
    expect(within(panel).queryByText(/Link your Jellyfin account/)).toBeNull();
  });

  it("shows the reconnect prompt with an Account link instead of the resume list", async () => {
    stubWatching({
      configured: true,
      linked: true,
      reconnect: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [makeResume({ title: "Heat (1995)" })],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    expect(
      await within(panel).findByText(
        "Reconnect your Silo account to see what you were watching.",
      ),
    ).toBeTruthy();
    const account = within(panel).getByRole("link", { name: "Account" });
    expect(account.getAttribute("href")).toBe("/account");
    expect(within(panel).queryByRole("heading", { name: "Continue watching" })).toBeNull();
    expect(within(panel).queryByText("Heat (1995)")).toBeNull();
    expect(within(panel).queryByText("Nothing in progress.")).toBeNull();
  });

  it.each(["admin", "manager"])(
    "%s sees the Now Playing unavailable note and the resume list when live_unavailable is true",
    async (role) => {
      stubWatching({
        configured: true,
        linked: true,
        live_unavailable: true,
        server: { kind: "silo", name: "Silo" },
        live: [],
        resume: [makeResume()],
      });
      const panel = await renderWatchingPanel(<WatchingPanel role={role} />);
      expect(
        await within(panel).findByText("Now Playing isn't available right now."),
      ).toBeTruthy();
      const link = within(panel).getByRole("link", {
        name: "Resume Heat (1995) in Silo",
      });
      expect(link.getAttribute("href")).toBe("http://jf.test/web/#/details?id=r1");
    },
  );

  it.each(["requester", "viewer"])(
    "%s sees the resume list without the Now Playing unavailable note",
    async (role) => {
      stubWatching({
        configured: true,
        linked: true,
        live_unavailable: true,
        server: { kind: "silo", name: "Silo" },
        live: [],
        resume: [makeResume()],
      });
      const panel = await renderWatchingPanel(<WatchingPanel role={role} />);
      await within(panel).findByRole("link", { name: "Resume Heat (1995) in Silo" });
      expect(within(panel).queryByText("Now Playing isn't available right now.")).toBeNull();
    },
  );

  it("treats missing reconnect and live_unavailable fields as false", async () => {
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [makeResume()],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByRole("link", { name: "Resume Heat (1995) in Silo" });
    expect(within(panel).queryByText(/Reconnect your/)).toBeNull();
    expect(within(panel).queryByText("Now Playing isn't available right now.")).toBeNull();
  });

  it("shows a resume item with a null jellyfin_url as poster and title without a link", async () => {
    const posterUrl = "/api/v1/watching/posters/" + "f".repeat(32);
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [makeResume({ title: "No Link Film", jellyfin_url: null, poster_url: posterUrl })],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByText("Continue watching");
    const rail = railAfter(panel, "Continue watching");
    const card = within(rail).getByRole("figure");
    expect(card.closest("a")).toBeNull();
    expect(within(panel).queryByRole("link", { name: /Resume/ })).toBeNull();
    expect(card.querySelector("img.poster")?.getAttribute("src")).toBe(posterUrl);
    expect(within(card).getByText("No Link Film")).toBeTruthy();
    expect(within(card).getByText("80 min left")).toBeTruthy();
  });

  it("shows a resume item with a null jellyfin_url and null poster as the title placeholder without a link", async () => {
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [makeResume({ title: "No Poster Film", jellyfin_url: null, poster_url: null })],
    });
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByText("Continue watching");
    const rail = railAfter(panel, "Continue watching");
    const card = within(rail).getByRole("figure");
    expect(card.closest("a")).toBeNull();
    expect(within(panel).queryByRole("link", { name: /Resume/ })).toBeNull();
    expect(card.querySelector("img")).toBeNull();
    expect(card.querySelector(".poster-nope span")?.textContent).toBe("No Poster Film");
    expect(card.querySelector("figcaption")?.textContent).toBe("No Poster Film");
  });
});

// ── next episode cards ─────────────────────────────────────────────

describe("next episode cards", () => {
  it("remainingText returns Next episode when next_up is true, regardless of runtime", () => {
    expect(
      remainingText(
        makeResume({
          kind: "episode",
          title: "Slow Horses · S03E03 · Negotiating with Tigers",
          position_seconds: 0,
          runtime_seconds: 2760,
          next_up: true,
        }),
      ),
    ).toBe("Next episode");
    expect(
      remainingText(
        makeResume({
          kind: "episode",
          position_seconds: 0,
          runtime_seconds: null,
          next_up: true,
        }),
      ),
    ).toBe("Next episode");
    // position_seconds === 0 without next_up: true is still a started resume item.
    expect(
      remainingText(
        makeResume({
          position_seconds: 0,
          runtime_seconds: 2760,
          next_up: false,
        }),
      ),
    ).toBe("46 min left");
    expect(
      remainingText(
        makeResume({
          position_seconds: 0,
          runtime_seconds: null,
        }),
      ),
    ).toBe("Stopped at 0:00");
  });

  it.each([
    { kind: "silo", name: "Silo", url: "https://silo.example.test/item/episode-tmdb-95403-3-3" },
    { kind: "jellyfin", name: "Jellyfin", url: "http://jf.test/web/#/details?id=ep3" },
  ])(
    "renders a mixed rail in $name with Next episode (no bar, Play link) and Resume (bar, min left)",
    async ({ kind, name, url }) => {
      const nextTitle = "Slow Horses · S03E03 · Negotiating with Tigers";
      const nextPoster = "/api/v1/watching/posters/" + "1".repeat(32);
      const resumePoster = "/api/v1/watching/posters/" + "2".repeat(32);
      stubWatching({
        configured: true,
        linked: true,
        server: { kind, name },
        live: [],
        resume: [
          makeResume({
            id: "ep3",
            kind: "episode",
            title: nextTitle,
            position_seconds: 0,
            runtime_seconds: 2760,
            jellyfin_url: url,
            poster_url: nextPoster,
            next_up: true,
          }),
          makeResume({
            id: "mov1",
            kind: "movie",
            title: "Heat (1995)",
            position_seconds: 5400,
            runtime_seconds: 10200,
            jellyfin_url: "http://jf.test/web/#/details?id=mov1",
            poster_url: resumePoster,
            next_up: false,
          }),
        ],
      });

      const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
      await within(panel).findByRole("heading", { name: "Continue watching" });

      const rail = railAfter(panel, "Continue watching");
      const cards = within(rail).getAllByRole("figure");
      expect(cards).toHaveLength(2);

      const nextCard = cards[0];
      expect(within(nextCard).queryByRole("progressbar")).toBeNull();
      expect(nextCard.querySelector(".meter")).toBeNull();
      const nextSpacer = nextCard.querySelector(".watching-bar-space");
      expect(nextSpacer).toBeTruthy();
      expect(nextSpacer!.getAttribute("aria-hidden")).toBe("true");
      expect(nextSpacer!.getAttribute("role")).toBeNull();
      expect(nextCard.querySelector("figcaption")?.textContent).toBe(nextTitle);
      expect(nextCard.querySelector(".watching-meta")?.textContent).toBe("Next episode");
      const playLink = within(nextCard).getByRole("link", {
        name: `Play ${nextTitle} in ${name}`,
      });
      expect(playLink.getAttribute("href")).toBe(url);
      expect(playLink.getAttribute("target")).toBe("_blank");
      expect(playLink.getAttribute("rel")).toContain("noopener");
      expect(playLink.querySelector("img.poster")?.getAttribute("src")).toBe(nextPoster);

      const resumeCard = cards[1];
      const bar = within(resumeCard).getByRole("progressbar");
      expect(bar.getAttribute("aria-valuenow")).toBe("53");
      expect(resumeCard.querySelector(".watching-bar-space")).toBeNull();
      expect(resumeCard.querySelector("figcaption")?.textContent).toBe("Heat (1995)");
      expect(resumeCard.querySelector(".watching-meta")?.textContent).toBe("80 min left");
      within(resumeCard).getByRole("link", { name: `Resume Heat (1995) in ${name}` });
    },
  );

  it("renders a next_up card with a null jellyfin_url without a link or progress bar", async () => {
    const posterUrl = "/api/v1/watching/posters/" + "3".repeat(32);
    const title = "Slow Horses · S03E03 · Negotiating with Tigers";
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [
        makeResume({
          id: "ep3",
          kind: "episode",
          title,
          position_seconds: 0,
          runtime_seconds: 2760,
          jellyfin_url: null,
          poster_url: posterUrl,
          next_up: true,
        }),
      ],
    });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });

    const rail = railAfter(panel, "Continue watching");
    const card = within(rail).getByRole("figure");
    expect(within(card).queryByRole("link")).toBeNull();
    expect(within(card).queryByRole("progressbar")).toBeNull();
    expect(card.querySelector(".meter")).toBeNull();
    expect(card.querySelector(".watching-bar-space")?.getAttribute("aria-hidden")).toBe("true");
    expect(card.querySelector("img.poster")?.getAttribute("src")).toBe(posterUrl);
    expect(card.querySelector("figcaption")?.textContent).toBe(title);
    expect(card.querySelector(".watching-meta")?.textContent).toBe("Next episode");
  });

  it("renders a bar spacer instead of a progress bar on cards without a bar in both rows", async () => {
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [
        makeSession({
          id: "live-no-len",
          title: "Live Stream",
          position_seconds: 120,
          runtime_seconds: null,
        }),
        makeSession({
          id: "live-with-len",
          title: "Dune",
          position_seconds: 1800,
          runtime_seconds: 7200,
        }),
      ],
      resume: [
        makeResume({
          id: "next-ep",
          kind: "episode",
          title: "Slow Horses · S03E03 · Negotiating with Tigers",
          position_seconds: 0,
          runtime_seconds: 2760,
          next_up: true,
        }),
        makeResume({
          id: "no-len",
          kind: "movie",
          title: "Unknown Length Film",
          position_seconds: 1845,
          runtime_seconds: null,
          next_up: false,
        }),
        makeResume({
          id: "half-watched",
          kind: "movie",
          title: "Heat (1995)",
          position_seconds: 5400,
          runtime_seconds: 10200,
          next_up: false,
        }),
      ],
    });

    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });

    const liveCards = within(railAfter(panel, "Now playing")).getAllByRole("figure");
    expect(liveCards).toHaveLength(2);
    // Live card with no length: spacer, no progress bar.
    expect(within(liveCards[0]).queryByRole("progressbar")).toBeNull();
    expect(liveCards[0].querySelector(".meter")).toBeNull();
    const liveSpacer = liveCards[0].querySelector(".watching-bar-space");
    expect(liveSpacer).toBeTruthy();
    expect(liveSpacer!.getAttribute("aria-hidden")).toBe("true");
    // Live card with length: progress bar, no spacer.
    expect(within(liveCards[1]).getByRole("progressbar").getAttribute("aria-valuenow")).toBe("25");
    expect(liveCards[1].querySelector(".watching-bar-space")).toBeNull();

    const resumeCards = within(railAfter(panel, "Continue watching")).getAllByRole("figure");
    expect(resumeCards).toHaveLength(3);
    // Next-episode card: spacer, no progress bar.
    expect(within(resumeCards[0]).queryByRole("progressbar")).toBeNull();
    expect(resumeCards[0].querySelector(".meter")).toBeNull();
    const nextSpacer = resumeCards[0].querySelector(".watching-bar-space");
    expect(nextSpacer).toBeTruthy();
    expect(nextSpacer!.getAttribute("aria-hidden")).toBe("true");
    // Half-watched card with no length: spacer, no progress bar.
    expect(within(resumeCards[1]).queryByRole("progressbar")).toBeNull();
    expect(resumeCards[1].querySelector(".meter")).toBeNull();
    const noLenSpacer = resumeCards[1].querySelector(".watching-bar-space");
    expect(noLenSpacer).toBeTruthy();
    expect(noLenSpacer!.getAttribute("aria-hidden")).toBe("true");
    // Half-watched card with length: progress bar, no spacer.
    expect(within(resumeCards[2]).getByRole("progressbar").getAttribute("aria-valuenow")).toBe("53");
    expect(resumeCards[2].querySelector(".watching-bar-space")).toBeNull();
  });

  it("shows the title placeholder for next_up cards with poster_url null or a failed image", async () => {
    const nullTitle = "Slow Horses · S03E03 · Negotiating with Tigers";
    const brokenTitle = "Andor · S01E02 · That Would Be Me";
    const brokenPoster = "/api/v1/watching/posters/" + "4".repeat(32);
    stubWatching({
      configured: true,
      linked: true,
      server: { kind: "silo", name: "Silo" },
      live: [],
      resume: [
        makeResume({
          id: "ep-null-poster",
          kind: "episode",
          title: nullTitle,
          position_seconds: 0,
          runtime_seconds: 2760,
          jellyfin_url: "https://silo.example.test/item/episode-tmdb-95403-3-3",
          poster_url: null,
          next_up: true,
        }),
        makeResume({
          id: "ep-broken-poster",
          kind: "episode",
          title: brokenTitle,
          position_seconds: 0,
          runtime_seconds: 2400,
          jellyfin_url: "https://silo.example.test/item/episode-tmdb-83867-1-2",
          poster_url: brokenPoster,
          next_up: true,
        }),
      ],
    });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });

    const cards = within(railAfter(panel, "Continue watching")).getAllByRole("figure");
    expect(cards).toHaveLength(2);

    const nullCard = cards[0];
    expect(nullCard.querySelector("img")).toBeNull();
    expect(nullCard.querySelector(".poster-nope span")?.textContent).toBe(nullTitle);

    const brokenCard = cards[1];
    const img = brokenCard.querySelector("img.poster");
    expect(img).toBeTruthy();
    expect(img!.getAttribute("src")).toBe(brokenPoster);

    fireEvent.error(img!);

    expect(brokenCard.querySelector("img")).toBeNull();
    expect(brokenCard.querySelector(".poster-nope span")?.textContent).toBe(brokenTitle);
  });
});

// ── rail scrolling ─────────────────────────────────────────────────

function stubWatchingRailMetrics(
  measure: (rail: HTMLElement) => { clientWidth: number; scrollWidth: number },
) {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (
    this: HTMLElement,
  ) {
    return this.classList.contains("watching-rail") ? measure(this).clientWidth : 0;
  });
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (
    this: HTMLElement,
  ) {
    return this.classList.contains("watching-rail") ? measure(this).scrollWidth : 0;
  });
}

describe("WatchingPanel rail scrolling", () => {
  it("hides arrows when cards fit while keeping the sub-head wrapper around the heading", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 930, scrollWidth: 776 }));
    const live = Array.from({ length: 5 }, (_, i) =>
      makeSession({ id: `s${i}`, title: `Show ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live, resume: [] });

    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    const heading = await within(panel).findByRole("heading", { name: "Now playing" });

    expect(heading.closest(".watching-sub-head")).toBeTruthy();
    expect(within(panel).queryByRole("button", { name: /Scroll Now playing/ })).toBeNull();
  });

  it("renders independent per-row arrows on initial mount and slides only the clicked row", async () => {
    stubWatchingRailMetrics((rail) => {
      const count = rail.querySelectorAll("figure").length;
      return {
        clientWidth: 610,
        scrollWidth: count === 5 ? 776 : 1232,
      };
    });
    const live = Array.from({ length: 5 }, (_, i) =>
      makeSession({ id: `s${i}`, title: `Live ${i + 1}` }),
    );
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live, resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    const liveHead = (
      await within(panel).findByRole("heading", { name: "Now playing" })
    ).closest(".watching-sub-head") as HTMLElement;
    const resumeHead = within(panel)
      .getByRole("heading", { name: "Continue watching" })
      .closest(".watching-sub-head") as HTMLElement;

    const liveBack = within(liveHead).getByRole("button", {
      name: "Scroll Now playing back",
    }) as HTMLButtonElement;
    const liveForward = within(liveHead).getByRole("button", {
      name: "Scroll Now playing forward",
    }) as HTMLButtonElement;
    const resumeBack = within(resumeHead).getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const resumeForward = within(resumeHead).getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;

    expect(liveBack.disabled).toBe(true);
    expect(liveForward.disabled).toBe(false);
    expect(resumeBack.disabled).toBe(true);
    expect(resumeForward.disabled).toBe(false);

    const liveRail = railAfter(panel, "Now playing");
    const resumeRail = railAfter(panel, "Continue watching");
    const liveScrollBy = vi.fn();
    const resumeScrollBy = vi.fn();
    liveRail.scrollBy = liveScrollBy;
    resumeRail.scrollBy = resumeScrollBy;

    fireEvent.click(resumeForward);
    expect(resumeScrollBy).toHaveBeenCalledTimes(1);
    expect(resumeScrollBy).toHaveBeenCalledWith({ left: 470, behavior: "smooth" });
    expect(liveScrollBy).not.toHaveBeenCalled();

    fireEvent.click(liveForward);
    expect(liveScrollBy).toHaveBeenCalledTimes(1);
    expect(liveScrollBy).toHaveBeenCalledWith({ left: 470, behavior: "smooth" });
  });

  it("disables forward only within 2 px of the end and slides back from the middle", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 1232 }));
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    const resumeHead = (
      await within(panel).findByRole("heading", { name: "Continue watching" })
    ).closest(".watching-sub-head") as HTMLElement;
    const back = within(resumeHead).getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const forward = within(resumeHead).getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;
    const rail = railAfter(panel, "Continue watching");
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;

    // Middle position and 24 px from end (maxScroll = 622): both enabled on unsnapped Watching rails.
    for (const scrollLeft of [300, 598, 619]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(back.disabled).toBe(false);
      expect(forward.disabled).toBe(false);
    }
    fireEvent.click(back);
    expect(scrollBy).toHaveBeenCalledWith({ left: -470, behavior: "smooth" });

    // Within 2 px of end (620), zoom-rounded 620.5, and exact end 622.
    for (const scrollLeft of [620, 620.5, 622]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(back.disabled).toBe(false);
      expect(forward.disabled).toBe(true);
    }
  });

  it("keeps small overflows (e.g. 22 px at 1280 px) scrollable in both directions", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 602, scrollWidth: 624 }));
    const live = Array.from({ length: 4 }, (_, i) =>
      makeSession({ id: `s${i}`, title: `Show ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live, resume: [] });

    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    const head = (
      await within(panel).findByRole("heading", { name: "Now playing" })
    ).closest(".watching-sub-head") as HTMLElement;
    const back = within(head).getByRole("button", {
      name: "Scroll Now playing back",
    }) as HTMLButtonElement;
    const forward = within(head).getByRole("button", {
      name: "Scroll Now playing forward",
    }) as HTMLButtonElement;
    const rail = railAfter(panel, "Now playing");

    expect(back.disabled).toBe(true);
    expect(forward.disabled).toBe(false);

    rail.scrollLeft = 22;
    fireEvent.scroll(rail);
    expect(back.disabled).toBe(false);
    expect(forward.disabled).toBe(true);
  });

  it("updates arrow visibility and disabled states on window resize and ResizeObserver", async () => {
    let clientWidth = 930;
    const scrollWidth = 776;
    let observerCb: ResizeObserverCallback | null = null;
    class FakeResizeObserver {
      constructor(cb: ResizeObserverCallback) {
        observerCb = cb;
      }
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    stubWatchingRailMetrics(() => ({ clientWidth, scrollWidth }));

    const resume = Array.from({ length: 5 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });
    expect(within(panel).queryByRole("button", { name: /Scroll Continue watching/ })).toBeNull();

    // Narrow panel via ResizeObserver -> arrows appear.
    clientWidth = 610;
    act(() => {
      observerCb?.([], {} as ResizeObserver);
    });
    const back = within(panel).getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const forward = within(panel).getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;
    expect(back.disabled).toBe(true);
    expect(forward.disabled).toBe(false);

    // Widen window back -> arrows disappear.
    clientWidth = 930;
    fireEvent(window, new Event("resize"));
    expect(within(panel).queryByRole("button", { name: /Scroll Continue watching/ })).toBeNull();
  });

  it("updates arrows when items are added or removed and preserves scrollLeft on reorder refresh", async () => {
    stubWatchingRailMetrics((rail) => {
      const count = rail.querySelectorAll("figure").length;
      return { clientWidth: 610, scrollWidth: 28 + count * 152 };
    });

    const initialResume = Array.from({ length: 2 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume: initialResume });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <WatchingPanel role="requester" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const panelHeading = await screen.findByRole("heading", { name: /^Watching/ });
    const panel = panelHeading.closest("section") as HTMLElement;
    await within(panel).findByRole("heading", { name: "Continue watching" });
    expect(within(panel).queryByRole("button", { name: /Scroll Continue watching/ })).toBeNull();

    // 10 s poll adds more cards -> overflows and arrows appear.
    const eightResume = Array.from({ length: 8 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume: eightResume });
    await act(async () => {
      await client.refetchQueries({ queryKey: ["watching"] });
    });

    const forward = await within(panel).findByRole("button", {
      name: "Scroll Continue watching forward",
    });
    expect((forward as HTMLButtonElement).disabled).toBe(false);

    // User scrolls partway, then a poll reorders cards: scrollLeft must not reset.
    const rail = railAfter(panel, "Continue watching");
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;
    rail.scrollLeft = 300;
    fireEvent.scroll(rail);

    const reordered = [...eightResume].reverse();
    stubWatching({ configured: true, linked: true, live: [], resume: reordered });
    await client.refetchQueries({ queryKey: ["watching"] });
    await waitFor(() => {
      const firstCaption = within(rail).getAllByRole("figure")[0].querySelector("figcaption");
      expect(firstCaption?.textContent).toBe("Film 8");
    });

    expect(rail.scrollLeft).toBe(300);
    expect(scrollBy).not.toHaveBeenCalled();

    // Poll shrinks back to 2 cards -> arrows disappear.
    stubWatching({ configured: true, linked: true, live: [], resume: initialResume });
    await client.refetchQueries({ queryKey: ["watching"] });
    await waitFor(() => {
      expect(within(rail).getAllByRole("figure")).toHaveLength(2);
      expect(
        within(panel).queryAllByRole("button", { name: /Scroll Continue watching/ }),
      ).toHaveLength(0);
    });
  });

  it("provides focusable arrow buttons for unlinked cards without adding tabIndex to figures", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 920 }));
    const live = Array.from({ length: 5 }, (_, i) =>
      makeSession({ id: `s${i}`, title: `Live ${i + 1}` }),
    );
    const resume = Array.from({ length: 6 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Unlinked ${i + 1}`, jellyfin_url: null }),
    );
    stubWatching({ configured: true, linked: true, live, resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });

    for (const headingName of ["Now playing", "Continue watching"]) {
      const rail = railAfter(panel, headingName);
      const scrollBy = vi.fn();
      rail.scrollBy = scrollBy;
      const figures = within(rail).getAllByRole("figure");
      for (const fig of figures) {
        expect(fig.getAttribute("tabindex")).toBeNull();
      }
      const forward = within(panel).getByRole("button", {
        name: `Scroll ${headingName} forward`,
      }) as HTMLButtonElement;
      expect(forward.disabled).toBe(false);
      fireEvent.click(forward);
      expect(scrollBy).toHaveBeenCalledWith({ left: 470, behavior: "smooth" });
    }
  });

  it("reserves a fixed 32 px border-box height on .watching-sub-head so headings never jump", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    const block = (selector: string) => {
      const start = css.indexOf(`${selector} {`);
      expect(start).toBeGreaterThan(-1);
      return css.slice(start, css.indexOf("}", start));
    };
    const subHead = block(".watching-sub-head");
    expect(subHead).toMatch(/height:\s*32px/);
    expect(subHead).toMatch(/padding:\s*0 14px/);
    expect(block(".watching-sub")).toMatch(/padding:\s*0/);
    expect(block(".watching-rail")).toMatch(/padding-top:\s*6px/);
  });

  it("disables scroll-snap-type on .posters.watching-rail after .posters.discover-rail while Discover keeps snapping", async () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    const discoverStart = css.indexOf(".posters.discover-rail {");
    const watchingStart = css.indexOf(".posters.watching-rail {");
    expect(discoverStart).toBeGreaterThan(-1);
    expect(watchingStart).toBeGreaterThan(discoverStart);

    const discoverBlock = css.slice(discoverStart, css.indexOf("}", discoverStart));
    const watchingBlock = css.slice(watchingStart, css.indexOf("}", watchingStart));
    expect(discoverBlock).toMatch(/scroll-snap-type:\s*x proximity/);
    expect(watchingBlock).toMatch(/scroll-snap-type:\s*none/);

    const resume = Array.from({ length: 4 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });
    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });
    const rail = railAfter(panel, "Continue watching");
    expect(rail.classList.contains("posters")).toBe(true);
    expect(rail.classList.contains("watching-rail")).toBe(true);
  });

  it("uses whole-card steps on Watching rails when layout sizes are present", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 1232 }));
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({ id: `r${i}`, title: `Film ${i + 1}` }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    const head = (
      await within(panel).findByRole("heading", { name: "Continue watching" })
    ).closest(".watching-sub-head") as HTMLElement;
    const forward = within(head).getByRole("button", {
      name: "Scroll Continue watching forward",
    });
    const rail = railAfter(panel, "Continue watching");
    mockWatchingCardRects(rail, { clientWidth: 610 });

    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;

    // Normal step is 610 - 140 = 470 -> Math.floor(470 / 152) * 152 = 456.
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenCalledWith({ left: 456, behavior: "smooth" });
  });

  it("scrolls a partially clipped card into view plus 14 px on keyboard focus (:focus-visible), clamped to ends", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 1232 }));
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({
        id: `r${i}`,
        title: `Film ${i + 1}`,
        jellyfin_url: `https://silo.example.test/item/r${i}`,
      }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    const head = (
      await within(panel).findByRole("heading", { name: "Continue watching" })
    ).closest(".watching-sub-head") as HTMLElement;
    const back = within(head).getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const forward = within(head).getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;
    const rail = railAfter(panel, "Continue watching");
    mockWatchingCardRects(rail, { clientWidth: 610 });

    const links = Array.from(rail.querySelectorAll("a"));
    expect(links).toHaveLength(8);
    for (const link of links) {
      vi.spyOn(link, "matches").mockImplementation((sel) => sel === ":focus-visible");
    }

    // Fully visible card at scrollLeft = 0 does not move the row.
    rail.scrollLeft = 0;
    fireEvent.scroll(rail);
    fireEvent.focus(links[1]);
    expect(rail.scrollLeft).toBe(0);

    // Card 6 clipped on the right at scrollLeft = 387 (relLeft 539, relRight 679 vs 610):
    // scrolls by (679 - 610) + 14 = 83 -> 470.
    rail.scrollLeft = 387;
    fireEvent.scroll(rail);
    fireEvent.focus(links[6]);
    expect(rail.scrollLeft).toBe(470);
    expect(back.disabled).toBe(false);
    expect(forward.disabled).toBe(false);

    // Card 7 near the right end at scrollLeft = 470 (relRight 748 vs 610):
    // 470 + 138 + 14 = 622, clamped to maxScroll = 622 and disables forward.
    fireEvent.focus(links[7]);
    expect(rail.scrollLeft).toBe(622);
    expect(forward.disabled).toBe(true);

    // Card 1 clipped on the left at scrollLeft = 235 (relLeft -69 vs 0):
    // scrolls by -(69 + 14) = -83 -> 152.
    rail.scrollLeft = 235;
    fireEvent.scroll(rail);
    fireEvent.focus(links[1]);
    expect(rail.scrollLeft).toBe(152);
    expect(back.disabled).toBe(false);

    // Card 0 clipped on the left near start at scrollLeft = 50 (relLeft -36 vs 0):
    // 50 - 36 - 14 = 0, clamped to 0 and disables back.
    rail.scrollLeft = 50;
    fireEvent.scroll(rail);
    fireEvent.focus(links[0]);
    expect(rail.scrollLeft).toBe(0);
    expect(back.disabled).toBe(true);
  });

  it("scrolls a card flush with either edge on keyboard focus, but not one with 14 px free", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 1232 }));
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({
        id: `r${i}`,
        title: `Film ${i + 1}`,
        jellyfin_url: `https://silo.example.test/item/r${i}`,
      }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    const head = (
      await within(panel).findByRole("heading", { name: "Continue watching" })
    ).closest(".watching-sub-head") as HTMLElement;
    const back = within(head).getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const forward = within(head).getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;
    const rail = railAfter(panel, "Continue watching");
    mockWatchingCardRects(rail, { clientWidth: 610 });

    const links = Array.from(rail.querySelectorAll("a"));
    for (const link of links) {
      vi.spyOn(link, "matches").mockImplementation((sel) => sel === ":focus-visible");
    }

    // Card 0 at scrollLeft = 0 has 14 px free on the left edge -> does not scroll.
    rail.scrollLeft = 0;
    fireEvent.scroll(rail);
    fireEvent.focus(links[0]);
    expect(rail.scrollLeft).toBe(0);

    // Card 3 at scrollLeft = 0 is flush with the right edge (relRight 610 === clientWidth 610):
    // scrolls by 14 px so the focus outline is not clipped, and re-focusing with 14 px free is a no-op.
    fireEvent.focus(links[3]);
    expect(rail.scrollLeft).toBe(14);
    expect(back.disabled).toBe(false);
    expect(forward.disabled).toBe(false);
    fireEvent.focus(links[3]);
    expect(rail.scrollLeft).toBe(14);

    // Card 7 at scrollLeft = 622 (maxScroll) has 14 px free on the right edge -> does not scroll.
    rail.scrollLeft = 622;
    fireEvent.scroll(rail);
    fireEvent.focus(links[7]);
    expect(rail.scrollLeft).toBe(622);

    // Card 4 at scrollLeft = 622 is flush with the left edge (relLeft 0 === 0):
    // scrolls left by 14 px to 608, and re-focusing with 14 px free is a no-op.
    fireEvent.focus(links[4]);
    expect(rail.scrollLeft).toBe(608);
    expect(back.disabled).toBe(false);
    expect(forward.disabled).toBe(false);
    fireEvent.focus(links[4]);
    expect(rail.scrollLeft).toBe(608);

    // 4 px clearance threshold on both edges: 3 px free still scrolls to 14 px pad, 4 px free does not.
    rail.scrollLeft = 3;
    fireEvent.scroll(rail);
    fireEvent.focus(links[3]);
    expect(rail.scrollLeft).toBe(14);

    rail.scrollLeft = 4;
    fireEvent.scroll(rail);
    fireEvent.focus(links[3]);
    expect(rail.scrollLeft).toBe(4);

    rail.scrollLeft = 619;
    fireEvent.scroll(rail);
    fireEvent.focus(links[4]);
    expect(rail.scrollLeft).toBe(608);

    rail.scrollLeft = 618;
    fireEvent.scroll(rail);
    fireEvent.focus(links[4]);
    expect(rail.scrollLeft).toBe(618);
  });

  it("does not scroll on mouse focus (:focus-visible false) and tolerates unsupported :focus-visible", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 1232 }));
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({
        id: `r${i}`,
        title: `Film ${i + 1}`,
        jellyfin_url: `https://silo.example.test/item/r${i}`,
      }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const panel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(panel).findByRole("heading", { name: "Continue watching" });
    const rail = railAfter(panel, "Continue watching");
    mockWatchingCardRects(rail, { clientWidth: 610 });

    const links = Array.from(rail.querySelectorAll("a"));
    // Mouse press on half-visible card 6 at scrollLeft = 387: :focus-visible is false.
    vi.spyOn(links[6], "matches").mockReturnValue(false);
    rail.scrollLeft = 387;
    fireEvent.scroll(rail);
    fireEvent.focus(links[6]);
    expect(rail.scrollLeft).toBe(387);

    // Environment where :focus-visible throws SyntaxError / DOMException.
    vi.spyOn(links[7], "matches").mockImplementation(() => {
      throw new DOMException("Unsupported selector", "SyntaxError");
    });
    expect(() => fireEvent.focus(links[7])).not.toThrow();
    expect(rail.scrollLeft).toBe(387);
  });

  it("does not move the row when a refresh reorders cards while one has focus", async () => {
    stubWatchingRailMetrics(() => ({ clientWidth: 610, scrollWidth: 1232 }));
    const resume = Array.from({ length: 8 }, (_, i) =>
      makeResume({
        id: `r${i}`,
        title: `Film ${i + 1}`,
        jellyfin_url: `https://silo.example.test/item/r${i}`,
      }),
    );
    stubWatching({ configured: true, linked: true, live: [], resume });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <WatchingPanel role="requester" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const panelHeading = await screen.findByRole("heading", { name: /^Watching/ });
    const panel = panelHeading.closest("section") as HTMLElement;
    await within(panel).findByRole("heading", { name: "Continue watching" });

    const rail = railAfter(panel, "Continue watching");
    mockWatchingCardRects(rail, { clientWidth: 610 });
    rail.scrollLeft = 152;
    fireEvent.scroll(rail);

    // Focus card 2 (currently fully visible at [166, 306]) by keyboard.
    const focusedLink = rail.querySelectorAll("a")[2] as HTMLAnchorElement;
    vi.spyOn(focusedLink, "matches").mockImplementation((sel) => sel === ":focus-visible");
    focusedLink.focus();
    fireEvent.focus(focusedLink);
    expect(document.activeElement).toBe(focusedLink);
    expect(rail.scrollLeft).toBe(152);

    // Refresh reorders cards so the focused item moves far to the end.
    const reordered = [resume[5], resume[6], resume[7], resume[0], resume[1], resume[3], resume[4], resume[2]];
    stubWatching({ configured: true, linked: true, live: [], resume: reordered });
    await client.refetchQueries({ queryKey: ["watching"] });
    await waitFor(() => {
      const firstCaption = within(rail).getAllByRole("figure")[0].querySelector("figcaption");
      expect(firstCaption?.textContent).toBe("Film 6");
    });

    expect(rail.scrollLeft).toBe(152);
  });
});

function mockWatchingCardRects(
  rail: HTMLElement,
  { clientWidth, cardWidth = 140, gap = 12, padding = 14, railLeft = 261 }: {
    clientWidth: number;
    cardWidth?: number;
    gap?: number;
    padding?: number;
    railLeft?: number;
  },
) {
  rail.style.paddingLeft = `${padding}px`;
  rail.getBoundingClientRect = () =>
    ({
      left: railLeft,
      right: railLeft + clientWidth,
      width: clientWidth,
      top: 0,
      bottom: 200,
      height: 200,
    }) as DOMRect;
  Array.from(rail.children).forEach((card, i) => {
    const contentLeft = padding + i * (cardWidth + gap);
    (card as HTMLElement).getBoundingClientRect = () =>
      ({
        left: railLeft + contentLeft - rail.scrollLeft,
        right: railLeft + contentLeft - rail.scrollLeft + cardWidth,
        width: cardWidth,
        top: 0,
        bottom: 200,
        height: 200,
      }) as DOMRect;
  });
}
