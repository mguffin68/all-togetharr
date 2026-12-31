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

function setupStepRoutes(): Record<string, Handler> {
  return {
    "GET /api/v1/settings/tmdb.api_key": () =>
      json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
    "GET /api/v1/download-client": () => json({ detail: "Not Found" }, 404),
    "GET /api/v1/download-client/engine-token": () => json({ available: false }),
    "GET /api/v1/remote-path-mappings": () => json([]),
    "GET /api/v1/indexers": () => json([]),
    "GET /api/v1/root-folders": () => json({ items: [] }),
    "GET /api/v1/media-server/servers": () => json([]),
  };
}

function renderApp(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <App />
        </ThemeProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
}

function api(routes: Record<string, Handler>) {
  return fakeApi({ "GET /api/health": healthy(), ...routes });
}

async function fillCredentials(name: string, password: string) {
  await userEvent.type(screen.getByLabelText("Name"), name);
  await userEvent.type(screen.getByLabelText("Password"), password);
}

async function fillSetup(name: string, password: string, repeat = password) {
  await userEvent.type(screen.getByLabelText("Name"), name);
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.type(screen.getByLabelText("Repeat password"), repeat);
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("first-run setup", () => {
  it("shows the setup screen when no users exist", async () => {
    api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();

    expect(await screen.findByRole("heading", { name: "Create the admin account" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    expect(screen.getByLabelText("Password").getAttribute("type")).toBe("password");
  });

  it("shows the welcome, intro, password hint, repeat field and next-step line", async () => {
    api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });

    expect(screen.getByRole("heading", { name: "Welcome aboard" })).toBeTruthy();
    expect(
      screen.getByText(
        "One library, one queue, one place to look when something is late. First, create the admin account. It can change every setting.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Next: connect TMDB, a download client, indexers and your folders. You can skip any step and come back.",
      ),
    ).toBeTruthy();

    const password = screen.getByLabelText("Password");
    const describedBy = password.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    const hint = document.getElementById(describedBy!);
    expect(hint?.textContent).toBe("At least 8 characters.");
    expect(hint?.getAttribute("role")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    const repeat = screen.getByLabelText("Repeat password");
    expect(repeat.getAttribute("type")).toBe("password");
    expect(repeat.getAttribute("autocomplete")).toBe("new-password");
  });

  it("refuses mismatched passwords without calling the API", async () => {
    const { calls } = api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse", "different horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect((await screen.findByRole("alert")).textContent).toContain("The passwords don't match.");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    expect(screen.getByRole("heading", { name: "Create the admin account" })).toBeTruthy();
  });

  it("creates the account once the repeated password matches again", async () => {
    let created = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: !created }),
      "POST /api/v1/auth/setup": () => {
        created = true;
        return json(alice, 201);
      },
      "GET /api/v1/auth/me": () => (created ? json(alice) : unauthorized()),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse", "wrong horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));
    await screen.findByText("The passwords don't match.");
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await userEvent.clear(screen.getByLabelText("Repeat password"));
    await userEvent.type(screen.getByLabelText("Repeat password"), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/setup");
    expect(post?.body).toEqual({ name: "alice", password: "correct horse" });
  });

  it("shows the setup frame with no main navigation and no search box", async () => {
    api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });

    expect(screen.getByRole("heading", { level: 1, name: "Set up All-Togetharr" })).toBeTruthy();
    expect(screen.getAllByRole("main")).toHaveLength(1);
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(screen.queryByLabelText("Search library and TMDB")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull();

    const nav = screen.getByRole("navigation", { name: "Setup steps" });
    expect(within(nav).queryAllByRole("link")).toHaveLength(0);
    const items = within(nav).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "1 Admin account",
      "2 TMDB key",
      "3 Download client",
      "4 Indexers",
      "5 Root folders",
      "6 Media server Optional",
    ]);
    expect(items[0].getAttribute("aria-current")).toBe("step");
    expect(within(items[0]).queryByText("Done")).toBeNull();
    expect(items[0].querySelector(".setup-step-state")).toBeNull();
    expect(within(nav).getByText("Optional")).toBeTruthy();
  });

  it("goes from the setup form straight to step 2 with no Home or Loading in between", async () => {
    let created = false;
    let setupAfterPost = 0;
    let resolveSetup: ((response: Response) => void) | null = null;
    api({
      "GET /api/v1/auth/setup": () => {
        if (!created) return json({ required: true });
        setupAfterPost += 1;
        return new Promise<Response>((resolve) => {
          resolveSetup = resolve;
        });
      },
      "POST /api/v1/auth/setup": () => {
        created = true;
        return json(guideAlice, 201);
      },
      "GET /api/v1/auth/me": () => json(guideAlice),
      ...setupStepRoutes(),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    const sawProblem: string[] = [];
    const observer = new MutationObserver(() => {
      if (document.body.textContent?.includes("Loading...")) sawProblem.push("Loading...");
      if (document.querySelector('[aria-label="Main navigation"]'))
        sawProblem.push("Main navigation");
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });

    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    await waitFor(() => expect(setupAfterPost).toBe(1));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    expect(window.location.pathname).toBe("/setup/tmdb");
    expect(screen.queryByRole("heading", { name: "Create the admin account" })).toBeNull();
    expect(screen.queryByText("Loading...")).toBeNull();
    expect(screen.getByRole("button", { name: "Finish later" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();

    await act(async () => {
      resolveSetup!(json({ required: false }));
    });
    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    observer.disconnect();
    expect(sawProblem).toEqual([]);
    expect(window.location.pathname).toBe("/setup/tmdb");
  });

  it("creates the admin account and signs in", async () => {
    let created = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: !created }),
      "POST /api/v1/auth/setup": () => {
        created = true;
        return json(alice, 201);
      },
      "GET /api/v1/auth/me": () => (created ? json(alice) : unauthorized()),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeTruthy();
    expect(screen.getByRole("search")).toBeTruthy();
    expect(screen.getByLabelText("Search library and TMDB")).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/setup");
    expect(post?.body).toEqual({ name: "alice", password: "correct horse" });
    expect(post?.headers.get("Content-Type")).toBe("application/json");
  });

  it("rejects a short password without calling the API", async () => {
    const { calls } = api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "short");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect((await screen.findByRole("alert")).textContent).toContain(
      "Password must be at least 8 characters",
    );
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows the server's message when setup is rejected", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: true }),
      "POST /api/v1/auth/setup": () => json({ detail: "name must not be blank" }, 422),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect((await screen.findByRole("alert")).textContent).toContain("name must not be blank");
    expect(screen.queryByText(/Signed in as/)).toBeNull();
  });

  it("switches to sign in when someone else finished setup first", async () => {
    let done = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: !done }),
      "POST /api/v1/auth/setup": () => {
        done = true;
        return json({ detail: "Already configured" }, 409);
      },
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(calls.filter((c) => c.method === "GET" && c.path === "/api/v1/auth/setup").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("Loading...")).toBeNull();
  });

  it("doesn't warn about the password before the form is submitted", async () => {
    api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await userEvent.type(screen.getByLabelText("Password"), "short");

    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("editing Password clears the mismatch alert", async () => {
    const { calls } = api({ "GET /api/v1/auth/setup": () => json({ required: true }) });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse", "different horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    expect((await screen.findByRole("alert")).textContent).toContain("The passwords don't match.");
    await userEvent.type(screen.getByLabelText("Password"), "x");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("a short password clears an old server error so only one alert shows", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: true }),
      "POST /api/v1/auth/setup": () => json({ detail: "name must not be blank" }, 422),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));
    expect((await screen.findByRole("alert")).textContent).toContain("name must not be blank");

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    await waitFor(() => {
      const alerts = screen.getAllByRole("alert");
      expect(alerts).toHaveLength(1);
      expect(alerts[0].textContent).toContain("Password must be at least 8 characters");
    });
  });

  it("a mismatch clears an old server error so only one alert shows", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: true }),
      "POST /api/v1/auth/setup": () => json({ detail: "name must not be blank" }, 422),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));
    expect((await screen.findByRole("alert")).textContent).toContain("name must not be blank");

    await userEvent.clear(screen.getByLabelText("Repeat password"));
    await userEvent.type(screen.getByLabelText("Repeat password"), "different horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    await waitFor(() => {
      const alerts = screen.getAllByRole("alert");
      expect(alerts).toHaveLength(1);
      expect(alerts[0].textContent).toContain("The passwords don't match.");
    });
  });

  it("shows a readable message for validation errors", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: true }),
      "POST /api/v1/auth/setup": () =>
        json({ detail: [{ type: "string_too_long", loc: ["body", "name"], msg: "too long" }] }, 422),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Create the admin account" });
    await fillSetup("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Check the name and password.");
    expect(alert.textContent).not.toContain("[object Object]");
  });
});

describe("sign in", () => {
  it("shows the sign-in screen when not signed in", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByLabelText("Password").getAttribute("type")).toBe("password");
    expect(screen.queryByText(/Signed in as/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("skips the sign-in screen when the session is still valid", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json(alice),
    });

    renderApp();

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });

  it("signs in with a name and password", async () => {
    let signedIn = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/login");
    expect(post?.body).toEqual({ name: "alice", password: "correct horse" });
    expect(post?.headers.get("Content-Type")).toBe("application/json");
  });

  it("shows an error for a wrong password and stays on the form", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/login": () => json({ detail: "Invalid name or password" }, 401),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await fillCredentials("alice", "wrong password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Invalid name or password");
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("signs out and returns to the sign-in screen", async () => {
    let signedIn = true;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
    });

    renderApp();
    await screen.findByRole("button", { name: "Sign out" });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText(/Signed in as/)).toBeNull();
    expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/logout")).toBe(true);
  });

  it("can sign in again after signing out", async () => {
    let signedIn = true;
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("button", { name: "Sign out" });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Sign in" });
    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });

  it("says when the server can't be reached while checking the session", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => {
        throw new TypeError("Failed to fetch");
      },
    });

    renderApp();

    expect((await screen.findByRole("alert")).textContent).toMatch(/can[’']t reach the server/i);
    expect(screen.queryByLabelText("Password")).toBeNull();
  });

  it("doesn't flash the sign-in form while the session is being checked", async () => {
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => new Promise<Response>(() => {}),
    });

    renderApp();
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/auth/me")).toBe(true));

    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
  });

  it("says when the server can't be reached instead of showing a form", async () => {
    api({
      "GET /api/v1/auth/setup": () => {
        throw new TypeError("Failed to fetch");
      },
    });

    renderApp();

    expect((await screen.findByRole("alert")).textContent).toMatch(/can[’']t reach the server/i);
    await waitFor(() => {
      expect(screen.queryByLabelText("Password")).toBeNull();
    });
  });

  it.each(["/", "/library?type=series", "/settings/media", "/nope"])(
    "shows the signed-out frame with no menu or search at %s",
    async (path) => {
      window.history.replaceState(null, "", path);
      api({
        "GET /api/v1/auth/setup": () => json({ required: false }),
        "GET /api/v1/auth/me": unauthorized,
      });

      renderApp();

      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
      expect(window.location.pathname + window.location.search).toBe(path);
      expect(screen.getByRole("heading", { level: 1, name: "All-Togetharr" })).toBeTruthy();
      expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
      expect(screen.queryByRole("search")).toBeNull();
      expect(screen.queryByLabelText("Search library and TMDB")).toBeNull();
      expect(screen.queryByRole("button", { name: "Open navigation" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Menu" })).toBeNull();
      await waitFor(() => expect(document.title).toBe("Sign in · All-Togetharr"));
    },
  );

  it("signs in at /library?type=series without changing the path and query", async () => {
    let signedIn = false;
    window.history.replaceState(null, "", "/library?type=series");
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(document.title).toBe("Sign in · All-Togetharr");
    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeTruthy();
    expect(screen.getByRole("search")).toBeTruthy();
    expect(window.location.pathname).toBe("/library");
    expect(window.location.search).toBe("?type=series");
    await waitFor(() => expect(document.title).toBe("Library · All-Togetharr"));
  });

  it("signs in with a Silo server tab at /library?type=series", async () => {
    let signedIn = false;
    window.history.replaceState(null, "", "/library?type=series");
    const { calls } = api({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/silo": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    await userEvent.type(screen.getByLabelText("Silo username"), "alice#Home");
    await userEvent.type(screen.getByLabelText("Password"), "secret#123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeTruthy();
    expect(window.location.pathname).toBe("/library");
    expect(window.location.search).toBe("?type=series");
    await waitFor(() => expect(document.title).toBe("Library · All-Togetharr"));
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/silo");
    expect(post?.body).toEqual({ username: "alice#Home", password: "secret#123" });
  });

  it.each([
    ["auth/setup", "/api/v1/auth/setup"],
    ["auth/me", "/api/v1/auth/me"],
  ])("shows Loading... in the signed-out frame while %s never answers", async (_label, pendingPath) => {
    const { calls } = api({
      "GET /api/v1/auth/setup": () =>
        pendingPath === "/api/v1/auth/setup"
          ? new Promise<Response>(() => {})
          : json({ required: false }),
      "GET /api/v1/auth/me": () =>
        pendingPath === "/api/v1/auth/me"
          ? new Promise<Response>(() => {})
          : unauthorized(),
    });

    renderApp();

    await waitFor(() => expect(calls.some((c) => c.path === pendingPath)).toBe(true));
    expect(screen.getByText("Loading...")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "All-Togetharr" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(screen.queryByRole("button", { name: "Open navigation" })).toBeNull();
    await waitFor(() => expect(document.title).toBe("All-Togetharr"));
  });

  it("shows the session error in the signed-out frame when auth/me throws", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => {
        throw new TypeError("Failed to fetch");
      },
    });

    renderApp();

    expect((await screen.findByRole("alert")).textContent).toMatch(/can[’']t reach the server/i);
    expect(screen.getByRole("heading", { level: 1, name: "All-Togetharr" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
    await waitFor(() => expect(document.title).toBe("All-Togetharr"));
  });

  it("shows the setup error in the signed-out frame when auth/setup throws", async () => {
    api({
      "GET /api/v1/auth/setup": () => {
        throw new TypeError("Failed to fetch");
      },
    });

    renderApp();

    expect((await screen.findByRole("alert")).textContent).toMatch(/can[’']t reach the server/i);
    expect(screen.getByRole("heading", { level: 1, name: "All-Togetharr" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
    await waitFor(() => expect(document.title).toBe("All-Togetharr"));
  });

  it("keeps the menu when auth/me fails on a refetch while signed in", async () => {
    let fail = false;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => {
        if (fail) throw new TypeError("Failed to fetch");
        return json(alice);
      },
      "GET /api/v1/health/checks": () =>
        json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    });

    renderApp(client);
    expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeTruthy();

    fail = true;
    await act(async () => {
      await client.refetchQueries({ queryKey: ["auth-me"] });
    });

    expect(client.getQueryState(["auth-me"])?.error).toBeTruthy();
    // Home has alerts of its own (its unmocked calls answer 404): wait for this one.
    const message = await screen.findByText(/can[’']t reach the server/i);
    expect(message.getAttribute("role")).toBe("alert");
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });

  it("returns to the signed-out frame with no menu and the sign-in title on sign out", async () => {
    let signedIn = true;
    window.history.replaceState(null, "", "/discover");
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
    });

    renderApp();
    await screen.findByRole("navigation", { name: "Main navigation" });
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(window.location.pathname).toBe("/");
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    await waitFor(() => expect(document.title).toBe("Sign in · All-Togetharr"));
  });

  it("clears the sign-in tab title when a guide admin signs in from /", async () => {
    let signedIn = false;
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(guideAlice) : unauthorized()),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(guideAlice);
      },
      ...setupStepRoutes(),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(document.title).toBe("Sign in · All-Togetharr");
    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    expect(window.location.pathname).toBe("/setup/tmdb");
    await waitFor(() => expect(document.title).toBe("All-Togetharr"));
    expect(document.title).not.toBe("Sign in · All-Togetharr");
  });

  it("shows no Menu button in the signed-out frame on a narrow screen", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => ({
        matches: query.includes("max-width: 767px"),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByRole("search")).toBeNull();
    expect(screen.queryByRole("button", { name: "Open navigation" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Menu" })).toBeNull();
  });
});

describe("sign-in error and password cleanup", () => {
  it("submitting the Account form clears a stale server sign-in refusal", async () => {
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    api({
      "GET /api/v1/auth/setup": () => json(setupData),
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/silo": () => {
        setupData = { required: false, media_server: null };
        return json({ detail: "Silo sign-in isn't available." }, 404);
      },
      "POST /api/v1/auth/login": () => json({ detail: "Invalid name or password" }, 401),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    await userEvent.type(screen.getByLabelText("Silo username"), "alice");
    await userEvent.type(screen.getByLabelText("Password"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    expect((await screen.findByRole("alert")).textContent).toContain(
      "Silo sign-in isn't available.",
    );
    await waitFor(() => expect(screen.queryByRole("tab")).toBeNull());

    await fillCredentials("alice", "wrong password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() =>
      expect((screen.getByRole("alert")).textContent).toContain("Invalid name or password"),
    );
    const alerts = screen.getAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0].textContent).not.toContain("Silo sign-in isn't available.");
  });

  it("shows no old server refusal after signing in and signing out", async () => {
    let signedIn = false;
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    api({
      "GET /api/v1/auth/setup": () => json(setupData),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/silo": () => {
        setupData = { required: false, media_server: null };
        return json({ detail: "Silo sign-in isn't available." }, 404);
      },
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return noContent();
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    await userEvent.type(screen.getByLabelText("Silo username"), "alice");
    await userEvent.type(screen.getByLabelText("Password"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));
    await screen.findByText("Silo sign-in isn't available.");
    await waitFor(() => expect(screen.queryByRole("tab")).toBeNull());

    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("button", { name: "Sign out" });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));

    await screen.findByRole("heading", { name: "Sign in" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/Silo sign-in isn't available/)).toBeNull();
  });

  it("clears the account password from mutation state and uses gcTime 0", async () => {
    let signedIn = false;
    let resolveLogin!: (response: Response) => void;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/login": () =>
        new Promise<Response>((resolve) => {
          resolveLogin = resolve;
        }),
    });

    renderApp(client);
    await screen.findByRole("heading", { name: "Sign in" });
    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      const pending = client
        .getMutationCache()
        .getAll()
        .find((m) => m.state.status === "pending");
      expect(pending).toBeTruthy();
      expect(pending!.options.gcTime).toBe(0);
      expect(JSON.stringify(pending!.state.variables)).toContain("correct horse");
    });

    await act(async () => {
      signedIn = true;
      resolveLogin(json(alice));
    });
    await screen.findByRole("button", { name: "Sign out" });

    await waitFor(() => {
      const mutations = client.getMutationCache().getAll();
      expect(JSON.stringify(mutations.map((m) => m.state.variables))).not.toContain(
        "correct horse",
      );
    });
  });
});

describe("Jellyfin sign-in", () => {
  it("jellyfin_enabled: false shows no Jellyfin tab", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: false }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Jellyfin" })).toBeNull();
    expect(screen.getByLabelText("Name")).toBeTruthy();
  });

  it("jellyfin_enabled: true shows tabs; clicking Jellyfin shows Jellyfin username; submit posts to /api/v1/auth/jellyfin", async () => {
    let signedIn = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/jellyfin": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });

    // Tabs should be visible
    expect(screen.getByRole("tab", { name: "Account" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Jellyfin" })).toBeTruthy();
    // Account is selected by default
    expect(screen.getByRole("tab", { name: "Account" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: "Jellyfin" }).getAttribute("aria-selected")).toBe("false");
    // Name field visible (local form)
    expect(screen.getByLabelText("Name")).toBeTruthy();
    expect(screen.queryByLabelText("Jellyfin username")).toBeNull();

    // Click Jellyfin tab
    await userEvent.click(screen.getByRole("tab", { name: "Jellyfin" }));
    expect(screen.getByRole("tab", { name: "Jellyfin" }).getAttribute("aria-selected")).toBe("true");
    // Jellyfin username field should be visible
    expect(screen.getByLabelText("Jellyfin username")).toBeTruthy();
    expect(screen.queryByLabelText("Name")).toBeNull();

    // Fill in and submit
    await userEvent.type(screen.getByLabelText("Jellyfin username"), "jfkid");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/jellyfin");
    expect(post?.body).toEqual({ username: "jfkid", password: "correct horse" });
  });

  it("sign-in tabs support ArrowLeft/ArrowRight, aria-controls and tabpanels", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    const accountTab = screen.getByRole("tab", { name: "Account" });
    const serverTab = screen.getByRole("tab", { name: "Jellyfin" });
    expect(accountTab.getAttribute("type")).toBe("button");
    expect(serverTab.getAttribute("type")).toBe("button");
    expect(accountTab.getAttribute("aria-controls")).toBe("login-panel-account");
    expect(serverTab.getAttribute("aria-controls")).toBe("login-panel-server");

    const accountPanel = screen.getByRole("tabpanel");
    expect(accountPanel.id).toBe("login-panel-account");
    expect(accountPanel.getAttribute("aria-labelledby")).toBe("login-tab-account");

    accountTab.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(serverTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(serverTab);
    const serverPanel = screen.getByRole("tabpanel");
    expect(serverPanel.id).toBe("login-panel-server");
    expect(within(serverPanel).getByLabelText("Jellyfin username")).toBeTruthy();

    await userEvent.keyboard("{ArrowLeft}");
    expect(accountTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(accountTab);
    expect(screen.getByRole("tabpanel").id).toBe("login-panel-account");
  });

  it("409 shows account-already-exists error", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/jellyfin": () => json({ detail: "An account named jfkid already exists. Ask an admin." }, 409),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Jellyfin" }));
    await userEvent.type(screen.getByLabelText("Jellyfin username"), "jfkid");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    expect((await screen.findByRole("alert")).textContent).toContain("An account named jfkid already exists. Ask an admin.");
  });

  it("401 shows invalid password; switching to Account clears it", async () => {
    api({
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/jellyfin": () => json({ detail: "Invalid name or password" }, 401),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Jellyfin" }));
    await userEvent.type(screen.getByLabelText("Jellyfin username"), "jfkid");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Invalid name or password");

    // Switch to Account tab - error should clear
    await userEvent.click(screen.getByRole("tab", { name: "Account" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("Jellyfin tab has no Silo profile hint", async () => {
    api({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    expect(screen.queryByRole("tab", { name: "Silo" })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Jellyfin" }));
    const username = screen.getByLabelText("Jellyfin username");
    expect(username.getAttribute("aria-describedby")).toBeNull();
    expect(username.id).toBe("jf-name");
    expect(username.getAttribute("name")).toBe("jf-name");
    expect(username.getAttribute("autocomplete")).toBe("username");
    expect(screen.queryByText(/type name#Profile/)).toBeNull();
  });

  it("Account tab still posts to /api/v1/auth/login", async () => {
    let signedIn = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: false, jellyfin_enabled: true }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    // Account tab is selected by default
    await userEvent.type(screen.getByLabelText("Name"), "alice");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/login");
    expect(post?.body).toEqual({ name: "alice", password: "correct horse" });
  });
});

describe("active media server sign-in", () => {
  it("shows the Silo tab, label, hint and button and posts to /api/v1/auth/silo", async () => {
    let signedIn = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/silo": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });

    expect(screen.getByRole("tab", { name: "Account" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Silo" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Jellyfin" })).toBeNull();

    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    const username = screen.getByLabelText("Silo username");
    expect(username.id).toBe("jf-name");
    expect(username.getAttribute("name")).toBe("jf-name");
    expect(username.getAttribute("class")).toContain("settings-field");
    expect(username.getAttribute("autocomplete")).toBe("username");

    const hintText =
      "If your Silo account has more than one profile, type name#Profile. For a profile with a PIN, type password#PIN.";
    const describedBy = username.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    const hint = document.getElementById(describedBy!);
    expect(hint?.textContent).toBe(hintText);

    const password = screen.getByLabelText("Password");
    expect(password.id).toBe("jf-password");
    expect(password.getAttribute("name")).toBe("jf-password");
    expect(password.getAttribute("autocomplete")).toBe("current-password");
    expect(password.getAttribute("aria-describedby")).toBeNull();

    await userEvent.type(username, "alice#Home");
    await userEvent.type(password, "secret#123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/auth/silo");
    expect(post?.body).toEqual({ username: "alice#Home", password: "secret#123" });
  });

  it("clears the server password from mutation state after Silo sign-in", async () => {
    let signedIn = false;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    api({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
      "GET /api/v1/auth/me": () => (signedIn ? json(alice) : unauthorized()),
      "POST /api/v1/auth/silo": () => {
        signedIn = true;
        return json(alice);
      },
    });

    renderApp(client);
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    await userEvent.type(screen.getByLabelText("Silo username"), "alice");
    await userEvent.type(screen.getByLabelText("Password"), "secret#123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));
    await screen.findByRole("button", { name: "Sign out" });

    const mutations = client.getMutationCache().getAll();
    expect(JSON.stringify(mutations.map((m) => m.state.variables))).not.toContain(
      "secret#123",
    );
  });

  it("media_server null shows only the Account form", async () => {
    api({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, jellyfin_enabled: true, media_server: null }),
      "GET /api/v1/auth/me": unauthorized,
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });

    expect(screen.queryByRole("tab", { name: /Jellyfin|Silo/ })).toBeNull();
    expect(screen.getByLabelText("Name")).toBeTruthy();
    expect(screen.queryByLabelText(/username$/)).toBeNull();
  });

  it("404 from the server sign-in reloads auth-setup and keeps the message visible", async () => {
    let setupCalls = 0;
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    api({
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

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    await userEvent.type(screen.getByLabelText("Silo username"), "alice");
    await userEvent.type(screen.getByLabelText("Password"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));

    expect(await screen.findByRole("tab", { name: "Jellyfin" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Silo" })).toBeNull();
    await waitFor(() => expect(setupCalls).toBeGreaterThanOrEqual(2));

    // The new server's form is shown, with nothing carried over.
    const newUsername = screen.getByLabelText("Jellyfin username") as HTMLInputElement;
    const newPassword = screen.getByLabelText("Password") as HTMLInputElement;
    expect(newUsername.value).toBe("");
    expect(newPassword.value).toBe("");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Silo sign-in isn't available.",
    );
  });

  it("409 from the server sign-in reloads auth-setup and keeps the message visible", async () => {
    let setupCalls = 0;
    api({
      "GET /api/v1/auth/setup": () => {
        setupCalls += 1;
        return json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } });
      },
      "GET /api/v1/auth/me": unauthorized,
      "POST /api/v1/auth/jellyfin": () =>
        json({ detail: "An account named jfkid already exists. Ask an admin." }, 409),
    });

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await waitFor(() => expect(setupCalls).toBeGreaterThanOrEqual(1));
    await userEvent.click(screen.getByRole("tab", { name: "Jellyfin" }));
    await userEvent.type(screen.getByLabelText("Jellyfin username"), "jfkid");
    await userEvent.type(screen.getByLabelText("Password"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Jellyfin" }));

    expect((await screen.findByRole("alert")).textContent).toContain(
      "An account named jfkid already exists. Ask an admin.",
    );
    await waitFor(() => expect(setupCalls).toBeGreaterThanOrEqual(2));
    expect(screen.getByRole("alert").textContent).toContain(
      "An account named jfkid already exists. Ask an admin.",
    );
  });

  it("when the server disappears while its tab is open, shows the Account form and clears input", async () => {
    let setupCalls = 0;
    let setupData: Record<string, unknown> = {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    };
    api({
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

    renderApp();
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.click(screen.getByRole("tab", { name: "Silo" }));
    await userEvent.type(screen.getByLabelText("Silo username"), "alice");
    await userEvent.type(screen.getByLabelText("Password"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Sign in with Silo" }));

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
});

describe("guided setup sign-in", () => {
  it("shows the sign-in page on a setup path, then the setup again for an admin in guide", async () => {
    let signedIn = false;
    const { calls } = api({
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => (signedIn ? json(guideAlice) : unauthorized()),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(guideAlice);
      },
      ...setupStepRoutes(),
    });

    window.history.replaceState(null, "", "/setup/tmdb");
    renderApp();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(screen.queryByLabelText("Search library and TMDB")).toBeNull();
    expect(calls.some((c) => c.path === "/api/v1/health/checks")).toBe(false);

    await fillCredentials("alice", "correct horse");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    expect(window.location.pathname).toBe("/setup/tmdb");
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    expect(calls.some((c) => c.path === "/api/v1/health/checks")).toBe(false);
  });
});
