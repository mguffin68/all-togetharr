import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
  return {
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
}

function railAfter(panel: HTMLElement, headingName: string): HTMLElement {
  const heading = within(panel).getByRole("heading", { name: headingName });
  return heading.nextElementSibling as HTMLElement;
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
  it("shows Now playing then Continue watching for a manager, with a System link", async () => {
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

    const system = within(panel).getByRole("link", { name: "System" });
    expect(system.getAttribute("href")).toBe("/system");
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

  it("gives a linked manager the System heading link and a linked requester none", async () => {
    stubWatching({ configured: true, linked: true, live: [], resume: [] });
    const managerPanel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await within(managerPanel).findByText("Nothing in progress.");
    const managerHeading = within(managerPanel).getByRole("heading", { level: 2 });
    const system = within(managerHeading).getByRole("link", { name: "System" });
    expect(system.getAttribute("href")).toBe("/system");

    cleanup();
    stubWatching({ configured: true, linked: true, live: [], resume: [] });
    const requesterPanel = await renderWatchingPanel(<WatchingPanel role="requester" />);
    await within(requesterPanel).findByText("Nothing in progress.");
    const requesterHeading = within(requesterPanel).getByRole("heading", { level: 2 });
    expect(within(requesterHeading).queryByRole("link")).toBeNull();
  });

  it("keeps System in the heading for a manager when the request errors", async () => {
    stubWatching({ detail: "Jellyfin: unreachable" }, 502);
    const panel = await renderWatchingPanel(<WatchingPanel role="manager" />);
    await screen.findByRole("alert");
    const heading = within(panel).getByRole("heading", { level: 2 });
    const system = within(heading).getByRole("link", { name: "System" });
    expect(system.getAttribute("href")).toBe("/system");
  });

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
