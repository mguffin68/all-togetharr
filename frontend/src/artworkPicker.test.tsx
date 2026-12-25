import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ArtworkPickerDialog, { type ArtworkResponse } from "./components/ArtworkPickerDialog";
import App from "./App";
import { fakeApi, healthy, json, type FakeRequest } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };

const FANART_POSTER = {
  source: "fanart",
  url: "https://fanart.tv/fanart/movies/603/movieposter/1/a.jpg",
  thumb_url: "https://fanart.tv/fanart/movies/603/movieposter/1/a.jpg",
  proxy_thumb_url: "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmovieposter%2F1%2Fa.jpg&size=preview",
  proxy_url: "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmovieposter%2F1%2Fa.jpg&size=full",
  lang: "en",
  likes: 100,
  width: 500,
  height: 750,
};

const TMDB_POSTER = {
  source: "tmdb",
  url: "https://image.tmdb.org/t/p/original/b.jpg",
  thumb_url: "https://image.tmdb.org/t/p/w342/b.jpg",
  proxy_thumb_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fb.jpg&size=preview",
  proxy_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Foriginal%2Fb.jpg&size=full",
  lang: "en",
  likes: 50,
  width: 500,
  height: 750,
};

const TMDB_POSTER_NO_TEXT = {
  source: "tmdb",
  url: "https://image.tmdb.org/t/p/original/c.jpg",
  thumb_url: "https://image.tmdb.org/t/p/w342/c.jpg",
  proxy_thumb_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fc.jpg&size=preview",
  proxy_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Foriginal%2Fc.jpg&size=full",
  lang: null,
  likes: 10,
  width: 500,
  height: 750,
};

const FANART_BACKGROUND = {
  source: "fanart",
  url: "https://fanart.tv/fanart/movies/603/moviebackground/1/bg.jpg",
  thumb_url: "https://fanart.tv/fanart/movies/603/moviebackground/1/bg.jpg",
  proxy_thumb_url: "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmoviebackground%2F1%2Fbg.jpg&size=preview",
  proxy_url: "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmoviebackground%2F1%2Fbg.jpg&size=full",
  lang: "en",
  likes: 80,
  width: 1280,
  height: 720,
};

const TMDB_BACKGROUND = {
  source: "tmdb",
  url: "https://image.tmdb.org/t/p/original/bg.jpg",
  thumb_url: "https://image.tmdb.org/t/p/w780/bg.jpg",
  proxy_thumb_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw780%2Fbg.jpg&size=preview",
  proxy_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Foriginal%2Fbg.jpg&size=full",
  lang: "en",
  likes: 40,
  width: 1280,
  height: 720,
};

function artwork(overrides: Partial<ArtworkResponse> = {}): ArtworkResponse {
  return {
    posters: [FANART_POSTER, TMDB_POSTER, TMDB_POSTER_NO_TEXT],
    backgrounds: [FANART_BACKGROUND, TMDB_BACKGROUND],
    current: {
      poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fb.jpg&size=preview",
      backdrop_url: null,
      poster_overridden: false,
      backdrop_overridden: false,
    },
    ...overrides,
  };
}

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderDialog(
  kind: "poster" | "background",
  data: ArtworkResponse,
  extra: Record<string, (req: FakeRequest) => Response> = {},
) {
  const api = fakeApi({
    "GET /api/v1/titles/7/artwork": () => json(data),
    ...extra,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={makeClient()}>
      <ArtworkPickerDialog titleId="7" kind={kind} onClose={onClose} />
    </QueryClientProvider>,
  );
  return { api, onClose };
}

function Harness({ kind }: { kind: "poster" | "background" }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Open picker</button>
      {open && <ArtworkPickerDialog titleId="7" kind={kind} onClose={() => setOpen(false)} />}
    </>
  );
}

function renderHarness(kind: "poster" | "background", data: ArtworkResponse) {
  const api = fakeApi({
    "GET /api/v1/titles/7/artwork": () => json(data),
  });
  vi.stubGlobal("fetch", api.fetchMock);
  render(
    <QueryClientProvider client={makeClient()}>
      <Harness kind={kind} />
    </QueryClientProvider>,
  );
  return { api };
}

beforeEach(() => {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "/");
});

describe("ArtworkPickerDialog — grid", () => {
  it("renders the grid from proxy_thumb_url images, lazy-loaded", async () => {
    renderDialog("poster", artwork());

    await waitFor(() => {
      expect(document.querySelectorAll(".artwork-picker-img").length).toBe(3);
    });
    const imgs = Array.from(document.querySelectorAll(".artwork-picker-img"));
    expect(imgs.length).toBe(3);
    const srcs = imgs.map((img) => img.getAttribute("src"));
    expect(srcs).toContain(FANART_POSTER.proxy_thumb_url);
    expect(srcs).toContain(TMDB_POSTER.proxy_thumb_url);
    expect(srcs).toContain(TMDB_POSTER_NO_TEXT.proxy_thumb_url);
    for (const img of imgs) {
      expect(img.getAttribute("loading")).toBe("lazy");
    }
  });

  it("shows the source small on each item", async () => {
    renderDialog("poster", artwork());

    const fanart = await screen.findByRole("button", { name: /fanart\.tv poster/ });
    expect(within(fanart).getByText("fanart.tv")).toBeTruthy();
    const tmdb = screen.getAllByRole("button", { name: /TMDB poster/ });
    expect(tmdb.length).toBe(2);
    for (const item of tmdb) {
      expect(within(item).getByText("TMDB")).toBeTruthy();
    }
  });

  it("sorts items by likes descending", async () => {
    renderDialog("poster", artwork());

    await screen.findByRole("button", { name: /fanart\.tv poster/ });
    const grid = document.querySelector(".artwork-picker-grid")!;
    const items = Array.from(grid.querySelectorAll(".artwork-picker-item"));
    expect(items[0].textContent).toContain("fanart.tv"); // 100 likes
    expect(items[1].textContent).toContain("TMDB"); // 50 likes
    expect(items[2].textContent).toContain("TMDB"); // 10 likes
  });

  it("marks the current item with a check and an outline", async () => {
    renderDialog("poster", artwork());

    await waitFor(() => {
      expect(document.querySelector(".artwork-picker-item--current")).toBeTruthy();
    });
    const current = document.querySelector(".artwork-picker-item--current")!;
    expect(within(current as HTMLElement).getByText("TMDB")).toBeTruthy();
    expect(within(current as HTMLElement).getByText("✓")).toBeTruthy();
  });

  it("filters by language, with null shown as No text", async () => {
    renderDialog("poster", artwork());

    const noText = await screen.findByRole("button", { name: "No text" });
    await waitFor(() => {
      expect(document.querySelectorAll(".artwork-picker-item").length).toBe(3);
    });
    await userEvent.click(noText);

    const grid = document.querySelector(".artwork-picker-grid")!;
    const items = grid.querySelectorAll(".artwork-picker-item");
    expect(items.length).toBe(1);
    expect(items[0].textContent).toContain("TMDB");

    await userEvent.click(screen.getByRole("button", { name: "All" }));
    expect(document.querySelectorAll(".artwork-picker-item").length).toBe(3);
  });

  it("shows the empty state with the fanart.tv hint", async () => {
    renderDialog("poster", artwork({ posters: [], backgrounds: [] }));

    expect(await screen.findByText(/No artwork found\. Add a fanart\.tv key in Settings for more choices\./)).toBeTruthy();
  });
});

describe("ArtworkPickerDialog — save", () => {
  it("selects and saves with the ORIGINAL url, not the proxy url", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/titles/7/artwork": () => json(artwork()),
      "PUT /api/v1/titles/7/artwork": (req: FakeRequest) => {
        putBody = req.body;
        return json(artwork());
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={makeClient()}>
        <ArtworkPickerDialog titleId="7" kind="poster" onClose={onClose} />
      </QueryClientProvider>,
    );

    const fanart = await screen.findByRole("button", { name: /fanart\.tv poster/ });
    await userEvent.click(fanart);

    await waitFor(() => {
      expect(putBody).toEqual({ poster_url: FANART_POSTER.url });
    });
    await waitFor(() => {
      expect(onClose).toHaveBeenCalled();
    });
  });

  it("selects a background with the ORIGINAL url", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/titles/7/artwork": () => json(artwork()),
      "PUT /api/v1/titles/7/artwork": (req: FakeRequest) => {
        putBody = req.body;
        return json(artwork());
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <ArtworkPickerDialog titleId="7" kind="background" onClose={() => {}} />
      </QueryClientProvider>,
    );

    const bg = await screen.findByRole("button", { name: /fanart\.tv background/ });
    await userEvent.click(bg);

    await waitFor(() => {
      expect(putBody).toEqual({ backdrop_url: FANART_BACKGROUND.url });
    });
  });

  it("shows the 422 detail with role=alert and keeps the dialog open", async () => {
    const api = fakeApi({
      "GET /api/v1/titles/7/artwork": () => json(artwork()),
      "PUT /api/v1/titles/7/artwork": () =>
        json({ detail: "That image is not in this title's artwork list." }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={makeClient()}>
        <ArtworkPickerDialog titleId="7" kind="poster" onClose={onClose} />
      </QueryClientProvider>,
    );

    const fanart = await screen.findByRole("button", { name: /fanart\.tv poster/ });
    await userEvent.click(fanart);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("That image is not in this title's artwork list.");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("reset sends null and is disabled when not overridden", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/titles/7/artwork": () => json(artwork()),
      "PUT /api/v1/titles/7/artwork": (req: FakeRequest) => {
        putBody = req.body;
        return json(artwork());
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <ArtworkPickerDialog titleId="7" kind="poster" onClose={() => {}} />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(document.querySelectorAll(".artwork-picker-item").length).toBe(3);
    });
    const reset = screen.getByRole("button", { name: "Reset to default" });
    expect((reset as HTMLButtonElement).disabled).toBe(true);
  });

  it("reset sends null when overridden", async () => {
    let putBody: unknown = null;
    const overridden = artwork({
      current: {
        poster_url: FANART_POSTER.proxy_thumb_url,
        backdrop_url: null,
        poster_overridden: true,
        backdrop_overridden: false,
      },
    });
    const api = fakeApi({
      "GET /api/v1/titles/7/artwork": () => json(overridden),
      "PUT /api/v1/titles/7/artwork": (req: FakeRequest) => {
        putBody = req.body;
        return json(artwork());
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <ArtworkPickerDialog titleId="7" kind="poster" onClose={() => {}} />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(document.querySelectorAll(".artwork-picker-item").length).toBe(3);
    });
    const reset = screen.getByRole("button", { name: "Reset to default" });
    expect((reset as HTMLButtonElement).disabled).toBe(false);
    await userEvent.click(reset);

    await waitFor(() => {
      expect(putBody).toEqual({ poster_url: null });
    });
  });

  it("marks the overridden item as current", async () => {
    const overridden = artwork({
      current: {
        poster_url: FANART_POSTER.proxy_thumb_url,
        backdrop_url: null,
        poster_overridden: true,
        backdrop_overridden: false,
      },
    });
    renderDialog("poster", overridden);

    await waitFor(() => {
      expect(document.querySelector(".artwork-picker-item--current")).toBeTruthy();
    });
    const current = document.querySelector(".artwork-picker-item--current");
    expect(current).toBeTruthy();
    expect(within(current as HTMLElement).getByText("fanart.tv")).toBeTruthy();
  });
});

describe("ArtworkPickerDialog — keyboard and focus", () => {
  it("moves focus into the dialog on open, traps Tab, restores focus on close", async () => {
    renderHarness("poster", artwork());

    const opener = screen.getByRole("button", { name: "Open picker" });
    await userEvent.click(opener);

    const dialog = await screen.findByRole("dialog");
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Tab cycles within the dialog.
    await userEvent.tab();
    expect(dialog.contains(document.activeElement)).toBe(true);

    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    await waitFor(() => {
      expect(document.activeElement).toBe(opener);
    });
  });
});

// ── Title page integration ────────────────────────────────────────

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
  poster_url: "/api/v1/images?src=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fsev.jpg&size=preview",
  backdrop_url: null,
  status: "downloading",
  monitored: true,
  tags: [],
  added_at: "2026-01-01T00:00:00Z",
  seasons: [],
  in_cinemas_at: null,
  digital_release_at: null,
  physical_release_at: null,
  minimum_availability: "released",
  available: true,
  available_on: null,
  jellyfin_url: null,
  watched_by: [],
  series_type: "standard",
};

function titleApi(role: string, detail: Record<string, unknown>) {
  return fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ ...alice, role }),
    "GET /api/v1/titles/7": () => json(detail),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
  });
}

function renderAt(url: string) {
  window.history.replaceState(null, "/", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("Artwork picker refetches the title", () => {
  it("refetches the title after a poster save and renders the new poster_url", async () => {
    let titleCalls = 0;
    const newPosterUrl =
      "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmovieposter%2F1%2Fa.jpg&size=full";
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(alice),
      "GET /api/v1/titles/7": () => {
        titleCalls += 1;
        return json(titleCalls === 1 ? severance : { ...severance, poster_url: newPosterUrl });
      },
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7/artwork": () => json(artwork()),
      "PUT /api/v1/titles/7/artwork": () => json(artwork()),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await userEvent.click(screen.getByRole("button", { name: "Change poster" }));
    const fanart = await screen.findByRole("button", { name: /fanart\.tv poster/ });
    await userEvent.click(fanart);

    await waitFor(() => {
      const titleGets = api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/titles/7");
      expect(titleGets.length).toBeGreaterThanOrEqual(2);
    });
    await waitFor(() => {
      const img = screen.getByRole("img", { name: "Poster for Severance" });
      expect(img.getAttribute("src")).toBe(newPosterUrl);
    });
  });

  it("refetches the title after a background save and renders the new backdrop_url", async () => {
    let titleCalls = 0;
    const newBackdropUrl =
      "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmoviebackground%2F1%2Fbg.jpg&size=full";
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(alice),
      "GET /api/v1/titles/7": () => {
        titleCalls += 1;
        return json(titleCalls === 1 ? severance : { ...severance, backdrop_url: newBackdropUrl });
      },
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7/artwork": () => json(artwork()),
      "PUT /api/v1/titles/7/artwork": () => json(artwork()),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderAt("/titles/7");

    await screen.findByRole("heading", { level: 2, name: "Severance" });
    await userEvent.click(screen.getByRole("button", { name: "Change background" }));
    const bg = await screen.findByRole("button", { name: /fanart\.tv background/ });
    await userEvent.click(bg);

    await waitFor(() => {
      const titleGets = api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/titles/7");
      expect(titleGets.length).toBeGreaterThanOrEqual(2);
    });
    await waitFor(() => {
      const img = document.querySelector(".title-backdrop-img") as HTMLImageElement | null;
      expect(img).toBeTruthy();
      expect(img!.getAttribute("src")).toBe(newBackdropUrl);
    });
  });
});

describe("Title page backdrop", () => {
  it("shows the backdrop only when backdrop_url is set", async () => {
    titleApi("admin", severance);
    renderAt("/titles/7");

    expect(await screen.findByRole("heading", { level: 2, name: "Severance" })).toBeTruthy();
    expect(document.querySelector(".title-backdrop-img")).toBeNull();
  });

  it("shows the backdrop behind the header when backdrop_url is set", async () => {
    titleApi("admin", {
      ...severance,
      backdrop_url: "/api/v1/images?src=https%3A%2F%2Ffanart.tv%2Ffanart%2Fmovies%2F603%2Fmoviebackground%2F1%2Fbg.jpg&size=full",
    });
    renderAt("/titles/7");

    expect(await screen.findByRole("heading", { level: 2, name: "Severance" })).toBeTruthy();
    const img = document.querySelector(".title-backdrop-img") as HTMLImageElement;
    expect(img).toBeTruthy();
    expect(img.getAttribute("src")).toContain("moviebackground");
    expect(img.getAttribute("alt")).toBe("");
    expect(document.querySelector(".title-backdrop-overlay")).toBeTruthy();
    expect(document.querySelector(".title-backdrop")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Back to library" })).toBeNull();
    // With a backdrop the overview sits on its own Paper surface
    // (.title-overview-panel) so it stays readable over the fading veil.
    const overview = screen.getByText("Mark leads a team of office workers.");
    expect(overview.closest(".title-overview-panel")).toBeTruthy();
  });

  it("renders no overview panel when the title has no overview, tags or availability note", async () => {
    titleApi("admin", { ...severance, overview: null, tags: [] });
    renderAt("/titles/7");

    expect(await screen.findByRole("heading", { level: 2, name: "Severance" })).toBeTruthy();
    expect(document.querySelector(".title-overview-panel")).toBeNull();
  });

  it("shows Change poster and Change background buttons for manager/admin only", async () => {
    titleApi("manager", severance);
    renderAt("/titles/7");

    expect(await screen.findByRole("button", { name: "Change poster" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Change background" })).toBeTruthy();
  });

  it("hides the Change buttons for requesters", async () => {
    titleApi("requester", severance);
    renderAt("/titles/7");

    expect(await screen.findByRole("heading", { level: 2, name: "Severance" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Change poster" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Change background" })).toBeNull();
  });
});
