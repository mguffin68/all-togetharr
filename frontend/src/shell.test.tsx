import { MemoryRouter, Routes, Route } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Shell from "./shell/Shell";
import { usePageTitle } from "./shell/PageTitle";
import HomePage from "./home/HomePage";
import TitlePage from "./titles/TitlePage";
import { fakeApi, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const NAV_ITEMS = [
  { label: "Home", route: "/", count: undefined, disabled: false },
  { label: "Library", route: "/library", count: undefined, disabled: false },
  { label: "Queue", route: "/queue", count: undefined, disabled: false },
  { label: "Calendar", route: "/calendar", count: undefined, disabled: false },
  { label: "Wanted", route: "/wanted", count: undefined, disabled: false },
  { label: "Settings", route: "/settings", count: undefined, disabled: true },
  { label: "System", route: "/system", count: undefined, disabled: false },
];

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

function mobileView() {
  setViewportWidth(375);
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

describe("Shell", () => {
  it("renders the nav rail with all items at desktop width", () => {
    renderShell("/");

    for (const item of NAV_ITEMS) {
      const links = screen.getAllByRole("link", { name: new RegExp(`^${item.label}`) });
      expect(links.length).toBeGreaterThan(0);
    }
  });

  it("marks the current route with aria-current and the signal bar", () => {
    renderShell("/library");

    const libraryLink = screen.getByRole("link", { name: /Library/ });
    expect(libraryLink.getAttribute("aria-current")).toBe("page");
    expect(libraryLink.getAttribute("data-active")).toBe("true");
  });

  it("enables the System link", () => {
    renderShell("/");

    const systemLink = within(screen.getByRole("navigation", { name: "Main navigation" })).getByRole("link", { name: /System/ });
    expect(systemLink.hasAttribute("aria-disabled")).toBe(false);
  });

  it("ends the desktop rail with Settings, then System", () => {
    renderShell("/");

    const rail = screen.getByRole("navigation", { name: "Main navigation" });
    const labels = within(rail)
      .getAllByRole("link")
      .map((link) => link.textContent?.replace(/\s+$/, "") ?? "");
    expect(labels.slice(-2)).toEqual(["Settings", "System"]);
  });

  it("keeps the mobile sheet nav links in rail order", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
    const labels = within(mobileMenu)
      .getAllByRole("link")
      .filter((link) => !link.closest(".shell-mobile-account"))
      .map((link) => link.textContent?.replace(/\s+$/, "") ?? "");
    // The sheet renders the same ordered link list as the rail, with the
    // Settings/System bottom group last for an admin.
    expect(labels).toEqual([
      "Home",
      "Discover",
      "Library",
      "Requests",
      "Queue",
      "Calendar",
      "Wanted",
      "Settings",
      "System",
    ]);
  });

  it("shows the manager-only items and the Settings/System tail in the mobile sheet for admins", async () => {
    mobileView();
    renderShell("/", false, { name: "alice" }, "admin");

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
    const links = within(mobileMenu)
      .getAllByRole("link")
      .filter((link) => !link.closest(".shell-mobile-account"));
    const labels = links.map(
      (link) => link.textContent?.replace(/\s+$/, "") ?? "",
    );
    expect(labels).toContain("Queue");
    expect(labels.slice(-2)).toEqual(["Settings", "System"]);
  });

  it("hides the manager-only items in the mobile sheet for requesters", async () => {
    mobileView();
    renderShell("/", false, { name: "carol" }, "requester");

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
    const links = within(mobileMenu)
      .getAllByRole("link")
      .filter((link) => !link.closest(".shell-mobile-account"));
    const labels = links.map(
      (link) => link.textContent?.replace(/\s+$/, "") ?? "",
    );
    expect(labels).toContain("Requests");
    expect(labels).not.toContain("Queue");
    expect(labels).not.toContain("Wanted");
    expect(labels).not.toContain("Indexers");
    expect(labels).not.toContain("Activity");
    expect(labels).not.toContain("Settings");
    expect(labels).not.toContain("System");
  });

  it("has no Activity link in the desktop rail for any role", () => {
    for (const role of ["admin", "manager", "requester", "viewer"]) {
      cleanup();
      renderShell("/", false, { name: "alice" }, role);
      const nav = screen.getByRole("navigation", { name: "Main navigation" });
      expect(within(nav).queryByRole("link", { name: /Activity/ })).toBeNull();
    }
  });

  it("has no Indexers link in the desktop rail for any role, including admin and manager", () => {
    for (const role of ["admin", "manager", "requester", "viewer"]) {
      cleanup();
      renderShell("/", false, { name: "alice" }, role);
      const nav = screen.getByRole("navigation", { name: "Main navigation" });
      expect(within(nav).queryByRole("link", { name: /Indexers/ })).toBeNull();
    }
  });

  it("has no Activity link in the mobile drawer for any role", async () => {
    for (const role of ["admin", "manager", "requester", "viewer"]) {
      cleanup();
      mobileView();
      renderShell("/", false, { name: "alice" }, role);
      await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
      const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
      expect(within(mobileMenu).queryByRole("link", { name: /Activity/ })).toBeNull();
    }
  });

  it("marks disabled items with aria-disabled", () => {
    renderShell("/");

    const queueLink = screen.getByRole("link", { name: /Queue/ });
    expect(queueLink.hasAttribute("aria-disabled")).toBe(false);

    const wantedLink = screen.getByRole("link", { name: /Wanted/ });
    expect(wantedLink.hasAttribute("aria-disabled")).toBe(false);
  });

  it("hides Settings for non-manager users", () => {
    renderShell("/", false, { name: "bob" }, "viewer");

    expect(screen.queryByRole("link", { name: /Settings/ })).toBeNull();
  });

  it("manages Settings link is visible but disabled for non-admin managers", () => {
    renderShell("/", false, { name: "alice" }, "manager");

    const settingsLink = screen.getByRole("link", { name: /Settings/ });
    expect(settingsLink).toBeTruthy();
    expect(settingsLink.getAttribute("aria-disabled")).toBe("true");
  });

  it("renders the top bar with the page heading", () => {
    renderShell("/");

    expect(screen.getByRole("heading", { level: 1, name: "Home" })).toBeTruthy();
  });

  it("renders the search input with the Ctrl+K hint", () => {
    renderShell("/");

    expect(screen.getByText("Ctrl+K")).toBeTruthy();
  });

  it("renders the theme picker button", () => {
    renderShell("/");

    expect(screen.getByRole("button", { name: "Choose theme" })).toBeTruthy();
  });

  it("shows the user link and actions in the top bar", () => {
    renderShell("/", false, { name: "alice" });

    const banner = screen.getByRole("banner");
    const link = within(banner).getByRole("link", { name: "Signed in as alice" });
    expect(link.getAttribute("title")).toBe("Signed in as alice");
    expect(link.getAttribute("href")).toBe("/account");
    expect(within(banner).getByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(within(banner).getByRole("button", { name: "Choose theme" })).toBeTruthy();
  });

  it("renders the Sign out button when user is present", () => {
    renderShell("/", false, { name: "alice" });

    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });

  it("does not render the Sign out button when user is absent", () => {
    renderShell("/", false, null);

    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("renders the mobile menu button at narrow width", () => {
    mobileView();
    renderShell("/", false);

    expect(screen.getByRole("button", { name: "Open navigation" })).toBeTruthy();
  });

  it("renders the desktop rail (nav links visible without Menu) at 768px", () => {
    setViewportWidth(768);
    renderShell("/");

    const libraryLink = screen.getByRole("link", { name: /Library/ });
    expect(libraryLink).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open navigation" })).toBeNull();
  });

  it("renders the Menu button at 767px", () => {
    setViewportWidth(767);
    renderShell("/", false);

    expect(screen.getByRole("button", { name: "Open navigation" })).toBeTruthy();
  });
});

describe("mobile navigation", () => {
  it("opens the mobile nav panel when the menu button is clicked", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
    const link = within(mobileMenu).getByRole("link", { name: /Library/ });
    expect(link).toBeTruthy();
  });

  it("closes the nav panel on Escape", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    await userEvent.keyboard("{Escape}");

    expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
  });

  it("navigates when a nav item is clicked", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
    await userEvent.click(within(mobileMenu).getByRole("link", { name: /Library/ }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Library" })).toBeTruthy();
    });
  });

  it("shows Sign out inside the mobile nav panel after opening Menu", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const mobileMenu = screen.getByRole("dialog", { name: "Navigation" });
    expect(within(mobileMenu).getByRole("button", { name: "Sign out" })).toBeTruthy();
  });

  it("renders exactly one navigation at mobile width", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const homeLinks = screen.getAllByRole("link", { name: "Home" });
    expect(homeLinks.length).toBe(1);
  });

  it("has aria-modal on the mobile menu dialog", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const dialog = screen.getByRole("dialog", { name: "Navigation" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
  });

  it("returns focus to the Menu button on Escape", async () => {
    mobileView();
    renderShell("/", false);

    const menuButton = screen.getByRole("button", { name: "Open navigation" });
    await userEvent.click(menuButton);

    fireEvent.keyDown(document, { key: "Escape" });

    await waitFor(() => {
      expect(document.activeElement).toBe(menuButton);
    });
  });

  it("closes on backdrop click", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(screen.getByRole("dialog", { name: "Navigation" })).toBeTruthy();

    const backdrop = document.querySelector(".shell-mobile-menu-backdrop");
    expect(backdrop).toBeTruthy();
    await userEvent.click(backdrop!);

    expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
  });

  it("does not close when clicking inside the sheet", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const dialog = screen.getByRole("dialog", { name: "Navigation" });
    await userEvent.click(dialog);

    expect(screen.getByRole("dialog", { name: "Navigation" })).toBeTruthy();
  });

  it("lets the theme picker be used inside the sheet without closing it", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    const dialog = screen.getByRole("dialog", { name: "Navigation" });

    await userEvent.click(within(dialog).getByRole("button", { name: "Choose theme" }));

    // The theme menu opens and the sheet stays open.
    const themeMenu = screen.getByRole("menu", { name: "Themes" });
    expect(screen.getByRole("dialog", { name: "Navigation" })).toBeTruthy();

    await userEvent.click(within(themeMenu).getByRole("menuitemradio", { name: /Heritage/ }));

    await waitFor(() => {
      expect(document.documentElement.dataset.palette).toBe("heritage");
    });
    // The sheet is still open after choosing a theme.
    expect(screen.getByRole("dialog", { name: "Navigation" })).toBeTruthy();
  });

  it("locks background scrolling while the sheet is open and restores it on close", async () => {
    mobileView();
    renderShell("/", false);

    const content = document.querySelector(".shell-content") as HTMLElement;
    expect(document.body.style.overflow).toBe("");
    expect(content.style.overflow).toBe("");

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    expect(document.body.style.overflow).toBe("hidden");
    expect(content.style.overflow).toBe("hidden");

    fireEvent.keyDown(document, { key: "Escape" });

    await waitFor(() => {
      expect(document.body.style.overflow).toBe("");
      expect(content.style.overflow).toBe("");
    });
  });

  it("restores background scrolling when unmounted with the sheet open", async () => {
    mobileView();
    const { unmount } = renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    const content = document.querySelector(".shell-content") as HTMLElement;
    expect(document.body.style.overflow).toBe("hidden");
    expect(content.style.overflow).toBe("hidden");

    unmount();

    expect(document.body.style.overflow).toBe("");
    expect(content.isConnected ? content.style.overflow : "").toBe("");
  });

  it("shows the brand block at the top of the mobile sheet", async () => {
    mobileView();
    renderShell("/", false);

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));

    const dialog = screen.getByRole("dialog", { name: "Navigation" });
    const brand = dialog.querySelector(".shell-brand");
    expect(brand).toBeTruthy();
    expect(brand!.textContent).toContain("All-Togetharr");
    expect(brand!.querySelector(".shell-brand-signal")?.textContent).toBe("AT");
    expect(dialog.firstElementChild).toBe(brand);
  });

  it("exposes aria-expanded and aria-controls on the Menu button", async () => {
    mobileView();
    renderShell("/", false);

    const menuButton = screen.getByRole("button", { name: "Open navigation" });
    expect(menuButton.getAttribute("aria-expanded")).toBe("false");
    const controls = menuButton.getAttribute("aria-controls");
    expect(controls).toBe("shell-mobile-menu");

    await userEvent.click(menuButton);

    expect(menuButton.getAttribute("aria-expanded")).toBe("true");
    const dialog = screen.getByRole("dialog", { name: "Navigation" });
    expect(dialog.id).toBe(controls);
  });
});

function renderAt(path: string, role = "admin") {
  window.history.replaceState(null, "", path);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <Shell user={{ name: "alice" }} onLogout={() => {}} role={role}>
            <div>content</div>
          </Shell>
        </ThemeProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("top bar titles", () => {
  it("shows Wanted for /wanted", () => {
    renderAt("/wanted");

    expect(screen.getByRole("heading", { level: 1, name: "Wanted" })).toBeTruthy();
  });

  it("shows Settings for /settings/media", () => {
    renderAt("/settings/media");

    expect(screen.getByRole("heading", { level: 1, name: "Settings" })).toBeTruthy();
  });

  it("shows Import movies for /movies/import", () => {
    renderAt("/movies/import");

    expect(screen.getByRole("heading", { level: 1, name: "Import movies" })).toBeTruthy();
  });

  it("shows Import series for /series/import", () => {
    renderAt("/series/import");

    expect(screen.getByRole("heading", { level: 1, name: "Import series" })).toBeTruthy();
  });

  it("shows Library for /titles/5", () => {
    renderAt("/titles/5");

    expect(screen.getByRole("heading", { level: 1, name: "Library" })).toBeTruthy();
  });

  it("shows Library for /library", () => {
    renderAt("/library");

    expect(screen.getByRole("heading", { level: 1, name: "Library" })).toBeTruthy();
  });

  it("shows the movie's name in the top bar on a title page", async () => {
    fakeApi({
      "GET /api/v1/titles/5": () =>
        json({
          id: 5,
          type: "movie",
          tmdb_id: 1,
          tvdb_id: null,
          imdb_id: null,
          name: "E2E Movie",
          year: 2024,
          overview: null,
          poster_path: null,
          status: "available",
          monitored: true,
          tags: [],
          added_at: "2026-01-01T00:00:00Z",
          seasons: [],
          in_cinemas_at: null,
          digital_release_at: null,
          physical_release_at: null,
          minimum_availability: "announced",
          available: true,
          available_on: null,
          jellyfin_url: null,
          watched_by: [],
        }),
      "GET /api/v1/titles/5/releases": () =>
        json({ title_id: 5, searched_at: null, cached: false, indexers: [], releases: [] }),
      "GET /api/v1/titles/5/downloads": () => json({ items: [] }),
      "GET /api/v1/titles/5/files": () => json({ items: [] }),
      "GET /api/v1/titles/5/history": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    });

    window.history.replaceState(null, "", "/titles/5");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <MemoryRouter initialEntries={["/titles/5"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Shell user={{ name: "alice" }} onLogout={() => {}}>
              <Routes>
                <Route path="/titles/:id" element={<TitlePage role="admin" />} />
              </Routes>
            </Shell>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("heading", { level: 1, name: "E2E Movie" })).toBeTruthy();
    expect(document.title).toBe("E2E Movie · All-Togetharr");
  });

  it("keeps a very long page title whole on the heading and in its tooltip", async () => {
    const LONG =
      "The Extremely Long and Completely Unreasonable Movie Title That Keeps Going and Going Well Past Any Sensible Limit For Sure Indeed!! Wow!";
    function LongTitlePage() {
      usePageTitle(LONG);
      return null;
    }
    window.history.replaceState(null, "", "/");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <MemoryRouter initialEntries={["/"]}>
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <Shell user={{ name: "alice" }} onLogout={() => {}}>
              <LongTitlePage />
            </Shell>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    const heading = await screen.findByRole("heading", { level: 1, name: LONG });
    expect(heading.getAttribute("title")).toBe(LONG);
  });
});

function renderShell(initialPath = "/", _mobile = false, user: { name: string } | null | undefined = { name: "alice" }, role = "admin") {
  window.history.replaceState(null, "", initialPath);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <Shell user={user} onLogout={() => {}} role={role}>
            <HomePage role={role} />
          </Shell>
        </ThemeProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}
