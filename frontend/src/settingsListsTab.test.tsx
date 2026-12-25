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

function stubListsApi() {
  vi.stubGlobal(
    "fetch",
    fakeApi({
      "GET /api/v1/import-lists": () => json({ items: [] }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/quality-profiles": () => json({ items: [] }),
    }).fetchMock,
  );
}

describe("SettingsPage lists tab", () => {
  it("marks the Lists tab active at /settings/lists and shows the import lists section", async () => {
    stubListsApi();

    renderAt("/settings/lists");

    const listsTab = await screen.findByRole("tab", { name: "Lists" });
    expect(listsTab.className).toContain("settings-tab--active");
    expect(listsTab.getAttribute("href")).toBe("/settings/lists");

    const mediaTab = screen.getByRole("tab", { name: "Media" });
    expect(mediaTab.className).not.toContain("settings-tab--active");

    expect(
      await screen.findByRole("heading", { name: "Import lists" }),
    ).toBeTruthy();
    expect(await screen.findByText("No lists yet.")).toBeTruthy();
  });

  it("renders Lists between Requests and Notifications, with Migrate last", async () => {
    stubListsApi();

    renderAt("/settings/lists");

    await screen.findByRole("tab", { name: "Lists" });
    const labels = screen.getAllByRole("tab").map((tab) => tab.textContent);

    const requestsIndex = labels.indexOf("Requests");
    expect(requestsIndex).toBeGreaterThanOrEqual(0);
    expect(labels[requestsIndex + 1]).toBe("Lists");
    expect(labels[requestsIndex + 2]).toBe("Notifications");
    expect(labels[labels.length - 1]).toBe("Migrate");
  });
});