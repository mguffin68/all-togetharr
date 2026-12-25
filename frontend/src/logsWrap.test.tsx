import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LogsSection from "./system/LogsSection";
import { fakeApi, json } from "./test/fakeApi";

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
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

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

// A 600-character message with a 200-character unbroken token.
function longMessage(): string {
  const token = "a".repeat(200);
  const rest = "b".repeat(396); // 200 + 396 + 4 spaces = 600
  return `${token} ${rest} ${"c".repeat(4)}`;
}

describe("logsWrap", () => {
  it("expanding an entry with a long message renders the detail row with logs-detail-cell class and the full message", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () =>
        json({ components: ["other"], entries: [{ time: "2026-01-01T00:00:00+00:00", level: "ERROR", logger: "test", component: "other", message: longMessage(), exception: null }] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Show details" })).toBeTruthy();
    });

    const detailsBtn = screen.getByRole("button", { name: "Show details" });
    await userEvent.click(detailsBtn);

    await waitFor(() => {
      const detailCell = document.querySelector(".logs-detail-cell");
      expect(detailCell).toBeTruthy();
      expect(detailCell!.textContent).toContain(longMessage());
    });
  });

  it("collapsing a detail row hides the logs-detail-cell", async () => {
    const api = fakeApi({
      "GET /api/v1/logs": () =>
        json({ components: ["other"], entries: [{ time: "2026-01-01T00:00:00+00:00", level: "ERROR", logger: "test", component: "other", message: longMessage(), exception: null }] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Show details" })).toBeTruthy();
    });

    // Expand
    const showBtn = screen.getByRole("button", { name: "Show details" });
    await userEvent.click(showBtn);

    await waitFor(() => {
      expect(document.querySelector(".logs-detail-cell")).toBeTruthy();
    });

    // Collapse
    const hideBtn = screen.getByRole("button", { name: "Hide details" });
    await userEvent.click(hideBtn);

    await waitFor(() => {
      expect(document.querySelector(".logs-detail-cell")).toBeNull();
    });
  });
});
