import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const now = new Date().toISOString();

function adminUser() {
  return { id: 1, name: "alice", role: "admin", auth_source: "local", created_at: now };
}
function localUser() {
  return { id: 2, name: "bob", role: "requester", auth_source: "local", created_at: now };
}
function jellyfinUser() {
  return { id: 3, name: "carol", role: "viewer", auth_source: "jellyfin", created_at: now };
}

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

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


function makeUsersApi(users: ReturnType<typeof adminUser>[]) {
  const routes: Record<string, (req: any) => Response> = {
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/me": () => json(adminUser()),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/users": () => json({ items: users }),
  };
  return routes;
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

// ── Rendering ──────────────────────────────────────────────────────

describe("Users section rendering", () => {
  it("renders names, role selects, auth sources, and (you) badge", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser(), jellyfinUser()]),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    expect(screen.getByText("alice")).toBeTruthy();
    expect(screen.getByText("bob")).toBeTruthy();
    expect(screen.getByText("carol")).toBeTruthy();

    const selects = Array.from(document.querySelectorAll<HTMLSelectElement>('select[aria-label^="Role for"]'));
    expect(selects).toHaveLength(3);
    expect(selects[0].value).toBe("admin");
    expect(selects[1].value).toBe("requester");
    expect(selects[2].value).toBe("viewer");

    const allText = Array.from(document.body.querySelectorAll("td")).map((td) => td.textContent);
    expect(allText.join("")).toContain("Local");
    expect(allText.join("")).toContain("Jellyfin");
    expect(screen.getByText("(you)")).toBeTruthy();

    // The space must sit outside the muted span: `.panel td span` is
    // inline-flex, which drops a leading space inside the span.
    const meCell = screen.getByText("(you)").closest("td")!;
    expect(meCell.textContent).toBe("alice (you)");
    expect(meCell.querySelector(".mute")!.textContent).toBe("(you)");
  });

  it("does not show Remove button on the signed-in user row", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser()]),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    const removeButtons = Array.from(document.querySelectorAll<HTMLButtonElement>('.btn--danger'));
    expect(removeButtons.length).toBe(1);
    expect(removeButtons[0].textContent).toBe("Remove");
  });
});

// ── Role change ────────────────────────────────────────────────────

describe("Role change", () => {
  it("PATCHes /api/v1/users/{id} with {role: \"manager\"}", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser()]),
      "PATCH /api/v1/users/1": (req: any) => {
        postedBody = req.body;
        return json({ ...adminUser(), role: "manager" });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    const select = document.querySelector<HTMLSelectElement>('select[aria-label="Role for alice"]');
    expect(select).toBeTruthy();
    await userEvent.selectOptions(select!, "Manager");
    await waitFor(() => expect(postedBody).toEqual({ role: "manager" }));
  });

  it("shows 409 message and select goes back on conflict", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser()]),
      "PATCH /api/v1/users/1": () => json({ detail: "There must be at least one admin." }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    const select = document.querySelector<HTMLSelectElement>('select[aria-label="Role for alice"]');
    expect(select).toBeTruthy();
    await userEvent.selectOptions(select!, "Viewer");
    await waitFor(() => screen.getByText("There must be at least one admin."));
    await waitFor(() => {
      expect(select!.value).toBe("admin");
    });
  });
});

// ── Reset password ─────────────────────────────────────────────────

describe("Reset password", () => {
  it("Reset password is shown only for local users", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser(), jellyfinUser()]),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    const resetButtons = Array.from(document.querySelectorAll<HTMLButtonElement>('button')).filter(
      (b) => b.textContent === "Reset password",
    );
    expect(resetButtons).toHaveLength(2);
  });

  it("Save PATCHes {password} and status line shows message", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser()]),
      "PATCH /api/v1/users/2": (req: any) => {
        postedBody = req.body;
        return json({ ...localUser(), id: 2 });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("bob"));
    const resetBtns = Array.from(document.querySelectorAll('button')).filter(
      (b) => b.textContent === "Reset password",
    );
    expect(resetBtns.length).toBe(2);
    await userEvent.click(resetBtns[1]);
    const input = document.querySelector<HTMLInputElement>('input[aria-label="New password for bob"]');
    expect(input).toBeTruthy();
    await userEvent.type(input!, "newpass123");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => expect(postedBody).toEqual({ password: "newpass123" }));
    await waitFor(() => screen.getByText(/Password changed for bob/));
  });

  it("422 shows its message inline", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser()]),
      "PATCH /api/v1/users/2": () => json({ detail: "Password too short" }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("bob"));
    const resetBtns = Array.from(document.querySelectorAll('button')).filter(
      (b) => b.textContent === "Reset password",
    );
    expect(resetBtns.length).toBe(2);
    await userEvent.click(resetBtns[1]);
    const input = document.querySelector<HTMLInputElement>('input[aria-label="New password for bob"]');
    expect(input).toBeTruthy();
    await userEvent.type(input!, "short");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => screen.getByText("Password too short"));
  });
});

// ── Remove user ────────────────────────────────────────────────────

describe("Remove user", () => {
  it("Confirm sends DELETE and row disappears after refetch", async () => {
    let deletedId: number | null = null;
    let getCallCount = 0;
    const api = fakeApi({
      "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/users": () => {
        getCallCount++;
        if (getCallCount > 1 && deletedId === 2) {
          return json({ items: [adminUser()] });
        }
        return json({ items: [adminUser(), localUser()] });
      },
      "DELETE /api/v1/users/2": () => {
        deletedId = 2;
        return new Response(null, { status: 204 });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("bob"));
    const removeBtn = Array.from(document.querySelectorAll<HTMLButtonElement>('.btn--danger')).find(
      (b) => b.textContent === "Remove",
    );
    expect(removeBtn).toBeTruthy();
    await userEvent.click(removeBtn!);
    await userEvent.click(screen.getByText("Confirm"));
    await waitFor(() => expect(deletedId).toBe(2));
    await waitFor(() => {
      expect(screen.queryByText("bob")).toBeNull();
    });
  });

  it("Cancel sends nothing", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser(), localUser()]),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("bob"));
    const removeBtn = Array.from(document.querySelectorAll<HTMLButtonElement>('.btn--danger')).find(
      (b) => b.textContent === "Remove",
    );
    expect(removeBtn).toBeTruthy();
    await userEvent.click(removeBtn!);
    await userEvent.click(screen.getByText("Cancel"));
    await waitFor(() => {
      expect(screen.queryByText("Cancel")).toBeNull();
    });
    await waitFor(() => {
      expect(api.calls.filter((c) => c.method === "DELETE").length).toBe(0);
    });
    await waitFor(() => {
      expect(screen.queryByText("bob")).toBeTruthy();
    });
  });
});

// ── Add user ───────────────────────────────────────────────────────

describe("Add user", () => {
  it("POSTs {name, role: \"requester\", password} by default", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      ...makeUsersApi([adminUser()]),
      "POST /api/v1/users": (req: any) => {
        postedBody = req.body;
        return json({ ...adminUser(), id: 4, name: "newuser" }, 201);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    await userEvent.click(screen.getByText("Add user"));
    const nameInput = document.querySelector<HTMLInputElement>('input[aria-label="Name"]');
    const passInput = document.querySelector<HTMLInputElement>('input[aria-label="Password"]');
    expect(nameInput).toBeTruthy();
    expect(passInput).toBeTruthy();
    await userEvent.type(nameInput!, "newuser");
    await userEvent.type(passInput!, "password123");
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => expect(postedBody).toEqual({ name: "newuser", role: "requester", password: "password123" }));
  });

  it("409 shows \"A user named Ann already exists.\"", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser()]),
      "POST /api/v1/users": () => json({ detail: "A user named Ann already exists." }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => screen.getByText("alice"));
    await userEvent.click(screen.getByText("Add user"));
    const nameInput = document.querySelector<HTMLInputElement>('input[aria-label="Name"]');
    const passInput = document.querySelector<HTMLInputElement>('input[aria-label="Password"]');
    expect(nameInput).toBeTruthy();
    expect(passInput).toBeTruthy();
    await userEvent.type(nameInput!, "Ann");
    await userEvent.type(passInput!, "password123");
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => screen.getByText("A user named Ann already exists."));
  });
});

// ── Routing ────────────────────────────────────────────────────────

describe("Settings routing", () => {
  it("the /settings/users tab exists", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser()]),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/users");
    renderApp();
    await waitFor(() => {
      expect(document.querySelector("h2.panel-head")?.textContent).toBe("Users");
    });
  });

  it("other tabs still work", async () => {
    const api = fakeApi({
      ...makeUsersApi([adminUser()]),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () => json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/settings/tmdb.language": () => json({ key: "tmdb.language", value: "en-US", secret: false, is_set: false }),
      "GET /api/v1/settings/tmdb.discover_region": () => json({ key: "tmdb.discover_region", value: null, secret: false, is_set: false }),
      "GET /api/v1/settings/tmdb.discover_languages": () => json({ key: "tmdb.discover_languages", value: [], secret: false, is_set: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/settings/media");
    renderApp();
    await waitFor(() => screen.getByText("Root folders"));
  });
});

// ── Jellyfin user column ──────────────────────────────────────────

// ── Silo account column ───────────────────────────────────────────

type SiloUser = {
  id: number;
  name: string;
  role: string;
  auth_source: string;
  jellyfin_user_id: string | null;
  silo_linked?: boolean;
  created_at: string;
};

function siloMike(overrides: Partial<SiloUser> = {}): SiloUser {
  return {
    id: 1,
    name: "Mike",
    role: "admin",
    auth_source: "local",
    jellyfin_user_id: null,
    silo_linked: true,
    created_at: now,
    ...overrides,
  };
}
function siloBob(overrides: Partial<SiloUser> = {}): SiloUser {
  return {
    id: 2,
    name: "Bob",
    role: "requester",
    auth_source: "local",
    jellyfin_user_id: null,
    silo_linked: true,
    created_at: now,
    ...overrides,
  };
}

function renderSiloUsersPage(
  users: SiloUser[],
  extra: Record<string, (req: any) => Response> = {},
  setup: Record<string, unknown> = {
    required: false,
    media_server: { kind: "silo", name: "Silo" },
  },
) {
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/me": () => json(users.find((u) => u.role === "admin") ?? users[0]),
    "GET /api/v1/auth/setup": () => json(setup),
    "GET /api/v1/users": () => json({ items: users }),
    ...extra,
  });
  window.history.replaceState(null, "", "/settings/users");
  renderApp();
  return api;
}

describe("Silo account column", () => {
  it("shows Silo labels, Linked/Not linked and Unlink without requesting jellyfin-users", async () => {
    const api = renderSiloUsersPage([
      siloMike(),
      siloBob({ silo_linked: undefined }),
      siloMike({ id: 3, name: "Silo Sam", role: "requester", auth_source: "silo" }),
    ]);

    await waitFor(() => screen.getByText("Mike"));
    expect(screen.getByText("Silo account")).toBeTruthy();
    expect(screen.queryByText("Jellyfin user")).toBeNull();
    expect(
      screen.getByText(/People who sign in with Silo are added here automatically\./),
    ).toBeTruthy();

    const samRow = screen.getByRole("row", { name: /Silo Sam/ });
    expect(within(samRow).getByText("Silo")).toBeTruthy();

    const mikeRow = screen.getByRole("row", { name: /Mike/ });
    expect(within(mikeRow).getByText("Linked")).toBeTruthy();
    expect(within(mikeRow).getByRole("button", { name: "Unlink" })).toBeTruthy();

    const bobRow = screen.getByRole("row", { name: /Bob/ });
    expect(within(bobRow).getByText("Not linked")).toBeTruthy();
    expect(within(bobRow).queryByRole("button", { name: "Unlink" })).toBeNull();

    expect(within(samRow).getByText("Linked")).toBeTruthy();
    expect(within(samRow).queryByRole("button", { name: "Unlink" })).toBeNull();
    const rowComboboxes = within(samRow).getAllByRole("combobox");
    expect(rowComboboxes).toHaveLength(1);
    expect(rowComboboxes[0].getAttribute("aria-label")).toBe("Role for Silo Sam");
    expect(within(screen.getByRole("table")).queryByRole("textbox")).toBeNull();

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
      ).toBe(false);
    });
  });

  it("Unlink asks for confirmation and PATCHes {silo_user_id: null}", async () => {
    let unlinked = false;
    let patchedBody: unknown;
    const api = renderSiloUsersPage(
      [
        siloMike(),
        siloBob(),
        siloMike({ id: 3, name: "Silo Sam", role: "requester", auth_source: "silo" }),
      ],
      {
        "GET /api/v1/users": () =>
          json({
            items: [
              siloMike(),
              siloBob({ silo_linked: unlinked ? false : true }),
              siloMike({ id: 3, name: "Silo Sam", role: "requester", auth_source: "silo" }),
            ],
          }),
        "PATCH /api/v1/users/2": (req: any) => {
          patchedBody = req.body;
          unlinked = true;
          return json(siloBob({ silo_linked: false }));
        },
      },
    );

    await waitFor(() => screen.getByText("Bob"));
    let bobRow = screen.getByRole("row", { name: /Bob/ });
    await userEvent.click(within(bobRow).getByRole("button", { name: "Unlink" }));
    bobRow = screen.getByRole("row", { name: /Bob/ });
    expect(within(bobRow).getByRole("button", { name: "Confirm" })).toBeTruthy();
    expect(within(bobRow).getByRole("button", { name: "Cancel" })).toBeTruthy();

    await userEvent.click(within(bobRow).getByRole("button", { name: "Cancel" }));
    expect(api.calls.some((c) => c.method === "PATCH")).toBe(false);

    bobRow = screen.getByRole("row", { name: /Bob/ });
    await userEvent.click(within(bobRow).getByRole("button", { name: "Unlink" }));
    bobRow = screen.getByRole("row", { name: /Bob/ });
    await userEvent.click(within(bobRow).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(patchedBody).toEqual({ silo_user_id: null }));
    await waitFor(() => {
      const row = screen.getByRole("row", { name: /Bob/ });
      expect(within(row).getByText("Not linked")).toBeTruthy();
      expect(within(row).queryByRole("button", { name: "Unlink" })).toBeNull();
    });
  });

  it("shows the server's message when the Silo unlink is refused", async () => {
    const refusal =
      "This user has no password here; their link to the active Silo server can't be removed or replaced.";
    renderSiloUsersPage([siloMike(), siloBob()], {
      "PATCH /api/v1/users/2": () => json({ detail: refusal }, 409),
    });

    await waitFor(() => screen.getByText("Bob"));
    let bobRow = screen.getByRole("row", { name: /Bob/ });
    await userEvent.click(within(bobRow).getByRole("button", { name: "Unlink" }));
    bobRow = screen.getByRole("row", { name: /Bob/ });
    await userEvent.click(within(bobRow).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText(refusal)).toBeTruthy();
    const row = screen.getByRole("row", { name: /Bob/ });
    expect(within(row).getByText("Linked")).toBeTruthy();
  });

  it("keeps the Jellyfin user column and picker when Jellyfin is active", async () => {
    const api = renderSiloUsersPage(
      [linkMike(), linkBob()],
      {
        "GET /api/v1/import-lists/jellyfin-users": () => json({ items: jfUserList() }),
      },
      { required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } },
    );

    await waitFor(() => screen.getByText("Bob"));
    expect(screen.getByText("Jellyfin user")).toBeTruthy();
    expect(screen.queryByText("Silo account")).toBeNull();
    expect(
      screen.getByText(/People who sign in with Jellyfin are added here automatically\./),
    ).toBeTruthy();
    await waitFor(() =>
      expect(
        api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
      ).toBe(true),
    );
    const row = screen.getByRole("row", { name: /Bob/ });
    expect(within(row).getByRole("combobox", { name: "Jellyfin user for Bob" })).toBeTruthy();
  });

  it("follows the saved active Silo server even when it is switched off", async () => {
    const api = renderSiloUsersPage(
      [siloMike(), siloBob()],
      {
        "GET /api/v1/media-server/servers": () =>
          json([{ kind: "silo", is_active: true, enabled: false }]),
      },
      { required: false, media_server: null },
    );

    await waitFor(() => screen.getByText("Bob"));
    expect(screen.getByText("Silo account")).toBeTruthy();
    expect(screen.queryByText("Jellyfin user")).toBeNull();
    expect(
      screen.getByText(/People who sign in with Silo are added here automatically\./),
    ).toBeTruthy();
    const row = screen.getByRole("row", { name: /Bob/ });
    expect(within(row).getByText("Linked")).toBeTruthy();
    expect(
      api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
    ).toBe(false);
  });

  it("keeps the Jellyfin user column when no server is active", async () => {
    const api = renderSiloUsersPage(
      [linkMike(), linkBob()],
      {
        "GET /api/v1/import-lists/jellyfin-users": () => json({ items: jfUserList() }),
      },
      { required: false, media_server: null },
    );

    await waitFor(() => screen.getByText("Bob"));
    expect(screen.getByText("Jellyfin user")).toBeTruthy();
    expect(screen.queryByText("Silo account")).toBeNull();
    await waitFor(() =>
      expect(
        api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
      ).toBe(true),
    );
  });
});

const JF_IDS = {
  a: "a".repeat(32),
  b: "b".repeat(32),
  c: "c".repeat(32),
  d: "d".repeat(32),
};

type LinkUser = {
  id: number;
  name: string;
  role: string;
  auth_source: string;
  jellyfin_user_id: string | null;
  created_at: string;
};

function linkMike(): LinkUser {
  return { id: 1, name: "Mike", role: "admin", auth_source: "local", jellyfin_user_id: JF_IDS.a, created_at: now };
}
function linkBob(): LinkUser {
  return { id: 2, name: "Bob", role: "requester", auth_source: "local", jellyfin_user_id: null, created_at: now };
}
function linkJelly(): LinkUser {
  return { id: 3, name: "Jelly", role: "requester", auth_source: "jellyfin", jellyfin_user_id: JF_IDS.c, created_at: now };
}

function jfUserList() {
  return [
    { id: JF_IDS.a, name: "mike-jf" },
    { id: JF_IDS.b, name: "bob-jf" },
    { id: JF_IDS.c, name: "jelly-jf" },
  ];
}

function renderLinkPage(users: LinkUser[], extra: Record<string, (req: any) => Response> = {}) {
  const api = fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/auth/me": () => json(users.find((u) => u.role === "admin") ?? users[0]),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/users": () => json({ items: users }),
    "GET /api/v1/import-lists/jellyfin-users": () => json({ items: jfUserList() }),
    ...extra,
  });
  window.history.replaceState(null, "", "/settings/users");
  renderApp();
  return api;
}

describe("Jellyfin user column", () => {
  it("Bob's select shows Not linked; choosing bob-jf PATCHes {jellyfin_user_id} and shows the saved status", async () => {
    let postedBody: unknown;
    renderLinkPage([linkMike(), linkBob(), linkJelly()], {
      "PATCH /api/v1/users/2": (req: any) => {
        postedBody = req.body;
        return json({ ...linkBob(), jellyfin_user_id: JF_IDS.b });
      },
    });
    await waitFor(() => screen.getByText("Bob"));
    const row = screen.getByRole("row", { name: /Bob/ });
    const select = within(row).getByRole("combobox", { name: "Jellyfin user for Bob" }) as HTMLSelectElement;
    expect(select.value).toBe("");
    expect(select.selectedOptions[0].textContent).toBe("Not linked");
    await userEvent.selectOptions(select, "bob-jf");
    await waitFor(() => expect(postedBody).toEqual({ jellyfin_user_id: JF_IDS.b }));
    await waitFor(() => screen.getByText("Jellyfin link saved for Bob."));
  });

  it("Mike's select shows mike-jf; choosing Not linked PATCHes {jellyfin_user_id: null}", async () => {
    let postedBody: unknown;
    renderLinkPage([linkMike(), linkBob(), linkJelly()], {
      "PATCH /api/v1/users/1": (req: any) => {
        postedBody = req.body;
        return json({ ...linkMike(), jellyfin_user_id: null });
      },
    });
    await waitFor(() => screen.getByText("Mike"));
    const row = screen.getByRole("row", { name: /Mike/ });
    const select = within(row).getByRole("combobox", { name: "Jellyfin user for Mike" }) as HTMLSelectElement;
    expect(select.value).toBe(JF_IDS.a);
    expect(select.selectedOptions[0].textContent).toBe("mike-jf");
    await userEvent.selectOptions(select, "");
    await waitFor(() => expect(postedBody).toEqual({ jellyfin_user_id: null }));
  });

  it("a Jellyfin sign-in user's row has no select and shows the Jellyfin user's name", async () => {
    renderLinkPage([linkMike(), linkBob(), linkJelly()]);
    await waitFor(() => screen.getByText("Jelly"));
    const row = screen.getByRole("row", { name: /\bJelly\b/ });
    expect(within(row).queryByRole("combobox", { name: /Jellyfin user for/ })).toBeNull();
    expect(within(row).getByText("jelly-jf")).toBeTruthy();
  });

  it("a 409 from the link PATCH shows the server text in the status line", async () => {
    renderLinkPage([linkMike(), linkBob(), linkJelly()], {
      "PATCH /api/v1/users/2": () =>
        json({ detail: "Another account is already linked to that Jellyfin user." }, 409),
    });
    await waitFor(() => screen.getByText("Bob"));
    const row = screen.getByRole("row", { name: /Bob/ });
    const select = within(row).getByRole("combobox", { name: "Jellyfin user for Bob" });
    await userEvent.selectOptions(select, "bob-jf");
    await waitFor(() =>
      screen.getByText("Another account is already linked to that Jellyfin user."),
    );
  });

  it("when the Jellyfin users query fails, rows show text instead of selects", async () => {
    renderLinkPage([linkMike(), linkBob(), linkJelly()], {
      "GET /api/v1/import-lists/jellyfin-users": () => json({ detail: "Jellyfin is not set up" }, 409),
    });
    await waitFor(() => screen.getByText("Mike"));
    const mikeRow = screen.getByRole("row", { name: /Mike/ });
    const bobRow = screen.getByRole("row", { name: /Bob/ });
    expect(within(mikeRow).queryByRole("combobox", { name: /Jellyfin user for/ })).toBeNull();
    expect(within(bobRow).queryByRole("combobox", { name: /Jellyfin user for/ })).toBeNull();
    expect(within(mikeRow).getByText("Linked")).toBeTruthy();
    expect(within(bobRow).getByText("Not linked")).toBeTruthy();
  });

  it("a stored id missing from the list shows Unknown Jellyfin user as the selected option", async () => {
    const bobStale: LinkUser = { ...linkBob(), jellyfin_user_id: JF_IDS.d };
    renderLinkPage([linkMike(), bobStale]);
    await waitFor(() => screen.getByText("Bob"));
    const row = screen.getByRole("row", { name: /Bob/ });
    const select = within(row).getByRole("combobox", { name: "Jellyfin user for Bob" }) as HTMLSelectElement;
    expect(select.value).toBe(JF_IDS.d);
    expect(select.selectedOptions[0].textContent).toBe("Unknown Jellyfin user");
  });
});
