import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import SettingsPage from "./settings/SettingsPage";
import LogsSection from "./system/LogsSection";
import { fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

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

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <LogsSection />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function defaultRoutes(overrides: Record<string, (req: import("./test/fakeApi").FakeRequest) => Response> = {}) {
  return {
    "GET /api/health": healthy(),
    "GET /api/v1/auth/me": () => json(adminUser()),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/health/checks": () => json({ items: [], checked_at: new Date().toISOString() }),
    ...overrides,
  };
}

const sampleEntry = {
  time: "2026-11-29T18:00:00+00:00",
  level: "WARNING",
  logger: "all_togetharr.indexers.torznab",
  component: "indexers",
  message: "Prowlarr connection is slow",
  exception: "Traceback (most recent call last):\n  ConnectError",
};

// ── /settings/logs redirects to /system ────────────────────────────

describe("/settings/logs redirect", () => {
  it("redirects to /system", async () => {
    const api = fakeApi(
      defaultRoutes({
        "GET /api/v1/logs": () => json({ components: ["indexers"], entries: [] }),
      }),
    );
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/logs");
    renderApp();

    await waitFor(() => {
      expect(window.location.pathname).toBe("/system");
    });
  });
});

// ── Direct section rendering ─────────────────────────────────────

describe("LogsSection", () => {
  it("renders log entries", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () => json({ components: ["indexers"], entries: [sampleEntry] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByText("Prowlarr connection is slow")).toBeTruthy();
    });
    expect(screen.getByText("WARNING")).toBeTruthy();
  });

  it("changing the component filter refetches with the right query string", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () => json({ components: ["indexers", "server"], entries: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByText("No log entries for this filter.")).toBeTruthy();
    });

    await userEvent.selectOptions(screen.getByLabelText("Component"), "Server");

    await waitFor(() => {
      const serverCalls = api.calls.filter(
        (c) => c.path === "/api/v1/logs" && c.search.get("component") === "server",
      );
      expect(serverCalls.length).toBe(1);
      expect(serverCalls[0].search.get("level")).toBe("WARNING");
    });
  });

  it("changing the level filter refetches with the right query string", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () => json({ components: ["indexers"], entries: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByText("No log entries for this filter.")).toBeTruthy();
    });

    await userEvent.selectOptions(screen.getByLabelText("Level"), "Error");

    await waitFor(() => {
      const errorCalls = api.calls.filter(
        (c) => c.path === "/api/v1/logs" && c.search.get("level") === "ERROR",
      );
      expect(errorCalls.length).toBe(1);
      expect(errorCalls[0].search.get("component")).toBeNull();
    });
  });

  it("expanding a row shows the exception text", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () => json({ components: ["indexers"], entries: [sampleEntry] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    const detailsBtn = await screen.findByRole("button", { name: "Show details" });
    await userEvent.click(detailsBtn);

    await waitFor(() => {
      expect(screen.getByText(/Traceback \(most recent call last\):/)).toBeTruthy();
    });
    expect(screen.getByText(/ConnectError/)).toBeTruthy();

    const hideBtn = screen.getByRole("button", { name: "Hide details" });
    expect(hideBtn.getAttribute("aria-expanded")).toBe("true");
  });

  it("shows an empty state when there are no entries", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () => json({ components: ["indexers"], entries: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByText("No log entries for this filter.")).toBeTruthy();
    });
  });

  it("shows an error state with a Retry button", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () => json({ detail: "Server error" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByText("Couldn't load logs.")).toBeTruthy();
    });
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("does not render an empty exception block", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () =>
        json({
          components: ["indexers"],
          entries: [{ ...sampleEntry, exception: "" }],
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    const detailsBtn = await screen.findByRole("button", { name: "Show details" });
    await userEvent.click(detailsBtn);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Hide details" })).toBeTruthy();
    });
    expect(document.querySelector(".logs-exception")).toBeNull();
  });
});
