import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, json, type Handler } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const CREDIT =
  "Cast, trailers and score from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.";

const FULL = {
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
      roles: ["Keeper Vance"],
      photo_path: "/odo.jpg",
    },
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
  ],
};

function previewTitle() {
  return {
    tmdb_id: 42,
    type: "movie",
    name: "Dune",
    year: 2021,
    overview: "An overview of this title.",
    poster_path: "/post.jpg",
    seasons: [],
    in_library: null,
    requested: false,
    origin_country: "US",
  };
}

function episode(season: number, number: number) {
  return {
    id: season * 100 + number,
    season_number: season,
    episode_number: number,
    name: `Episode name ${season}x${number}`,
    absolute_no: null,
    air_date: "2022-02-18",
    monitored: true,
    file_id: null,
    download_id: null,
  };
}

const severance = {
  id: 7,
  type: "series",
  tmdb_id: 95396,
  tvdb_id: 371980,
  imdb_id: "tt11280740",
  name: "Severance",
  year: 2022,
  overview: "Mark leads a team of office workers.",
  poster_path: "/sev.jpg",
  poster_url:
    "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fsev.jpg&size=preview",
  backdrop_url: null,
  status: "downloading",
  monitored: true,
  tags: ["drama"],
  added_at: "2026-01-01T00:00:00Z",
  series_type: "standard",
  origin_country: "US",
  seasons: [
    {
      id: 2,
      season_number: 1,
      monitored: true,
      size_bytes: 0,
      episodes: [episode(1, 1)],
    },
  ],
  in_cinemas_at: null,
  digital_release_at: null,
  physical_release_at: null,
  minimum_availability: "released",
  available: true,
  available_on: null,
  jellyfin_url: null,
  jellyfin_item_id: null,
  watched_by: [],
};

const arrival = {
  ...severance,
  id: 8,
  type: "movie",
  tmdb_id: 603,
  name: "Arrival",
  year: 2016,
  overview: "A linguist works with the military.",
  poster_path: null,
  poster_url: null,
  backdrop_url: null,
  status: "available",
  tags: [],
  seasons: [],
  series_type: null,
};

function setViewportWidth(width: number) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => {
      const m = query.match(/max-width:\s*(\d+)px/);
      if (!m) {
        return {
          matches: false,
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
        };
      }
      return {
        matches: width <= Number(m[1]),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      };
    }),
  );
}

function renderApp(
  url: string,
  extraApi: Record<string, Handler>,
  role = "viewer",
) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () =>
      json({ id: 1, name: "alice", role, auth_source: "local" }),
    ...extraApi,
  });
  return {
    ...render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    ),
    api,
    client,
  };
}

function extrasCalls(api: { calls: Array<{ path: string }> }, path: string) {
  return api.calls.filter((c) => c.path === path).length;
}

function deferredExtras() {
  let resolveExtras: (r: Response) => void = () => {};
  const handler: Handler = () =>
    new Promise<Response>((resolve) => {
      resolveExtras = resolve;
    });
  return {
    handler,
    resolve: (body: unknown) => resolveExtras(json(body)),
  };
}

beforeEach(() => {
  localStorage.clear();
  setViewportWidth(1024);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.title = "";
  window.history.replaceState(null, "", "/");
});

describe("extras on the preview page", () => {
  it("shows the heading and Request button while extras are still open, makes one extras request, and puts the rows after the Request panel", async () => {
    const extras = deferredExtras();
    const { api } = renderApp(
      "/discover/movie/42",
      {
        "GET /api/v1/discover/title/movie/42": () => json(previewTitle()),
        "GET /api/v1/discover/title/movie/42/extras": extras.handler,
      },
      "requester",
    );

    // The page does not wait for extras.
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { level: 2, name: "Dune" }),
      ).toBeTruthy(),
    );
    expect(screen.getByRole("button", { name: "Request" })).toBeTruthy();
    expect(screen.getByText("An overview of this title.")).toBeTruthy();

    // No grey rows on the preview while loading, and so no notice yet.
    expect(screen.queryByRole("heading", { name: "Cast & Crew" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Trailers" })).toBeNull();
    expect(screen.queryByText(CREDIT)).toBeNull();

    await waitFor(() =>
      expect(
        extrasCalls(api, "/api/v1/discover/title/movie/42/extras"),
      ).toBe(1),
    );

    extras.resolve(FULL);

    expect(await screen.findByRole("heading", { name: "Cast & Crew" })).toBeTruthy();
    expect(await screen.findByText("Odo Samplefield")).toBeTruthy();
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);
    expect(screen.getByText(CREDIT).closest("section")).toBeNull();

    // The rows come after the Request panel in document order.
    const requestHeading = screen.getByRole("heading", { name: "Request" });
    const castHeading = screen.getByRole("heading", { name: "Cast & Crew" });
    expect(
      requestHeading.compareDocumentPosition(castHeading) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Facts and rows shared the one request.
    expect(
      extrasCalls(api, "/api/v1/discover/title/movie/42/extras"),
    ).toBe(1);
  });

  it("leaves the rest of the preview page working when extras fail with 502", async () => {
    const { api } = renderApp(
      "/discover/movie/42",
      {
        "GET /api/v1/discover/title/movie/42": () => json(previewTitle()),
        "GET /api/v1/discover/title/movie/42/extras": () =>
          json({ detail: "TMDB is down", code: "network" }, 502),
      },
      "requester",
    );

    await waitFor(() =>
      expect(
        screen.getByRole("heading", { level: 2, name: "Dune" }),
      ).toBeTruthy(),
    );
    expect(screen.getByRole("button", { name: "Request" })).toBeTruthy();

    expect(
      await screen.findByText(/Couldn't load cast and trailers\./),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Request" })).toBeTruthy();
    expect(
      screen.getByRole("heading", { level: 2, name: "Dune" }),
    ).toBeTruthy();
    expect(
      extrasCalls(api, "/api/v1/discover/title/movie/42/extras"),
    ).toBe(1);
  });
});

describe("extras on the title page", () => {
  it("shows the heading and seasons while extras are still open, with grey rows, and makes one extras request", async () => {
    const extras = deferredExtras();
    const { api, container } = renderApp(
      "/titles/7",
      {
        "GET /api/v1/titles/7": () => json(severance),
        "GET /api/v1/discover/title/series/95396/extras": extras.handler,
      },
      "admin",
    );

    await waitFor(() =>
      expect(
        screen.getByRole("heading", { level: 2, name: "Severance" }),
      ).toBeTruthy(),
    );
    expect(
      screen.getByText("Mark leads a team of office workers."),
    ).toBeTruthy();
    // Seasons are already there while extras load.
    expect(screen.getByRole("region", { name: "Season 1" })).toBeTruthy();

    // Grey rows on the title page while loading, with the notice already
    // in its loaded place below them.
    expect(screen.getByRole("heading", { name: "Cast & Crew" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Trailers" })).toBeTruthy();
    expect(
      container.querySelectorAll('.extras-rail[aria-hidden="true"]'),
    ).toHaveLength(2);
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);

    await waitFor(() =>
      expect(
        extrasCalls(api, "/api/v1/discover/title/series/95396/extras"),
      ).toBe(1),
    );
  });

  it("puts Cast & Crew before Details and keeps .panel.mt-6 as exactly Details, File, Releases, History", async () => {
    renderApp(
      "/titles/8",
      {
        "GET /api/v1/titles/8": () => json(arrival),
        "GET /api/v1/discover/title/movie/603/extras": () => json(FULL),
      },
      "admin",
    );

    expect(await screen.findByText("Odo Samplefield")).toBeTruthy();

    const castHeading = screen.getByRole("heading", { name: "Cast & Crew" });
    const detailsHeading = screen.getByRole("heading", { name: "Details" });
    expect(
      castHeading.compareDocumentPosition(detailsHeading) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    const sections = document.querySelectorAll(".panel.mt-6");
    const titles: string[] = [];
    sections.forEach((section) => {
      const btn = section.querySelector(".collapsible-head");
      if (btn) {
        const h2 = btn.querySelector("h2");
        titles.push(h2?.textContent?.trim() ?? "");
      }
    });
    expect(titles).toEqual(["Details", "File", "Releases", "History"]);
    // The extras sections themselves are not .panel.mt-6.
    expect(
      document.querySelector(".title-extras")?.querySelectorAll(".panel.mt-6"),
    ).toHaveLength(0);
    // The notice is once, below both sections, and outside them.
    expect(screen.getAllByText(CREDIT)).toHaveLength(1);
    expect(screen.getByText(CREDIT).closest("section")).toBeNull();
    expect(
      screen.getByText(CREDIT).parentElement?.lastElementChild,
    ).toBe(screen.getByText(CREDIT));
  });

  it("leaves the rest of the title page working when extras fail with 502", async () => {
    renderApp(
      "/titles/8",
      {
        "GET /api/v1/titles/8": () => json(arrival),
        "GET /api/v1/discover/title/movie/603/extras": () =>
          json({ detail: "TMDB is down", code: "network" }, 502),
      },
      "admin",
    );

    await waitFor(() =>
      expect(
        screen.getByRole("heading", { level: 2, name: "Arrival" }),
      ).toBeTruthy(),
    );
    expect(
      await screen.findByText(/Couldn't load cast and trailers\./),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { level: 2, name: "Arrival" }),
    ).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Details" })).toBeTruthy();
    expect(
      screen.getByText("A linguist works with the military."),
    ).toBeTruthy();
  });
});
