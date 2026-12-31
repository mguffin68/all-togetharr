import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { THEME_STORAGE_KEY, ThemeProvider } from "./theme";
import { fakeApi, healthy, json, noContent, unauthorized } from "./test/fakeApi";

const ADMIN = { id: 1, name: "mike", role: "admin", auth_source: "local", ntfy_topic: null, jellyfin_linked: false };
const REQUESTER = { id: 2, name: "sam", role: "requester", auth_source: "local", ntfy_topic: null, jellyfin_linked: false };

function renderApp(path: string) {
  window.history.replaceState(null, "", path);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

let originalSwDescriptor: PropertyDescriptor | undefined;
let registerMock: ReturnType<typeof vi.fn>;
let updateMock: ReturnType<typeof vi.fn>;
let onlineState = true;

beforeEach(() => {
  onlineState = true;
  onlineManager.setOnline(true);
  vi.spyOn(navigator, "onLine", "get").mockImplementation(() => onlineState);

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
  updateMock = vi.fn().mockResolvedValue(undefined);
  registerMock = vi.fn().mockResolvedValue({ update: updateMock });
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { register: registerMock },
  });

  document.head.innerHTML = [
    '<meta name="theme-color" content="#12306b" media="(prefers-color-scheme: light)">',
    '<meta name="theme-color" content="#0e1e42" media="(prefers-color-scheme: dark)">',
  ].join("");
});

afterEach(() => {
  cleanup();
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.palette;
  document.head.innerHTML = "";
  window.history.replaceState(null, "", "/");
  if (originalSwDescriptor) {
    Object.defineProperty(navigator, "serviceWorker", originalSwDescriptor);
  } else {
    Reflect.deleteProperty(navigator as unknown as Record<string, unknown>, "serviceWorker");
  }
});

describe("phone shell routing and admin isolation", () => {
  it("redirects /m to /m/discover and renders exactly two bottom tabs", async () => {
    const api = fakeApi({
      "GET /api/health": () => json({ status: "ok", version: "1.0.0", commit: "abc1234" }),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/m");

    await waitFor(() => {
      expect(window.location.pathname).toBe("/m/discover");
    });
    expect(await screen.findByRole("heading", { level: 2, name: "Discover" })).toBeTruthy();

    const nav = screen.getByRole("navigation", { name: "Phone navigation" });
    const links = within(nav).getAllByRole("link");
    expect(links).toHaveLength(2);
    expect(links[0].textContent).toContain("Discover");
    expect(links[0].getAttribute("href")).toBe("/m/discover");
    expect(links[0].getAttribute("aria-current")).toBe("page");
    expect(links[1].textContent).toContain("Library");
    expect(links[1].getAttribute("href")).toBe("/m/library");
    expect(links[1].getAttribute("aria-current")).toBeNull();

    // Must not call desktop admin/manager endpoints like health checks
    expect(api.calls.some((c) => c.path.includes("health/checks") || c.path.includes("system/health"))).toBe(false);
    // Must not render desktop sidebar nav
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
  });

  it("navigates between Discover and Library", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(ADMIN),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Discover" });

    const nav = screen.getByRole("navigation", { name: "Phone navigation" });
    await user.click(within(nav).getByRole("link", { name: "Library" }));

    expect(window.location.pathname).toBe("/m/library");
    expect(screen.getByRole("heading", { level: 2, name: "Library" })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "Library" }).getAttribute("aria-current")).toBe("page");
  });

  it("normalizes trailing slash on /m/library/ for header title and active tab", async () => {
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/m/library/");
    await screen.findByRole("heading", { level: 2, name: "Library" });
    expect(screen.getByRole("heading", { level: 1, name: "Library" })).toBeTruthy();

    const nav = screen.getByRole("navigation", { name: "Phone navigation" });
    expect(within(nav).getByRole("link", { name: "Library" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).getByRole("link", { name: "Discover" }).getAttribute("aria-current")).toBeNull();
  });

  it.each(["/m/settings", "/m/queue", "/m/system", "/m/requests", "/m/admin"])(
    "redirects admin/desktop path %s to /m/discover",
    async (path) => {
      fakeApi({
        "GET /api/health": healthy("1.0.0"),
        "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
        "GET /api/v1/auth/me": () => json(ADMIN),
      });

      renderApp(path);
      await waitFor(() => {
        expect(window.location.pathname).toBe("/m/discover");
      });
      expect(await screen.findByRole("heading", { level: 2, name: "Discover" })).toBeTruthy();
      expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    },
  );

  it("registers the service worker with scope /m/ and updateViaCache none only on /m/*", async () => {
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/library");
    await screen.findByRole("navigation", { name: "Main navigation" });
    expect(registerMock).not.toHaveBeenCalled();

    cleanup();

    renderApp("/m/discover");
    await screen.findByRole("navigation", { name: "Phone navigation" });
    expect(registerMock).toHaveBeenCalledTimes(1);
    expect(registerMock).toHaveBeenCalledWith("/sw.js", {
      scope: "/m/",
      updateViaCache: "none",
    });
  });
});

describe("phone shell auth and setup gating", () => {
  it("renders a desktop-setup notice instead of SetupForm when setup is required", async () => {
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: true, jellyfin_enabled: false }),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Finish setup on desktop" });

    const desktopLink = screen.getByRole("link", { name: /Open full desktop site/i });
    expect(desktopLink.getAttribute("href")).toBe("/?site=desktop");
    expect(desktopLink.getAttribute("target")).toBe("_blank");
    expect(desktopLink.getAttribute("rel")).toContain("noopener");
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByLabelText(/Confirm password/i)).toBeNull();
  });

  it("supports inline local sign-in and lands on the requested phone route", async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      "GET /api/health": () => json({ status: "ok", version: "1.0.0", commit: "deadbeef" }),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => unauthorized(),
      "POST /api/v1/auth/login": () => json(REQUESTER),
    });

    renderApp("/m/library");
    await screen.findByRole("heading", { level: 2, name: "Sign in" });
    expect(screen.queryByRole("navigation", { name: "Phone navigation" })).toBeNull();

    await user.type(screen.getByLabelText("Name"), "sam");
    await user.type(screen.getByLabelText("Password"), "secret123456");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await screen.findByRole("heading", { level: 2, name: "Library" });
    expect(window.location.pathname).toBe("/m/library");
    const loginCall = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/login");
    expect(loginCall?.body).toEqual({ name: "sam", password: "secret123456" });
  });

  it("phone sign-in tabs support ArrowLeft/ArrowRight, aria-controls and tabpanels", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": () => unauthorized(),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Sign in" });
    const accountTab = screen.getByRole("tab", { name: "Account" });
    const serverTab = screen.getByRole("tab", { name: "Jellyfin" });
    expect(accountTab.getAttribute("type")).toBe("button");
    expect(accountTab.getAttribute("aria-controls")).toBe("phone-login-panel-account");
    expect(serverTab.getAttribute("aria-controls")).toBe("phone-login-panel-server");
    const accountPanel = screen.getByRole("tabpanel");
    expect(accountPanel.id).toBe("phone-login-panel-account");
    expect(accountPanel.getAttribute("aria-labelledby")).toBe("phone-login-tab-account");

    accountTab.focus();
    await user.keyboard("{ArrowRight}");
    expect(serverTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(serverTab);
    const serverPanel = screen.getByRole("tabpanel");
    expect(serverPanel.id).toBe("phone-login-panel-server");
    expect(within(serverPanel).getByLabelText("Jellyfin username")).toBeTruthy();

    await user.keyboard("{ArrowLeft}");
    expect(accountTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(accountTab);
    expect(screen.getByRole("tabpanel").id).toBe("phone-login-panel-account");
  });

  it("supports Jellyfin sign-in when jellyfin_enabled is true", async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": () => unauthorized(),
      "POST /api/v1/auth/jellyfin": () => json({ ...REQUESTER, auth_source: "jellyfin" }),
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Jellyfin" });
    await user.click(screen.getByRole("tab", { name: "Jellyfin" }));

    await user.type(screen.getByLabelText("Jellyfin username"), "sam");
    await user.type(screen.getByLabelText("Password"), "jf-pass");
    await user.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    await screen.findByRole("heading", { level: 2, name: "Discover" });
    const jfCall = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/jellyfin");
    expect(jfCall?.body).toEqual({ username: "sam", password: "jf-pass" });
  });

  it("shows the Silo hint and posts to /api/v1/auth/silo when Silo is active", async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/silo": () => json({ ...REQUESTER, auth_source: "silo" }),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Sign in" });
    expect(screen.queryByRole("tab", { name: "Jellyfin" })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Silo" }));

    const username = screen.getByLabelText("Silo username");
    expect(username.id).toBe("phone-jf-name");
    expect(username.getAttribute("name")).toBe("jf-username");
    expect(username.getAttribute("class")).toContain("phone-input");
    expect(username.getAttribute("autocomplete")).toBe("username");
    const hintText =
      "If your Silo account has more than one profile, type name#Profile. For a profile with a PIN, type password#PIN.";
    const describedBy = username.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    expect(document.getElementById(describedBy!)?.textContent).toBe(hintText);

    await user.type(username, "sam#Home");
    await user.type(screen.getByLabelText("Password"), "secret#1");
    await user.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    await screen.findByRole("heading", { level: 2, name: "Discover" });
    const call = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/silo");
    expect(call?.body).toEqual({ username: "sam#Home", password: "secret#1" });
  });

  it("Jellyfin sign-in has no Silo hint and keeps its field ids", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Jellyfin" });
    await user.click(screen.getByRole("tab", { name: "Jellyfin" }));
    const username = screen.getByLabelText("Jellyfin username");
    expect(username.id).toBe("phone-jf-name");
    expect(username.getAttribute("aria-describedby")).toBeNull();
    expect(screen.queryByText(/type name#Profile/)).toBeNull();
  });

  it("media_server null shows only the Account form on phone", async () => {
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () =>
        json({ required: false, jellyfin_enabled: true, media_server: null }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Sign in" });
    expect(screen.queryByRole("tab", { name: /Jellyfin|Silo/ })).toBeNull();
    expect(screen.getByLabelText("Name")).toBeTruthy();
    expect(screen.queryByLabelText(/username$/)).toBeNull();
  });

  it("404 from the phone server sign-in reloads auth-setup, shows the new server and keeps the message", async () => {
    const user = userEvent.setup();
    let setupCalls = 0;
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => {
        setupCalls += 1;
        return json(setupData);
      },
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/silo": () => {
        setupData = { required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } };
        return json({ detail: "Silo sign-in isn't available." }, 404);
      },
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Silo" });
    await user.click(screen.getByRole("tab", { name: "Silo" }));
    await user.type(screen.getByLabelText("Silo username"), "sam");
    await user.type(screen.getByLabelText("Password"), "secret");
    await user.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    expect(await screen.findByRole("tab", { name: "Jellyfin" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Silo" })).toBeNull();
    await waitFor(() => expect(setupCalls).toBeGreaterThanOrEqual(2));
    const newUsername = screen.getByLabelText("Jellyfin username") as HTMLInputElement;
    expect(newUsername.value).toBe("");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Silo sign-in isn't available.",
    );
  });

  it("409 from the phone server sign-in reloads auth-setup and keeps the message", async () => {
    const user = userEvent.setup();
    let setupCalls = 0;
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => {
        setupCalls += 1;
        return json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } });
      },
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/jellyfin": () =>
        json({ detail: "An account named sam already exists. Ask an admin." }, 409),
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Jellyfin" });
    await user.click(screen.getByRole("tab", { name: "Jellyfin" }));
    await user.type(screen.getByLabelText("Jellyfin username"), "sam");
    await user.type(screen.getByLabelText("Password"), "secret");
    await user.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    expect((await screen.findByRole("alert")).textContent).toContain(
      "An account named sam already exists. Ask an admin.",
    );
    await waitFor(() => expect(setupCalls).toBeGreaterThanOrEqual(2));
    expect(screen.getByRole("alert").textContent).toContain(
      "An account named sam already exists. Ask an admin.",
    );
  });

  it("when the server disappears while its phone tab is open, shows the Account form and clears input", async () => {
    const user = userEvent.setup();
    let setupCalls = 0;
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => {
        setupCalls += 1;
        return json(setupData);
      },
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/silo": () => {
        setupData = { required: false, media_server: null };
        return json({ detail: "Silo sign-in isn't available." }, 404);
      },
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Silo" });
    await user.click(screen.getByRole("tab", { name: "Silo" }));
    await user.type(screen.getByLabelText("Silo username"), "sam");
    await user.type(screen.getByLabelText("Password"), "secret");
    await user.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    await waitFor(() => expect(setupCalls).toBeGreaterThanOrEqual(2));
    await waitFor(() => {
      expect(screen.queryByRole("tab")).toBeNull();
    });
    expect(screen.getByLabelText("Name")).toBeTruthy();
    expect(screen.queryByLabelText("Silo username")).toBeNull();
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Silo sign-in isn't available.",
    );
  });

  it("clears a stale phone server refusal when the Account form is submitted", async () => {
    const user = userEvent.setup();
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json(setupData),
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/silo": () => {
        setupData = { required: false, media_server: null };
        return json({ detail: "Silo sign-in isn't available." }, 404);
      },
      "POST /api/v1/auth/login": () => json({ detail: "Invalid name or password" }, 401),
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Silo" });
    await user.click(screen.getByRole("tab", { name: "Silo" }));
    await user.type(screen.getByLabelText("Silo username"), "sam");
    await user.type(screen.getByLabelText("Password"), "secret");
    await user.click(screen.getByRole("button", { name: "Sign in with Silo" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Silo sign-in isn't available.",
    );
    await waitFor(() => expect(screen.queryByRole("tab")).toBeNull());

    await user.type(screen.getByLabelText("Name"), "sam");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("Invalid name or password"),
    );
    const alerts = screen.getAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0].textContent).not.toContain("Silo sign-in isn't available.");
  });

  it("allows Jellyfin sign-in with an empty password", async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": () => unauthorized(),
      "POST /api/v1/auth/jellyfin": () => json({ ...REQUESTER, auth_source: "jellyfin" }),
    });

    renderApp("/m/discover");
    await screen.findByRole("tab", { name: "Jellyfin" });
    await user.click(screen.getByRole("tab", { name: "Jellyfin" }));

    await user.type(screen.getByLabelText("Jellyfin username"), "sam");
    await user.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    await screen.findByRole("heading", { level: 2, name: "Discover" });
    const jfCall = api.calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/jellyfin");
    expect(jfCall?.body).toEqual({ username: "sam", password: "" });
  });
});

describe("phone account menu and theme-color sync", () => {
  it("shows identity, toggles Light/Dark theme + meta theme-color, links to desktop, shows commit, and signs out", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/health": () => json({ status: "ok", version: "0.2.0", commit: "1a2b3c4" }),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(ADMIN),
      "POST /api/v1/auth/logout": () => noContent(),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Discover" });

    // ThemeProvider deduplicates meta[name="theme-color"] and strips media attributes
    const initialMetas = document.querySelectorAll('meta[name="theme-color"]');
    expect(initialMetas).toHaveLength(1);
    expect(initialMetas[0].getAttribute("media")).toBeNull();
    expect(initialMetas[0].getAttribute("content")).toBe("#12306b");

    const trigger = screen.getByRole("button", { name: "Account menu" });
    await user.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Account menu" });
    expect(within(dialog).getByText("mike")).toBeTruthy();
    expect(within(dialog).getByText("admin")).toBeTruthy();
    expect(within(dialog).getByText("API 0.2.0 · 1a2b3c4")).toBeTruthy();

    const desktopLink = within(dialog).getByRole("link", { name: /Open full desktop site/i });
    expect(desktopLink.getAttribute("href")).toBe("/?site=desktop");
    expect(desktopLink.getAttribute("target")).toBe("_blank");
    expect(desktopLink.getAttribute("rel")).toContain("noopener");

    const darkBtn = within(dialog).getByRole("button", { name: "Dark" });
    darkBtn.focus();
    await user.click(darkBtn);
    expect(darkBtn.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(darkBtn);
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.dataset.palette).toBe("station-night");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("station-night");
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute("content")).toBe("#0e1e42");

    // Clicking the backdrop closes the dialog and restores focus to trigger
    await user.click(screen.getByRole("presentation"));
    expect(screen.queryByRole("dialog", { name: "Account menu" })).toBeNull();
    expect(document.activeElement).toBe(trigger);

    // Reopen, Escape closes dialog and restores focus to trigger
    await user.click(trigger);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Account menu" })).toBeNull();
    expect(document.activeElement).toBe(trigger);

    // Reopen and sign out
    await user.click(trigger);
    await user.click(within(screen.getByRole("dialog", { name: "Account menu" })).getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { level: 2, name: "Sign in" });
  });

  it("shows dev fallback when commit is omitted from /api/health", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/health": () => json({ status: "ok", version: "0.2.0", commit: null }),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Discover" });
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    expect(screen.getByText("API 0.2.0 · dev")).toBeTruthy();
  });
});

describe("phone shell offline and server-unreachable recovery", () => {
  it("shows offline panel on cold launch and auto-recovers when online event fires", async () => {
    onlineState = false;
    let setupCalls = 0;
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => {
        setupCalls += 1;
        if (!onlineState) throw new TypeError("Failed to fetch");
        return json({ required: false, jellyfin_enabled: false });
      },
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "You're offline" });
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();

    await act(async () => {
      onlineState = true;
      window.dispatchEvent(new Event("online"));
    });

    await screen.findByRole("heading", { level: 2, name: "Discover" });
    expect(setupCalls).toBeGreaterThanOrEqual(2);
  });

  it("shows inline offline banner when already signed in", async () => {
    fakeApi({
      "GET /api/health": healthy("1.0.0"),
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Discover" });

    act(() => {
      onlineState = false;
      window.dispatchEvent(new Event("offline"));
    });

    await screen.findByText(/You're offline — showing last loaded screen/i);
    expect(screen.getByRole("heading", { level: 2, name: "Discover" })).toBeTruthy();
  });

  it("shows server-unreachable panel on 503 and recovers via Retry", async () => {
    const user = userEvent.setup();
    let down = true;
    fakeApi({
      "GET /api/health": () => (down ? json({ status: "error" }, 503) : json({ status: "ok", version: "1.0.0", commit: "abc1234" })),
      "GET /api/v1/auth/setup": () => (down ? json({ detail: "Service Unavailable" }, 503) : json({ required: false, jellyfin_enabled: false })),
      "GET /api/v1/auth/me": () => json(REQUESTER),
    });

    renderApp("/m/discover");
    await screen.findByRole("heading", { level: 2, name: "Can't reach the server" });

    down = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByRole("heading", { level: 2, name: "Discover" });
  });

  it("shows server-unreachable panel when health fails before setup loads", async () => {
    fakeApi({
      "GET /api/health": () => {
        throw new TypeError("Network error");
      },
      "GET /api/v1/auth/setup": () => new Promise(() => {}),
    });

    renderApp("/m/discover");
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 2, name: "Can't reach the server" })).toBeTruthy();
    });
    expect(fireEvent.click(screen.getByRole("button", { name: "Retry" }))).toBe(true);
  });
});
