import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { within } from "@testing-library/react";

import DownloadClientSection, { type DownloadClient } from "./settings/DownloadClientSection";
import { fakeApi as baseFakeApi, json, noContent, type FakeRequest, type Handler } from "./test/fakeApi";

/**
 * fakeApi with GET /api/v1/seeding-rules routed, so the Seeding panel nested in
 * DownloadClientSection resolves instead of showing its load error.
 */
function fakeApiWithSeeding(routes: Record<string, Handler>) {
  return baseFakeApi({
    "GET /api/v1/seeding-rules": () => json({ ratio_limit: null, time_limit_minutes: null, action: "pause" }),
    ...routes,
  });
}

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

const defaultDC: DownloadClient = {
  id: 1, kind: "qbittorrent", base_url: "http://x",
  username: "a", has_password: false, category: "a", enabled: true,
};

/* ── Helper: wait for form (Save button) to appear — indicates query resolved ── */

async function waitForForm() {
  const panel = await screen.findByRole("region", { name: "Download client" });
  await within(panel).findByRole("button", { name: "Save" });
}

/* ── 1: 404 "No download client yet." + form (no 200 needed) ── */

describe("DownloadClientSection — 404 (no client)", () => {
  it("renders form fields when client is 404", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    const panel = await screen.findByRole("region", { name: "Download client" });
    await screen.findByText("No download client yet.");

    const { getByLabelText, queryByLabelText, getByRole } = within(panel);
    const typeSelect = getByRole("combobox", { name: "Type" }) as HTMLSelectElement;
    expect(typeSelect.value).toBe("embedded");
    const baseUrl = getByLabelText("Base URL") as HTMLInputElement;
    expect(baseUrl.value).toBe("http://engine:8081");
    expect(baseUrl.readOnly).toBe(true);
    expect(queryByLabelText("Username")).toBeNull();
    getByLabelText("Engine token");
    getByLabelText("Category");
    getByLabelText("Enabled");
  });
});

/* ── 2: first save (404 → create) ── */

describe("DownloadClientSection — save (create)", () => {
  it("sends correct PUT body when creating", async () => {
    let putBody: unknown = null;
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const { getByLabelText, getByText } = within(screen.getByRole("region", { name: "Download client" }));

    await userEvent.type(getByLabelText("Engine token"), "secret123");
    await userEvent.click(getByText("Save"));

    await new Promise((r) => setTimeout(r, 50));
    expect(putBody).toEqual({
      kind: "embedded",
      base_url: "http://engine:8081",
      username: "",
      password: "secret123",
      category: "all-togetharr",
      enabled: true,
    });
  });
});

/* ── 3: configured client 200 — password ── */

describe("DownloadClientSection — save (edit)", () => {
  it("handles password field correctly with configured client", async () => {
    let putBody: unknown = null;
    const dc = { ...defaultDC, has_password: true };
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(dc),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    // Wait for form to appear (query resolves → Save button shows)
    await waitForForm();

    const panel = screen.getByRole("region", { name: "Download client" });
    const passwordInput = panel.querySelector("#dc-password") as HTMLInputElement;
    expect(passwordInput.placeholder).toBe("Saved — leave blank to keep");

    await userEvent.click(within(panel).getByRole("button", { name: "Save" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(putBody).not.toHaveProperty("password");
  });
});

/* ── 4: Test button (200) ── */

describe("DownloadClientSection — Test button", () => {
  it('shows "Connected — qBittorrent v5.0.1" on success', async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "POST /api/v1/download-client/test": () => json({ ok: true, version: "v5.0.1" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.click(within(dcPanel).getByRole("button", { name: "Test" }));
    await screen.findByText("Connected — qBittorrent v5.0.1");
  });

  it('shows "Connected — v2.1.0" for embedded on success', async () => {
    const embeddedDC = { ...defaultDC, kind: "embedded", username: "", has_password: true };
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(embeddedDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "POST /api/v1/download-client/test": () => json({ ok: true, version: "v2.1.0" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.click(within(dcPanel).getByRole("button", { name: "Test" }));
    await screen.findByText("Connected — v2.1.0");
  });
});

/* ── 4b: Test failure text (Task 92b) ── */

async function renderAndTest(testResponse: unknown, client: DownloadClient = defaultDC) {
  const api = fakeApiWithSeeding({
    "GET /api/v1/download-client": () => json(client),
    "GET /api/v1/remote-path-mappings": () => json([]),
    "POST /api/v1/download-client/test": () => json(testResponse),
  });
  vi.stubGlobal("fetch", api.fetchMock);

  render(
    <QueryClientProvider client={makeClient()}>
      <DownloadClientSection />
    </QueryClientProvider>,
  );

  await waitForForm();
  const dcPanel = screen.getByRole("region", { name: "Download client" });
  await userEvent.click(within(dcPanel).getByRole("button", { name: "Test" }));
}

describe("DownloadClientSection — Test failure text", () => {
  it.each([
    ["unauthorized", "Failed: qBittorrent rejected the login."],
    ["unreachable", "Failed: Couldn't reach the download client."],
    ["rejected", "Failed: The download client rejected the request."],
    ["bad_response", "Failed: The download client returned an unexpected response."],
    ["something_else", "Failed: The test failed."],
  ])("maps error_kind %s to a readable sentence", async (kind, expected) => {
    await renderAndTest({ ok: false, error_kind: kind, detail: null });
    await screen.findByText(expected);
    expect(screen.queryByText(`Failed: ${kind}`)).toBeNull();
  });

  it("maps a null error_kind to the generic sentence", async () => {
    await renderAndTest({ ok: false, error_kind: null, detail: null });
    await screen.findByText("Failed: The test failed.");
  });

  it("appends the detail sentence after the kind sentence", async () => {
    const detail =
      "This URL is not a qBittorrent WebUI (http://nas:8080/api/v2/auth/login answered HTTP 405). Check the host and port.";
    await renderAndTest({ ok: false, error_kind: "bad_response", detail });
    await screen.findByText(
      `Failed: The download client returned an unexpected response. — ${detail}`,
    );
  });

  it("adds no trailing dash when detail is null", async () => {
    await renderAndTest({ ok: false, error_kind: "unauthorized", detail: null });
    const line = await screen.findByText("Failed: qBittorrent rejected the login.");
    expect(line.textContent).toBe("Failed: qBittorrent rejected the login.");
  });

  it("adds no trailing dash when detail is an empty string", async () => {
    await renderAndTest({ ok: false, error_kind: "unreachable", detail: "" });
    const line = await screen.findByText("Failed: Couldn't reach the download client.");
    expect(line.textContent).toBe("Failed: Couldn't reach the download client.");
  });

  it("names the built-in engine when the client is embedded", async () => {
    const embeddedDC = { ...defaultDC, kind: "embedded" as const, username: "", has_password: true };
    await renderAndTest({ ok: false, error_kind: "unauthorized", detail: null }, embeddedDC);
    const line = await screen.findByText("Failed: The built-in engine rejected the login.");
    expect(line.textContent).not.toContain("qBittorrent");
  });

  it("keeps the network-error message readable", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await userEvent.click(within(dcPanel).getByRole("button", { name: "Test" }));
    await screen.findByText(
      "Failed: Can't reach the server. Check that the backend is running.",
    );
  });
});

/* ── 4c: Test result cleared on config change (Task 92b regression) ── */

describe("DownloadClientSection — Test result cleared", () => {
  it("clears a failed test result after Save succeeds", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "POST /api/v1/download-client/test": () => json({ ok: false, error_kind: "unreachable", detail: null }),
      "PUT /api/v1/download-client": () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.click(within(dcPanel).getByRole("button", { name: "Test" }));
    await screen.findByText("Failed: Couldn't reach the download client.");

    await userEvent.click(within(dcPanel).getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(screen.queryByText("Failed: Couldn't reach the download client.")).toBeNull();
    });
  });

  it("clears a failed test result after Remove succeeds", async () => {
    let clientExists = true;
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => (clientExists ? json(defaultDC) : json({ detail: "Not found" }, 404)),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "POST /api/v1/download-client/test": () => json({ ok: false, error_kind: "unreachable", detail: null }),
      "DELETE /api/v1/download-client": () => { clientExists = false; return noContent(); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.click(within(dcPanel).getByRole("button", { name: "Test" }));
    await screen.findByText("Failed: Couldn't reach the download client.");

    await userEvent.click(within(dcPanel).getByText("Remove"));
    await screen.findByText("Confirm");
    await userEvent.click(screen.getByText("Confirm"));

    await waitFor(() => {
      expect(screen.queryByText("Failed: Couldn't reach the download client.")).toBeNull();
    });
    await screen.findByText("No download client yet.");
  });
});

/* ── 5: Remove (200) ── */

describe("DownloadClientSection — Remove (client)", () => {
  it("no DELETE after clicking Remove; DELETE after Confirm", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "DELETE /api/v1/download-client": noContent,
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    const { getByText: dcGetByText } = within(dcPanel);

    await userEvent.click(dcGetByText("Remove"));
    await screen.findByText("Confirm");

    // Only the DELETE calls matter here; the panel also fetches seeding rules etc.
    expect(calls.filter((c) => c.method === "DELETE").length).toBe(0);

    await userEvent.click(screen.getByText("Confirm"));
    await new Promise((r) => setTimeout(r, 50));
    const delCalls = calls.filter((c) => c.method === "DELETE");
    expect(delCalls.length).toBe(1);
  });
});

/* ── 6: Mapping add (already uses 404, works) ── */

describe("DownloadClientSection — Mapping add", () => {
  it("sends correct POST body", async () => {
    let postBody: unknown = null;
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "POST /api/v1/remote-path-mappings": (req: FakeRequest) => { postBody = req.body; return json({ id: 99, remote_path: "/downloads", local_path: "/data/downloads" }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.selectOptions(within(dcPanel).getByRole("combobox", { name: "Type" }), "qbittorrent");
    await screen.findByText("No path mappings yet.");
    const rpmPanel = screen.getByRole("region", { name: "Remote path mappings" });
    await userEvent.type(within(rpmPanel).getByLabelText("Remote path"), "/downloads");
    await userEvent.type(within(rpmPanel).getByLabelText("Local path"), "/data/downloads");
    await userEvent.click(within(rpmPanel).getByText("Add mapping"));

    await new Promise((r) => setTimeout(r, 50));
    expect(postBody).toEqual({ remote_path: "/downloads", local_path: "/data/downloads" });
  });
});

/* ── 7: Mapping 409 (already uses 404, works) ── */

describe("DownloadClientSection — Mapping 409", () => {
  it("shows the detail message inline", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "POST /api/v1/remote-path-mappings": () => json({ detail: "Mapping already exists" }, 409),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.selectOptions(within(dcPanel).getByRole("combobox", { name: "Type" }), "qbittorrent");
    await screen.findByText("No path mappings yet.");
    const rpmPanel = screen.getByRole("region", { name: "Remote path mappings" });
    await userEvent.type(within(rpmPanel).getByLabelText("Remote path"), "/downloads");
    await userEvent.type(within(rpmPanel).getByLabelText("Local path"), "/data/downloads");
    await userEvent.click(within(rpmPanel).getByText("Add mapping"));

    await new Promise((r) => setTimeout(r, 50));
    await screen.findByText("Mapping already exists");
  });
});

/* ── 8: Mapping remove (200) ── */

describe("DownloadClientSection — Mapping remove", () => {
  it("DELETE only after Confirm", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([
        { id: 1, remote_path: "/downloads", local_path: "/data/downloads" },
      ]),
      "DELETE /api/v1/remote-path-mappings/1": noContent,
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const rpmPanel = screen.getByRole("region", { name: "Remote path mappings" });
    await screen.findByText("/downloads");

    await userEvent.click(within(rpmPanel).getByRole("button", { name: "Remove" }));
    await screen.findByText("Confirm");
  });
});

/* ── 8b: Remote path mappings visibility ── */

describe("DownloadClientSection — Remote path mappings visibility", () => {
  const embeddedDC: DownloadClient = { ...defaultDC, kind: "embedded", base_url: "http://engine:8081", username: "", has_password: true };

  function renderWith(routes: Record<string, Handler>) {
    const api = fakeApiWithSeeding(routes);
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );
    return api;
  }

  const mappingsRegion = () => screen.queryByRole("region", { name: "Remote path mappings" });
  const mappingGets = (calls: FakeRequest[]) =>
    calls.filter((c) => c.method === "GET" && c.path === "/api/v1/remote-path-mappings");

  it("saved embedded client hides the panel and does not fetch mappings", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json(embeddedDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();

    expect(mappingsRegion()).toBeNull();
    expect(screen.queryByText("Add mapping")).toBeNull();
    expect(screen.queryByLabelText("Remote path")).toBeNull();
    expect(screen.queryByLabelText("Local path")).toBeNull();
    expect(screen.queryByText(/Couldn't load path mappings/)).toBeNull();
    expect(mappingGets(api.calls)).toHaveLength(0);
  });

  it("saved qBittorrent client shows the panel", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });

    const panel = await screen.findByRole("region", { name: "Remote path mappings" });
    await within(panel).findByText("No path mappings yet.");
  });

  it("no client with the default Type hides the panel and does not fetch mappings", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await screen.findByText("No download client yet.");

    expect(mappingsRegion()).toBeNull();
    expect(mappingGets(api.calls)).toHaveLength(0);
  });

  it("selecting qBittorrent before saving a client shows the panel, selecting the engine hides it", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await screen.findByText("No download client yet.");
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(dcPanel).getByRole("combobox", { name: "Type" });

    await userEvent.selectOptions(typeSelect, "qbittorrent");
    const rpmPanel = await screen.findByRole("region", { name: "Remote path mappings" });
    await within(rpmPanel).findByText("No path mappings yet.");
    expect(mappingGets(api.calls).length).toBeGreaterThan(0);

    await userEvent.selectOptions(typeSelect, "embedded");
    expect(mappingsRegion()).toBeNull();
  });

  it("saved embedded client shows the panel after flipping Type to qBittorrent", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(embeddedDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    expect(mappingsRegion()).toBeNull();

    await userEvent.selectOptions(within(dcPanel).getByRole("combobox", { name: "Type" }), "qbittorrent");
    await screen.findByRole("region", { name: "Remote path mappings" });
  });

  it("saved qBittorrent client hides the panel on flipping to the engine and restores its rows on flipping back", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([
        { id: 1, remote_path: "/downloads", local_path: "/data/downloads" },
      ]),
    });
    await waitForForm();
    const panel = await screen.findByRole("region", { name: "Remote path mappings" });
    await within(panel).findByText("/downloads");

    const dcPanel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(dcPanel).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "embedded");
    expect(mappingsRegion()).toBeNull();

    await userEvent.selectOptions(typeSelect, "qbittorrent");
    const restored = await screen.findByRole("region", { name: "Remote path mappings" });
    await within(restored).findByText("/downloads");
  });
});

/* ── 9: Type select defaults to the built-in engine ── */

describe("DownloadClientSection — Type select defaults", () => {
  it("defaults to the built-in engine, lists it first, and hides Username for a new client", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" }) as HTMLSelectElement;
    expect(typeSelect.value).toBe("embedded");
    expect(Array.from(typeSelect.options).map((o) => o.value)).toEqual(["embedded", "qbittorrent"]);
    expect(() => within(panel).getByLabelText("Username")).toThrow();
    within(panel).getByLabelText("Engine token");
  });
});

/* ── 10: Switch to Built-in engine ── */

describe("DownloadClientSection — Built-in engine switch", () => {
  it("hides Username, shows Engine token, and saves with kind: embedded", async () => {
    let putBody: unknown = null;
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });

    await userEvent.selectOptions(typeSelect, "embedded");
    expect((typeSelect as HTMLSelectElement).value).toBe("embedded");

    // Username should be hidden
    expect(() => within(panel).getByLabelText("Username")).toThrow();

    // Engine token should be visible
    within(panel).getByLabelText("Engine token");

    // Fill in fields (Base URL is pre-filled with the engine URL and read-only)
    await userEvent.type(within(panel).getByLabelText("Engine token"), "mytoken123");
    await userEvent.click(within(panel).getByText("Save"));

    await new Promise((r) => setTimeout(r, 50));
    expect(putBody).toEqual({
      kind: "embedded",
      base_url: "http://engine:8081",
      username: "",
      password: "mytoken123",
      category: "all-togetharr",
      enabled: true,
    });
  });
});

/* ── 11: Saved embedded client loads with engine fields ── */

describe("DownloadClientSection — Saved embedded client", () => {
  it("loads with engine fields shown", async () => {
    const embeddedDC = { ...defaultDC, kind: "embedded", base_url: "http://engine:8081", username: "", has_password: true };
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json(embeddedDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });
    expect((typeSelect as HTMLSelectElement).value).toBe("embedded");

    // Username should be hidden
    expect(() => within(panel).getByLabelText("Username")).toThrow();

    // Engine token should be visible with correct placeholder
    const tokenInput = within(panel).getByLabelText("Engine token") as HTMLInputElement;
    expect(tokenInput.placeholder).toBe("Saved — leave blank to keep");
  });
});

/* ── 12: Embedded no token on create ── */

describe("DownloadClientSection — Embedded no token", () => {
  it("shows required error and sends nothing", async () => {
    let putBody: unknown = null;
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });

    await userEvent.selectOptions(typeSelect, "embedded");
    await userEvent.click(within(panel).getByText("Save"));

    await screen.findByText("Engine token is required.");
    expect(putBody).toBeNull();
  });
});

/* ── 13: Switching to Built-in engine clears username ── */

describe("DownloadClientSection — username kept on switch", () => {
  it("hides Username for the Built-in engine and shows it again on switching back", async () => {
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });

    await userEvent.selectOptions(typeSelect, "qbittorrent");
    const usernameInput = within(panel).getByLabelText("Username") as HTMLInputElement;

    await userEvent.type(usernameInput, "admin");
    expect(usernameInput.value).toBe("admin");

    await userEvent.selectOptions(typeSelect, "embedded");
    expect(() => within(panel).getByLabelText("Username")).toThrow();

    await userEvent.selectOptions(typeSelect, "qbittorrent");
    const usernameAgain = within(panel).getByLabelText("Username") as HTMLInputElement;
    expect(usernameAgain.value).toBe("admin");
  });
});

/* ── 14: qBittorrent still requires username ── */

describe("DownloadClientSection — qBittorrent requires username", () => {
  it("shows required error when username is empty", async () => {
    let putBody: unknown = null;
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );

    await screen.findByText("No download client yet.");
    const panel = screen.getByRole("region", { name: "Download client" });

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "Type" }), "qbittorrent");
    await userEvent.type(within(panel).getByLabelText("Base URL"), "http://localhost:8080");
    await userEvent.type(within(panel).getByLabelText("Password"), "secret123");
    await userEvent.click(within(panel).getByText("Save"));

    await screen.findByText("Username is required.");
    expect(putBody).toBeNull();
  });
});

/* ── 15: Container engine token (B2) ── */

describe("DownloadClientSection — container engine token", () => {
  const ENGINE_TOKEN_ROUTE = "GET /api/v1/download-client/engine-token";
  const FOUND = "Found. The app already has it, so there is nothing to copy.";
  const savedEmbedded: DownloadClient = {
    ...defaultDC, kind: "embedded", base_url: "http://engine:8081", username: "", has_password: true,
  };

  function renderWith(routes: Record<string, Handler>) {
    const api = fakeApiWithSeeding(routes);
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );
    return api;
  }

  function panel() {
    return screen.getByRole("region", { name: "Download client" });
  }

  it("stacks the found and container-chosen Engine token blocks as full-width field rows using classes", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await waitForForm();
    const form = panel().querySelector("form") as HTMLFormElement;

    const assertNotice = (text: string, buttonName: string) => {
      const label = within(panel()).getByText("Engine token");
      expect(label.className).toBe("form-label");
      expect(label.getAttribute("style")).toBeNull();
      const field = label.closest(".form-field") as HTMLElement;
      expect(field).toBeTruthy();
      expect(field.parentElement).toBe(form);
      expect(field.querySelector(".form-row")).toBeNull();

      const kids = Array.from(field.children);
      expect(kids).toHaveLength(3);
      expect(kids[0]).toBe(label);
      expect(kids[1].tagName).toBe("P");
      expect(kids[1].className).toBe("help-text");
      expect(kids[1].textContent).toBe(text);
      expect(kids[2].tagName).toBe("BUTTON");
      expect(kids[2].className).toContain("btn--ghost");
      expect(kids[2].textContent).toBe(buttonName);
      for (const child of kids) {
        expect(child.getAttribute("style")).toBeNull();
      }

      // Category's label comes straight after the block, on the next row.
      const categoryLabel = form.querySelector('label[for="dc-category"]') as HTMLLabelElement;
      const formChildren = Array.from(form.children);
      expect(formChildren.indexOf(categoryLabel)).toBe(formChildren.indexOf(field) + 1);
    };

    // The token-offered field shows the container button too.
    const useContainer = await within(panel()).findByRole("button", {
      name: "Use the container's token",
    });
    expect(useContainer.parentElement).toBe(form);
    expect(useContainer.getAttribute("style")).toBeNull();

    await userEvent.click(useContainer);
    await screen.findByText("The container's token will be saved with Save.");
    assertNotice("The container's token will be saved with Save.", "Undo");

    await userEvent.click(within(panel()).getByRole("button", { name: "Undo" }));
    await within(panel()).findByRole("button", { name: "Use the container's token" });
  });

  it("has CSS for the full-width Engine token field block", () => {
    const css = readFileSync(join(dirname(__filename), "index.css"), "utf8");
    const block = (selector: string) => {
      const start = css.indexOf(`${selector} {`);
      expect(start).toBeGreaterThan(-1);
      return css.slice(start, css.indexOf("}", start));
    };
    const field = block(".panel-body form > .form-field");
    expect(field).toMatch(/display:\s*flex/);
    expect(field).toMatch(/flex-direction:\s*column/);
    expect(field).toMatch(/align-items:\s*flex-start/);
    expect(field).toMatch(/width:\s*100%/);
    const label = block(".form-label");
    expect(label).toMatch(/font-weight:\s*600/);
    expect(label).toMatch(/font-size:\s*14px/);
    expect(label).toMatch(/color:\s*var\(--text\)/);
  });

  it("shows the found message for a new built-in engine and saves the container token", async () => {
    let putBody: unknown = null;
    const api = renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await screen.findByText("No download client yet.");
    await screen.findByText(FOUND);
    const p = panel();
    within(p).getByText("Engine token");
    within(p).getByRole("button", { name: "Enter it by hand" });
    expect(within(p).queryByLabelText("Engine token")).toBeNull();

    await userEvent.click(within(p).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toEqual({
      kind: "embedded",
      base_url: "http://engine:8081",
      username: "",
      category: "all-togetharr",
      enabled: true,
      use_container_token: true,
    });
    expect(putBody).not.toHaveProperty("password");
    expect(api.calls.some((c) => c.path === "/api/v1/download-client/engine-token")).toBe(true);
  });

  it("lets the user enter the engine token by hand and go back to the container token", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await screen.findByText(FOUND);
    await userEvent.click(within(panel()).getByRole("button", { name: "Enter it by hand" }));
    const input = within(panel()).getByLabelText("Engine token") as HTMLInputElement;
    expect(input.placeholder).toBe("Enter engine token");
    expect(within(panel()).getByRole("button", { name: "Use the container's token" })).toBeTruthy();

    await userEvent.type(input, "typed-token");
    await userEvent.click(within(panel()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toMatchObject({ password: "typed-token" });
    expect(putBody).not.toHaveProperty("use_container_token");

    // A successful save resets the choice back to the found state.
    await screen.findByText(FOUND);
    expect(within(panel()).queryByLabelText("Engine token")).toBeNull();
  });

  it("returns to the found state from manual entry with Use the container's token", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await screen.findByText(FOUND);
    await userEvent.click(within(panel()).getByRole("button", { name: "Enter it by hand" }));
    within(panel()).getByLabelText("Engine token");
    await userEvent.click(within(panel()).getByRole("button", { name: "Use the container's token" }));
    await screen.findByText(FOUND);
    expect(within(panel()).queryByLabelText("Engine token")).toBeNull();
  });

  it("shows today's field while availability is loading, then the found message", async () => {
    let resolveAvailability: (response: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => { resolveAvailability = resolve; });
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => pending,
    });

    await screen.findByText("No download client yet.");
    within(panel()).getByLabelText("Engine token");
    expect(screen.queryByText(FOUND)).toBeNull();

    await act(async () => { resolveAvailability(json({ available: true })); });
    await screen.findByText(FOUND);
    expect(within(panel()).queryByLabelText("Engine token")).toBeNull();
  });

  it.each([
    ["server error", (() => json({ detail: "boom" }, 500)) as Handler],
    ["network error", (() => { throw new TypeError("Failed to fetch"); }) as Handler],
  ])("keeps today's field when availability fails (%s)", async (_name, handler) => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: handler,
    });

    await screen.findByText("No download client yet.");
    await waitFor(() => {
      expect(api.calls.some((c) => c.path === "/api/v1/download-client/engine-token")).toBe(true);
    });
    await new Promise((r) => setTimeout(r, 20));

    const input = within(panel()).getByLabelText("Engine token") as HTMLInputElement;
    expect(input.placeholder).toBe("Enter engine token");
    expect(screen.queryByText(FOUND)).toBeNull();
    expect(within(panel()).queryByRole("button", { name: "Enter it by hand" })).toBeNull();
  });

  it("shows today's field when availability is false", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: false }),
    });

    await screen.findByText("No download client yet.");
    await new Promise((r) => setTimeout(r, 20));
    const input = within(panel()).getByLabelText("Engine token") as HTMLInputElement;
    expect(input.placeholder).toBe("Enter engine token");
    expect(screen.queryByText(FOUND)).toBeNull();
    expect(screen.queryByRole("button", { name: "Use the container's token" })).toBeNull();
  });

  it("only asks about availability while the form's type is the built-in engine", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await waitForForm();
    await new Promise((r) => setTimeout(r, 20));
    expect(api.calls.some((c) => c.path === "/api/v1/download-client/engine-token")).toBe(false);

    await userEvent.selectOptions(within(panel()).getByRole("combobox", { name: "Type" }), "embedded");
    await waitFor(() => {
      expect(api.calls.filter((c) => c.path === "/api/v1/download-client/engine-token").length).toBe(1);
    });
  });

  it("treats a saved qBittorrent client switched to the built-in engine as a new engine", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await waitForForm();
    await userEvent.selectOptions(within(panel()).getByRole("combobox", { name: "Type" }), "embedded");

    await screen.findByText(FOUND);
    within(panel()).getByRole("button", { name: "Enter it by hand" });
    await userEvent.click(within(panel()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toEqual({
      kind: "embedded",
      base_url: "http://engine:8081",
      username: "",
      category: "a",
      enabled: true,
      use_container_token: true,
    });
    expect(putBody).not.toHaveProperty("password");
  });

  it("shows the saved field and container-token button for a saved built-in engine", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await waitForForm();
    const input = within(panel()).getByLabelText("Engine token") as HTMLInputElement;
    expect(input.placeholder).toBe("Saved — leave blank to keep");
    expect(within(panel()).queryByText(FOUND)).toBeNull();
    // A typed token must not be sent alongside the container's token.
    await userEvent.type(input, "typed-before-container");

    await userEvent.click(within(panel()).getByRole("button", { name: "Use the container's token" }));
    await screen.findByText("The container's token will be saved with Save.");
    expect(within(panel()).queryByLabelText("Engine token")).toBeNull();
    within(panel()).getByRole("button", { name: "Undo" });

    await userEvent.click(within(panel()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toMatchObject({ kind: "embedded", use_container_token: true });
    expect(putBody).not.toHaveProperty("password");

    // A successful save resets the choice: the field and the button are back.
    await within(panel()).findByRole("button", { name: "Use the container's token" });
    expect(within(panel()).queryByText("The container's token will be saved with Save.")).toBeNull();
    expect((within(panel()).getByLabelText("Engine token") as HTMLInputElement).placeholder).toBe("Saved — leave blank to keep");
  });

  it("lets the user undo using the container's token and keeps the saved secret when blank", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await waitForForm();
    await userEvent.click(await within(panel()).findByRole("button", { name: "Use the container's token" }));
    await screen.findByText("The container's token will be saved with Save.");
    await userEvent.click(within(panel()).getByRole("button", { name: "Undo" }));

    const input = within(panel()).getByLabelText("Engine token") as HTMLInputElement;
    expect(input.placeholder).toBe("Saved — leave blank to keep");
    expect(screen.queryByText("The container's token will be saved with Save.")).toBeNull();

    await userEvent.click(within(panel()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).not.toHaveProperty("password");
    expect(putBody).not.toHaveProperty("use_container_token");
  });

  it("does not offer the container token for a saved built-in engine with a different address", async () => {
    const otherEmbedded: DownloadClient = {
      ...savedEmbedded, base_url: "http://other-engine:9000",
    };
    renderWith({
      "GET /api/v1/download-client": () => json(otherEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await waitForForm();
    await new Promise((r) => setTimeout(r, 20));
    const input = within(panel()).getByLabelText("Engine token") as HTMLInputElement;
    expect(input.placeholder).toBe("Saved — leave blank to keep");
    expect(screen.queryByRole("button", { name: "Use the container's token" })).toBeNull();
    expect(screen.queryByText(FOUND)).toBeNull();
  });

  it("requires a secret when the type changes from the saved one", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: false }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await waitForForm();
    await userEvent.selectOptions(within(panel()).getByRole("combobox", { name: "Type" }), "embedded");
    await new Promise((r) => setTimeout(r, 20));
    await userEvent.click(within(panel()).getByRole("button", { name: "Save" }));

    await screen.findByText("Engine token is required.");
    expect(putBody).toBeNull();
  });

  it("requires a password when switching a saved built-in engine to qBittorrent", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await waitForForm();
    const p = panel();
    await userEvent.selectOptions(within(p).getByRole("combobox", { name: "Type" }), "qbittorrent");
    await userEvent.type(within(p).getByLabelText("Base URL"), "http://localhost:8080");
    await userEvent.type(within(p).getByLabelText("Username"), "admin");
    await userEvent.click(within(p).getByRole("button", { name: "Save" }));

    await screen.findByText("Password is required.");
    expect(putBody).toBeNull();
  });

  it("requires a password when creating a qBittorrent client", async () => {
    let putBody: unknown = null;
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "PUT /api/v1/download-client": (req: FakeRequest) => { putBody = req.body; return json({ ok: true }); },
    });

    await screen.findByText("No download client yet.");
    const p = panel();
    await userEvent.selectOptions(within(p).getByRole("combobox", { name: "Type" }), "qbittorrent");
    await userEvent.type(within(p).getByLabelText("Base URL"), "http://localhost:8080");
    await userEvent.type(within(p).getByLabelText("Username"), "admin");
    await userEvent.click(within(p).getByRole("button", { name: "Save" }));

    await screen.findByText("Password is required.");
    expect(putBody).toBeNull();
  });

  it("keeps the container-token choice when the type changes and back", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await waitForForm();
    await userEvent.click(await within(panel()).findByRole("button", { name: "Use the container's token" }));
    await screen.findByText("The container's token will be saved with Save.");

    const typeSelect = within(panel()).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "qbittorrent");
    await userEvent.selectOptions(typeSelect, "embedded");

    screen.getByText("The container's token will be saved with Save.");
    expect(within(panel()).queryByLabelText("Engine token")).toBeNull();
  });

  it("keeps manual entry when the type changes and back", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await screen.findByText(FOUND);
    await userEvent.click(within(panel()).getByRole("button", { name: "Enter it by hand" }));
    within(panel()).getByLabelText("Engine token");

    const typeSelect = within(panel()).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "qbittorrent");
    await userEvent.selectOptions(typeSelect, "embedded");

    within(panel()).getByLabelText("Engine token");
    expect(screen.queryByText(FOUND)).toBeNull();
  });
});

describe("DownloadClientSection — Seeding and engine URL (#57)", () => {
  function renderWith(routes: Record<string, Handler>) {
    const api = fakeApiWithSeeding(routes);
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );
    return api;
  }

  it("qBittorrent client shows Seeding rules", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    expect(screen.queryByRole("region", { name: "Seeding rules" })).not.toBeNull();
    await waitFor(() => {
      expect(api.calls.some((c) => c.path === "/api/v1/seeding-rules")).toBe(true);
    });
  });

  it("No client (404) hides Seeding rules", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    expect(screen.queryByRole("region", { name: "Seeding rules" })).toBeNull();
    expect(api.calls.some((c) => c.path === "/api/v1/seeding-rules")).toBe(false);
  });

  it("Saved embedded client shows Seeding rules", async () => {
    const embeddedDC = { ...defaultDC, kind: "embedded" as const, base_url: "http://engine:8081", username: "", has_password: true };
    renderWith({
      "GET /api/v1/download-client": () => json(embeddedDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await screen.findByRole("region", { name: "Seeding rules" });
  });

  it("Switching the unsaved Type select does not show Seeding rules", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "embedded");
    expect(screen.queryByRole("region", { name: "Seeding rules" })).toBeNull();
  });

  it("Switch to engine pre-fills and locks Base URL", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "embedded");
    const baseUrl = within(panel).getByLabelText("Base URL") as HTMLInputElement;
    expect(baseUrl.value).toBe("http://engine:8081");
    expect(baseUrl.readOnly).toBe(true);
    await userEvent.type(baseUrl, "zzz");
    expect(baseUrl.value).toBe("http://engine:8081");
  });

  it("Switch back to qBittorrent unlocks and clears", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json({ detail: "Not found" }, 404),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "embedded");
    await userEvent.selectOptions(typeSelect, "qbittorrent");
    const baseUrl = within(panel).getByLabelText("Base URL") as HTMLInputElement;
    expect(baseUrl.readOnly).toBe(false);
    expect(baseUrl.value).toBe("");
  });

  it("Switch back restores the saved qBittorrent URL", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const typeSelect = within(panel).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "embedded");
    await userEvent.selectOptions(typeSelect, "qbittorrent");
    const baseUrl = within(panel).getByLabelText("Base URL") as HTMLInputElement;
    expect(baseUrl.value).toBe("http://x");
  });

  it("Loaded embedded client keeps its saved URL, read-only", async () => {
    const embeddedDC = { ...defaultDC, kind: "embedded" as const, base_url: "http://other-engine:9000", username: "", has_password: true };
    renderWith({
      "GET /api/v1/download-client": () => json(embeddedDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const baseUrl = within(panel).getByLabelText("Base URL") as HTMLInputElement;
    expect(baseUrl.value).toBe("http://other-engine:9000");
    expect(baseUrl.readOnly).toBe(true);
  });

  it("qBittorrent Base URL is editable", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    });
    await waitForForm();
    const panel = screen.getByRole("region", { name: "Download client" });
    const baseUrl = within(panel).getByLabelText("Base URL") as HTMLInputElement;
    expect(baseUrl.readOnly).toBe(false);
  });
});

/* ── 16: Compact mode (B7) ── */

describe("DownloadClientSection — compact", () => {
  const savedEmbedded: DownloadClient = {
    ...defaultDC, kind: "embedded", base_url: "http://engine:8081", username: "", has_password: true,
  };

  function renderWith(routes: Record<string, Handler>, compact: boolean) {
    const api = fakeApiWithSeeding(routes);
    vi.stubGlobal("fetch", api.fetchMock);
    render(
      <QueryClientProvider client={makeClient()}>
        <DownloadClientSection compact={compact} />
      </QueryClientProvider>,
    );
    return api;
  }

  it("hides engine and seeding settings and sends no request for them", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "GET /api/v1/download-client/engine-token": () => json({ available: true }),
      "GET /api/v1/download-client/engine-settings": () => json({}),
    }, true);

    await waitForForm();
    await new Promise((r) => setTimeout(r, 20));

    expect(screen.queryByRole("heading", { name: "Engine torrent settings" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Seeding rules" })).toBeNull();
    const paths = api.calls.map((c) => c.path);
    expect(paths).not.toContain("/api/v1/download-client/engine-settings");
    expect(paths).not.toContain("/api/v1/seeding-rules");
    // The token field still works in compact mode.
    expect(within(screen.getByRole("region", { name: "Download client" })).getByLabelText("Engine token")).toBeTruthy();
  });

  it("keeps remote path mappings for qBittorrent in compact mode", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json(defaultDC),
      "GET /api/v1/remote-path-mappings": () => json([]),
    }, true);

    await waitForForm();
    const mappings = await screen.findByRole("region", { name: "Remote path mappings" });
    await within(mappings).findByText("No path mappings yet.");
    expect(api.calls.some((c) => c.path === "/api/v1/seeding-rules")).toBe(false);
    expect(screen.queryByRole("region", { name: "Seeding rules" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Engine torrent settings" })).toBeNull();
  });

  it("still shows engine and seeding settings without compact", async () => {
    const api = renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "GET /api/v1/download-client/engine-token": () => json({ available: true }),
      "GET /api/v1/download-client/engine-settings": () => json({}),
    }, false);

    await waitForForm();
    expect(screen.getByRole("heading", { name: "Engine torrent settings" })).toBeTruthy();
    expect(await screen.findByRole("region", { name: "Seeding rules" })).toBeTruthy();
    await waitFor(() => {
      expect(api.calls.some((c) => c.path === "/api/v1/download-client/engine-settings")).toBe(true);
      expect(api.calls.some((c) => c.path === "/api/v1/seeding-rules")).toBe(true);
    });
  });
});

/* ── What the user typed (#149) ── */

describe("DownloadClientSection — typed values (#149)", () => {
  const first: DownloadClient = {
    id: 1, kind: "qbittorrent", base_url: "http://first", username: "ann", has_password: true, category: "films", enabled: true,
  };
  const second: DownloadClient = { ...first, base_url: "http://second", username: "bob", category: "shows", enabled: false };

  afterEach(() => focusManager.setFocused(undefined));

  type Gate = "get" | "put" | "token" | "test";

  /** A server that saves what it gets. `hold` makes the next answer wait. */
  async function open(saved: DownloadClient | null = first, containerToken = false) {
    const now = { saved, containerToken, reachable: true, putError: null as string | null };
    const gates: Partial<Record<Gate, Promise<void>>> = {};
    const pass = async (which: Gate) => {
      const gate = gates[which];
      delete gates[which];
      if (gate) await gate;
    };
    const puts: Record<string, unknown>[] = [];
    /** Every save that arrives, also one that is refused or still waits for its answer. */
    const received: Record<string, unknown>[] = [];
    const api = fakeApiWithSeeding({
      "GET /api/v1/download-client": async () => {
        // What the server knew when it was asked, also if the answer is slow.
        const answer = now.saved;
        await pass("get");
        if (!now.reachable) throw new TypeError("Failed to fetch");
        return answer ? json(answer) : json({ detail: "Not found" }, 404);
      },
      "GET /api/v1/remote-path-mappings": () => json([]),
      "GET /api/v1/download-client/engine-token": async () => {
        await pass("token");
        return json({ available: now.containerToken });
      },
      "GET /api/v1/engine-settings": () => json({ detail: "Not here" }, 503),
      "POST /api/v1/download-client/test": async () => {
        await pass("test");
        return json({ ok: true, version: "v1" });
      },
      "DELETE /api/v1/download-client": () => {
        now.saved = null;
        return noContent();
      },
      "PUT /api/v1/download-client": async (req: FakeRequest) => {
        received.push(req.body as Record<string, unknown>);
        await pass("put");
        if (now.putError) return json({ detail: now.putError }, 422);
        const { password, use_container_token, ...values } = req.body as Record<string, unknown>;
        puts.push(req.body as Record<string, unknown>);
        // The real server drops the last slash too.
        now.saved = { ...first, ...values, base_url: String(values.base_url).replace(/\/+$/, "") } as DownloadClient;
        return json(now.saved);
      },
    });
    const queries = makeClient();
    render(
      <QueryClientProvider client={queries}>
        <DownloadClientSection />
      </QueryClientProvider>,
    );
    await waitForForm();
    await settle();
    const hold = (which: Gate) => {
      let release = () => {};
      gates[which] = new Promise((resolve) => (release = resolve));
      return async () => {
        release();
        await settle();
      };
    };
    return { now, puts, received, queries, hold, calls: api.calls };
  }

  const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 30)));
  const panel = () => within(screen.getByRole("region", { name: "Download client" }));
  const field = (name: string) => panel().getByLabelText<HTMLInputElement>(name);
  const save = async () => {
    await userEvent.click(panel().getByRole("button", { name: "Save" }));
    await settle();
  };
  async function retype(name: string, text: string) {
    await userEvent.clear(field(name));
    await userEvent.type(field(name), text);
  }
  async function returnToTab() {
    act(() => focusManager.setFocused(false));
    act(() => focusManager.setFocused(true));
    await settle();
  }
  const shown = () => ({
    kind: field("Type").value,
    base_url: field("Base URL").value,
    username: field("Username").value,
    password: field("Password").value,
    category: field("Category").value,
    enabled: field("Enabled").checked,
  });
  const values = ({ kind, base_url, username, category, enabled }: DownloadClient) => ({
    kind, base_url, username, password: "", category, enabled,
  });

  it("shows the newest saved values while nobody has changed the form", async () => {
    const { now } = await open();
    expect(shown()).toEqual(values(first));
    await userEvent.click(field("Base URL"));
    now.saved = second;
    await returnToTab();
    expect(shown()).toEqual(values(second));
  });

  it.each([
    ["Base URL", "base_url", "http://typed"],
    ["Username", "username", "typed"],
    ["Password", "password", "typed"],
    ["Category", "category", "typed"],
  ])("keeps a typed %s, and the rest as it was, when other values load", async (name, key, text) => {
    const { now, queries } = await open();
    await retype(name, text);
    now.saved = second;
    await returnToTab();
    expect(shown()).toEqual({ ...values(first), [key]: text });

    now.saved = { ...second, category: "third" };
    await act(() => queries.invalidateQueries());
    expect(shown()).toEqual({ ...values(first), [key]: text });
  });

  it("keeps a changed checkbox and a changed type", async () => {
    const { now } = await open();
    await userEvent.click(field("Enabled"));
    now.saved = { ...second, enabled: true };
    await returnToTab();
    expect(shown()).toEqual({ ...values(first), enabled: false });

    await userEvent.selectOptions(field("Type"), "embedded");
    now.saved = first;
    await returnToTab();
    expect(field("Type").value).toBe("embedded");
  });

  it("saves what is on the screen, then shows what was saved and follows the server again", async () => {
    const { now, puts } = await open();
    await retype("Base URL", "http://typed/");
    await userEvent.type(field("Password"), "secret");
    now.saved = second;
    await returnToTab();
    await save();
    expect(puts).toEqual([{ kind: "qbittorrent", base_url: "http://typed/", username: "ann", category: "films", enabled: true, password: "secret" }]);
    expect(shown()).toEqual({ ...values(first), base_url: "http://typed" });

    now.saved = second;
    await returnToTab();
    expect(shown()).toEqual(values(second));
  });

  it("shows what was saved, also when the values cannot be loaded again", async () => {
    const { now } = await open();
    await retype("Category", "typed");
    now.reachable = false;
    await save();
    expect(shown()).toEqual({ ...values(first), category: "typed" });
  });

  it("does not go back to an older answer that comes after the save", async () => {
    const { hold } = await open();
    await retype("Category", "typed");
    const releaseOld = hold("get");
    await returnToTab();
    await save();
    await releaseOld();
    expect(shown()).toEqual({ ...values(first), category: "typed" });
  });

  it("keeps everything after a save that fails", async () => {
    const { now, puts } = await open();
    await retype("Category", "typed");
    await userEvent.type(field("Password"), "secret");
    now.putError = "Not accepted.";
    await save();
    panel().getByText("Not accepted.");
    now.saved = second;
    await returnToTab();
    expect(shown()).toEqual({ ...values(first), category: "typed", password: "secret" });

    now.putError = null;
    await save();
    expect(puts).toHaveLength(1);
    expect(shown()).toEqual({ ...values(first), category: "typed" });
  });

  it("keeps what is typed while the save is running, but not the saved password", async () => {
    const { hold, puts } = await open();
    await retype("Category", "typed");
    await userEvent.type(field("Password"), "secret");
    const release = hold("put");
    await userEvent.click(panel().getByRole("button", { name: "Save" }));
    await userEvent.type(field("Category"), " more");
    await release();
    expect(puts[0]).toMatchObject({ category: "typed", password: "secret" });
    expect(shown()).toEqual({ ...values(first), category: "typed more" });
    await returnToTab();
    expect(field("Category").value).toBe("typed more");
  });

  it.each([
    // The server drops the last slash when it saves.
    ["a changed form", "http://first", "http://other/", "http://other"],
    ["an untouched form", "http://stored/", null, "http://stored"],
  ])("shows the other fields as the server saved them after typing during the save of %s", async (_label, stored, typed, saved) => {
    const { now, hold } = await open();
    now.saved = { ...first, base_url: stored };
    await returnToTab();
    expect(field("Base URL").value).toBe(stored);
    if (typed) await retype("Base URL", typed);
    const release = hold("put");
    await userEvent.click(panel().getByRole("button", { name: "Save" }));
    await userEvent.type(field("Category"), " more");
    await release();
    expect(shown()).toEqual({ ...values(first), base_url: saved, category: "films more" });
  });

  it("counts as untouched again when what was typed during the save is taken back", async () => {
    const { now, hold } = await open();
    const release = hold("put");
    await userEvent.click(panel().getByRole("button", { name: "Save" }));
    await userEvent.type(field("Category"), "x{Backspace}");
    await release();
    now.saved = second;
    await returnToTab();
    expect(shown()).toEqual(values(second));
  });

  it("keeps a new password that is typed while the save is running", async () => {
    const { hold } = await open();
    await userEvent.type(field("Password"), "secret");
    const release = hold("put");
    await userEvent.click(panel().getByRole("button", { name: "Save" }));
    await userEvent.type(field("Password"), "2");
    await release();
    expect(field("Password").value).toBe("secret2");
  });

  it("starts empty again when the client was removed elsewhere, but keeps what is typed", async () => {
    const { now } = await open();
    now.saved = null;
    await returnToTab();
    panel().getByText("No download client yet.");
    expect(field("Type").value).toBe("embedded");

    now.saved = first;
    await returnToTab();
    await retype("Category", "typed");
    now.saved = null;
    await returnToTab();
    expect(shown()).toEqual({ ...values(first), category: "typed" });
  });

  it("asks for the password again when the saved type changed meanwhile", async () => {
    const { now, puts } = await open();
    await retype("Category", "typed");
    now.saved = { ...second, kind: "embedded", username: "" };
    await returnToTab();
    await save();
    panel().getByText("Password is required.");
    expect(puts).toEqual([]);
  });

  it("does not keep a typed password in the browser's storage or among the loaded values", async () => {
    const { queries } = await open();
    const kept = () => {
      const loaded = queries.getQueryCache().getAll().map((query) => query.state.data);
      return JSON.stringify([loaded, { ...localStorage }, { ...sessionStorage }]);
    };
    await userEvent.type(field("Password"), "secret");
    expect(kept()).not.toContain("secret");
    await save();
    expect(kept()).not.toContain("secret");
  });

  const engine: DownloadClient = { ...first, kind: "embedded", base_url: "http://engine:8081", username: "" };
  const change = (type: "embedded" | "qbittorrent") => userEvent.selectOptions(field("Type"), type);
  const press = (name: string) => userEvent.click(panel().getByRole("button", { name }));
  const CHOSEN = "The container's token will be saved with Save.";

  it("never sends the qBittorrent password as the engine token", async () => {
    const { puts } = await open();
    await userEvent.type(field("Password"), "secret");
    await change("embedded");
    expect(field("Engine token").value).toBe("");
    await save();
    panel().getByText("Engine token is required.");
    expect(puts).toEqual([]);

    await userEvent.type(field("Engine token"), "token");
    await save();
    expect(puts).toEqual([{ kind: "embedded", base_url: "http://engine:8081", username: "", category: "films", enabled: true, password: "token" }]);
    // The password that was not needed is forgotten with the save.
    await change("qbittorrent");
    expect(field("Password").value).toBe("");
  });

  it("never sends the engine token as the qBittorrent password", async () => {
    const { puts } = await open(engine);
    await userEvent.type(field("Engine token"), "token");
    await change("qbittorrent");
    expect(field("Password").value).toBe("");
    await retype("Base URL", "http://typed");
    await retype("Username", "ann");
    await save();
    panel().getByText("Password is required.");
    expect(puts).toEqual([]);

    await userEvent.type(field("Password"), "secret");
    await save();
    expect(puts).toEqual([{ kind: "qbittorrent", base_url: "http://typed", username: "ann", category: "films", enabled: true, password: "secret" }]);
  });

  it("sends no typed secret with the container's token", async () => {
    const { puts } = await open(first, true);
    await userEvent.type(field("Password"), "secret");
    await change("embedded");
    await press("Enter it by hand");
    await userEvent.type(field("Engine token"), "token");
    await press("Use the container's token");
    await save();
    expect(puts).toEqual([{ kind: "embedded", base_url: "http://engine:8081", username: "", category: "films", enabled: true, use_container_token: true }]);
  });

  it("keeps everything typed for a type while the other one is chosen", async () => {
    const { puts } = await open();
    await retype("Base URL", "http://typed");
    await retype("Username", "bob");
    await userEvent.type(field("Password"), "secret");
    await change("embedded");
    expect(field("Base URL").value).toBe("http://engine:8081");
    await userEvent.type(field("Engine token"), "token");
    await change("qbittorrent");
    expect(shown()).toEqual({ ...values(first), base_url: "http://typed", username: "bob", password: "secret" });
    await change("embedded");
    expect(field("Engine token").value).toBe("token");
    await change("qbittorrent");
    await save();
    expect(puts).toEqual([{ kind: "qbittorrent", base_url: "http://typed", username: "bob", category: "films", enabled: true, password: "secret" }]);
  });

  it("returns to the saved address of an engine that runs elsewhere", async () => {
    const { puts } = await open({ ...engine, base_url: "http://elsewhere:9000" }, true);
    await change("qbittorrent");
    expect(field("Base URL").value).toBe("");
    await change("embedded");
    expect(field("Base URL").value).toBe("http://elsewhere:9000");
    await save();
    expect(puts).toEqual([{ kind: "embedded", base_url: "http://elsewhere:9000", username: "", category: "films", enabled: true }]);
  });

  it("keeps the typed password when the address is corrected", async () => {
    const { puts } = await open();
    await userEvent.type(field("Password"), "secret");
    await retype("Base URL", "http://corrected");
    expect(field("Password").value).toBe("secret");
    await save();
    expect(puts[0]).toMatchObject({ base_url: "http://corrected", password: "secret" });
  });

  it("keeps a type and a token that are chosen while the save is running", async () => {
    const { hold, puts } = await open(first, true);
    await retype("Base URL", "http://typed/");
    await userEvent.type(field("Password"), "secret");
    const release = hold("put");
    await press("Save");
    await change("embedded");
    await press("Enter it by hand");
    await userEvent.type(field("Engine token"), "token");
    await release();
    expect(field("Type").value).toBe("embedded");
    expect(field("Engine token").value).toBe("token");
    await change("qbittorrent");
    expect(shown()).toEqual({ ...values(first), base_url: "http://typed" });

    await change("embedded");
    await save();
    expect(puts[1]).toEqual({ kind: "embedded", base_url: "http://engine:8081", username: "", category: "films", enabled: true, password: "token" });
  });

  it.each([
    ["a saved engine", engine],
    ["a new engine", null],
  ])("keeps the choice for the container's token that is made while the save of %s is running", async (_label, saved) => {
    const { hold, puts } = await open(saved, true);
    if (!saved) await press("Enter it by hand");
    await userEvent.type(field("Engine token"), "token");
    const release = hold("put");
    await press("Save");
    await press("Use the container's token");
    await release();
    panel().getByText(CHOSEN);
    await save();
    expect(puts[0]).toMatchObject({ password: "token" });
    expect(puts[1]).toMatchObject({ use_container_token: true });
    expect(puts[1]).not.toHaveProperty("password");
    // Saved now, so the choice is over.
    expect(panel().queryByText(CHOSEN)).toBeNull();
    expect(field("Engine token").value).toBe("");
  });

  it("does not replace a token that is being typed when the container's token is found", async () => {
    const { hold, puts } = await open(first, true);
    const release = hold("token");
    await change("embedded");
    await userEvent.type(field("Engine token"), "tok");
    await release();
    await userEvent.type(field("Engine token"), "en");
    await save();
    expect(puts[0]).toMatchObject({ kind: "embedded", password: "token" });
    expect(puts[0]).not.toHaveProperty("use_container_token");
  });

  it("does not keep the password after a save, whether it worked or not", async () => {
    const { now, queries } = await open();
    const kept = () => JSON.stringify(queries.getMutationCache().getAll().map((mutation) => mutation.state));
    await userEvent.type(field("Password"), "secret");
    now.putError = "Not accepted.";
    await save();
    panel().getByText("Not accepted.");
    expect(field("Password").value).toBe("secret");
    expect(kept()).not.toContain("secret");

    now.putError = null;
    await save();
    expect(panel().queryByText("Not accepted.")).toBeNull();
    expect(field("Password").value).toBe("");
    expect(kept()).not.toContain("secret");
  });

  it("takes the message about a missing or refused secret away with the type", async () => {
    const { now } = await open();
    await change("embedded");
    await save();
    panel().getByText("Engine token is required.");
    await change("qbittorrent");
    expect(panel().queryByText("Engine token is required.")).toBeNull();
    now.putError = "Not accepted.";
    await save();
    panel().getByText("Not accepted.");
    await change("embedded");
    expect(panel().queryByText("Not accepted.")).toBeNull();
  });

  it.each([
    ["saved", async () => save()],
    ["removed", async () => { await press("Remove"); await press("Confirm"); await settle(); }],
  ])("does not show the result of a test from before the client was %s", async (_label, act) => {
    const { hold } = await open();
    const release = hold("test");
    await press("Test");
    await act();
    await release();
    expect(panel().queryByText(/Connected/)).toBeNull();
  });

  it("keeps the engine's address with the token that was typed for it", async () => {
    const elsewhere = { ...engine, base_url: "http://elsewhere:9000" };
    const { now, puts } = await open(elsewhere);
    await userEvent.type(field("Engine token"), "token");
    now.saved = { ...engine, base_url: "http://moved:9000" };
    await returnToTab();
    expect(field("Base URL").value).toBe("http://elsewhere:9000");
    await save();
    expect(puts).toEqual([{ kind: "embedded", base_url: "http://elsewhere:9000", username: "", category: "films", enabled: true, password: "token" }]);
  });

  it("keeps the engine's address with a token that is typed while qBittorrent is being saved", async () => {
    const { hold } = await open({ ...engine, base_url: "http://elsewhere:9000" });
    await change("qbittorrent");
    await retype("Base URL", "http://typed");
    await retype("Username", "ann");
    await userEvent.type(field("Password"), "secret");
    const release = hold("put");
    await press("Save");
    await change("embedded");
    await userEvent.type(field("Engine token"), "token");
    await release();
    expect([field("Base URL").value, field("Engine token").value]).toEqual(["http://elsewhere:9000", "token"]);
  });

  it.each([
    ["address", { base_url: "http://second" }],
    ["user name", { username: "bob" }],
  ])("asks for the password when the saved %s is no longer the one the user saw", async (_label, other) => {
    const { now, puts } = await open();
    await retype("Category", "typed");
    expect(field("Password").placeholder).toBe("Saved — leave blank to keep");
    now.saved = { ...first, ...other };
    await returnToTab();
    expect(field("Password").placeholder).toBe("Enter password");
    await save();
    panel().getByText("Password is required.");
    expect(puts).toEqual([]);
  });

  it("keeps an untouched form after a Save that fails its own check", async () => {
    const { now, received } = await open(null);
    await press("Save");
    panel().getByText("Engine token is required.");
    now.saved = first;
    await returnToTab();
    expect([field("Type").value, field("Base URL").value]).toEqual(["embedded", "http://engine:8081"]);
    expect(received).toEqual([]);
  });

  it("does not take over values that load while the save is running", async () => {
    const { now, hold } = await open();
    const release = hold("put");
    await press("Save");
    now.saved = second;
    await returnToTab();
    expect(shown()).toEqual(values(first));
    await userEvent.type(field("Category"), " more");
    await release();
    expect(shown()).toEqual({ ...values(first), category: "films more" });
  });

  it("names the client that was tested, also when another one is saved elsewhere", async () => {
    const { now } = await open();
    await press("Test");
    await panel().findByText("Connected — qBittorrent v1");
    now.saved = engine;
    await returnToTab();
    panel().getByText("Connected — qBittorrent v1");
  });

  /** What the form holds, for each type. */
  type Seen = {
    kind: string; category: string; enabled: boolean;
    qbittorrent: { base_url: string; username: string; password: string };
    embedded: { base_url: string; token: string; container: boolean };
  };
  const fresh = (client: DownloadClient | null): Seen => ({
    kind: client?.kind ?? "embedded",
    category: client?.category ?? "all-togetharr",
    enabled: client?.enabled ?? true,
    qbittorrent: client?.kind === "qbittorrent"
      ? { base_url: client.base_url, username: client.username, password: "" }
      : { base_url: "", username: "", password: "" },
    embedded: client?.kind === "embedded"
      ? { base_url: client.base_url, token: "", container: false }
      : { base_url: "http://engine:8081", token: "", container: true },
  });
  const login = (client: DownloadClient | null) => client && [client.kind, client.base_url, client.username].join(" ");

  // Walks through random orders of everything that can happen to the form. `form` changes only by what
  // the user does and by what a save brings, so the screen must not change by anything else.
  it.each(Array.from({ length: 40 }, (_, i) => i + 1))("shows what the user left and sends what it shows, order %i", async (seed) => {
    let state = seed * 7919;
    const pick = <T,>(from: readonly T[]): T => {
      state = (state * 48271) % 2147483647;
      return from[state % from.length];
    };
    const elsewhere = [
      first, { ...second, enabled: true }, engine, { ...engine, base_url: "http://elsewhere:9000" }, { ...engine, base_url: "http://moved:9000" }, null,
    ];
    const { now, received, hold, queries, calls } = await open(pick(elsewhere), pick([true, false]));
    let form = fresh(now.saved);
    let seen = now.saved;
    let touched = false;
    let pending: { sent: Seen; release: () => Promise<void> } | null = null;
    const steps: string[] = [];
    /** What was on the screen at each save that passed the form's own check. */
    const saves: unknown[] = [];
    const set = (id: string, value: string) => {
      touched = true;
      fireEvent.change(document.getElementById(id)!, { target: { value } });
    };
    const click = (element: HTMLElement) => {
      touched = true;
      fireEvent.click(element);
    };
    const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 5)));
    const button = (name: string) => panel().queryByRole<HTMLButtonElement>("button", { name });

    /** What Save must send for what is on the screen. */
    const read = () => {
      const kind = field("Type").value;
      const token = document.getElementById("dc-password") as HTMLInputElement | null;
      return {
        kind, base_url: field("Base URL").value,
        username: kind === "embedded" ? "" : field("Username").value,
        category: field("Category").value, enabled: field("Enabled").checked,
        ...(token === null ? { use_container_token: true } : token.value ? { password: token.value } : {}),
      };
    };
    const expected = () => {
      const own = form[form.kind as "qbittorrent" | "embedded"];
      const container = "token" in own && own.container && own.base_url === "http://engine:8081" && now.containerToken;
      const secret = "token" in own ? own.token : own.password;
      return {
        kind: form.kind, base_url: own.base_url, username: "username" in own ? own.username : "",
        category: form.category, enabled: form.enabled,
        ...(container ? { use_container_token: true } : secret ? { password: secret } : {}),
      };
    };
    const clientFetches = () =>
      calls.filter((c) => c.method === "GET" && c.path === "/api/v1/download-client").length;
    // A reload is only done once the refetch it starts has landed and the
    // screen shows it. A fixed wait is not enough under load: the timer
    // can expire before the answer is applied, leaving the old saved
    // client (and its secret) on screen.
    const reload = async () => {
      const fetches = clientFetches();
      act(() => focusManager.setFocused(false));
      act(() => focusManager.setFocused(true));
      await act(() => queries.invalidateQueries({ queryKey: ["download-client"] }));
      await waitFor(() => expect(clientFetches()).toBeGreaterThan(fetches), { timeout: 5_000 });
      await waitFor(
        () => expect(queries.getQueryState(["download-client"])?.fetchStatus).toBe("idle"),
        { timeout: 5_000 },
      );
      if (!touched) form = fresh(now.saved);
      await waitFor(() => expect(read()).toEqual(expected()), { timeout: 5_000 });
    };
    /** After a save: what was changed since then stays, the rest is what the server saved. */
    const finish = (sent: Seen) => {
      const kept = structuredClone(form);
      const saved = fresh(now.saved);
      touched = JSON.stringify(kept) !== JSON.stringify(sent);
      seen = now.saved;
      form = saved;
      if (!touched) return;
      for (const key of ["kind", "category", "enabled"] as const) {
        if (kept[key] !== sent[key]) Object.assign(form, { [key]: kept[key] });
      }
      for (const type of ["qbittorrent", "embedded"] as const) {
        for (const [key, value] of Object.entries(kept[type])) {
          const before = sent[type][key as keyof Seen[typeof type]];
          if (type !== sent.kind || value !== before) Object.assign(form[type], { [key]: value });
        }
      }
    };

    const actions: Record<string, () => Promise<void> | void> = {
      type: async () => {
        form.kind = form.kind === "embedded" ? "qbittorrent" : "embedded";
        set("dc-type", form.kind);
        await settle();
      },
      address: () => {
        if (form.kind === "embedded") return;
        form.qbittorrent.base_url = `http://typed-${steps.length}${pick(["", "/"])}`;
        set("dc-base-url", form.qbittorrent.base_url);
      },
      username: () => {
        if (form.kind === "embedded") return;
        form.qbittorrent.username = `user-${steps.length}`;
        set("dc-username", form.qbittorrent.username);
      },
      secret: () => {
        if (!document.getElementById("dc-password")) return;
        // Says what it is for, so that a wrong one shows.
        const secret = `${form.kind} ${form.kind === "embedded" ? form.embedded.base_url : ""} ${steps.length}`;
        if (form.kind === "embedded") Object.assign(form.embedded, { token: secret, container: false });
        else form.qbittorrent.password = secret;
        set("dc-password", secret);
      },
      container: () => {
        const use = button("Use the container's token");
        const other = button("Enter it by hand") ?? button("Undo");
        if (!use && !other) return;
        form.embedded.container = use !== null;
        click((use ?? other)!);
      },
      category: () => { form.category = `category-${steps.length}`; set("dc-category", form.category); },
      enabled: () => { form.enabled = !form.enabled; click(field("Enabled")); },
      reload,
      elsewhere: async () => {
        now.saved = pick(elsewhere);
        now.containerToken = pick([true, false]);
        await reload();
      },
      remove: async () => {
        if (!now.saved) return;
        if (!button("Confirm")) fireEvent.click(button("Remove")!);
        fireEvent.click(button("Confirm")!);
        await settle();
      },
      save: async () => {
        if (pending) {
          await pending.release();
          finish(pending.sent);
          pending = null;
          return;
        }
        const how = pick(["works", "fails", "waits"]);
        now.putError = how === "fails" ? "Not accepted." : null;
        const release = how === "waits" ? hold("put") : null;
        const [screenBefore, savedBefore] = [read(), login(now.saved)];
        const sent = structuredClone(form);
        click(button("Save")!);
        await settle();
        if (panel().queryByText(/is required\.$|must start with/)) {
          // The form's own check failed: nothing is sent, and the form is the user's all the same.
          await release?.();
          return;
        }
        saves.push(screenBefore);
        // The server keeps its secret only for the client the user saw.
        if (!("password" in screenBefore) && !("use_container_token" in screenBefore)) expect(savedBefore).toBe(login(seen));
        if (how === "works") finish(sent);
        if (release) pending = { sent, release };
      },
    };
    // Nothing is saved and there is no container's token: an untouched form has no secret to send.
    actions.saveWithoutSecret = async () => {
      if (touched || pending) return;
      Object.assign(now, { saved: null, containerToken: false });
      await reload();
      [form, seen] = [fresh(null), null];
      click(button("Save")!);
      panel().getByText("Engine token is required.");
    };
    for (let step = 0; step < 14; step++) {
      const name = pick([...Object.keys(actions), "save", "type", "secret"]);
      steps.push(name);
      await actions[name]();
      if (!touched) { form = fresh(now.saved); seen = now.saved; }
      expect(read(), steps.join(", ")).toEqual(expected());
      expect(received, steps.join(", ")).toEqual(saves);
    }
  }, 20_000);
});
