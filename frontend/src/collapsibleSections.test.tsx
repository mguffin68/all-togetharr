import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router";
import { createPortal } from "react-dom";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import type { ReactElement } from "react";

import TitlePage from "./titles/TitlePage";
import CollapsibleSection, { useCollapsibleActionsSlot } from "./components/CollapsibleSection";
import { ThemeProvider } from "./theme";
import { fakeApi, json, healthy } from "./test/fakeApi";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };
const manager = { id: 2, name: "carl", role: "manager", auth_source: "local" };

const movie = {
  id: 8,
  type: "movie" as const,
  tmdb_id: 414076,
  tvdb_id: null,
  imdb_id: "tt2015387",
  name: "Arrival",
  year: 2016,
  overview: "A linguist works with the military.",
  poster_path: null,
  status: "available",
  monitored: true,
  tags: [],
  added_at: "2026-01-01T00:00:00Z",
  seasons: [],
  in_cinemas_at: "2016-11-11",
  digital_release_at: null,
  physical_release_at: null,
  minimum_availability: "released",
  available: true,
  available_on: null,
  jellyfin_url: null,
  watched_by: [],
};

const series = {
  ...movie,
  id: 7,
  type: "series" as const,
  tmdb_id: 95396,
  name: "Severance",
  year: 2022,
  seasons: [
    {
      id: 1,
      season_number: 1,
      monitored: true,
      episodes: [
        {
          id: 101,
          season_number: 1,
          episode_number: 1,
          name: "Pilot",
          absolute_no: null,
          air_date: "2022-02-18",
          monitored: true,
          file_id: null,
        },
      ],
    },
  ],
  in_cinemas_at: null,
  digital_release_at: null,
  physical_release_at: null,
  minimum_availability: "released",
  available: true,
  available_on: null,
  jellyfin_url: null,
  watched_by: [],
};

const otherMovie = {
  ...movie,
  id: 9,
  tmdb_id: 157336,
  imdb_id: "tt0816692",
  name: "Interstellar",
  year: 2014,
};

function renderWithTitle(
  ui: ReactElement,
  handlers: Record<string, (req: unknown) => Response> = {},
  path = "/titles/8",
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(alice),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/titles/8": () => json(movie),
    "GET /api/v1/titles/7": () => json(series),
    "GET /api/v1/titles/9": () => json(otherMovie),
    ...handlers,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  return { ...render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <Routes>
            <Route path="/titles/:id" element={ui} />
          </Routes>
        </ThemeProvider>
      </QueryClientProvider>
    </MemoryRouter>
  ), client, api, fetchMock: api.fetchMock };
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
  window.history.replaceState(null, "", "/");
});

describe("CollapsibleSection", () => {
  it("renders the title and chevron", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");
    expect(screen.getByText("Details")).toBeTruthy();
    // Find the chevron within the Details button
    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn.querySelector(".collapsible-chevron")).toBeTruthy();
  });

  it("toggles open by click", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    // Details should be open by default
    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Details").closest("section")).not.toBeNull();

    // Close it
    await userEvent.click(detailsBtn);
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("false");
    // Body should be gone
    expect(screen.queryByText("In cinemas")).toBeNull();
  });

  it("toggles open by Enter key", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    await userEvent.click(detailsBtn); // close
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("false");

    await userEvent.keyboard("{Enter}");
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("true");
  });

  it("toggles open by Space key", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    await userEvent.click(detailsBtn); // close
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("false");

    await userEvent.keyboard(" ");
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("true");
  });

  it("shows summary text when collapsed", async () => {
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/files": () =>
        json({
          items: [
            {
              id: 1,
              path: "/movies/Arrival/Arrival.2016.1080p.mkv",
              size: 14_000_000_000,
              quality: "Bluray-1080p",
              resolution: "1080p",
              hdr: null,
              audio: null,
              subtitle_languages: null,
            },
          ],
        }),
      "GET /api/v1/titles/8/history": () =>
        json({
          items: [
            {
              id: 1,
              type: "grabbed",
              payload: { release_name: "Arrival.2016.1080p" },
              created_at: "2026-01-01T10:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });
    await screen.findByText("Arrival");

    // File section should show summary
    const fileBtn = screen.getByRole("button", { name: /File/ });
    const fileSection = fileBtn.closest("section");
    expect(fileSection).not.toBeNull();
    await waitFor(() => expect(fileBtn.textContent).toContain("1080p"));
  });

  it("shows 'not searched' for Releases when no cache", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    expect(releasesBtn.textContent).toContain("not searched");
  });

  it("shows 'no events' for History when no events", async () => {
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/history": () =>
        json({ items: [], total: 0, page: 1, page_size: 50 }),
    });
    await screen.findByText("Arrival");

    const historyBtn = screen.getByRole("button", { name: /History/ });
    await waitFor(() => expect(historyBtn.textContent).toContain("no events"));
  });

  it("shows 'missing' for File when no files", async () => {
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/files": () => json({ items: [] }),
    });
    await screen.findByText("Arrival");

    const fileBtn = screen.getByRole("button", { name: /File/ });
    await waitFor(() => expect(fileBtn.textContent).toContain("missing"));
  });

  it("persisted state restored on remount", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    // Close the Details section
    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    await userEvent.click(detailsBtn);
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("false");

    // Remount the component (simulated by re-rendering)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <MemoryRouter initialEntries={["/titles/8"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Routes>
              <Route path="/titles/:id" element={<TitlePage role="admin" />} />
            </Routes>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    await screen.findByText("Arrival");

    // Details should still be collapsed
    const detailsBtn2 = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn2.getAttribute("aria-expanded")).toBe("false");
  });

  it("works when localStorage throws", async () => {
    const origGetItem = localStorage.getItem;
    const origSetItem = localStorage.setItem;
    localStorage.getItem = vi.fn(() => {
      throw new Error("localStorage blocked");
    });
    localStorage.setItem = vi.fn(() => {
      throw new Error("localStorage blocked");
    });

    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    // Should still render with default state
    expect(screen.getByText("Details")).toBeTruthy();
    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("true");

    localStorage.getItem = origGetItem;
    localStorage.setItem = origSetItem;
  });

  it("never fetches /releases while collapsed, and fetches exactly once on open", async () => {
    // The fetch spy (fakeApi's recorded calls) is installed before the
    // first render, so a load-time /releases request cannot slip past it.
    const { api } = renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/downloads": () => json({ items: [] }),
      "GET /api/v1/titles/8/files": () => json({ items: [] }),
      "GET /api/v1/titles/8/history": () => json({ items: [] }),
      "GET /api/v1/titles/8/releases": () =>
        json({
          title_id: 8,
          searched_at: "2026-01-01T00:00:00Z",
          cached: false,
          indexers: [],
          releases: [],
        }),
    });
    await screen.findByText("Arrival");

    // Page has settled: the collapsed summaries prove the load-time
    // queries (title, files, history) have all completed.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /History/ }).textContent).toContain("no events"),
    );
    const releaseCalls = () =>
      api.calls.filter((c) => c.path === "/api/v1/titles/8/releases");
    expect(releaseCalls()).toHaveLength(0);

    // Opening Releases runs the search — exactly one request.
    await userEvent.click(screen.getByRole("button", { name: /Releases/ }));
    await screen.findByText("No releases found.");
    expect(releaseCalls()).toHaveLength(1);
  });

  it("Releases calls fetch /releases after opening", async () => {
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/releases": () =>
        json({
          title_id: 8,
          searched_at: "2026-01-01T00:00:00Z",
          cached: false,
          indexers: [],
          releases: [],
        }),
    });
    await screen.findByText("Arrival");

    // Open the Releases section
    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    expect(releasesBtn.getAttribute("aria-expanded")).toBe("false");

    await userEvent.click(releasesBtn);
    expect(releasesBtn.getAttribute("aria-expanded")).toBe("true");

    // Now the fetch should have been triggered
    await waitFor(() => {
      expect(screen.getByText("No releases found.")).toBeTruthy();
    });
  });
});

describe("CollapsibleSection — movie order", () => {
  it("renders sections in order: Details, File, Releases, History", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const sections = document.querySelectorAll(".panel.mt-6");
    const titles: string[] = [];
    sections.forEach((section) => {
      const btn = section.querySelector(".collapsible-head");
      if (btn) {
        const h2 = btn.querySelector("h2");
        titles.push(h2?.textContent?.trim() ?? btn.textContent?.trim() ?? "");
      }
    });

    expect(titles).toEqual(["Details", "File", "Releases", "History"]);
  });

  it("only Details is open by default for movies", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("true");

    const fileBtn = screen.getByRole("button", { name: /File/ });
    expect(fileBtn.getAttribute("aria-expanded")).toBe("false");

    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    expect(releasesBtn.getAttribute("aria-expanded")).toBe("false");

    const historyBtn = screen.getByRole("button", { name: /History/ });
    expect(historyBtn.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("CollapsibleSection — series order", () => {
  it("renders series sections: seasons, History", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(alice),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json(series),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <MemoryRouter initialEntries={["/titles/7"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Routes>
              <Route path="/titles/:id" element={<TitlePage role="admin" />} />
            </Routes>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    await screen.findByText("Severance");

    const sections = document.querySelectorAll(".panel.mt-6");
    const titles: string[] = [];
    sections.forEach((section) => {
      const btn = section.querySelector(".collapsible-head");
      if (btn) {
        const h2 = btn.querySelector("h2");
        titles.push(h2?.textContent?.trim() ?? btn.textContent?.trim() ?? "");
      }
    });

    // Should have a History collapsible section
    expect(titles).toContain("History");
    // No Details for series
    expect(titles).not.toContain("Details");
    expect(titles).not.toContain("File");
    expect(titles).not.toContain("Releases");
  });

  it("History is collapsed by default for series", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(alice),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
      "GET /api/v1/titles/7": () => json(series),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <MemoryRouter initialEntries={["/titles/7"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Routes>
              <Route path="/titles/:id" element={<TitlePage role="admin" />} />
            </Routes>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    await screen.findByText("Severance");

    const historyBtn = screen.getByRole("button", { name: /History/ });
    expect(historyBtn.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("CollapsibleSection — shared state across titles", () => {
  it("state is shared across different titles", async () => {
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/downloads": () => json({ items: [] }),
    });
    await screen.findByText("Arrival");

    // Close Details (open by default) on Arrival.
    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    await userEvent.click(detailsBtn);
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("false");

    // Open Releases (collapsed by default) on Arrival.
    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    await userEvent.click(releasesBtn);
    expect(releasesBtn.getAttribute("aria-expanded")).toBe("true");

    // Render a DIFFERENT movie with fresh storage-backed components.
    cleanup();
    renderWithTitle(<TitlePage role="admin" />, {}, "/titles/9");
    await screen.findByText("Interstellar");

    // The stored overrides carry across titles: Details closed even
    // though its default is open, Releases open even though its
    // default is closed.
    const detailsBtn2 = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn2.getAttribute("aria-expanded")).toBe("false");
    const releasesBtn2 = screen.getByRole("button", { name: /Releases/ });
    expect(releasesBtn2.getAttribute("aria-expanded")).toBe("true");
  });
});

describe("CollapsibleSection — aria attributes", () => {
  it("sets aria-expanded correctly on the button", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("true");

    await userEvent.click(detailsBtn);
    expect(detailsBtn.getAttribute("aria-expanded")).toBe("false");
  });

  it("sets aria-controls pointing to the body id", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    const detailsBtn = screen.getByRole("button", { name: /Details/ });
    const controlsId = detailsBtn.getAttribute("aria-controls");
    expect(controlsId).toBe("details-body");

    const body = document.getElementById("details-body");
    expect(body).not.toBeNull();
  });

  it("body is not rendered when collapsed", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    // Close the File section
    const fileBtn = screen.getByRole("button", { name: /File/ });
    expect(fileBtn.getAttribute("aria-expanded")).toBe("false");

    // Body should not exist
    const body = document.getElementById("file-body");
    expect(body).toBeNull();
  });

  it("body is rendered when open", async () => {
    renderWithTitle(<TitlePage role="admin" />);
    await screen.findByText("Arrival");

    // Open the File section
    const fileBtn = screen.getByRole("button", { name: /File/ });
    await userEvent.click(fileBtn);
    expect(fileBtn.getAttribute("aria-expanded")).toBe("true");

    const body = document.getElementById("file-body");
    expect(body).not.toBeNull();
  });
});

describe("CollapsibleSection — Releases summary follows the cache", () => {
  function makeReleases(total: number, accepted: number) {
    return Array.from({ length: total }, (_, i) => ({
      id: i + 1,
      indexer_name: "NZBs",
      name: `Arrival.2016.1080p.BLURAY.x264-GROUP.${i + 1}`,
      size_bytes: 8 * 1024 ** 3,
      seeders: 42,
      quality: "Bluray-1080p",
      accepted: i < accepted,
      score: 1000 - i,
      format_score: 90,
      matched_formats: ["bluray", "1080p"],
      rejections: i < accepted ? [] : [{ code: "pref", message: "not preferred" }],
      season_pack: null,
    }));
  }

  const releasesPayload = (total: number, accepted: number) =>
    json({
      title_id: 8,
      searched_at: "2026-01-01T00:00:00Z",
      cached: false,
      indexers: [],
      releases: makeReleases(total, accepted),
    });

  // Each release row carries aria-label={release.name}.
  const releaseRowCount = () =>
    document.querySelectorAll("tbody tr[aria-label]").length;

  it("updates after open → data arrives → collapse (no refetch on collapse)", async () => {
    const { api } = renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/releases": () => releasesPayload(24, 4),
    });
    await screen.findByText("Arrival");

    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    expect(releasesBtn.textContent).toContain("not searched");

    // Open: the search runs and 24 results arrive while the section is open.
    await userEvent.click(releasesBtn);
    await waitFor(() => expect(releaseRowCount()).toBe(24));

    // Collapse: the header must show the counts from the cached result,
    // not the stale "not searched".
    await userEvent.click(releasesBtn);
    await waitFor(() =>
      expect(releasesBtn.textContent).toContain("24 found · 4 accepted"),
    );
    expect(releasesBtn.textContent).not.toContain("not searched");
    // Collapsing must not fire another /releases request.
    expect(
      api.calls.filter((c) => c.path === "/api/v1/titles/8/releases"),
    ).toHaveLength(1);
  });

  it("shows the latest counts after \"Search again\"", async () => {
    let searches = 0;
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/releases": () => {
        searches += 1;
        // First search: 24 found · 4 accepted; every later one: 10 · 2.
        return searches === 1 ? releasesPayload(24, 4) : releasesPayload(10, 2);
      },
    });
    await screen.findByText("Arrival");

    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    await userEvent.click(releasesBtn);
    await waitFor(() => expect(releaseRowCount()).toBe(24));

    // "Search again" stores a newer result under a new searchCount key.
    await userEvent.click(screen.getByRole("button", { name: "Search again" }));
    await waitFor(() => expect(releaseRowCount()).toBe(10));

    // The collapsed summary must follow the most recent result, not the
    // searchCount=0 one.
    await userEvent.click(releasesBtn);
    await waitFor(() =>
      expect(releasesBtn.textContent).toContain("10 found · 2 accepted"),
    );
    expect(releasesBtn.textContent).not.toContain("24 found");
  });
});

describe("CollapsibleSection — summary texts", () => {
  it("shows 'Grabbed · Xh ago' for History with events", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-01T10:00:00Z"));

    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/history": () =>
        json({
          items: [
            {
              id: 1,
              type: "grabbed",
              payload: { release_name: "Arrival.2016.1080p" },
              created_at: "2026-01-01T08:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 50,
        }),
    });

    await vi.advanceTimersByTimeAsync(0);

    const historyBtn = screen.getByRole("button", { name: /History/ });
    expect(historyBtn.textContent).toContain("Grabbed");
    expect(historyBtn.textContent).toContain("2h ago");

    vi.useRealTimers();
  });

  it("shows '24 found · 4 accepted' for Releases when cached", async () => {
    fakeApi({
      "GET /api/v1/titles/8": () => json(movie),
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    client.setQueryData(
      ["title-releases", "8", 0, undefined, undefined],
      {
        title_id: 8,
        searched_at: "2026-01-01T00:00:00Z",
        cached: false,
        indexers: [],
        releases: Array.from({ length: 24 }, (_, i) => ({
          id: i + 1,
          accepted: i < 4,
        })),
      },
    );

    render(
      <MemoryRouter initialEntries={["/titles/8"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Routes>
              <Route path="/titles/:id" element={<TitlePage role="admin" />} />
            </Routes>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    await screen.findByText("Arrival");

    const releasesBtn = screen.getByRole("button", { name: /Releases/ });
    await waitFor(() => expect(releasesBtn.textContent).toContain("24 found"));
    expect(releasesBtn.textContent).toContain("4 accepted");
  });

  it("shows '1080p · 13.6 GB' for File with resolution and size", async () => {
    renderWithTitle(<TitlePage role="admin" />, {
      "GET /api/v1/titles/8/files": () =>
        json({
          items: [
            {
              id: 1,
              path: "/movies/Arrival/Arrival.2016.1080p.mkv",
              size: 14_600_000_000,
              quality: "Bluray-1080p",
              resolution: "1080p",
              hdr: null,
              audio: null,
              subtitle_languages: null,
            },
          ],
        }),
    });

    await screen.findByText("Arrival");

    const fileBtn = screen.getByRole("button", { name: /File/ });
    await waitFor(() => expect(fileBtn.textContent).toContain("1080p"));
    expect(fileBtn.textContent).toContain("GB");
  });
});

describe("CollapsibleSection — actions slot", () => {
  function PortalProbe() {
    const slot = useCollapsibleActionsSlot();
    const [clicks, setClicks] = useState(0);
    return (
      <>
        <span>body</span>
        {slot ? createPortal(<button onClick={() => setClicks((c) => c + 1)}>Search again {clicks}</button>, slot) : null}
      </>
    );
  }

  it("portals the action into the header and it works without toggling the section", async () => {
    render(
      <CollapsibleSection id="probe" title="Probe" defaultOpen>
        <PortalProbe />
      </CollapsibleSection>,
    );

    const actionBtn = screen.getByRole("button", { name: /Search again/ });
    // The action lives in the header actions container, not the body.
    expect(actionBtn.closest(".collapsible-actions")).not.toBeNull();

    await userEvent.click(actionBtn);
    expect(screen.getByRole("button", { name: /Search again 1/ })).toBeTruthy();
    // Clicking the action must not toggle the section.
    const toggleBtn = screen.getByRole("button", { name: /Probe/ });
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");
  });

  it("the toggle button does not contain the action", () => {
    render(
      <CollapsibleSection id="probe" title="Probe" defaultOpen>
        <PortalProbe />
      </CollapsibleSection>,
    );

    expect(
      screen
        .getByRole("button", { name: /Probe/ })
        .contains(screen.getByRole("button", { name: /Search again/ })),
    ).toBe(false);
  });

  it("actions container exists but is empty with no consumer", () => {
    render(
      <CollapsibleSection id="probe" title="Probe" defaultOpen>
        <p>plain body</p>
      </CollapsibleSection>,
    );

    const actions = document.querySelector(".collapsible-actions");
    expect(actions).not.toBeNull();
    expect(actions!.children).toHaveLength(0);
  });

  it("collapsing unmounts the probe and the action disappears", async () => {
    render(
      <CollapsibleSection id="probe" title="Probe" defaultOpen>
        <PortalProbe />
      </CollapsibleSection>,
    );

    expect(screen.getByRole("button", { name: /Search again/ })).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: /Probe/ }));
    expect(screen.getByRole("button", { name: /Probe/ }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: /Search again/ })).toBeNull();
  });
});

describe("CollapsibleSection — embedded variant", () => {
  it("renders without the mt-6 margin when embedded", () => {
    render(
      <CollapsibleSection id="embedded-test" title="Embedded" embedded>
        <p>body</p>
      </CollapsibleSection>,
    );

    const section = screen.getByRole("heading", { name: "Embedded" }).closest("section")! as HTMLElement;
    expect(section.className).toBe("panel");
    expect(section.className).not.toContain("mt-6");
  });

  it("renders with the mt-6 margin by default", () => {
    render(
      <CollapsibleSection id="default-test" title="Default">
        <p>body</p>
      </CollapsibleSection>,
    );

    const section = screen.getByRole("heading", { name: "Default" }).closest("section")! as HTMLElement;
    expect(section.className).toBe("panel mt-6");
  });
});
