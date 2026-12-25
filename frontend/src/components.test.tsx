import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import SettingsPage from "./settings/SettingsPage";
import { fakeApi, json } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

describe("SettingsPage tabs", () => {
  it("marks the Media Server tab active at /settings/media-server", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <MemoryRouter initialEntries={["/settings/media-server"]}>
          <Routes>
            <Route path="/settings/*" element={<SettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const mediaServerTab = await screen.findByRole("tab", { name: "Media Server" });
    expect(mediaServerTab.className).toContain("settings-tab--active");

    for (const name of ["Media", "Indexers", "Download client", "Profiles"]) {
      const tab = screen.getByRole("tab", { name });
      expect(tab.className).not.toContain("settings-tab--active");
    }
  });
});

describe("button variants", () => {
  it("Save button in MediaServerSection is btn--primary", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <MemoryRouter initialEntries={["/settings/media-server"]}>
          <Routes>
            <Route path="/settings/*" element={<SettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const saveButton = await screen.findByRole("button", { name: "Save" });
    expect(saveButton.className).toContain("btn--primary");
  });

  it("Remove buttons in RootFoldersSection are btn--danger", async () => {
    const api = fakeApi({
      "GET /api/v1/root-folders": () =>
        json({
          items: [
            { id: 1, path: "/media/movies", accessible: true, free_space: null, total_space: null },
            { id: 2, path: "/media/4k", accessible: true, free_space: null, total_space: null },
          ],
        }),
      "GET /api/v1/quality-profiles": () => json({ items: [] }),
      "GET /api/v1/custom-formats": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/settings/tmdb.language": () => json({ key: "tmdb.language", value: "en-US", secret: false, is_set: false }),
      "GET /api/v1/settings/tmdb.discover_region": () => json({ key: "tmdb.discover_region", value: null, secret: false, is_set: false }),
      "GET /api/v1/settings/tmdb.discover_languages": () => json({ key: "tmdb.discover_languages", value: [], secret: false, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <MemoryRouter initialEntries={["/settings/media"]}>
          <Routes>
            <Route path="/settings/*" element={<SettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const removeButtons = await screen.findAllByRole("button", { name: "Remove" });
    expect(removeButtons.length).toBe(2);
    for (const button of removeButtons) {
      expect(button.className).toContain("btn--danger");
    }
  });
});
