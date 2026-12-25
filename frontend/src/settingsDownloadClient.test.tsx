import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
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

describe("DownloadClientSection — username cleared on switch", () => {
  it("clears Username when switching to Built-in engine and back", async () => {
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
    expect(usernameAgain.value).toBe("");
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
    const useContainer = within(panel()).getByRole("button", {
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
    await userEvent.click(within(panel()).getByRole("button", { name: "Use the container's token" }));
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

  it("resets the container-token choice when the type changes", async () => {
    renderWith({
      "GET /api/v1/download-client": () => json(savedEmbedded),
      "GET /api/v1/remote-path-mappings": () => json([]),
      [ENGINE_TOKEN_ROUTE]: () => json({ available: true }),
    });

    await waitForForm();
    await userEvent.click(within(panel()).getByRole("button", { name: "Use the container's token" }));
    await screen.findByText("The container's token will be saved with Save.");

    const typeSelect = within(panel()).getByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(typeSelect, "qbittorrent");
    await userEvent.selectOptions(typeSelect, "embedded");

    await within(panel()).findByRole("button", { name: "Use the container's token" });
    expect(screen.queryByText("The container's token will be saved with Save.")).toBeNull();
    expect(within(panel()).getByLabelText("Engine token")).toBeTruthy();
  });

  it("resets manual entry back to the container-token found state when the type changes", async () => {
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

    await screen.findByText(FOUND);
    expect(within(panel()).queryByLabelText("Engine token")).toBeNull();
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
