import { StrictMode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json, noContent, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = { id: 1, name: "alice", role: "admin", auth_source: "local" };
const guideAlice = { ...alice, setup_state: "guide" };
const bob = { id: 2, name: "bob", role: "admin", auth_source: "local" };
const guideBob = { ...bob, setup_state: "guide" };
const viewerBob = { ...bob, role: "viewer" };
const SIGN_OUT_MESSAGE = "Couldn't sign out. You're still signed in.";

type Person = typeof alice & { setup_state?: string };

/** A server that knows who is signed in. `logout` replaces the normal sign-out answer. */
function start(
  url: string,
  options: { first?: Person | null; next?: Person; logout?: Handler } = {},
) {
  const server = { person: options.first === undefined ? alice : options.first };
  window.history.replaceState(null, "", url);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => (server.person ? json(server.person) : unauthorized()),
    "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 48 }),
    "POST /api/v1/auth/logout":
      options.logout ??
      (() => {
        server.person = null;
        return noContent();
      }),
    "POST /api/v1/auth/login": () => {
      server.person = options.next ?? bob;
      return json(server.person);
    },
  });
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
  const checkSession = () =>
    act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });
  return { api, server, checkSession };
}

function address() {
  return window.location.pathname + window.location.search + window.location.hash;
}

function gate() {
  let open!: (response: Response) => void;
  const answer = new Promise<Response>((resolve) => {
    open = resolve;
  });
  return { answer, open: (response: Response) => act(async () => open(response)) };
}

async function clickSignOut(user: ReturnType<typeof userEvent.setup>, phone = false) {
  if (phone) {
    await screen.findByRole("navigation", { name: "Phone navigation" });
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    const menu = screen.getByRole("dialog", { name: "Account menu" });
    await user.click(within(menu).getByRole("button", { name: "Sign out" }));
    return;
  }
  const button = await screen.findByRole("button", { name: "Sign out" });
  await user.click(button);
}

async function signIn(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole("heading", { name: "Sign in" });
  await user.type(screen.getByLabelText("Name"), "someone");
  await user.type(screen.getByLabelText("Password"), "correct horse");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

async function goTo(url: string) {
  await act(async () => {
    window.history.pushState(null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
}

/** Records the headings of every state the page goes through. */
function recordScreens() {
  const seen: string[] = [];
  const observer = new MutationObserver(() => {
    const headings = Array.from(document.querySelectorAll("h1, h2"), (h) => h.textContent);
    const state = headings.join(" / ");
    if (seen[seen.length - 1] !== state) seen.push(state);
  });
  observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  return { seen, stop: () => observer.disconnect() };
}

/** How many requests carried the first person's search text. */
function searches(api: ReturnType<typeof fakeApi>) {
  return api.calls.filter((call) => call.search.toString().includes("alice-secret")).length;
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState(null, "", "/");
});

describe("the address after signing out", () => {
  it.each<[string, string, Person]>([
    ["/calendar?view=agenda", "/", alice],
    ["/search?q=alice-secret", "/", alice],
    ["/settings/media#keys", "/", alice],
    ["/setup/tmdb", "/", guideAlice],
    ["/setup/ready", "/", guideAlice],
    ["/m/library?q=alice-secret", "/m/discover", alice],
    ["/m/discover", "/m/discover", alice],
  ])("goes from %s to %s in one step", async (url, startPage, first) => {
    const user = userEvent.setup();
    start(url, { first });
    await screen.findByRole("button", {
      name: url.startsWith("/m/") ? "Account menu" : "Sign out",
    });
    const before = window.history.length;
    const screens = recordScreens();

    await clickSignOut(user, url.startsWith("/m/"));
    await screen.findByRole("heading", { name: "Sign in" });
    screens.stop();

    expect(address()).toBe(startPage);
    expect(window.history.length).toBe(before);
    // From the first signed-out screen on, only the start page's sign-in is drawn.
    const signedOut = screens.seen.slice(screens.seen.findIndex((s) => s.includes("Sign in")));
    expect(signedOut).toEqual(["All-Togetharr / Sign in"]);
    expect(screens.seen.join()).not.toContain("Home");
  });

  it("goes to the start page when the server answers 401", async () => {
    const user = userEvent.setup();
    start("/search?q=alice-secret", { logout: unauthorized });
    await clickSignOut(user);
    await screen.findByRole("heading", { name: "Sign in" });
    expect(address()).toBe("/");
  });

  it.each<[string, Handler]>([
    ["a 500", () => json({ detail: "Server error" }, 500)],
    [
      "a network error",
      () => {
        throw new TypeError("Failed to fetch");
      },
    ],
  ])("keeps the address when the sign-out fails with %s", async (_label, logout) => {
    const user = userEvent.setup();
    const { server, checkSession } = start("/m/library?q=alice-secret", { logout });
    await clickSignOut(user, true);
    expect(await screen.findByText(SIGN_OUT_MESSAGE)).toBeTruthy();
    expect(address()).toBe("/m/library?q=alice-secret");

    // The failed try is over: a session that ends later still keeps the address.
    server.person = null;
    await checkSession();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(address()).toBe("/m/library?q=alice-secret");
  });

  it("goes to the start page from the page that is open when the answer arrives", async () => {
    const user = userEvent.setup();
    const { answer, open } = gate();
    start("/calendar", { logout: () => answer });
    await clickSignOut(user);
    await user.click(screen.getByRole("link", { name: "Signed in as alice" }));
    await waitFor(() => expect(address()).toBe("/account"));

    await open(noContent());
    await screen.findByRole("heading", { name: "Sign in" });
    expect(address()).toBe("/");
  });

  it("does not wait for a slow sign-out answer, and that answer never moves the next person", async () => {
    const user = userEvent.setup();
    const { answer, open } = gate();
    const { server, checkSession } = start("/search?q=alice-secret", { logout: () => answer });
    await clickSignOut(user);
    server.person = null;
    await checkSession();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(address()).toBe("/");

    await signIn(user);
    await screen.findByRole("link", { name: "Signed in as bob" });
    await goTo("/calendar?view=month");
    await open(noContent());
    await screen.findByRole("link", { name: "Signed in as bob" });
    expect(address()).toBe("/calendar?view=month");
  });
});

describe("the address when nobody signed out", () => {
  it("stays when the session ends by itself and the same person signs in again", async () => {
    const user = userEvent.setup();
    const { server, checkSession } = start("/search?q=alice-secret", { next: alice });
    await screen.findByRole("link", { name: "Signed in as alice" });
    server.person = null;
    await checkSession();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(address()).toBe("/search?q=alice-secret");

    await signIn(user);
    await screen.findByRole("link", { name: "Signed in as alice" });
    expect(address()).toBe("/search?q=alice-secret");
  });

  it("goes to the start page when someone else signs in after the session ended", async () => {
    const user = userEvent.setup();
    const { api, server, checkSession } = start("/m/library?q=alice-secret");
    await screen.findByRole("navigation", { name: "Phone navigation" });
    await waitFor(() => expect(searches(api)).toBeGreaterThan(0));
    server.person = null;
    await checkSession();
    await screen.findByRole("heading", { name: "Sign in" });
    const before = searches(api);

    await signIn(user);
    await screen.findByRole("navigation", { name: "Phone navigation" });
    expect(address()).toBe("/m/discover");
    expect(searches(api)).toBe(before);
  });

  it("goes to the start page when the session check finds someone else", async () => {
    const { api, server, checkSession } = start("/search?q=alice-secret");
    await screen.findByRole("link", { name: "Signed in as alice" });
    await waitFor(() => expect(searches(api)).toBeGreaterThan(0));
    const before = searches(api);
    server.person = bob;
    await checkSession();
    await screen.findByRole("link", { name: "Signed in as bob" });
    expect(address()).toBe("/");
    expect(searches(api)).toBe(before);
  });

  it.each(["/library?type=series", "/m/library?q=dune"])(
    "stays at %s when the link was opened while signed out",
    async (url) => {
      const user = userEvent.setup();
      start(url, { first: null });
      await signIn(user);
      await screen.findByRole("navigation", { name: /^(Main|Phone) navigation$/ });
      expect(address()).toBe(url);
    },
  );
});

describe("the next person after a sign-out", () => {
  it("gets their own Home, not the settings page or the setup", async () => {
    const user = userEvent.setup();
    start("/setup/tmdb", { first: guideAlice, next: viewerBob });
    await clickSignOut(user);
    await screen.findByRole("heading", { name: "Sign in" });
    const screens = recordScreens();
    await signIn(user);
    expect(await screen.findByRole("heading", { level: 1, name: "Home" })).toBeTruthy();
    screens.stop();
    expect(address()).toBe("/");
    expect(screens.seen.join()).not.toMatch(/Set up All-Togetharr|Step \d of 6/);
  });

  it("gets the setup when their own account still needs it", async () => {
    const user = userEvent.setup();
    start("/settings/media", { next: guideBob });
    await clickSignOut(user);
    await signIn(user);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Set up All-Togetharr" }),
    ).toBeTruthy();
    expect(window.location.pathname).toMatch(/^\/setup(\/|$)/);
  });

  it("starts at the start page even after pressing Back to an older search", async () => {
    const user = userEvent.setup();
    const { api } = start("/m/library?q=alice-secret");
    await waitFor(() => expect(searches(api)).toBeGreaterThan(0));
    await clickSignOut(user, true);
    await screen.findByRole("heading", { name: "Sign in" });
    await goTo("/m/library?q=alice-secret");
    const before = searches(api);
    await signIn(user);
    await screen.findByRole("navigation", { name: "Phone navigation" });
    expect(address()).toBe("/m/discover");
    expect(searches(api)).toBe(before);
  });
});
