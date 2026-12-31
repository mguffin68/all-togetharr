import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import AccountPage from "./account/AccountPage";
import { type Handler, fakeApi, healthy, json, noContent } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const alice = {
  id: 1,
  name: "alice",
  role: "admin",
  auth_source: "local",
  ntfy_topic: null,
};

const jellyfinUser = {
  id: 2,
  name: "bob",
  role: "viewer",
  auth_source: "jellyfin",
  ntfy_topic: null,
};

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

function api(routes: Record<string, Handler>) {
  return fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json(alice),
    ...routes,
  });
}

function renderAccountPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AccountPage role="viewer" />
    </QueryClientProvider>,
  );
}

function renderAccountPageWithClient(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <AccountPage role="viewer" />
    </QueryClientProvider>,
  );
}

function meCallCount(calls: Array<{ method: string; path: string }>) {
  return calls.filter((c) => c.method === "GET" && c.path === "/api/v1/auth/me").length;
}

async function typeInto(label: string, value: string) {
  await userEvent.type(screen.getByLabelText(label), value);
}

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, "", "/account");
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

describe("account page", () => {
  it("opens from the Signed in as link in the shell", async () => {
    window.history.replaceState(null, "", "/");
    api({});

    renderApp();
    const link = await screen.findByRole("link", { name: /Signed in as alice/ });
    await userEvent.click(link);

    await screen.findByText("Signs in with");
    expect(screen.getByRole("heading", { name: "Account" })).toBeTruthy();
    expect(window.location.pathname).toBe("/account");
  });

  it("shows the name, the role and how the user signs in", async () => {
    api({});

    renderApp();

    await screen.findByText("Signs in with");
    expect(screen.getByRole("heading", { name: "Account" })).toBeTruthy();
    expect(screen.getByText("alice")).toBeTruthy();
    expect(screen.getByText("Admin")).toBeTruthy();
    expect(screen.getByText("Local account")).toBeTruthy();
    expect(
      screen.getByText(
        "Get a phone notification from ntfy when something you requested is ready or fails.",
      ),
    ).toBeTruthy();
  });

  it("saves a valid ntfy topic", async () => {
    const { calls } = api({
      "PATCH /api/v1/auth/me/ntfy-topic": () => json({ ...alice, ntfy_topic: "my-topic" }),
    });

    renderApp();
    await screen.findByText("Signs in with");

    await typeInto("ntfy topic", "my-topic");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const patch = calls.find(
        (c) => c.method === "PATCH" && c.path === "/api/v1/auth/me/ntfy-topic",
      );
      expect(patch?.body).toEqual({ ntfy_topic: "my-topic", user_id: 1 });
    });
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });

  it("rejects an invalid ntfy topic without calling the API", async () => {
    const { calls } = api({});

    renderApp();
    await screen.findByText("Signs in with");

    await typeInto("ntfy topic", "a b");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Use 1 to 64 letters, numbers, - or _.")).toBeTruthy();
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  });

  it("clears the ntfy topic", async () => {
    const { calls } = api({
      "GET /api/v1/auth/me": () => json({ ...alice, ntfy_topic: "my-topic" }),
      "PATCH /api/v1/auth/me/ntfy-topic": () => json({ ...alice, ntfy_topic: null }),
    });

    renderApp();
    await screen.findByText("Signs in with");

    await userEvent.click(screen.getByRole("button", { name: "Clear" }));

    await waitFor(() => {
      const patch = calls.find(
        (c) => c.method === "PATCH" && c.path === "/api/v1/auth/me/ntfy-topic",
      );
      expect(patch?.body).toEqual({ ntfy_topic: null, user_id: 1 });
    });
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });

  it("shows the server's message when the topic is rejected", async () => {
    api({
      "PATCH /api/v1/auth/me/ntfy-topic": () => json({ detail: "Bad topic" }, 422),
    });

    renderApp();
    await screen.findByText("Signs in with");

    await typeInto("ntfy topic", "my-topic");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Bad topic")).toBeTruthy();
  });

  it("fetches the account again after saving the topic", async () => {
    const { calls } = api({
      "PATCH /api/v1/auth/me/ntfy-topic": () => json({ ...alice, ntfy_topic: "my-topic" }),
    });

    renderApp();
    await screen.findByText("Signs in with");

    const before = meCallCount(calls);
    await typeInto("ntfy topic", "my-topic");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Saved.")).toBeTruthy();
    await waitFor(() => expect(meCallCount(calls)).toBeGreaterThan(before));
  });

  it("never shows the password form before the account has loaded", async () => {
    api({ "GET /api/v1/auth/me": () => new Promise<Response>(() => {}) });

    renderAccountPage();

    expect(await screen.findByText("Loading your account…")).toBeTruthy();
    expect(screen.queryByLabelText("Current password")).toBeNull();
    expect(screen.queryByRole("button", { name: "Change password" })).toBeNull();
  });

  it("does not send a password change when the new passwords differ", async () => {
    const { calls } = api({});

    renderApp();
    await screen.findByText("Signs in with");

    await typeInto("Current password", "old-password");
    await typeInto("New password", "new-password");
    await typeInto("Confirm new password", "other-password");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));

    expect(await screen.findByText("The new passwords don't match.")).toBeTruthy();
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  });

  it("shows the server's message when the current password is wrong", async () => {
    api({
      "PATCH /api/v1/auth/me/password": () => json({ detail: "Current password is wrong." }, 400),
    });

    renderApp();
    await screen.findByText("Signs in with");

    await typeInto("Current password", "wrong-password");
    await typeInto("New password", "new-password");
    await typeInto("Confirm new password", "new-password");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));

    expect(await screen.findByText("Current password is wrong.")).toBeTruthy();
  });

  it("clears the password fields after a successful change", async () => {
    api({
      "PATCH /api/v1/auth/me/password": () => noContent(),
    });

    renderApp();
    await screen.findByText("Signs in with");

    await typeInto("Current password", "old-password");
    await typeInto("New password", "new-password");
    await typeInto("Confirm new password", "new-password");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));

    expect(await screen.findByText("Password changed.")).toBeTruthy();
    expect((screen.getByLabelText("Current password") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("New password") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("Confirm new password") as HTMLInputElement).value).toBe("");
  });

  it("hides the password form for a Jellyfin user", async () => {
    api({ "GET /api/v1/auth/me": () => json(jellyfinUser) });

    renderApp();
    await screen.findByText("Signs in with");

    expect(screen.queryByLabelText("Current password")).toBeNull();
    expect(
      screen.getByText("You sign in with Jellyfin, so there is no password to change here."),
    ).toBeTruthy();
  });
});

describe("Jellyfin account", () => {
  function jellyfinSection() {
    const heading = screen.getByRole("heading", { name: "Jellyfin account" });
    return heading.closest("section")!;
  }

  it("links a local account, trimming the name", async () => {
    let linked = false;
    const { calls } = api({
      "GET /api/v1/auth/me": () => json(linked ? { ...alice, jellyfin_linked: true } : alice),
      "POST /api/v1/auth/me/jellyfin-link": () => {
        linked = true;
        return json({ ...alice, jellyfin_linked: true });
      },
    });

    renderAccountPage();
    await screen.findByLabelText("Jellyfin name");
    const section = jellyfinSection();

    await userEvent.type(within(section).getByLabelText("Jellyfin name"), " bob ");
    await userEvent.type(within(section).getByLabelText("Jellyfin password"), "pw");
    await userEvent.click(within(section).getByRole("button", { name: "Link" }));

    await waitFor(() => {
      const post = calls.find(
        (c) => c.method === "POST" && c.path === "/api/v1/auth/me/jellyfin-link",
      );
      expect(post?.body).toEqual({ username: "bob", password: "pw" });
    });
    expect(await screen.findByText("Linked.")).toBeTruthy();
    const passwordInput = within(section).queryByLabelText("Jellyfin password") as
      | HTMLInputElement
      | null;
    if (passwordInput) {
      expect(passwordInput.value).toBe("");
    }
    await waitFor(() => expect(meCallCount(calls)).toBeGreaterThan(1));
  });

  it("shows the server's message and clears only the password on a failed link", async () => {
    api({
      "POST /api/v1/auth/me/jellyfin-link": () => json({ detail: "Invalid name or password" }, 401),
    });

    renderAccountPage();
    await screen.findByLabelText("Jellyfin name");
    const section = jellyfinSection();

    await userEvent.type(within(section).getByLabelText("Jellyfin name"), "bob");
    await userEvent.type(within(section).getByLabelText("Jellyfin password"), "pw");
    await userEvent.click(within(section).getByRole("button", { name: "Link" }));

    expect(await within(section).findByText("Invalid name or password")).toBeTruthy();
    expect(
      (within(section).getByLabelText("Jellyfin password") as HTMLInputElement).value,
    ).toBe("");
    expect((within(section).getByLabelText("Jellyfin name") as HTMLInputElement).value).toBe(
      "bob",
    );
  });

  it("disables Link while the name is blank", async () => {
    api({});

    renderAccountPage();
    await screen.findByLabelText("Jellyfin name");
    const section = jellyfinSection();

    expect((within(section).getByRole("button", { name: "Link" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
    await userEvent.type(within(section).getByLabelText("Jellyfin name"), "bob");
    expect(
      (within(section).getByRole("button", { name: "Link" }) as HTMLButtonElement).disabled,
    ).toBe(false);
  });

  it("unlinks a linked account with DELETE", async () => {
    let linked = true;
    const { calls } = api({
      "GET /api/v1/auth/me": () => json(linked ? { ...alice, jellyfin_linked: true } : alice),
      "DELETE /api/v1/auth/me/jellyfin-link": () => {
        linked = false;
        return json(alice);
      },
    });

    renderAccountPage();
    await screen.findByText("Linked. What you watch in Jellyfin shows on Home.");
    const section = jellyfinSection();

    await userEvent.click(within(section).getByRole("button", { name: "Unlink" }));

    await waitFor(() => {
      const del = calls.find(
        (c) => c.method === "DELETE" && c.path === "/api/v1/auth/me/jellyfin-link",
      );
      expect(del).toBeTruthy();
    });
    expect(
      calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/me/jellyfin-link"),
    ).toBe(false);
    expect(await screen.findByText("Unlinked.")).toBeTruthy();
  });

  it("invalidates the watching query after linking", async () => {
    api({
      "GET /api/v1/auth/me": () => json(alice),
      "POST /api/v1/auth/me/jellyfin-link": () => json({ ...alice, jellyfin_linked: true }),
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["watching"], { items: [] });
    const spy = vi.spyOn(client, "invalidateQueries");

    renderAccountPageWithClient(client);
    await screen.findByLabelText("Jellyfin name");
    const section = jellyfinSection();

    await userEvent.type(within(section).getByLabelText("Jellyfin name"), "bob");
    await userEvent.type(within(section).getByLabelText("Jellyfin password"), "pw");
    await userEvent.click(within(section).getByRole("button", { name: "Link" }));

    await screen.findByText("Linked.");
    await waitFor(() =>
      expect(spy).toHaveBeenCalledWith(expect.objectContaining({ queryKey: ["watching"] })),
    );
  });

  it("invalidates the watching query after unlinking", async () => {
    api({
      "GET /api/v1/auth/me": () => json({ ...alice, jellyfin_linked: true }),
      "DELETE /api/v1/auth/me/jellyfin-link": () => json(alice),
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["watching"], { items: [] });
    const spy = vi.spyOn(client, "invalidateQueries");

    renderAccountPageWithClient(client);
    await screen.findByText("Linked. What you watch in Jellyfin shows on Home.");
    const section = jellyfinSection();

    await userEvent.click(within(section).getByRole("button", { name: "Unlink" }));

    await screen.findByText("Unlinked.");
    await waitFor(() =>
      expect(spy).toHaveBeenCalledWith(expect.objectContaining({ queryKey: ["watching"] })),
    );
  });

  it("shows the already-linked note for a Jellyfin sign-in user", async () => {
    api({ "GET /api/v1/auth/me": () => json(jellyfinUser) });

    renderAccountPage();
    const note = await screen.findByText(
      "You sign in with Jellyfin, so this account is already linked.",
    );
    const section = jellyfinSection();

    expect(note.closest("section")).toBe(section);
    expect(section.querySelectorAll("input")).toHaveLength(0);
    expect(within(section).queryAllByRole("button")).toHaveLength(0);
  });

  it("orders the sections", async () => {
    api({});

    renderAccountPage();
    await screen.findByText("Signs in with");

    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings).toEqual([
      "Your details",
      "Jellyfin account",
      "Personal notifications",
      "Password",
    ]);
  });
});

describe("Account link panels for saved servers", () => {
  const bothServers = [
    { kind: "jellyfin", name: "Jellyfin", active: true },
    { kind: "silo", name: "Silo", active: false },
  ];
  const siloActiveServers = [
    { kind: "jellyfin", name: "Jellyfin", active: false },
    { kind: "silo", name: "Silo", active: true },
  ];

  function panelFor(name: string): HTMLElement {
    const heading = screen.getByRole("heading", { name });
    return heading.closest("section")!;
  }

  it("shows one panel per linkable server in order and notes the inactive one", async () => {
    api({
      "GET /api/v1/auth/me": () => json({ ...alice, linkable_servers: bothServers }),
    });

    renderAccountPage();
    await screen.findByRole("heading", { name: "Silo account" });

    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings).toEqual([
      "Your details",
      "Jellyfin account",
      "Silo account",
      "Personal notifications",
      "Password",
    ]);
    const siloPanel = panelFor("Silo account");
    expect(
      within(siloPanel).getByText(
        "Silo isn't the active server yet. Link it now so you can sign in after a switch.",
      ),
    ).toBeTruthy();
    expect(
      within(panelFor("Jellyfin account")).queryByText(
        "Jellyfin isn't the active server yet. Link it now so you can sign in after a switch.",
      ),
    ).toBeNull();
  });

  it("tells a linked person on an inactive server they are ready after a switch", async () => {
    api({
      "GET /api/v1/auth/me": () =>
        json({ ...alice, silo_linked: true, linkable_servers: bothServers }),
    });

    renderAccountPage();
    await screen.findByRole("heading", { name: "Silo account" });

    const siloPanel = panelFor("Silo account");
    expect(
      within(siloPanel).getByText(
        "Silo isn't the active server. You're ready to sign in with it after a switch.",
      ),
    ).toBeTruthy();
    expect(
      within(siloPanel).queryByText(
        "Silo isn't the active server yet. Link it now so you can sign in after a switch.",
      ),
    ).toBeNull();
    expect(within(siloPanel).getByText("Linked.")).toBeTruthy();
    expect(within(siloPanel).queryByText(/What you watch in Silo shows on Home/)).toBeNull();
  });

  it("does not show the fallback Jellyfin panel while linkable_servers is still loading", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["auth-me"], { ...alice });
    api({
      "GET /api/v1/auth/me": () => new Promise<Response>(() => {}),
    });

    renderAccountPageWithClient(client);
    await screen.findByText("Signs in with");
    expect(screen.queryByRole("heading", { name: "Jellyfin account" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Silo account" })).toBeNull();
  });

  it("links the Silo name hint and submits the link form with Enter", async () => {
    const bodies: unknown[] = [];
    api({
      "GET /api/v1/auth/me": () => json({ ...alice, linkable_servers: [siloActiveServers[1]] }),
      "POST /api/v1/auth/me/silo-link": (req) => {
        bodies.push(req.body);
        return json({ ...alice, silo_linked: true });
      },
    });

    renderAccountPage();
    const siloPanel = await waitFor(() => panelFor("Silo account"));
    const nameInput = within(siloPanel).getByLabelText("Silo name");
    const describedBy = nameInput.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    const hint = document.getElementById(describedBy!);
    expect(hint?.id).toBe("silo-name-hint");
    expect(hint?.textContent).toContain("type name#Profile");
    expect(nameInput.closest("form")).toBeTruthy();

    await userEvent.type(nameInput, "alice#Main");
    await userEvent.type(
      within(siloPanel).getByLabelText("Silo password"),
      "pw#123{Enter}",
    );
    await waitFor(() =>
      expect(bodies).toEqual([{ username: "alice#Main", password: "pw#123" }]),
    );
  });

  it("shows only the Silo panel when only Silo is linkable", async () => {
    api({
      "GET /api/v1/auth/me": () => json({ ...alice, linkable_servers: [siloActiveServers[1]] }),
    });

    renderAccountPage();
    await screen.findByRole("heading", { name: "Silo account" });
    expect(screen.queryByRole("heading", { name: "Jellyfin account" })).toBeNull();
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
  });

  it("loads /auth/me fresh when opening with sign-in data missing linkable_servers", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["auth-me"], { ...alice });
    const { calls } = api({
      "GET /api/v1/auth/me": () => json({ ...alice, linkable_servers: bothServers }),
    });

    renderAccountPageWithClient(client);
    expect(await screen.findByRole("heading", { name: "Silo account" })).toBeTruthy();
    await waitFor(() => expect(meCallCount(calls)).toBeGreaterThanOrEqual(1));
  });

  it("keeps fields, ids, errors and link routes separate for each panel", async () => {
    const jellyfinBodies: unknown[] = [];
    const siloBodies: unknown[] = [];
    api({
      "GET /api/v1/auth/me": () => json({ ...alice, linkable_servers: bothServers }),
      "POST /api/v1/auth/me/jellyfin-link": (req) => {
        jellyfinBodies.push(req.body);
        return json({ ...alice, jellyfin_linked: true });
      },
      "POST /api/v1/auth/me/silo-link": (req) => {
        siloBodies.push(req.body);
        return json({ detail: "Invalid name or password" }, 401);
      },
    });

    renderAccountPage();
    await screen.findByLabelText("Silo name");
    const jellyfinPanel = panelFor("Jellyfin account");
    const siloPanel = panelFor("Silo account");

    const hint =
      "If your Silo account has more than one profile, type name#Profile. For a profile with a PIN, type password#PIN.";
    expect(within(siloPanel).getByText(hint)).toBeTruthy();
    expect(within(jellyfinPanel).queryByText(hint)).toBeNull();

    const jfName = within(jellyfinPanel).getByLabelText("Jellyfin name") as HTMLInputElement;
    const jfPassword = within(jellyfinPanel).getByLabelText("Jellyfin password") as HTMLInputElement;
    const siloName = within(siloPanel).getByLabelText("Silo name") as HTMLInputElement;
    const siloPassword = within(siloPanel).getByLabelText("Silo password") as HTMLInputElement;
    expect(jfName.id).toBe("jellyfin-name");
    expect(jfPassword.id).toBe("jellyfin-password");
    expect(siloName.id).toBe("silo-name");
    expect(siloPassword.id).toBe("silo-password");
    expect(new Set([jfName.id, jfPassword.id, siloName.id, siloPassword.id]).size).toBe(4);

    await userEvent.type(jfName, "jfuser");
    await userEvent.type(jfPassword, "jfpw");
    await userEvent.type(siloName, "silouser");
    await userEvent.type(siloPassword, "silopw");

    expect(jfName.value).toBe("jfuser");
    expect(jfPassword.value).toBe("jfpw");
    expect(siloName.value).toBe("silouser");
    expect(siloPassword.value).toBe("silopw");

    await userEvent.click(within(siloPanel).getByRole("button", { name: "Link" }));
    expect(await within(siloPanel).findByText("Invalid name or password")).toBeTruthy();
    await waitFor(() => expect(siloBodies).toEqual([{ username: "silouser", password: "silopw" }]));
    expect(jellyfinBodies).toHaveLength(0);
    expect(within(jellyfinPanel).queryByText("Invalid name or password")).toBeNull();
    // The Silo failure keeps the Silo name and clears only its password.
    expect((within(siloPanel).getByLabelText("Silo name") as HTMLInputElement).value).toBe("silouser");
    expect((within(siloPanel).getByLabelText("Silo password") as HTMLInputElement).value).toBe("");
    // Jellyfin's typed text is untouched.
    expect((within(jellyfinPanel).getByLabelText("Jellyfin name") as HTMLInputElement).value).toBe(
      "jfuser",
    );
    expect((within(jellyfinPanel).getByLabelText("Jellyfin password") as HTMLInputElement).value).toBe(
      "jfpw",
    );

    await userEvent.click(within(jellyfinPanel).getByRole("button", { name: "Link" }));
    await waitFor(() =>
      expect(jellyfinBodies).toEqual([{ username: "jfuser", password: "jfpw" }]),
    );
    expect(await within(jellyfinPanel).findByText("Linked.")).toBeTruthy();
    expect(within(siloPanel).queryByText("Linked.")).toBeNull();
    expect(siloBodies).toHaveLength(1);
  });

  it("shows the Silo sign-in text, no Unlink, and Reconnect for an account created through Silo", async () => {
    const bodies: unknown[] = [];
    api({
      "GET /api/v1/auth/me": () =>
        json({
          ...alice,
          auth_source: "silo",
          silo_linked: true,
          linkable_servers: siloActiveServers,
        }),
      "POST /api/v1/auth/me/silo-link": (req) => {
        bodies.push(req.body);
        return json({ ...alice, auth_source: "silo", silo_linked: true });
      },
    });

    renderAccountPage();
    const siloPanel = await waitFor(() => panelFor("Silo account"));
    expect(
      within(siloPanel).getByText("You sign in with Silo, so this account is already linked."),
    ).toBeTruthy();
    expect(within(siloPanel).queryByRole("button", { name: "Unlink" })).toBeNull();
    expect(within(siloPanel).getByRole("button", { name: "Reconnect" })).toBeTruthy();
    expect(
      screen.getByText("You sign in with Silo, so there is no password to change here."),
    ).toBeTruthy();
    expect(screen.getByText("Silo", { selector: "dd" })).toBeTruthy();

    await userEvent.type(within(siloPanel).getByLabelText("Silo name"), " alice#Main ");
    await userEvent.type(within(siloPanel).getByLabelText("Silo password"), "pw#1234");
    await userEvent.click(within(siloPanel).getByRole("button", { name: "Reconnect" }));

    await waitFor(() =>
      expect(bodies).toEqual([{ username: "alice#Main", password: "pw#1234" }]),
    );
    expect(await within(siloPanel).findByText("Reconnected.")).toBeTruthy();
  });

  it("shows Unlink and Reconnect for a linked Silo account on the active server", async () => {
    const bodies: unknown[] = [];
    api({
      "GET /api/v1/auth/me": () =>
        json({ ...alice, silo_linked: true, linkable_servers: siloActiveServers }),
      "POST /api/v1/auth/me/silo-link": (req) => {
        bodies.push(req.body);
        return json({ ...alice, silo_linked: true });
      },
    });

    renderAccountPage();
    const siloPanel = await waitFor(() => panelFor("Silo account"));
    expect(
      within(siloPanel).getByText("Linked. What you watch in Silo shows on Home."),
    ).toBeTruthy();
    expect(within(siloPanel).getByRole("button", { name: "Unlink" })).toBeTruthy();

    await userEvent.type(within(siloPanel).getByLabelText("Silo name"), "alice");
    await userEvent.type(within(siloPanel).getByLabelText("Silo password"), "pw");
    await userEvent.click(within(siloPanel).getByRole("button", { name: "Reconnect" }));
    await waitFor(() => expect(bodies).toEqual([{ username: "alice", password: "pw" }]));
    expect(await within(siloPanel).findByText("Reconnected.")).toBeTruthy();
  });

  it("hides Reconnect for a linked Silo account when Silo is not active", async () => {
    api({
      "GET /api/v1/auth/me": () =>
        json({ ...alice, silo_linked: true, linkable_servers: bothServers }),
    });

    renderAccountPage();
    const siloPanel = await waitFor(() => panelFor("Silo account"));
    expect(within(siloPanel).getByRole("button", { name: "Unlink" })).toBeTruthy();
    expect(within(siloPanel).queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(within(siloPanel).getByText("Linked.")).toBeTruthy();
    expect(within(siloPanel).queryByText(/What you watch in Silo shows on Home/)).toBeNull();
  });

  it("shows the server's 409 message when an unlink is refused", async () => {
    const message =
      "This account has no password here; its link to the active Silo server can't be removed or replaced.";
    api({
      "GET /api/v1/auth/me": () =>
        json({ ...alice, silo_linked: true, linkable_servers: siloActiveServers }),
      "DELETE /api/v1/auth/me/silo-link": () => json({ detail: message }, 409),
    });

    renderAccountPage();
    const siloPanel = await waitFor(() => panelFor("Silo account"));
    await userEvent.click(within(siloPanel).getByRole("button", { name: "Unlink" }));
    expect(await within(siloPanel).findByText(message)).toBeTruthy();
    expect(within(siloPanel).getByRole("button", { name: "Unlink" })).toBeTruthy();
    expect(
      within(siloPanel).getByText("Linked. What you watch in Silo shows on Home."),
    ).toBeTruthy();
  });
});
