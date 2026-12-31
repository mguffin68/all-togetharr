import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, healthy, json, unauthorized, type Handler } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const ADMIN = { id: 1, name: "alice", role: "admin", auth_source: "local" };

function renderApp(path: string, routes: Record<string, Handler>) {
  window.history.replaceState(null, "", path);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  fakeApi(routes);
  return render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

function signedInRoutes(): Record<string, Handler> {
  return {
    "GET /api/health": healthy("1.0.0"),
    "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
    "GET /api/v1/auth/me": () => json(ADMIN),
  };
}

function signedOutRoutes(): Record<string, Handler> {
  return {
    "GET /api/health": healthy("1.0.0"),
    "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
    "GET /api/v1/auth/me": () => unauthorized(),
  };
}

let originalSwDescriptor: PropertyDescriptor | undefined;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
  originalSwDescriptor = Object.getOwnPropertyDescriptor(navigator, "serviceWorker");
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { register: vi.fn().mockResolvedValue({ update: vi.fn().mockResolvedValue(undefined) }) },
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-phone");
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  if (originalSwDescriptor) {
    Object.defineProperty(navigator, "serviceWorker", originalSwDescriptor);
  } else {
    Reflect.deleteProperty(navigator as unknown as Record<string, unknown>, "serviceWorker");
  }
});

describe("Open mobile site link", () => {
  it("shows in the signed-in shell on a phone, first inside the outlet", async () => {
    document.documentElement.setAttribute("data-phone", "");
    renderApp("/", signedInRoutes());
    await screen.findByRole("textbox", { name: "Search library and TMDB" });

    const link = screen.getByRole("link", { name: "Open mobile site" });
    expect(link.getAttribute("href")).toBe("/m/discover");
    expect(link.className).toContain("min-h-11");
    expect(link.closest(".shell-outlet")).not.toBeNull();
    const outlet = document.querySelector<HTMLElement>(".shell-outlet")!;
    expect(
      within(outlet).getByRole("link", { name: "Open mobile site" }).getAttribute("href"),
    ).toBe("/m/discover");
    expect(outlet.firstElementChild?.getAttribute("href")).toBe("/m/discover");
  });

  it("shows on the desktop sign-in page on a phone, first inside the outlet", async () => {
    document.documentElement.setAttribute("data-phone", "");
    renderApp("/", signedOutRoutes());
    await screen.findByRole("heading", { level: 2, name: "Sign in" });

    const link = screen.getByRole("link", { name: "Open mobile site" });
    expect(link.getAttribute("href")).toBe("/m/discover");
    expect(link.closest(".shell-outlet")).not.toBeNull();
    const outlet = document.querySelector<HTMLElement>(".shell-outlet")!;
    expect(outlet.firstElementChild?.getAttribute("href")).toBe("/m/discover");
  });

  it("clicking it clears the stored desktop choice and shows the mobile site", async () => {
    const user = userEvent.setup();
    document.documentElement.setAttribute("data-phone", "");
    sessionStorage.setItem("all-togetharr.site", "desktop");
    renderApp("/", signedInRoutes());
    await screen.findByRole("textbox", { name: "Search library and TMDB" });
    const link = screen.getByRole("link", { name: "Open mobile site" });
    sessionStorage.setItem("delete-warnings", "keep-me");

    await user.click(link);

    await screen.findByRole("heading", { level: 2, name: "Discover" });
    expect(window.location.pathname).toBe("/m/discover");
    expect(sessionStorage.getItem("all-togetharr.site")).toBeNull();
    expect(sessionStorage.getItem("delete-warnings")).toBe("keep-me");
  });

  it("is not shown in the signed-in shell without data-phone", async () => {
    renderApp("/", signedInRoutes());
    await screen.findByRole("textbox", { name: "Search library and TMDB" });
    expect(screen.queryByRole("link", { name: "Open mobile site" })).toBeNull();
  });

  it("is not shown on the sign-in page without data-phone", async () => {
    renderApp("/", signedOutRoutes());
    await screen.findByRole("heading", { level: 2, name: "Sign in" });
    expect(screen.queryByRole("link", { name: "Open mobile site" })).toBeNull();
  });

  it("is not shown in Setup even on a phone", async () => {
    document.documentElement.setAttribute("data-phone", "");
    renderApp("/", {
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: true, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => unauthorized(),
    });
    await screen.findByRole("button", { name: "Create admin account" });
    expect(screen.queryByRole("link", { name: "Open mobile site" })).toBeNull();
  });
});
