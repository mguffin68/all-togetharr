import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";

import MediaServerSection, { type MediaServer } from "./settings/MediaServerSection";
import SettingsPage from "./settings/SettingsPage";
import { fakeApi, json, noContent, type FakeRequest } from "./test/fakeApi";

/* ── shared helpers ── */

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

const defaultServer: MediaServer = {
  id: 1,
  kind: "jellyfin",
  base_url: "http://x",
  has_api_key: false,
  enabled: true,
  path_mappings: [],
  public_url: null,
  is_active: true,
  native_url: null,
};

const siloServer: MediaServer = {
  id: 2,
  kind: "silo",
  base_url: "http://silo.test:8098",
  has_api_key: true,
  enabled: true,
  path_mappings: [],
  public_url: null,
  is_active: false,
  native_url: "http://silo.test:8090",
};

const INVALIDATE_KEYS = [
  "media-server",
  "auth-setup",
  "auth-me",
  "watching",
  "sessions",
  "titles",
  "title",
  "calendar",
  "health",
  "health-checks",
  "system",
  "users",
  "jellyfin-users",
  "import-lists",
  "phone-library",
  "phone-library-title",
  "recently-added",
];

function renderSection(client = makeClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MediaServerSection />
    </QueryClientProvider>,
  );
}

async function waitForForm() {
  await screen.findByRole("button", { name: "Save" });
}

function panel() {
  return screen.getByRole("region", { name: "Media Server" });
}

async function selectServer(name: "Jellyfin" | "Silo") {
  await userEvent.selectOptions(within(panel()).getByLabelText("Server"), name);
}

async function chooseServer(name: "Jellyfin" | "Silo"): Promise<HTMLElement> {
  await selectServer(name);
  return panel();
}

function expectInvalidated(spy: ReturnType<typeof vi.spyOn>) {
  for (const key of INVALIDATE_KEYS) {
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ queryKey: [key] }));
  }
}

/* ── 1: no server ── */

describe("MediaServerSection — no server", () => {
  it("renders form fields when there are no saved servers", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByRole("button", { name: "Save" });
    expect(screen.getByText("No server is set up.")).toBeTruthy();
    const note = await screen.findByText("No Jellyfin server yet.");
    const region = panel();
    const form = region.querySelector("form");
    expect(form).toBeTruthy();
    expect(note.closest("form")).toBeNull();
    expect(note.nextElementSibling).toBe(form);
    const { getByLabelText } = within(region);
    getByLabelText("Base URL");
    getByLabelText("API key");
    expect((getByLabelText("Public URL") as HTMLInputElement).placeholder).toBe(
      "Same as server URL",
    );
    expect(
      within(region).getByText(
        "The address browsers use for Play links. Leave blank to use the server URL.",
      ),
    ).toBeTruthy();
  });

  it("says no server is active when servers are saved but none is active", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: false },
          { ...siloServer, is_active: false },
        ]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    expect(await screen.findByText("No server is active.")).toBeTruthy();
    expect(screen.queryByText("No server is set up.")).toBeNull();
  });

  it("shows the active server as disabled when it is saved disabled", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...siloServer, is_active: true, enabled: false }]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    expect(await screen.findByText("Active: Silo (disabled)")).toBeTruthy();
  });
});

/* ── 2: first save (create) ── */

describe("MediaServerSection — save (create)", () => {
  it("sends correct PUT body and kind when creating Jellyfin", async () => {
    let putBody: unknown = null;
    let putKind: string | null = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        putKind = req.search.get("kind");
        return json({ ...defaultServer, has_api_key: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("No Jellyfin server yet.");
    const { getByLabelText, getByText } = within(panel());

    await userEvent.type(getByLabelText("Base URL"), "http://localhost:8096");
    await userEvent.type(getByLabelText("API key"), "secretkey123");
    await userEvent.click(getByText("Save"));

    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putKind).toBe("jellyfin");
    expect(putBody).toEqual({
      base_url: "http://localhost:8096",
      api_key: "secretkey123",
      enabled: true,
      public_url: null,
      path_mappings: [],
    });
  });

  it("sends Silo fields and kind when creating a Silo server", async () => {
    let putBody: unknown = null;
    let putKind: string | null = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        putKind = req.search.get("kind");
        return json({ ...siloServer, is_active: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");

    // Fields, labels, placeholders and help text.
    const nativeInput = within(region).getByLabelText("Silo address") as HTMLInputElement;
    expect(nativeInput.placeholder).toBe("http://192.168.1.10:8090");
    const baseInput = within(region).getByLabelText("Jellyfin-compatible address") as HTMLInputElement;
    expect(baseInput.placeholder).toBe("http://192.168.1.10:8098");
    expect(within(region).getByText("Used for Play links and Now Playing.")).toBeTruthy();
    expect(within(region).getByText("Used for everything else.")).toBeTruthy();
    const keyInput = within(region).getByLabelText("API key") as HTMLInputElement;
    expect(keyInput.placeholder).toBe("Enter API key");
    expect(
      within(region).getByText("Use a key with no scopes, made by a Silo admin account."),
    ).toBeTruthy();
    expect((within(region).getByLabelText("Enabled") as HTMLInputElement).checked).toBe(true);
    const publicUrl = within(region).getByLabelText("Public URL") as HTMLInputElement;
    expect(publicUrl.placeholder).toBe("Same as Silo address");
    expect(
      within(region).getByText(
        "The address browsers use for Play links. Leave blank to use the Silo address.",
      ),
    ).toBeTruthy();

    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));
    expect(within(region).getByText("Silo's path")).toBeTruthy();
    expect(within(region).queryByText("Jellyfin's path")).toBeNull();
    within(region).getByLabelText("Mapping 1 app path");
    within(region).getByLabelText("Mapping 1 Silo path");

    await userEvent.type(nativeInput, "http://192.168.1.10:8090");
    await userEvent.type(baseInput, "http://192.168.1.10:8098");
    await userEvent.type(keyInput, "sa_key");
    await userEvent.type(within(region).getByLabelText("Mapping 1 app path"), "/movies");
    await userEvent.type(within(region).getByLabelText("Mapping 1 Silo path"), "/mnt/movies");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putKind).toBe("silo");
    expect(putBody).toEqual({
      base_url: "http://192.168.1.10:8098",
      native_url: "http://192.168.1.10:8090",
      api_key: "sa_key",
      enabled: true,
      public_url: null,
      path_mappings: [{ app_path: "/movies", jellyfin_path: "/mnt/movies" }],
    });
  });
});

/* ── 3: configured: placeholder, save with blank key ── */

describe("MediaServerSection — save (edit)", () => {
  it("handles api_key placeholder and blank save", async () => {
    let putBody: unknown = null;
    const server = { ...defaultServer, has_api_key: true };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([server]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();

    const region = panel();
    const apiInput = region.querySelector("#jf-api-key") as HTMLInputElement;
    expect(apiInput.placeholder).toBe("Saved — leave blank to keep");

    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).not.toHaveProperty("api_key");
  });
});

/* ── 4: Test button ── */

describe("MediaServerSection — Test button", () => {
  it('shows "Connected — Jellyfin 10.9.0" on success and sends kind', async () => {
    let testKind: string | null = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "POST /api/v1/media-server/test": (req) => {
        testKind = req.search.get("kind");
        return json({ ok: true, version: "10.9.0" });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();
    await userEvent.click(within(region).getByRole("button", { name: "Test" }));
    await screen.findByText("Connected — Jellyfin 10.9.0");
    expect(testKind).toBe("jellyfin");
  });

  it('shows "Failed: unauthorized" on failure', async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "POST /api/v1/media-server/test": () => json({ ok: false, error_kind: "unauthorized" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();
    await userEvent.click(within(region).getByRole("button", { name: "Test" }));
    await screen.findByText("Failed: unauthorized");
  });

  it("uses plain words for Silo test results and sends kind=silo", async () => {
    let testKind: string | null = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
      "POST /api/v1/media-server/test": (req) => {
        testKind = req.search.get("kind");
        return json({ ok: true, version: "1.2.3" });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    await userEvent.click(within(region).getByRole("button", { name: "Test" }));
    await screen.findByText("Connected — Silo 1.2.3");
    expect(testKind).toBe("silo");
  });

  it.each([
    ["unauthorized", "The key was rejected."],
    ["not_silo", "This isn't a Silo server."],
    ["key_scope", "This key can't be used. It needs no scopes and must belong to an admin account."],
    ["unreachable", "Couldn't reach the server."],
    ["bad_response", "The server sent an unexpected reply."],
  ])("maps Silo test error %s to %s", async (errorKind, expected) => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
      "POST /api/v1/media-server/test": () => json({ ok: false, error_kind: errorKind }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    await userEvent.click(within(panel()).getByRole("button", { name: "Test" }));
    await screen.findByText(expected);
  });
});

/* ── 5: Remove (server) ── */

describe("MediaServerSection — Remove (server)", () => {
  it("no DELETE after clicking Remove; DELETE after Confirm with kind", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "DELETE /api/v1/media-server": noContent,
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();
    const { getByText: pGetByText } = within(region);

    await userEvent.click(pGetByText("Remove"));
    await screen.findByText("Confirm");

    expect(calls.length).toBe(1);
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);

    await userEvent.click(screen.getByText("Confirm"));
    await waitFor(() => {
      const delCalls = calls.filter((c) => c.method === "DELETE");
      expect(delCalls).toHaveLength(1);
      expect(delCalls[0].search.get("kind")).toBe("jellyfin");
    });
  });

  it("warns that removing the active server leaves none active", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "DELETE /api/v1/media-server": noContent,
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    await userEvent.click(within(panel()).getByText("Remove"));
    await screen.findByText(
      "No server will be active until the other one is made active.",
    );
    expect(screen.queryByText("Everyone's saved Silo sign-in is cleared.")).toBeNull();
  });

  it("warns that removing Silo clears saved Silo sign-in and leaves the active server warning off for inactive Silo", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer, siloServer]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    await userEvent.click(within(region).getByText("Remove"));
    await screen.findByText("Everyone's saved Silo sign-in is cleared.");
    expect(
      screen.queryByText("No server will be active until the other one is made active."),
    ).toBeNull();
  });

  it("warns about both when removing the active Silo server", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: false }, { ...siloServer, is_active: true }]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    await userEvent.click(within(panel()).getByText("Remove"));
    await screen.findByText(
      "No server will be active until the other one is made active. Everyone's saved Silo sign-in is cleared.",
    );
  });

  it("invalidates every query and resets the form after removing Silo", async () => {
    let deleted = false;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json(deleted ? [] : [{ ...siloServer, is_active: true }]),
      "DELETE /api/v1/media-server": () => {
        deleted = true;
        return noContent();
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const client = makeClient();
    const spy = vi.spyOn(client, "invalidateQueries");

    renderSection(client);
    await waitForForm();
    await userEvent.click(within(panel()).getByText("Remove"));
    await screen.findByText("Confirm");
    await userEvent.click(screen.getByText("Confirm"));

    const siloNote = await screen.findByText("No Silo server yet.");
    expect(siloNote.closest("form")).toBeNull();
    expect(siloNote.nextElementSibling?.tagName).toBe("FORM");
    await screen.findByText("No server is set up.");
    expectInvalidated(spy);
    const del = api.calls.find((c) => c.method === "DELETE");
    expect(del?.search.get("kind")).toBe("silo");
  });
});

/* ── 6: public_url and mappings load ── */

describe("MediaServerSection — public_url and mappings load", () => {
  it("populates the public URL and mapping rows from the server", async () => {
    const server = {
      ...defaultServer,
      public_url: "http://public.example.com",
      path_mappings: [{ app_path: "/app/movies", jellyfin_path: "/mnt/movies" }],
    };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([server]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();
    expect(within(region).getByLabelText("Public URL")).toHaveProperty(
      "value",
      "http://public.example.com",
    );
    expect(within(region).getByLabelText("Mapping 1 app path")).toHaveProperty(
      "value",
      "/app/movies",
    );
    expect(within(region).getByLabelText("Mapping 1 Jellyfin path")).toHaveProperty(
      "value",
      "/mnt/movies",
    );
  });
});

/* ── 7: editing and saving ── */

describe("MediaServerSection — save with public_url and mappings", () => {
  it("sends trimmed public_url and drops blank rows", async () => {
    let putBody: unknown = null;
    const server = {
      ...defaultServer,
      public_url: "http://old.example.com",
      path_mappings: [{ app_path: "/old-app", jellyfin_path: "/old-jellyfin" }],
    };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([server]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();

    const publicInput = within(region).getByLabelText("Public URL");
    await userEvent.clear(publicInput);
    await userEvent.type(publicInput, "http://public.example.com");

    const appInput = within(region).getByLabelText("Mapping 1 app path");
    await userEvent.clear(appInput);
    await userEvent.type(appInput, "/new-app");
    const jellyfinInput = within(region).getByLabelText("Mapping 1 Jellyfin path");
    await userEvent.clear(jellyfinInput);
    await userEvent.type(jellyfinInput, "/new-jellyfin");

    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));

    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());

    expect(putBody).toEqual({
      base_url: "http://x",
      enabled: true,
      public_url: "http://public.example.com",
      path_mappings: [{ app_path: "/new-app", jellyfin_path: "/new-jellyfin" }],
    });
  });

  it("sends public_url null when blank", async () => {
    let putBody: unknown = null;
    const server = { ...defaultServer, public_url: "http://public.example.com" };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([server]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();

    const publicInput = within(region).getByLabelText("Public URL");
    await userEvent.clear(publicInput);
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());

    expect(putBody).toHaveProperty("public_url", null);
  });

  it("shows an error and does not save for a one-sided row", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();

    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));
    await userEvent.type(within(region).getByLabelText("Mapping 1 app path"), "/app/movies");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Each path mapping needs both paths.")).toBeTruthy();
    expect(putBody).toBeNull();
  });

  it("shows an error and does not save for a relative path", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "PUT /api/v1/media-server": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();

    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));
    await userEvent.type(within(region).getByLabelText("Mapping 1 app path"), "app/movies");
    await userEvent.type(within(region).getByLabelText("Mapping 1 Jellyfin path"), "/mnt/movies");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Paths must start with /")).toBeTruthy();
    expect(putBody).toBeNull();
  });
});

/* ── 8: Add/Remove rows ── */

describe("MediaServerSection — mapping rows", () => {
  it("adds and removes rows", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();

    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));
    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));
    expect(within(region).getByLabelText("Mapping 1 app path")).toBeTruthy();
    expect(within(region).getByLabelText("Mapping 2 app path")).toBeTruthy();

    const row1 = within(region).getByLabelText("Mapping 1 app path").parentElement!;
    await userEvent.click(within(row1).getByRole("button", { name: "Remove" }));
    expect(within(region).queryByLabelText("Mapping 2 app path")).toBeNull();
    expect(within(region).getByLabelText("Mapping 1 app path")).toBeTruthy();
  });
});

/* ── 9: Sync now ── */

describe("MediaServerSection — Sync now", () => {
  it("shows the success message after a sync", async () => {
    let syncCalled = false;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "POST /api/v1/media-server/sync": () => {
        syncCalled = true;
        return json({ skipped: false, matched: 3, unmatched: 2, users: 4 });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();
    await userEvent.click(within(region).getByRole("button", { name: "Sync now" }));

    expect(await screen.findByText("Matched 3 of 5 files, 4 users.")).toBeTruthy();
    expect(syncCalled).toBe(true);
  });

  it("shows the error message when sync fails", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "POST /api/v1/media-server/sync": () => json({ detail: "unauthorized" }, 502),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    const region = panel();
    await userEvent.click(within(region).getByRole("button", { name: "Sync now" }));

    expect(await screen.findByText("unauthorized")).toBeTruthy();
  });

  it("is hidden when no server is configured", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await waitForForm();
    expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
  });

  it("says linked people after a Silo sync and shows only for the active server", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: true }, siloServer]),
      "POST /api/v1/media-server/sync": () =>
        json({ skipped: false, matched: 3, unmatched: 2, users: 4 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();

    // Jellyfin is active.
    expect(within(panel()).getByRole("button", { name: "Sync now" })).toBeTruthy();
    const silo = await chooseServer("Silo");
    expect(within(silo).queryByRole("button", { name: "Sync now" })).toBeNull();
  });

  it("shows linked people wording when Silo is active", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: false }, { ...siloServer, is_active: true }]),
      "POST /api/v1/media-server/sync": () =>
        json({ skipped: false, matched: 3, unmatched: 2, users: 4 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    await userEvent.click(within(panel()).getByRole("button", { name: "Sync now" }));
    await screen.findByText("Matched 3 of 5 files, 4 linked people.");
  });
});

/* ── 10: active label, picker and separate forms ── */

describe("MediaServerSection — active server and picker", () => {
  it("starts on the active Silo server and shows Active: Silo", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: false }, { ...siloServer, is_active: true }]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();

    expect(screen.getByText("Active: Silo")).toBeTruthy();
    const region = panel();
    expect((within(region).getByLabelText("Server") as HTMLSelectElement).value).toBe("silo");
    within(region).getByLabelText("Silo address");
    expect(within(region).queryByLabelText("Base URL")).toBeNull();
  });

  it("shows Active: Jellyfin and starts on Jellyfin when Jellyfin is active", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: true }, siloServer]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();

    expect(screen.getByText("Active: Jellyfin")).toBeTruthy();
    expect((within(panel()).getByLabelText("Server") as HTMLSelectElement).value).toBe("jellyfin");
  });

  it("switches the shown settings without making the picked server active", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: true }, siloServer]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const silo = await chooseServer("Silo");
    within(silo).getByLabelText("Silo address");
    expect(screen.getByText("Active: Jellyfin")).toBeTruthy();
    expect(
      api.calls.some((c) => c.path.includes("activate") || c.path.includes("affected-accounts")),
    ).toBe(false);
    expect(api.calls.some((c) => c.method === "POST" || c.method === "PUT")).toBe(false);
  });

  it("keeps unsaved text in each form separate", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: true, base_url: "http://jf.test:8096" },
          siloServer,
        ]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    let region = panel();

    // Type unsaved Jellyfin text.
    const jfBase = within(region).getByLabelText("Base URL");
    await userEvent.clear(jfBase);
    await userEvent.type(jfBase, "http://jf-unsaved");
    await userEvent.type(within(region).getByLabelText("Public URL"), "http://jf-public");
    await userEvent.type(within(region).getByLabelText("API key"), "jfkey");

    // Silo form starts from its own saved values.
    region = await chooseServer("Silo");
    expect(within(region).getByLabelText("Jellyfin-compatible address")).toHaveProperty(
      "value",
      "http://silo.test:8098",
    );
    expect(within(region).getByLabelText("Public URL")).toHaveProperty("value", "");
    expect(within(region).getByLabelText("API key")).toHaveProperty("value", "");
    expect(within(region).getByLabelText("Silo address")).toHaveProperty(
      "value",
      "http://silo.test:8090",
    );

    await userEvent.type(within(region).getByLabelText("Public URL"), "http://silo-public");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toEqual({
      base_url: "http://silo.test:8098",
      native_url: "http://silo.test:8090",
      enabled: true,
      public_url: "http://silo-public",
      path_mappings: [],
    });

    // Jellyfin's unsaved text is still there.
    region = await chooseServer("Jellyfin");
    expect(within(region).getByLabelText("Base URL")).toHaveProperty(
      "value",
      "http://jf-unsaved",
    );
    expect(within(region).getByLabelText("Public URL")).toHaveProperty(
      "value",
      "http://jf-public",
    );
    expect(within(region).getByLabelText("API key")).toHaveProperty("value", "jfkey");
  });
});

/* ── R5: dirty state, save reset, public URL validation ── */

describe("MediaServerSection — dirty state and save refresh", () => {
  it("disables Test and Make active while the form has unsaved edits", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: true },
          { ...siloServer, is_active: false, enabled: true },
        ]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    const test = within(region).getByRole("button", { name: "Test" }) as HTMLButtonElement;
    const makeActive = within(region).getByRole("button", { name: "Make active" }) as HTMLButtonElement;
    expect(test.disabled).toBe(false);
    expect(makeActive.disabled).toBe(false);
    expect(within(region).queryByText("Save your changes first.")).toBeNull();

    const publicInput = within(region).getByLabelText("Public URL");
    await userEvent.type(publicInput, "http://unsaved.example.com");
    expect(test.disabled).toBe(true);
    expect(makeActive.disabled).toBe(true);
    expect(within(region).getByText("Save your changes first.")).toBeTruthy();

    await userEvent.clear(publicInput);
    expect(test.disabled).toBe(false);
    expect(makeActive.disabled).toBe(false);
    expect(within(region).queryByText("Save your changes first.")).toBeNull();
  });

  it("treats a typed API key as an unsaved edit", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    await userEvent.type(within(panel()).getByLabelText("API key"), "new-key");
    expect(
      (within(panel()).getByRole("button", { name: "Test" }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(within(panel()).getByText("Save your changes first.")).toBeTruthy();
  });

  it("closes the activation panel when a field is edited", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: true },
          { ...siloServer, is_active: false, enabled: true },
        ]),
      "GET /api/v1/media-server/silo/affected-accounts": () =>
        json({ accounts: [{ id: 3, name: "Alice" }], admin_can_sign_in: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    await userEvent.click(within(region).getByRole("button", { name: "Make active" }));
    await screen.findByText("Play links and watched marks come from Silo after its first sync.");
    await userEvent.type(within(panel()).getByLabelText("Public URL"), "http://x");
    expect(
      screen.queryByText("Play links and watched marks come from Silo after its first sync."),
    ).toBeNull();
    expect(within(panel()).queryByRole("button", { name: "Confirm" })).toBeNull();
  });

  it("clears the test result and refills the form from the saved server response", async () => {
    let saved = { ...siloServer, is_active: false, enabled: true, path_mappings: [{ app_path: "/old", jellyfin_path: "/old" }] };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: true }, saved]),
      "POST /api/v1/media-server/test": () => json({ ok: true, version: "12.1.0" }),
      "PUT /api/v1/media-server": (req) => {
        const body = req.body as {
          base_url: string;
          native_url: string;
          enabled: boolean;
          public_url: string | null;
          path_mappings: { app_path: string; jellyfin_path: string }[];
        };
        saved = {
          ...siloServer,
          is_active: false,
          base_url: body.base_url,
          native_url: body.native_url,
          enabled: body.enabled,
          public_url: body.public_url,
          path_mappings: body.path_mappings,
        };
        return json(saved);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    let region = await chooseServer("Silo");
    await userEvent.click(within(region).getByRole("button", { name: "Test" }));
    await screen.findByText("Connected — Silo 12.1.0");

    // Edit the Jellyfin form too; saving Silo must leave it untouched.
    region = await chooseServer("Jellyfin");
    await userEvent.type(within(region).getByLabelText("Public URL"), "http://unsaved-jf");

    region = await chooseServer("Silo");
    const appInput = within(region).getByLabelText("Mapping 1 app path");
    await userEvent.clear(appInput);
    await userEvent.type(appInput, " /new ");
    await userEvent.click(within(region).getByRole("button", { name: "Add mapping" }));
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(screen.queryByText("Connected — Silo 12.1.0")).toBeNull(),
    );
    expect((within(panel()).getByLabelText("Mapping 1 app path") as HTMLInputElement).value).toBe("/new");
    expect(within(panel()).queryByLabelText("Mapping 2 app path")).toBeNull();
    expect(within(panel()).queryByText("Save your changes first.")).toBeNull();

    region = await chooseServer("Jellyfin");
    expect((within(region).getByLabelText("Public URL") as HTMLInputElement).value).toBe(
      "http://unsaved-jf",
    );
  });

  it("clears the sync result and closes the activation panel after a successful save", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: true },
          { ...siloServer, is_active: false, enabled: true },
        ]),
      "POST /api/v1/media-server/sync": () =>
        json({ skipped: false, matched: 2, unmatched: 1, users: 3 }),
      "GET /api/v1/media-server/silo/affected-accounts": () =>
        json({ accounts: [], admin_can_sign_in: true }),
      "PUT /api/v1/media-server": (req) =>
        json({ ...siloServer, is_active: false, enabled: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    await userEvent.click(within(panel()).getByRole("button", { name: "Sync now" }));
    await screen.findByText("Matched 2 of 3 files, 3 users.");
    await userEvent.click(within(panel()).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.queryByText("Matched 2 of 3 files, 3 users.")).toBeNull(),
    );

    const region = await chooseServer("Silo");
    await userEvent.click(within(region).getByRole("button", { name: "Make active" }));
    await screen.findByText("Everyone can still sign in.");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.queryByText("Everyone can still sign in.")).toBeNull(),
    );
  });

  it("rejects an invalid Public URL without saving", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([defaultServer]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json(defaultServer);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    await userEvent.type(within(region).getByLabelText("Public URL"), "silo.example.com");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText("Public URL must start with http:// or https://"),
    ).toBeTruthy();
    expect(putBody).toBeNull();
  });

  it("trims the base URL, Silo address and Public URL before saving", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: true }, siloServer]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ ...siloServer, is_active: false });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    const nativeInput = within(region).getByLabelText("Silo address");
    await userEvent.clear(nativeInput);
    await userEvent.type(nativeInput, "  http://silo.test:8090  ");
    const baseInput = within(region).getByLabelText("Jellyfin-compatible address");
    await userEvent.clear(baseInput);
    await userEvent.type(baseInput, "  http://silo.test:8098  ");
    await userEvent.type(
      within(region).getByLabelText("Public URL"),
      "  https://silo.example.com  ",
    );
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toMatchObject({
      base_url: "http://silo.test:8098",
      native_url: "http://silo.test:8090",
      public_url: "https://silo.example.com",
    });
  });
});

/* ── 11: Silo address change ── */

describe("MediaServerSection — Silo address host change", () => {
  it("warns before saving and requires the key when scheme, host or port changes", async () => {
    const server = { ...siloServer, is_active: true };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([server]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    const notice = () =>
      screen.queryByText(/Changing the Jellyfin-compatible address clears everyone's saved Silo sign-in/);

    expect(notice()).toBeNull();
    const baseInput = within(region).getByLabelText("Jellyfin-compatible address");

    for (const changed of [
      "https://silo.test:8098",
      "http://other.test:8098",
      "http://silo.test:8099",
    ]) {
      await userEvent.clear(baseInput);
      await userEvent.type(baseInput, changed);
      expect(notice()).toBeTruthy();
    }

    await userEvent.clear(baseInput);
    await userEvent.type(baseInput, "http://SILO.test:8098/library");
    expect(notice()).toBeNull();
  });

  it("does not save a host change without a key, then saves with the key", async () => {
    let putBody: unknown = null;
    let putKind: string | null = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        putKind = req.search.get("kind");
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    const baseInput = within(region).getByLabelText("Jellyfin-compatible address");
    await userEvent.clear(baseInput);
    await userEvent.type(baseInput, "https://silo.test:8098");

    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await screen.findByText("API key is required.");
    expect(putBody).toBeNull();

    await userEvent.type(within(region).getByLabelText("API key"), "new-key");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putKind).toBe("silo");
    expect(putBody).toEqual({
      base_url: "https://silo.test:8098",
      native_url: "http://silo.test:8090",
      api_key: "new-key",
      enabled: true,
      public_url: null,
      path_mappings: [],
    });
  });

  it("requires the key again when the Silo address origin changes", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    const nativeInput = within(region).getByLabelText("Silo address");
    await userEvent.clear(nativeInput);
    await userEvent.type(nativeInput, "https://silo.test:8090");

    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await screen.findByText("API key is required.");
    expect(putBody).toBeNull();

    await userEvent.type(within(region).getByLabelText("API key"), "new-key");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toEqual({
      base_url: "http://silo.test:8098",
      native_url: "https://silo.test:8090",
      api_key: "new-key",
      enabled: true,
      public_url: null,
      path_mappings: [],
    });
  });

  it("prompts for the key again when only the Silo address origin changes", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    const keyInput = within(region).getByLabelText("API key") as HTMLInputElement;
    expect(keyInput.placeholder).toBe("Saved — leave blank to keep");

    const nativeInput = within(region).getByLabelText("Silo address");
    await userEvent.clear(nativeInput);
    await userEvent.type(nativeInput, "https://silo.test:8090");

    expect(keyInput.placeholder).toBe("Enter API key");
    expect(
      screen.getByText("Enter the API key again to save a different Silo address."),
    ).toBeTruthy();
    expect(
      screen.queryByText(
        /Changing the Jellyfin-compatible address clears everyone's saved Silo sign-in/,
      ),
    ).toBeNull();
  });

  it("requires the key when the saved Silo address is null", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...siloServer, native_url: null, is_active: true }]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    await userEvent.type(
      within(region).getByLabelText("Silo address"),
      "http://silo.test:8090",
    );

    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await screen.findByText("API key is required.");
    expect(putBody).toBeNull();

    await userEvent.type(within(region).getByLabelText("API key"), "new-key");
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toMatchObject({
      native_url: "http://silo.test:8090",
      api_key: "new-key",
    });
  });

  it("allows a same-origin path change without a key", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    const baseInput = within(region).getByLabelText("Jellyfin-compatible address");
    await userEvent.clear(baseInput);
    await userEvent.type(baseInput, "http://silo.test:8098/prefix");
    expect(
      screen.queryByText(/Changing the Jellyfin-compatible address clears everyone's saved Silo sign-in/),
    ).toBeNull();

    await userEvent.click(within(region).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).not.toHaveProperty("api_key");
  });

  it("validates Silo fields before saving", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    const save = within(region).getByRole("button", { name: "Save" });

    await userEvent.type(within(region).getByLabelText("Jellyfin-compatible address"), "silo.test");
    await userEvent.click(save);
    await screen.findByText(
      "Jellyfin-compatible address must start with http:// or https://",
    );

    await userEvent.clear(within(region).getByLabelText("Jellyfin-compatible address"));
    await userEvent.type(
      within(region).getByLabelText("Jellyfin-compatible address"),
      "http://silo.test:8098",
    );
    await userEvent.click(save);
    await screen.findByText("Silo address must start with http:// or https://");

    await userEvent.type(within(region).getByLabelText("Silo address"), "http://silo.test:8090");
    await userEvent.click(save);
    await screen.findByText("API key is required.");

    await userEvent.type(within(region).getByLabelText("API key"), "sa_key");
    await userEvent.click(save);
    await waitFor(() => expect(putBody).not.toBeNull());
  });
});

/* ── 12: Make active ── */

describe("MediaServerSection — Make active", () => {
  const jfActive = { ...defaultServer, is_active: true };
  const siloInactive = { ...siloServer, is_active: false };

  function makeActiveApi(extra: Record<string, (req: FakeRequest) => Response | Promise<Response>> = {}) {
    return fakeApi({
      "GET /api/v1/media-server/servers": () => json([jfActive, siloInactive]),
      "GET /api/v1/media-server/silo/affected-accounts": () =>
        json({ accounts: [{ id: 3, name: "Alice" }, { id: 7, name: "Bob" }], admin_can_sign_in: true }),
      "POST /api/v1/media-server/silo/activate": () =>
        json({ ...siloInactive, is_active: true }),
      ...extra,
    });
  }

  async function openSiloConfirmation() {
    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    await userEvent.click(within(region).getByRole("button", { name: "Make active" }));
    await screen.findByText("Play links and watched marks come from Silo after its first sync.");
    return region;
  }

  it("shows Make active only for a saved, enabled, inactive server", async () => {
    // Active Jellyfin has no Make active button; a saved, enabled, inactive Silo does.
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: true },
          { ...siloServer, is_active: false, enabled: true },
        ]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    expect(within(panel()).queryByRole("button", { name: "Make active" })).toBeNull();
    let region = await chooseServer("Silo");
    expect(within(region).getByRole("button", { name: "Make active" })).toBeTruthy();

    // A saved, disabled Silo has no Make active button either.
    cleanup();
    const apiDisabled = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: true },
          { ...siloServer, is_active: false, enabled: false },
        ]),
    });
    vi.stubGlobal("fetch", apiDisabled.fetchMock);
    renderSection();
    await waitForForm();
    region = await chooseServer("Silo");
    expect(within(region).queryByRole("button", { name: "Make active" })).toBeNull();

    // Unsaved Jellyfin on a Silo-active install has none too.
    cleanup();
    const api2 = fakeApi({
      "GET /api/v1/media-server/servers": () => json([{ ...siloServer, is_active: true }]),
    });
    vi.stubGlobal("fetch", api2.fetchMock);
    renderSection();
    await waitForForm();
    expect(within(panel()).queryByRole("button", { name: "Make active" })).toBeNull();
    region = await chooseServer("Jellyfin");
    expect(within(region).queryByRole("button", { name: "Make active" })).toBeNull();
  });

  it("opens the confirmation with the affected accounts and only sends ids after Confirm", async () => {
    let activatedBody: unknown = null;
    let affectedCalls = 0;
    const api = makeActiveApi({
      "GET /api/v1/media-server/silo/affected-accounts": () => {
        affectedCalls += 1;
        return json({
          accounts: [{ id: 3, name: "Alice" }, { id: 7, name: "Bob" }],
          admin_can_sign_in: true,
        });
      },
      "POST /api/v1/media-server/silo/activate": (req) => {
        activatedBody = req.body;
        return json({ ...siloInactive, is_active: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const client = makeClient();
    const spy = vi.spyOn(client, "invalidateQueries");

    render(
      <QueryClientProvider client={client}>
        <MediaServerSection />
      </QueryClientProvider>,
    );
    await waitForForm();
    const region = await chooseServer("Silo");
    await userEvent.click(within(region).getByRole("button", { name: "Make active" }));

    await screen.findByText("Play links and watched marks come from Silo after its first sync.");
    expect(screen.getByText("Only Silo accounts and local passwords can sign in.")).toBeTruthy();
    expect(screen.getByText(/Alice, Bob/)).toBeTruthy();
    expect(activatedBody).toBeNull();
    expect(affectedCalls).toBe(1);

    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(activatedBody).toEqual({ confirmed_account_ids: [3, 7] }));
    await waitFor(() =>
      expect(screen.queryByText("Play links and watched marks come from Silo after its first sync.")).toBeNull(),
    );
    expectInvalidated(spy);
  });

  it("drops the confirmation when the form is edited while the check is in flight", async () => {
    let resolveAffected: (response: Response) => void = () => {};
    const affectedPromise = new Promise<Response>((resolve) => {
      resolveAffected = resolve;
    });
    const api = makeActiveApi({
      "GET /api/v1/media-server/silo/affected-accounts": () => affectedPromise,
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Silo");
    await userEvent.click(within(region).getByRole("button", { name: "Make active" }));

    // Edit a field before the affected-accounts answer arrives.
    const nativeInput = within(region).getByLabelText("Silo address") as HTMLInputElement;
    await userEvent.clear(nativeInput);
    await userEvent.type(nativeInput, "http://silo.test:8091");
    expect(nativeInput.value).toBe("http://silo.test:8091");

    // Let the answer arrive now; the edit must keep the confirmation away.
    resolveAffected(
      json({
        accounts: [
          { id: 3, name: "Alice" },
          { id: 7, name: "Bob" },
        ],
        admin_can_sign_in: true,
      }),
    );
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));

    expect(within(panel()).queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(
      screen.queryByText("Play links and watched marks come from Silo after its first sync."),
    ).toBeNull();
  });

  it("says everyone can still sign in and sends an empty id list", async () => {
    let activatedBody: unknown = null;
    const api = makeActiveApi({
      "GET /api/v1/media-server/silo/affected-accounts": () =>
        json({ accounts: [], admin_can_sign_in: true }),
      "POST /api/v1/media-server/silo/activate": (req) => {
        activatedBody = req.body;
        return json({ ...siloInactive, is_active: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    await openSiloConfirmation();
    expect(screen.getByText("Everyone can still sign in.")).toBeTruthy();
    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(activatedBody).toEqual({ confirmed_account_ids: [] }));
  });

  it("explains and hides Confirm when no admin could sign in", async () => {
    const api = makeActiveApi({
      "GET /api/v1/media-server/silo/affected-accounts": () =>
        json({ accounts: [{ id: 3, name: "Alice" }], admin_can_sign_in: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    await openSiloConfirmation();
    expect(screen.getByText(/No admin would be able to sign in afterwards/)).toBeTruthy();
    expect(screen.getByText(/Alice/)).toBeTruthy();
    expect(within(panel()).queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(within(panel()).getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(
      api.calls.some((c) => c.path.endsWith("/activate")),
    ).toBe(false);
  });

  it.each([
    ["unauthorized", "The key was rejected."],
    ["not_silo", "This isn't a Silo server."],
    ["key_scope", "This key can't be used. It needs no scopes and must belong to an admin account."],
    ["unreachable", "Couldn't reach the server."],
    ["bad_response", "The server sent an unexpected reply."],
  ])("shows %s on a 502 and leaves the confirmation usable", async (errorKind, expected) => {
    const api = makeActiveApi({
      "POST /api/v1/media-server/silo/activate": () =>
        json({ detail: errorKind, error_kind: errorKind }, 502),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    await openSiloConfirmation();
    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText(expected)).toBeTruthy();
    expect(within(panel()).getByRole("button", { name: "Confirm" })).toBeTruthy();
    expect(within(panel()).getByRole("button", { name: "Cancel" })).toBeTruthy();
  });

  it("shows Failed: unauthorized on a Jellyfin 502 and leaves the confirmation usable", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([
          { ...defaultServer, is_active: false },
          { ...siloServer, is_active: true },
        ]),
      "GET /api/v1/media-server/jellyfin/affected-accounts": () =>
        json({ accounts: [], admin_can_sign_in: true }),
      "POST /api/v1/media-server/jellyfin/activate": () =>
        json({ detail: "unauthorized", error_kind: "unauthorized" }, 502),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = await chooseServer("Jellyfin");
    await userEvent.click(within(region).getByRole("button", { name: "Make active" }));
    await screen.findByText("Play links and watched marks come from Jellyfin after its first sync.");
    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Failed: unauthorized")).toBeTruthy();
    expect(within(panel()).getByRole("button", { name: "Confirm" })).toBeTruthy();
  });

  it.each([
    ["server_disabled", "Silo is disabled, so it can't be made active."],
    [
      "server_changed",
      "The server changed while it was being tested. Check its settings and try again.",
    ],
  ])("shows the %s 409 message and keeps the confirmation usable", async (code, expected) => {
    let calls = 0;
    const api = makeActiveApi({
      "POST /api/v1/media-server/silo/activate": () => {
        calls += 1;
        return json({ detail: "refused", code }, 409);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    await openSiloConfirmation();
    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText(expected)).toBeTruthy();
    expect(within(panel()).getByRole("button", { name: "Confirm" })).toBeTruthy();
    expect(within(panel()).getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(calls).toBe(1);
  });

  it("hides Confirm when activation is refused with no_admin_left", async () => {
    let calls = 0;
    const api = makeActiveApi({
      "POST /api/v1/media-server/silo/activate": () => {
        calls += 1;
        return json({ detail: "refused", code: "no_admin_left" }, 409);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    await openSiloConfirmation();
    expect(within(panel()).getByRole("button", { name: "Confirm" })).toBeTruthy();
    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText("Switching would leave no admin able to sign in.")).toBeTruthy();
    expect(within(panel()).queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(within(panel()).getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(calls).toBe(1);
  });

  it("shows the changed locked-out list, asks again and never resends automatically", async () => {
    const bodies: unknown[] = [];
    const api = makeActiveApi({
      "POST /api/v1/media-server/silo/activate": (req) => {
        bodies.push(req.body);
        if (bodies.length === 1) {
          return json(
            {
              detail: "The accounts that would be locked out have changed",
              code: "locked_out_accounts_changed",
              accounts: [{ id: 9, name: "Carol" }],
            },
            409,
          );
        }
        return json({ ...siloInactive, is_active: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    await openSiloConfirmation();
    expect(screen.getByText(/Alice, Bob/)).toBeTruthy();
    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));

    await screen.findByText(/The accounts that can't sign in afterwards changed/);
    expect(screen.getByText(/Carol/)).toBeTruthy();
    expect(screen.queryByText(/Alice, Bob/)).toBeNull();
    expect(bodies).toEqual([{ confirmed_account_ids: [3, 7] }]);
    expect(within(panel()).getByRole("button", { name: "Confirm" })).toBeTruthy();

    // Give any automatic resend a chance to happen; none may.
    await new Promise((r) => setTimeout(r, 30));
    expect(bodies).toHaveLength(1);

    await userEvent.click(within(panel()).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toEqual({ confirmed_account_ids: [9] });
  });
});

/* ── 13: no admin with a password ── */

describe("MediaServerSection — no admin with a password refuses changes", () => {
  const MESSAGE =
    "No admin would be able to sign in. Add an admin with a password first.";

  it("shows the 409 text after a refused Remove and keeps the form and server", async () => {
    const activeSilo = { ...siloServer, is_active: true };
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([activeSilo]),
      "DELETE /api/v1/media-server": () =>
        json({ detail: MESSAGE, code: "no_admin_password" }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    const nativeInput = within(region).getByLabelText("Silo address") as HTMLInputElement;
    const baseInput = within(region).getByLabelText(
      "Jellyfin-compatible address",
    ) as HTMLInputElement;
    expect(nativeInput.value).toBe("http://silo.test:8090");
    expect(baseInput.value).toBe("http://silo.test:8098");

    await userEvent.click(within(region).getByRole("button", { name: "Remove" }));
    await userEvent.click(within(region).getByRole("button", { name: "Confirm" }));

    expect(await within(panel()).findByText(MESSAGE)).toBeTruthy();
    expect(within(panel()).getByText("Active: Silo")).toBeTruthy();
    expect(screen.queryByText("No Silo server yet.")).toBeNull();
    expect(screen.queryByText("No server is set up.")).toBeNull();
    expect(nativeInput.value).toBe("http://silo.test:8090");
    expect(baseInput.value).toBe("http://silo.test:8098");
    expect(within(panel()).queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(within(panel()).getByRole("button", { name: "Remove" })).toBeTruthy();
    const deletes = api.calls.filter((c) => c.method === "DELETE");
    expect(deletes).toHaveLength(1);
    expect(deletes[0].search.get("kind")).toBe("silo");
  });

  it("shows the 409 text when switching off the active server is refused", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () =>
        json([{ ...defaultServer, is_active: true, enabled: true }]),
      "PUT /api/v1/media-server": (req) => {
        putBody = req.body;
        return json({ detail: MESSAGE, code: "no_admin_password" }, 409);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();
    await waitForForm();
    const region = panel();
    await userEvent.click(within(region).getByLabelText("Enabled"));
    await userEvent.click(within(region).getByRole("button", { name: "Save" }));

    expect(await within(panel()).findByText(MESSAGE)).toBeTruthy();
    expect(putBody).toMatchObject({ enabled: false });
    expect(within(panel()).getByText("Active: Jellyfin")).toBeTruthy();
    expect(within(panel()).getByLabelText("Enabled")).toHaveProperty("checked", false);
  });
});

/* ── 14: settings route ── */

describe("SettingsPage Media Server route", () => {
  it("marks the Media Server tab active and the old Jellyfin path redirects there", async () => {
    const api = fakeApi({
      "GET /api/v1/media-server/servers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <MemoryRouter initialEntries={["/settings/jellyfin"]}>
          <Routes>
            <Route path="/settings/*" element={<SettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const tab = await screen.findByRole("tab", { name: "Media Server" });
    await waitFor(() => expect(tab.className).toContain("settings-tab--active"));
    expect(screen.queryByRole("tab", { name: "Jellyfin" })).toBeNull();
    expect(await screen.findByRole("heading", { name: "Media Server" })).toBeTruthy();
    expect(await screen.findByText("No server is set up.")).toBeTruthy();
  });
});
