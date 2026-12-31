import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import TitleExtras from "./extras/TitleExtras";
import type { TitleExtrasData } from "./extras/useTitleExtras";
import { fakeApi, json, type Handler } from "./test/fakeApi";

const CREDIT =
  "Cast, trailers and score from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.";

const FULL: TitleExtrasData = {
  tagline: "Nobody leaves the tower.",
  certification: { rating: "TV-MA", country: "US" },
  runtime_minutes: 52,
  genres: ["Drama"],
  score: 8.26,
  people: [
    {
      id: 9001,
      name: "Mira Testwood",
      roles: ["Creator"],
      photo_path: null,
    },
    {
      id: 9002,
      name: "Odo Samplefield",
      roles: ["Keeper Vance", "Old Vance"],
      photo_path: "/odo.jpg",
    },
    {
      id: 9003,
      name: "Ana de Testa",
      roles: [],
      photo_path: null,
    },
    { id: 9004, name: "Zed", roles: ["Guard"], photo_path: null },
  ],
  trailers: [
    {
      youtube_id: "abcdefghijk",
      name: "Official Trailer",
      kind: "trailer",
      language: null,
      thumbnail_url:
        "/api/v1/images?src=https%3A%2F%2Fi.ytimg.com%2Fvi%2Fabcdefghijk%2Fmqdefault.jpg&size=preview",
    },
    {
      youtube_id: "abc_EFG-123",
      name: "Deutscher Teaser",
      kind: "teaser",
      language: "de",
      thumbnail_url:
        "/api/v1/images?src=https%3A%2F%2Fi.ytimg.com%2Fvi%2Fabc_EFG-123%2Fmqdefault.jpg&size=preview",
    },
  ],
};

const EMPTY: TitleExtrasData = {
  tagline: null,
  certification: null,
  runtime_minutes: null,
  genres: [],
  score: null,
  people: [],
  trailers: [],
};

function renderExtras(
  handler: Handler,
  opts: { showLoading?: boolean; type?: "movie" | "series"; tmdbId?: number } = {},
) {
  const type = opts.type ?? "movie";
  const tmdbId = opts.tmdbId ?? 603;
  const api = fakeApi({
    [`GET /api/v1/discover/title/${type}/${tmdbId}/extras`]: handler,
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const utils = render(
    <QueryClientProvider client={client}>
      <TitleExtras
        type={type}
        tmdbId={tmdbId}
        showLoading={opts.showLoading}
      />
    </QueryClientProvider>,
  );
  return { ...utils, api, client };
}

function setRailMetrics(
  el: HTMLElement,
  {
    clientWidth,
    scrollWidth,
    scrollLeft = 0,
  }: { clientWidth: number; scrollWidth: number; scrollLeft?: number },
) {
  Object.defineProperty(el, "clientWidth", { configurable: true, value: clientWidth });
  Object.defineProperty(el, "scrollWidth", { configurable: true, value: scrollWidth });
  el.scrollLeft = scrollLeft;
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("TitleExtras", () => {
  it("shows people in API order with photo address, roles and initials tiles", async () => {
    const { container } = renderExtras(() => json(FULL));

    expect(await screen.findByText("Odo Samplefield")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Cast & Crew" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Trailers" })).toBeTruthy();

    const castRail = screen.getByRole("list", { name: "Cast & Crew" });
    const items = within(castRail).getAllByRole("listitem");
    expect(items).toHaveLength(4);
    // API order is kept.
    expect(items[0].textContent).toContain("Mira Testwood");
    expect(items[0].textContent).toContain("Creator");
    expect(items[1].textContent).toContain("Odo Samplefield");
    expect(items[1].textContent).toContain("Keeper Vance, Old Vance");
    expect(items[1].querySelector(".extras-name")?.getAttribute("title")).toBe(
      "Odo Samplefield",
    );
    expect(items[1].querySelector(".extras-meta")?.getAttribute("title")).toBe(
      "Keeper Vance, Old Vance",
    );

    // Photo address keeps the leading slash from photo_path.
    const img = items[1].querySelector("img.person-photo") as HTMLImageElement;
    expect(img).toBeTruthy();
    expect(img.getAttribute("src")).toBe(
      "https://image.tmdb.org/t/p/w185/odo.jpg",
    );
    expect(img.getAttribute("alt")).toBe("");
    expect(img.getAttribute("loading")).toBe("lazy");

    // No photo: initials from the first and last word, and from a single word.
    const tiles = Array.from(
      container.querySelectorAll(".person-initials"),
    ).map((el) => el.textContent);
    expect(tiles).toContain("MT");
    expect(tiles).toContain("AT");
    expect(tiles).toContain("Z");

    // Both sections are embedded panels, never .panel.mt-6.
    expect(container.querySelectorAll(".panel.mt-6")).toHaveLength(0);
    expect(container.querySelectorAll(".title-extras > section.panel")).toHaveLength(2);

    // The TMDB notice appears once, as the last element inside
    // .title-extras, below (not inside) both sections.
    const credit = screen.getByText(CREDIT);
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);
    expect(credit.closest("section")).toBeNull();
    expect(credit.parentElement).toBe(container.querySelector(".title-extras"));
    expect(credit.parentElement?.lastElementChild).toBe(credit);
  });

  it("shows a broken person photo as an initials tile", async () => {
    const { container } = renderExtras(() => json(FULL));
    await screen.findByText("Odo Samplefield");

    const img = container.querySelector("img.person-photo") as HTMLImageElement;
    expect(img).toBeTruthy();
    fireEvent.error(img);

    await waitFor(() =>
      expect(container.querySelector("img.person-photo")).toBeNull(),
    );
    const tiles = Array.from(
      container.querySelectorAll(".person-initials"),
    ).map((el) => el.textContent);
    expect(tiles).toContain("OS");
  });

  it("builds trailer links exactly, labels teasers and languages, and contacts no YouTube host", async () => {
    const { container } = renderExtras(() => json(FULL));
    await screen.findByText("Official Trailer");

    const links = Array.from(container.querySelectorAll("a"));
    expect(links).toHaveLength(2);
    expect(links[0].getAttribute("href")).toBe(
      "https://www.youtube.com/watch?v=abcdefghijk",
    );
    expect(links[0].getAttribute("target")).toBe("_blank");
    expect(links[0].getAttribute("rel")).toBe("noopener noreferrer");
    expect(links[0].textContent).toContain("Official Trailer");
    expect(links[0].textContent).toContain("Trailer · YouTube");
    expect(links[0].textContent).toContain("(opens YouTube in a new tab)");

    expect(links[1].getAttribute("href")).toBe(
      "https://www.youtube.com/watch?v=abc_EFG-123",
    );
    expect(links[1].getAttribute("target")).toBe("_blank");
    expect(links[1].getAttribute("rel")).toBe("noopener noreferrer");
    expect(links[1].textContent).toContain("Teaser · German · YouTube");

    // Thumbnails come through the image proxy as given by the API.
    const thumb = links[0].querySelector("img") as HTMLImageElement;
    expect(thumb.getAttribute("src")).toBe(FULL.trailers[0].thumbnail_url);
    expect(thumb.getAttribute("alt")).toBe("");
    expect(thumb.getAttribute("loading")).toBe("lazy");
    expect(links[0].querySelector(".trailer-play")?.textContent).toContain("▶");

    // No other href/src may mention youtube.com or ytimg.com except the
    // trailer watch link and the encoded proxy address.
    const attrs: string[] = [];
    container
      .querySelectorAll("[href], [src]")
      .forEach((el) => {
        const href = el.getAttribute("href");
        const src = el.getAttribute("src");
        if (href) attrs.push(href);
        if (src) attrs.push(src);
      });
    for (const value of attrs) {
      if (value.includes("youtube.com")) {
        expect(value).toMatch(
          /^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/,
        );
      }
      if (value.includes("ytimg.com")) {
        expect(value.startsWith("/api/v1/images?src=")).toBe(true);
      }
    }
  });

  it("shows a play tile when a trailer thumbnail fails to load", async () => {
    const { container } = renderExtras(() => json(FULL));
    await screen.findByText("Official Trailer");

    const thumbImg = container.querySelector(
      ".trailer-card img",
    ) as HTMLImageElement;
    expect(thumbImg).toBeTruthy();
    fireEvent.error(thumbImg);

    await waitFor(() =>
      expect(container.querySelectorAll(".trailer-card img")).toHaveLength(1),
    );
    const card = container.querySelector(".trailer-card");
    expect(card?.querySelector(".trailer-thumb .trailer-play")).toBeTruthy();
  });

  it("renders nothing for an empty answer, a missing key and a 404", async () => {
    const empty = renderExtras(() => json(EMPTY));
    await waitFor(() => expect(empty.container.textContent).toBe(""));
    expect(empty.container.querySelector(".title-extras")).toBeNull();
    expect(screen.queryByText(CREDIT)).toBeNull();
    cleanup();

    const missing = renderExtras(() =>
      json({ detail: "TMDB API key is not configured", code: "not_configured" }, 503),
    );
    await waitFor(() => expect(missing.container.textContent).toBe(""));
    expect(missing.container.querySelector(".title-extras")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    cleanup();

    const notFound = renderExtras(() =>
      json({ detail: "Not found", code: "not_found" }, 404),
    );
    await waitFor(() => expect(notFound.container.textContent).toBe(""));
    expect(notFound.container.querySelector(".title-extras")).toBeNull();
  });

  it("hides a section with no people or no trailers and still shows the notice once below the sections", async () => {
    const castOnly = renderExtras(() =>
      json({ ...FULL, trailers: [] }),
    );
    await screen.findByText("Odo Samplefield");
    expect(screen.queryByRole("heading", { name: "Trailers" })).toBeNull();
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);
    expect(screen.getByText(CREDIT).closest("section")).toBeNull();
    cleanup();

    const trailersOnly = renderExtras(() =>
      json({ ...FULL, people: [] }),
    );
    await screen.findByText("Official Trailer");
    expect(screen.queryByRole("heading", { name: "Cast & Crew" })).toBeNull();
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);
  });

  it("shows grey cards on first load by default, and nothing with showLoading false", () => {
    const first = renderExtras(() => new Promise<Response>(() => {}));
    expect(screen.getByRole("heading", { name: "Cast & Crew" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Trailers" })).toBeTruthy();
    const greyRails = first.container.querySelectorAll(
      '.extras-rail[aria-hidden="true"]',
    );
    expect(greyRails).toHaveLength(2);
    expect(
      first.container.querySelectorAll(".person-card").length,
    ).toBeGreaterThan(0);
    // The notice is already there while the grey rows load, in the same
    // place it will have after loading, so the rows reserve its height.
    const greyCredit = screen.getAllByText(CREDIT);
    expect(greyCredit).toHaveLength(1);
    expect(greyCredit[0].closest("section")).toBeNull();
    expect(greyCredit[0].parentElement?.lastElementChild).toBe(greyCredit[0]);
    cleanup();

    const second = renderExtras(() => new Promise<Response>(() => {}), {
      showLoading: false,
    });
    expect(second.container.textContent).toBe("");
    expect(second.container.querySelector(".title-extras")).toBeNull();
    expect(screen.queryByText(CREDIT)).toBeNull();
  });

  it("shows an error panel with Retry on 502, and Retry loads the rows (also with showLoading false)", async () => {
    let attempt = 0;
    let resolveSecond: ((r: Response) => void) | null = null;
    const { container } = renderExtras(
      () => {
        attempt += 1;
        if (attempt === 1) {
          return json({ detail: "TMDB is down", code: "network" }, 502);
        }
        return new Promise<Response>((resolve) => {
          resolveSecond = resolve;
        });
      },
      { showLoading: false },
    );

    await waitFor(() =>
      expect(screen.getByText(/Couldn't load cast and trailers\./)).toBeTruthy(),
    );
    expect(screen.queryByText(CREDIT)).toBeNull();
    const panel = container.querySelector("section.panel");
    expect(panel).toBeTruthy();
    expect(panel?.classList.contains("mt-6")).toBe(false);
    expect(container.querySelector(".title-extras")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    // While the retry is in flight the grey rows show, even though
    // showLoading is false: this retry follows an error.
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Cast & Crew" })).toBeTruthy(),
    );
    expect(screen.getByRole("heading", { name: "Trailers" })).toBeTruthy();
    expect(
      container.querySelector('.extras-rail[aria-hidden="true"]'),
    ).toBeTruthy();
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);

    resolveSecond!(json(FULL));
    expect(await screen.findByRole("heading", { name: "Cast & Crew" })).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByText("Odo Samplefield")).toBeTruthy(),
    );
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("keeps loaded data on screen when a later reload fails", async () => {
    let fail = false;
    const { client } = renderExtras(() =>
      fail
        ? json({ detail: "TMDB is down", code: "network" }, 502)
        : json(FULL),
    );
    await screen.findByText("Odo Samplefield");

    fail = true;
    await client.refetchQueries({
      queryKey: ["title-extras", "movie", 603],
    });
    // Wait until the failed reload has reached the page, not just the cache:
    // waitFor flushes the re-render, so a component that swapped the rows
    // for the error panel cannot pass on the stale DOM.
    await waitFor(() =>
      expect(
        client.getQueryState(["title-extras", "movie", 603])?.errorUpdateCount,
      ).toBe(1),
    );

    expect(screen.getByText("Odo Samplefield")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Cast & Crew" })).toBeTruthy();
    expect(screen.queryByText(/Couldn't load cast and trailers\./)).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("shows rail arrows only when a row overflows, disabled at the ends, and slides on click", async () => {
    const { container } = renderExtras(() => json(FULL));
    await screen.findByText("Odo Samplefield");

    const castRail = screen.getByRole("list", { name: "Cast & Crew" });
    // Short row: no arrows.
    setRailMetrics(castRail, { clientWidth: 1200, scrollWidth: 600, scrollLeft: 0 });
    fireEvent.scroll(castRail);
    expect(
      screen.queryByRole("button", { name: "Scroll Cast & Crew forward" }),
    ).toBeNull();
    expect(castRail.getAttribute("tabindex")).toBeNull();

    // Overflowing row: arrows appear in the header, back disabled at start.
    setRailMetrics(castRail, { clientWidth: 500, scrollWidth: 1200, scrollLeft: 0 });
    fireEvent.scroll(castRail);
    const back = await screen.findByRole("button", {
      name: "Scroll Cast & Crew back",
    });
    const forward = screen.getByRole("button", {
      name: "Scroll Cast & Crew forward",
    });
    expect((back as HTMLButtonElement).disabled).toBe(true);
    expect((forward as HTMLButtonElement).disabled).toBe(false);
    expect(castRail.getAttribute("tabindex")).toBe("0");

    const scrollBy = vi.fn();
    (castRail as HTMLElement).scrollBy = scrollBy;
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 360, behavior: "smooth" });

    // At the end: forward disabled, back enabled.
    setRailMetrics(castRail, { clientWidth: 500, scrollWidth: 1200, scrollLeft: 700 });
    fireEvent.scroll(castRail);
    await waitFor(() =>
      expect((forward as HTMLButtonElement).disabled).toBe(true),
    );
    expect((back as HTMLButtonElement).disabled).toBe(false);

    // The arrows live in the section header, not inside the rail.
    const section = castRail.closest("section") as HTMLElement;
    expect(within(section).getByRole("button", { name: "Scroll Cast & Crew back" })).toBeTruthy();
    expect(container.querySelector(".title-extras")).toBeTruthy();
  });

  it("does not make the trailers rail focusable itself", async () => {
    renderExtras(() => json(FULL));
    await screen.findByText("Official Trailer");

    const trailersRail = screen.getByRole("list", { name: "Trailers" });
    setRailMetrics(trailersRail, { clientWidth: 500, scrollWidth: 1200, scrollLeft: 0 });
    fireEvent.scroll(trailersRail);

    expect(
      await screen.findByRole("button", { name: "Scroll Trailers forward" }),
    ).toBeTruthy();
    expect(trailersRail.getAttribute("tabindex")).toBeNull();
  });

  it("keeps the TMDB notice after Cast & Crew is closed", async () => {
    renderExtras(() => json(FULL));
    await screen.findByText("Odo Samplefield");
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);

    await userEvent.click(
      screen.getByRole("button", { name: /Cast & Crew/ }),
    );

    await waitFor(() =>
      expect(
        screen.queryByRole("list", { name: "Cast & Crew" }),
      ).toBeNull(),
    );
    expect(screen.getByRole("list", { name: "Trailers" })).toBeTruthy();
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);
    expect(screen.getByText(CREDIT).closest("section")).toBeNull();
  });

  it("retries a person photo when photo_path changes after a failure", async () => {
    let photoPath = "/odo.jpg";
    const { container, client } = renderExtras(() =>
      json({
        ...FULL,
        people: [{ ...FULL.people[1], photo_path: photoPath }],
        trailers: [],
      }),
    );
    await screen.findByText("Odo Samplefield");
    const img = container.querySelector(
      "img.person-photo",
    ) as HTMLImageElement;
    expect(img.getAttribute("src")).toBe(
      "https://image.tmdb.org/t/p/w185/odo.jpg",
    );

    fireEvent.error(img);
    await waitFor(() =>
      expect(container.querySelector("img.person-photo")).toBeNull(),
    );
    expect(container.querySelector(".person-initials")?.textContent).toBe("OS");

    photoPath = "/vance.jpg";
    await client.refetchQueries({
      queryKey: ["title-extras", "movie", 603],
    });

    await waitFor(() =>
      expect(
        container.querySelector("img.person-photo")?.getAttribute("src"),
      ).toBe("https://image.tmdb.org/t/p/w185/vance.jpg"),
    );
    expect(container.querySelector(".person-initials")).toBeNull();
  });

  it("retries a trailer thumbnail when thumbnail_url changes after a failure", async () => {
    let thumbnail = FULL.trailers[0].thumbnail_url;
    const { container, client } = renderExtras(() =>
      json({
        ...FULL,
        people: [],
        trailers: [{ ...FULL.trailers[0], thumbnail_url: thumbnail }],
      }),
    );
    await screen.findByText("Official Trailer");
    const img = container.querySelector(
      ".trailer-card img",
    ) as HTMLImageElement;
    expect(img.getAttribute("src")).toBe(thumbnail);

    fireEvent.error(img);
    await waitFor(() =>
      expect(container.querySelector(".trailer-card img")).toBeNull(),
    );

    thumbnail =
      "/api/v1/images?src=https%3A%2F%2Fi.ytimg.com%2Fvi%2Fxyz_EFG-987%2Fmqdefault.jpg&size=preview";
    await client.refetchQueries({
      queryKey: ["title-extras", "movie", 603],
    });

    await waitFor(() =>
      expect(
        container.querySelector(".trailer-card img")?.getAttribute("src"),
      ).toBe(thumbnail),
    );
  });

  it("does not ask again within the hour when remounted with the same client", async () => {
    const first = renderExtras(() => json(FULL));
    await screen.findByText("Odo Samplefield");
    await waitFor(() =>
      expect(
        first.api.calls.filter((c) => c.path.endsWith("/extras")),
      ).toHaveLength(1),
    );

    first.unmount();
    render(
      <QueryClientProvider client={first.client}>
        <TitleExtras type="movie" tmdbId={603} />
      </QueryClientProvider>,
    );

    await screen.findByText("Odo Samplefield");
    expect(
      first.api.calls.filter((c) => c.path.endsWith("/extras")),
    ).toHaveLength(1);
  });

  it("moves a person card with its person when the order changes", async () => {
    let people = [FULL.people[1], FULL.people[0]];
    const { container, client } = renderExtras(() =>
      json({ ...FULL, people, trailers: [] }),
    );
    await screen.findByText("Odo Samplefield");
    const odoCard = screen
      .getByText("Odo Samplefield")
      .closest(".person-card");

    people = [FULL.people[0], FULL.people[1]];
    await client.refetchQueries({
      queryKey: ["title-extras", "movie", 603],
    });

    await waitFor(() =>
      expect(
        container.querySelectorAll(".person-card")[1]?.textContent,
      ).toContain("Odo Samplefield"),
    );
    expect(
      screen.getByText("Odo Samplefield").closest(".person-card"),
    ).toBe(odoCard);
  });

  it("styles the notice for the page ground and for a backdrop, positions the rail, and badges the play sign", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8").replace(
      /\/\*[\s\S]*?\*\//g,
      "",
    );
    const rules = [
      ...css.matchAll(/(?:^|\n)([^\s@{}][^{}]*)\{([^{}]*)\}/g),
    ].flatMap(([, selectors, body]) =>
      selectors.split(",").map((selector) => ({
        selector: selector.trim(),
        body,
      })),
    );
    const base = rules.filter((r) => r.selector === ".extras-credit");
    const overBackdrop = rules.filter(
      (r) => r.selector === ".title-backdrop ~ .title-body .extras-credit",
    );

    expect(base).toHaveLength(1);
    expect(base[0].body).toContain("margin: 0;");
    expect(base[0].body).toContain("color: var(--text-muted);");

    expect(overBackdrop).toHaveLength(1);
    expect(overBackdrop[0].body).toContain("background: var(--paper);");
    expect(overBackdrop[0].body).toContain("border: 1px solid var(--rule);");
    expect(overBackdrop[0].body).toContain("color: var(--text-muted);");

    // The row itself is the positioned ancestor for hidden text in any
    // card, so sr-only text cannot escape the rail's overflow clip and
    // widen the page (preview at 1280/1600 px). Filtering by the exact
    // selector means removing that one declaration fails this test.
    const rail = rules.filter((r) => r.selector === ".extras-rail");
    expect(rail).toHaveLength(1);
    expect(rail[0].body).toContain("position: relative;");

    const play = rules.filter((r) => r.selector === ".trailer-play");
    expect(play).toHaveLength(1);
    expect(play[0].body).toContain("border-radius: 50%;");
    expect(play[0].body).toContain("background: rgba(0, 0, 0, 0.5);");
    expect(play[0].body).toContain("color: #ffffff;");

    // The trailer focus ring rule is untouched by the positioned rail.
    const focus = rules.filter(
      (r) => r.selector === ".trailer-card a:focus-visible",
    );
    expect(focus).toHaveLength(1);
    expect(focus[0].body).toContain("box-shadow: var(--focus-ring);");
  });
});
