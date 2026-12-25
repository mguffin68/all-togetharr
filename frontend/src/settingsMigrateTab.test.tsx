import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import SettingsPage from "./settings/SettingsPage";
import { fakeApi } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderAt(entry: string) {
  render(
    <QueryClientProvider client={makeClient()}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/settings/*" element={<SettingsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("SettingsPage migrate tab", () => {
  it("marks the Migrate tab active at /settings/migrate and shows its heading", async () => {
    vi.stubGlobal("fetch", fakeApi({}).fetchMock);

    renderAt("/settings/migrate");

    const migrateTab = await screen.findByRole("tab", { name: "Migrate" });
    expect(migrateTab.className).toContain("settings-tab--active");
    expect(migrateTab.getAttribute("href")).toBe("/settings/migrate");

    const mediaTab = screen.getByRole("tab", { name: "Media" });
    expect(mediaTab.className).not.toContain("settings-tab--active");

    expect(
      await screen.findByRole("heading", { name: "Root folders from Radarr and Sonarr" }),
    ).toBeTruthy();
  });

  it("renders the Migrate tab as the last tab", async () => {
    vi.stubGlobal("fetch", fakeApi({}).fetchMock);

    renderAt("/settings/migrate");

    await screen.findByRole("tab", { name: "Migrate" });
    const tabs = screen.getAllByRole("tab");
    expect(tabs[tabs.length - 1].textContent).toBe("Migrate");
  });

  it("shows the Migrate tab without the Radarr heading at /settings/media", async () => {
    vi.stubGlobal("fetch", fakeApi({}).fetchMock);

    renderAt("/settings/media");

    const migrateTab = await screen.findByRole("tab", { name: "Migrate" });
    expect(migrateTab.className).not.toContain("settings-tab--active");

    expect(
      screen.queryByRole("heading", { name: "Root folders from Radarr and Sonarr" }),
    ).toBeNull();
  });
});