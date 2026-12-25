import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Shell, { isNavActive } from "./shell/Shell";
import { ThemeProvider } from "./theme";

function setViewportWidth(width: number) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => {
      const m = query.match(/max-width:\s*(\d+)px/);
      if (!m) return { matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() };
      const breakpoint = Number(m[1]);
      return { matches: width <= breakpoint, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    }),
  );
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = new URL(input instanceof Request ? input.url : String(input), "http://localhost");
      if (url.pathname === "/api/health") {
        return Promise.resolve(new Response(JSON.stringify({ status: "ok", version: "1.2.3" }), { headers: { "Content-Type": "application/json" } }));
      }
      if (url.pathname === "/api/v1/auth/setup") {
        return Promise.resolve(new Response(JSON.stringify({ required: false }), { headers: { "Content-Type": "application/json" } }));
      }
      if (url.pathname === "/api/v1/auth/me") {
        return Promise.resolve(new Response(JSON.stringify({ id: 1, name: "alice", role: "admin", auth_source: "local" }), { headers: { "Content-Type": "application/json" } }));
      }
      if (url.pathname === "/api/v1/root-folders") {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { headers: { "Content-Type": "application/json" } }));
      }
      return Promise.resolve(new Response(JSON.stringify({ status: "ok", version: "1.2.3" }), { headers: { "Content-Type": "application/json" } }));
    }),
  );
}

function desktopView() {
  setViewportWidth(1024);
}

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.palette;
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.title = "";
  window.history.replaceState(null, "", "/");
});

function renderShell(initialPath = "/") {
  window.history.replaceState(null, "", initialPath);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <Shell user={{ name: "alice" }} onLogout={() => {}} role="admin">
            <div />
          </Shell>
        </ThemeProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("isNavActive", () => {
  it("marks a route active on itself", () => {
    expect(isNavActive("/discover", "/discover")).toBe(true);
  });

  it("marks a route active on any page below it", () => {
    expect(isNavActive("/discover", "/discover/trending")).toBe(true);
    expect(isNavActive("/discover", "/discover/movie/5")).toBe(true);
  });

  it("keeps Home active only on exactly /", () => {
    expect(isNavActive("/", "/")).toBe(true);
    expect(isNavActive("/", "/discover")).toBe(false);
  });

  it("ends the prefix match at a slash", () => {
    expect(isNavActive("/library", "/library-old")).toBe(false);
  });
});

describe("Shell nav active state", () => {
  it("/discover/trending highlights Discover and titles the page Discover", () => {
    renderShell("/discover/trending");

    const discoverLinks = screen.getAllByRole("link", { name: /^Discover/ });
    expect(discoverLinks.some((link) => link.getAttribute("aria-current") === "page")).toBe(true);

    const homeLinks = screen.getAllByRole("link", { name: /^Home/ });
    expect(homeLinks.every((link) => !link.hasAttribute("aria-current"))).toBe(true);

    expect(document.title).toBe("Discover · All-Togetharr");
  });
});