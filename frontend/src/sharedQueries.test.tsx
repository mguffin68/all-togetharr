import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const oneTB = 1024 * 1024 * 1024 * 1024;

function adminUser() {
  return { id: 1, name: "alice", role: "admin", auth_source: "local" } as const;
}

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
}

beforeEach(() => {
  localStorage.clear();
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function renderApp(url: string, extraApi: Record<string, () => Response> = {}) {
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(adminUser()),
    "GET /api/v1/root-folders": () =>
      json({
        items: [
          {
            id: 1,
            path: "/data/media/movies",
            accessible: true,
            free_space: Math.round(3.1 * oneTB),
            total_space: Math.round(8 * oneTB),
          },
        ],
      }),
    "GET /api/v1/quality-profiles": () =>
      json({
        items: [
          {
            id: 1,
            name: "HD",
            qualities: ["WEBRip-1080p", "WEBDL-1080p"],
            cutoff: "WEBDL-1080p",
            is_default: true,
            format_scores: {},
            min_format_score: 0,
            cutoff_format_score: 0,
          },
        ],
      }),
    "GET /api/v1/requests/settings": () =>
      json({
        movie_quality_profile_id: 1,
        movie_root_folder_id: 1,
        series_quality_profile_id: 1,
        series_root_folder_id: 1,
        series_monitor: "all",
      }),
    ...extraApi,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  return {
    ...render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>,
    ),
    api,
  };
}

// ── 1. Settings > Requests → Home (no e.map crash) ────────────

describe("sharedQueries — requests to home navigation", () => {
  it("clicking Home from Settings > Requests renders Disk panel without error", async () => {
    renderApp("/settings/requests");

    // Wait for the Requests form to load
    await waitFor(() => {
      return screen.getByLabelText("Movie quality profile");
    });

    // Click the Home link in the rail
    await userEvent.click(screen.getByRole("link", { name: "Home" }));

    // Home should render: Disk panel heading and folder path visible
    await waitFor(() => {
      return screen.getByText("Disk");
    });
    expect(screen.getByText("movies")).toBeTruthy();
    // No error text on the page
    expect(screen.queryByText(/Something went wrong/)).toBeNull();
  });
});

// ── 2. Home → Settings > Requests (folder select populated) ───

describe("sharedQueries — home to requests navigation", () => {
  it("root folder select lists the fetched folder after navigating from Home", async () => {
    renderApp("/");

    // Wait for Home to render
    await waitFor(() => {
      return screen.getByText("Disk");
    });

    // Click Settings in the rail, then Requests tab
    await userEvent.click(screen.getByRole("link", { name: "Settings" }));
    await userEvent.click(screen.getByRole("tab", { name: "Requests" }));

    // Wait for the Requests form
    await waitFor(() => {
      return screen.getByLabelText("Movie quality profile");
    });

    // The root folder select should list "/data/media/movies"
    const select = screen.getByLabelText("Movie root folder") as HTMLSelectElement;
    expect(select.value).toBe("1");
    const option = select.querySelector('option[value="1"]');
    expect(option?.textContent).toBe("/data/media/movies");
  });
});

// ── 3. Error boundary ────────────────────────────────────────

describe("sharedQueries — error boundary", () => {
  it("shows the fallback when a page throws, and recovers on remount with a new key", async () => {
    const RouteErrorBoundary = (await import("./shell/RouteErrorBoundary")).default;
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    let renderCount = 0;
    function Throws(): React.ReactElement {
      renderCount++;
      throw new Error("test crash");
    }

    const { rerender } = render(
      <RouteErrorBoundary key="1">
        <Throws />
      </RouteErrorBoundary>,
    );

    expect(screen.getByText(/Something went wrong on this page\./)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
    // React retries a failed render a fixed few times, then stops: the count
    // must not keep climbing once the fallback is shown (no render loop).
    const settled = renderCount;
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(renderCount).toBe(settled);
    // componentDidCatch logs the error
    expect(consoleError).toHaveBeenCalledWith(expect.objectContaining({ message: "test crash" }));

    rerender(
      <RouteErrorBoundary key="2">
        <p>Recovered</p>
      </RouteErrorBoundary>,
    );

    expect(screen.getByText("Recovered")).toBeTruthy();
    expect(screen.queryByText(/Something went wrong on this page\./)).toBeNull();
    consoleError.mockRestore();
  });
});
