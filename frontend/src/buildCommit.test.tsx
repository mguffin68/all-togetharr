import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, json, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

function stubHealth(response: Response) {
  const { fetchMock } = fakeApi({
    "GET /api/health": () => response.clone(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": unauthorized,
  });
  return fetchMock;
}

function renderApp() {
  window.history.replaceState(null, "", "/m/discover");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: query === "(prefers-color-scheme: dark)" ? false : false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("build commit in the phone menu", () => {
  it("shows the commit hash when present", async () => {
    stubHealth(json({ status: "ok", version: "1.0.0", commit: "36cd11e" }));

    renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));

    expect(
      await within(screen.getByRole("dialog", { name: "Account menu" })).findByText("API 1.0.0 · 36cd11e"),
    ).toBeTruthy();
  });

  it("shows 'dev' when commit is null", async () => {
    stubHealth(json({ status: "ok", version: "1.0.0", commit: null }));

    renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));

    expect(
      await within(screen.getByRole("dialog", { name: "Account menu" })).findByText("API 1.0.0 · dev"),
    ).toBeTruthy();
  });

  it("shows 'dev' when commit key is missing", async () => {
    stubHealth(json({ status: "ok", version: "1.0.0" }));

    renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));

    expect(
      await within(screen.getByRole("dialog", { name: "Account menu" })).findByText("API 1.0.0 · dev"),
    ).toBeTruthy();
  });

  it("shows 'dev' when commit is a number", async () => {
    stubHealth(json({ status: "ok", version: "1.0.0", commit: 5 }));

    renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));

    expect(
      await within(screen.getByRole("dialog", { name: "Account menu" })).findByText("API 1.0.0 · dev"),
    ).toBeTruthy();
  });

  it("shows 'dev' when commit is an object", async () => {
    stubHealth(json({ status: "ok", version: "1.0.0", commit: {} }));

    renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));

    expect(
      await within(screen.getByRole("dialog", { name: "Account menu" })).findByText("API 1.0.0 · dev"),
    ).toBeTruthy();
  });

  it("shows 'API offline' when the health request answers 503", async () => {
    stubHealth(json({ status: "ok", version: "1.0.0" }, 503));

    renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));

    expect(
      await within(screen.getByRole("dialog", { name: "Account menu" })).findByText("API offline"),
    ).toBeTruthy();
  });
});
