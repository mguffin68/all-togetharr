import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import DownloadClientSection, { type DownloadClient } from "./settings/DownloadClientSection";
import { fakeApi, json, type FakeRequest, type Handler } from "./test/fakeApi";

/* ── fixtures ── */

type EngineBody = {
  download_limit_kib: number;
  upload_limit_kib: number;
  max_active_downloads: number;
  max_active_seeds: number;
  max_active_torrents: number;
  listen_port: number;
  dht: boolean;
  lsd: boolean;
  encryption: "prefer" | "require" | "disable";
  pex: boolean;
  max_active_checking: number;
  queueing_enabled: boolean;
  dont_count_slow_torrents: boolean;
  slow_download_kib: number;
  slow_upload_kib: number;
  inactivity_timer_seconds: number;
  restart_required?: boolean;
};

const ENGINE_DEFAULTS: EngineBody = {
  download_limit_kib: 0,
  upload_limit_kib: 0,
  max_active_downloads: 3,
  max_active_seeds: 5,
  max_active_torrents: 500,
  listen_port: 6881,
  dht: true,
  lsd: true,
  encryption: "prefer",
  pex: true,
  max_active_checking: 1,
  queueing_enabled: true,
  dont_count_slow_torrents: false,
  slow_download_kib: 2,
  slow_upload_kib: 2,
  inactivity_timer_seconds: 60,
};

function engineSettings(overrides: Partial<EngineBody> = {}): EngineBody {
  return { ...ENGINE_DEFAULTS, ...overrides };
}

function embeddedClient(): DownloadClient {
  return {
    id: 1, kind: "embedded", base_url: "http://engine:8081",
    username: "", has_password: true, category: "all-togetharr", enabled: true,
  };
}

function qbittorrentClient(): DownloadClient {
  return {
    id: 1, kind: "qbittorrent", base_url: "http://localhost:8080",
    username: "admin", has_password: false, category: "all-togetharr", enabled: true,
  };
}

/**
 * fakeApi with GET /api/v1/seeding-rules and GET /api/v1/remote-path-mappings
 * routed, so the Seeding and Remote path mapping panels nested in
 * DownloadClientSection resolve instead of showing their load errors.
 */
function fakeApiWithSeedingAndMappings(routes: Record<string, Handler>) {
  return fakeApi({
    "GET /api/v1/seeding-rules": () => json({ ratio_limit: null, time_limit_minutes: null, inactive_time_limit_minutes: null, match: "any", action: "pause" }),
    "GET /api/v1/remote-path-mappings": () => json([]),
    ...routes,
  });
}

/** A saved embedded client whose engine settings load, plus any overriding routes. */
function embeddedRoutes(overrides: Record<string, Handler> = {}) {
  const api = fakeApiWithSeedingAndMappings({
    "GET /api/v1/download-client": () => json(embeddedClient()),
    "GET /api/v1/download-client/engine-settings": () => json(engineSettings()),
    ...overrides,
  });
  vi.stubGlobal("fetch", api.fetchMock);
  return api;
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

function renderPanel(ui: React.ReactElement) {
  return render(<QueryClientProvider client={makeClient()}>{ui}</QueryClientProvider>);
}

/** Renders the settings page and returns the Engine panel once its values are in. */
async function renderEngine() {
  renderPanel(<DownloadClientSection />);
  const panel = await screen.findByRole("region", { name: "Engine torrent settings" });
  await within(panel).findByLabelText("Download limit (KiB/s)");
  return panel;
}

/** Renders with a client the test can poke, e.g. to start a background refetch. */
async function renderEngineWithClient() {
  const qc = makeClient();
  render(<QueryClientProvider client={qc}><DownloadClientSection /></QueryClientProvider>);
  const panel = await screen.findByRole("region", { name: "Engine torrent settings" });
  await within(panel).findByLabelText("Download limit (KiB/s)");
  return { qc, panel };
}

async function refetchEngine(qc: QueryClient) {
  await act(async () => {
    await qc.invalidateQueries({ queryKey: ["engine-settings"] });
  });
  // React Query notifies its observers on a later tick, so let React commit that render.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function setValue(input: HTMLInputElement, value: string) {
  fireEvent.change(input, { target: { value } });
}

function field(panel: HTMLElement, label: string): HTMLInputElement {
  return within(panel).getByLabelText(label) as HTMLInputElement;
}

async function save(panel: HTMLElement) {
  await userEvent.click(within(panel).getByRole("button", { name: "Save" }));
}

function putBodies(calls: FakeRequest[]) {
  return calls
    .filter((c) => c.method === "PUT" && c.path === "/api/v1/download-client/engine-settings")
    .map((c) => c.body as Record<string, unknown>);
}

/* ── Rendering ────────────────────────────────────────────────────── */

describe("EngineSettingsSection rendering", () => {
  it("not rendered for a saved qbittorrent client", async () => {
    const api = fakeApiWithSeedingAndMappings({
      "GET /api/v1/download-client": () => json(qbittorrentClient()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel(<DownloadClientSection />);

    await screen.findByRole("heading", { name: "Download client" });
    expect(screen.queryByRole("heading", { name: "Engine torrent settings" })).toBeNull();
  });

  it("rendered for a saved embedded client (not just because the select was switched without saving)", async () => {
    embeddedRoutes();

    renderPanel(<DownloadClientSection />);

    await screen.findByRole("heading", { name: "Download client" });
    const engine = await screen.findByRole("heading", { name: "Engine torrent settings" });
    expect(engine).toBeTruthy();
  });

  it("selecting the built-in engine without saving one does not render it", async () => {
    const api = fakeApiWithSeedingAndMappings({
      "GET /api/v1/download-client": () => json(qbittorrentClient()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel(<DownloadClientSection />);

    await screen.findByRole("heading", { name: "Download client" });
    await userEvent.selectOptions(await screen.findByLabelText("Type"), "embedded");
    expect(screen.queryByRole("heading", { name: "Engine torrent settings" })).toBeNull();
    expect(
      api.calls.filter((c) => c.path === "/api/v1/download-client/engine-settings").length,
    ).toBe(0);
  });

  it("shows every field, the help texts and the encryption options", async () => {
    embeddedRoutes();
    const panel = await renderEngine();

    for (const label of [
      "Download limit (KiB/s)",
      "Upload limit (KiB/s)",
      "Max active checking torrents",
      "Max active downloads",
      "Max active uploads",
      "Max active torrents",
      "Listen port",
      "DHT",
      "Peer Exchange (PeX)",
      "Local Peer Discovery",
      "Torrent queueing",
      "Do not count slow torrents in these limits",
      "Encryption",
    ]) {
      expect(within(panel).getByLabelText(label)).toBeTruthy();
    }

    expect(within(panel).getAllByText("0 means no limit.").length).toBe(2);
    expect(
      within(panel).getByText("Also publish this port for the engine container in your compose file."),
    ).toBeTruthy();
    expect(within(panel).getByText("Applies after the engine restarts")).toBeTruthy();

    const encryption = within(panel).getByLabelText("Encryption") as HTMLSelectElement;
    expect(within(encryption).getByRole("option", { name: "Allow encryption" })).toBeTruthy();
    expect(within(encryption).getByRole("option", { name: "Require encryption" })).toBeTruthy();
    expect(within(encryption).getByRole("option", { name: "Disable encryption" })).toBeTruthy();
  });
});

/* ── Loading values ───────────────────────────────────────────────── */

describe("Loading values", () => {
  it("shows the loading text (aria-busy) until the settings arrive", async () => {
    let release: (() => void) | null = null;
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () =>
        new Promise<Response>((resolve) => {
          release = () => resolve(json(engineSettings({ download_limit_kib: 42 })));
        }),
    });

    renderPanel(<DownloadClientSection />);

    const panel = await screen.findByRole("region", { name: "Engine torrent settings" });
    expect(within(panel).getByRole("status").textContent).toBe("Loading engine settings…");
    expect(panel.getAttribute("aria-busy")).toBe("true");

    release!();

    const downloadLimit = (await within(panel).findByLabelText("Download limit (KiB/s)")) as HTMLInputElement;
    expect(downloadLimit.value).toBe("42");
    expect(panel.getAttribute("aria-busy")).toBe("false");
  });

  it("loads values from the API", async () => {
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => json(engineSettings({
        download_limit_kib: 500,
        upload_limit_kib: 200,
        max_active_downloads: 10,
        max_active_seeds: 20,
        max_active_torrents: 100,
        listen_port: 7777,
        dht: false,
        lsd: false,
        encryption: "require",
        pex: false,
        max_active_checking: 7,
        queueing_enabled: true,
        dont_count_slow_torrents: true,
        slow_download_kib: 12,
        slow_upload_kib: 34,
        inactivity_timer_seconds: 120,
      })),
    });

    const panel = await renderEngine();

    expect(field(panel, "Download limit (KiB/s)").value).toBe("500");
    expect(field(panel, "Upload limit (KiB/s)").value).toBe("200");
    expect(field(panel, "Max active checking torrents").value).toBe("7");
    expect(field(panel, "Max active downloads").value).toBe("10");
    expect(field(panel, "Max active uploads").value).toBe("20");
    expect(field(panel, "Max active torrents").value).toBe("100");
    expect(field(panel, "Listen port").value).toBe("7777");
    expect(field(panel, "DHT").checked).toBe(false);
    expect(field(panel, "Peer Exchange (PeX)").checked).toBe(false);
    expect(field(panel, "Local Peer Discovery").checked).toBe(false);
    expect(field(panel, "Encryption").value).toBe("require");
    expect(field(panel, "Torrent queueing").checked).toBe(true);
    expect(field(panel, "Do not count slow torrents in these limits").checked).toBe(true);
    expect(field(panel, "Download rate threshold (KiB/s)").value).toBe("12");
    expect(field(panel, "Upload rate threshold (KiB/s)").value).toBe("34");
    expect(field(panel, "Torrent inactivity timer (seconds)").value).toBe("120");
  });

  it("a field can be emptied while typing", async () => {
    embeddedRoutes();
    const panel = await renderEngine();

    const maxDownloads = field(panel, "Max active downloads");
    await userEvent.clear(maxDownloads);
    expect(maxDownloads.value).toBe("");

    await userEvent.type(maxDownloads, "7");
    expect(maxDownloads.value).toBe("7");
  });
});

/* ── Saving ────────────────────────────────────────────────────────── */

describe("Saving", () => {
  it("saving sends the exact full body", async () => {
    const api = embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => json(req.body),
    });

    const panel = await renderEngine();
    await save(panel);

    await waitFor(() => {
      expect(putBodies(api.calls).length).toBe(1);
    });
    expect(putBodies(api.calls)[0]).toEqual(ENGINE_DEFAULTS);
  });

  it("an edited value and a flipped checkbox reach the PUT body", async () => {
    const api = embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => json(req.body),
    });

    const panel = await renderEngine();
    const downloadLimit = field(panel, "Download limit (KiB/s)");
    await userEvent.clear(downloadLimit);
    await userEvent.type(downloadLimit, "500");
    await userEvent.click(field(panel, "DHT"));
    await save(panel);

    await waitFor(() => {
      expect(putBodies(api.calls).length).toBe(1);
    });
    expect(putBodies(api.calls)[0]).toEqual({
      ...ENGINE_DEFAULTS,
      download_limit_kib: 500,
      dht: false,
    });
  });

  it("pressing Enter in a field saves", async () => {
    const api = embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => json(req.body),
    });

    const panel = await renderEngine();
    const downloadLimit = field(panel, "Download limit (KiB/s)");
    await userEvent.clear(downloadLimit);
    await userEvent.type(downloadLimit, "500{Enter}");

    await waitFor(() => {
      expect(putBodies(api.calls).length).toBe(1);
    });
    expect(putBodies(api.calls)[0]).toMatchObject({ download_limit_kib: 500 });
  });

  it("shows Saved. as a status message after a successful save", async () => {
    embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => json(req.body),
    });

    const panel = await renderEngine();
    await save(panel);

    await waitFor(() => {
      // Scoped: the Seeding panel next to it has its own role="status" note.
      expect(within(panel).getByRole("status").textContent).toBe("Saved.");
    });
  });

  it("after a save the fields show the values the server returned", async () => {
    let sent: Record<string, unknown> | null = null;
    embeddedRoutes({
      // The engine stores 750 even though 500 was sent: the panel must show what was stored.
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => {
        sent = req.body as Record<string, unknown>;
        return json(engineSettings({ download_limit_kib: 750 }));
      },
    });

    const panel = await renderEngine();
    const downloadLimit = field(panel, "Download limit (KiB/s)");
    await userEvent.clear(downloadLimit);
    await userEvent.type(downloadLimit, "500");
    await save(panel);

    await waitFor(() => {
      expect(field(panel, "Download limit (KiB/s)").value).toBe("750");
    });
    expect(sent).toMatchObject({ download_limit_kib: 500 });
    expect(within(panel).getByRole("status").textContent).toBe("Saved.");
  });
});

/* ── Client-side validation ────────────────────────────────────────── */

describe("Client-side validation", () => {
  async function expectInvalid(value: string, label: string, id: string, message: string, helpId?: string) {
    const api = embeddedRoutes();
    const panel = await renderEngine();
    const input = field(panel, label);
    setValue(input, value);
    await save(panel);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(message);
    expect(alert.id).toBe(`${id}-error`);
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(input.getAttribute("aria-describedby")).toBe(
      helpId ? `${id}-error ${helpId}` : `${id}-error`,
    );
    expect(putBodies(api.calls).length).toBe(0);
  }

  it("listen_port 80 shows its error message and sends nothing", async () => {
    await expectInvalid("80", "Listen port", "engine-listen-port",
      "Listen port must be between 1024 and 65535.", "engine-listen-port-help");
  });

  it("max_active_downloads 0 shows its error message and sends nothing", async () => {
    await expectInvalid("0", "Max active downloads", "engine-max-downloads",
      "Max active downloads must be between 1 and 100.");
  });

  it("max_active_seeds 1001 shows its error message and sends nothing", async () => {
    await expectInvalid("1001", "Max active uploads", "engine-max-seeds",
      "Max active uploads must be between 0 and 1,000.");
  });

  it("max_active_torrents 0 shows its error message and sends nothing", async () => {
    await expectInvalid("0", "Max active torrents", "engine-max-torrents",
      "Max active torrents must be between 1 and 5,000.");
  });

  it("negative download limit shows its error message and sends nothing", async () => {
    await expectInvalid("-1", "Download limit (KiB/s)", "engine-download-limit",
      "Download limit must be between 0 and 1,000,000 KiB/s.", "engine-download-limit-help");
  });

  it("an upload limit typed as -1 shows its error message and sends nothing", async () => {
    const api = embeddedRoutes();
    const panel = await renderEngine();
    const uploadLimit = field(panel, "Upload limit (KiB/s)");
    await userEvent.clear(uploadLimit);
    await userEvent.type(uploadLimit, "-1");
    expect(uploadLimit.value).toBe("-1");

    await save(panel);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Upload limit must be between 0 and 1,000,000 KiB/s.");
    expect(uploadLimit.getAttribute("aria-invalid")).toBe("true");
    expect(uploadLimit.getAttribute("aria-describedby"))
      .toBe("engine-upload-limit-error engine-upload-limit-help");
    expect(putBodies(api.calls).length).toBe(0);
  });

  it("a non-integer listen port is rejected client-side instead of being sent", async () => {
    await expectInvalid("9999.5", "Listen port", "engine-listen-port",
      "Listen port must be between 1024 and 65535.", "engine-listen-port-help");
  });

  it("an emptied required field shows its range message and sends nothing", async () => {
    const api = embeddedRoutes();
    const panel = await renderEngine();
    const maxDownloads = field(panel, "Max active downloads");
    await userEvent.clear(maxDownloads);
    expect(maxDownloads.value).toBe("");

    await save(panel);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Max active downloads must be between 1 and 100.");
    expect(putBodies(api.calls).length).toBe(0);
  });

  it("the error clears when the field is corrected", async () => {
    embeddedRoutes();
    const panel = await renderEngine();
    const listenPort = field(panel, "Listen port");
    setValue(listenPort, "80");
    await save(panel);
    expect((await screen.findByRole("alert")).textContent)
      .toBe("Listen port must be between 1024 and 65535.");

    setValue(listenPort, "6881");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(listenPort.getAttribute("aria-invalid")).toBe("false");
    expect(listenPort.getAttribute("aria-describedby")).toBe("engine-listen-port-help");
  });
});

/* ── API errors ────────────────────────────────────────────────────── */

describe("API errors", () => {
  it("a 422 shows the generic invalid-values message", async () => {
    embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": () =>
        json({ detail: [{ loc: ["body", "listen_port"], msg: "Input should be greater than or equal to 1024" }] }, 422),
    });

    const panel = await renderEngine();
    await save(panel);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("One or more values are not valid.");
  });

  it("a 502 shows the backend detail", async () => {
    embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": () =>
        json({ detail: "The engine process is not responding", error_kind: "unreachable" }, 502),
    });

    const panel = await renderEngine();
    await save(panel);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("The engine process is not responding");
    expect(alert.textContent).not.toBe("One or more values are not valid.");
  });

  it("a 409 shows the backend detail", async () => {
    embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": () =>
        json({ detail: "The built-in engine is not the configured download client" }, 409),
    });

    const panel = await renderEngine();
    await save(panel);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("The built-in engine is not the configured download client");
  });

  it("a GET error shows the error and Retry refetches", async () => {
    let failing = true;
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () =>
        failing ? json({ detail: "boom" }, 500) : json(engineSettings({ download_limit_kib: 100 })),
    });

    renderPanel(<DownloadClientSection />);

    await screen.findByText(/Couldn't load engine settings\./);

    failing = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    const panel = await screen.findByRole("region", { name: "Engine torrent settings" });
    const downloadLimit = field(panel, "Download limit (KiB/s)");
    expect(downloadLimit.value).toBe("100");
    expect(screen.queryByText(/Couldn't load engine settings\./)).toBeNull();
  });
});

/* ── Refetches ────────────────────────────────────────────────────── */

describe("Refetches", () => {
  it("a background refetch does not discard unsaved typing", async () => {
    let reads = 0;
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => {
        reads += 1;
        return json(engineSettings({ download_limit_kib: reads === 1 ? 100 : 999 }));
      },
    });

    const { qc, panel } = await renderEngineWithClient();
    const downloadLimit = field(panel, "Download limit (KiB/s)");
    expect(downloadLimit.value).toBe("100");

    await userEvent.clear(downloadLimit);
    await userEvent.type(downloadLimit, "500");

    await refetchEngine(qc);

    expect(reads).toBeGreaterThan(1);
    expect(field(panel, "Download limit (KiB/s)").value).toBe("500");
  });

  it("a background refetch updates a draft that was not edited", async () => {
    let reads = 0;
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => {
        reads += 1;
        return json(engineSettings({ listen_port: reads === 1 ? 6881 : 7000 }));
      },
    });

    const { qc, panel } = await renderEngineWithClient();
    expect(field(panel, "Listen port").value).toBe("6881");

    await refetchEngine(qc);

    expect(reads).toBeGreaterThan(1);
    expect(field(panel, "Listen port").value).toBe("7000");
  });

  it("a failed refetch keeps the form instead of replacing it with the Retry panel", async () => {
    let reads = 0;
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => {
        reads += 1;
        return reads === 1 ? json(engineSettings({ listen_port: 6881 })) : json({ detail: "boom" }, 500);
      },
    });

    const { qc, panel } = await renderEngineWithClient();

    await refetchEngine(qc);

    expect(reads).toBeGreaterThan(1);
    expect(within(panel).getByLabelText("Listen port")).toBeTruthy();
    expect(screen.queryByText(/Couldn't load engine settings\./)).toBeNull();
  });
});

/* ── Grouping and new fields (Task 99c) ───────────────────────────── */

describe("Grouping and new fields", () => {
  it("groups Privacy, Queueing and Speed & connection in order", async () => {
    embeddedRoutes();
    const panel = await renderEngine();

    const subheads = within(panel).getAllByRole("heading", { level: 3 });
    expect(subheads.map((h) => h.textContent)).toEqual([
      "Privacy",
      "Queueing",
      "Speed & connection",
    ]);

    // Privacy comes before Queueing, which comes before Speed & connection.
    const privacy = subheads[0];
    const queueing = subheads[1];
    const speed = subheads[2];
    expect(privacy.compareDocumentPosition(queueing) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(queueing.compareDocumentPosition(speed) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // Privacy fields sit under the Privacy subheading, Queueing fields under Queueing.
    const pex = within(panel).getByLabelText("Peer Exchange (PeX)");
    const queueingCheckbox = within(panel).getByLabelText("Torrent queueing");
    const maxChecking = within(panel).getByLabelText("Max active checking torrents");
    const downloadLimit = within(panel).getByLabelText("Download limit (KiB/s)");
    expect(privacy.compareDocumentPosition(pex) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(pex.compareDocumentPosition(queueing) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(queueing.compareDocumentPosition(queueingCheckbox) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(queueingCheckbox.compareDocumentPosition(maxChecking) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(maxChecking.compareDocumentPosition(speed) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(speed.compareDocumentPosition(downloadLimit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("encryption labels map to the right values", async () => {
    embeddedRoutes();
    const panel = await renderEngine();

    const encryption = within(panel).getByLabelText("Encryption") as HTMLSelectElement;
    const options = within(encryption).getAllByRole("option");
    expect(options.map((o) => [o.textContent, o.getAttribute("value")])).toEqual([
      ["Allow encryption", "prefer"],
      ["Require encryption", "require"],
      ["Disable encryption", "disable"],
    ]);
  });

  it("encryption select sends the chosen value in the PUT body", async () => {
    const api = embeddedRoutes({
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => json(req.body),
    });

    const panel = await renderEngine();
    await userEvent.selectOptions(within(panel).getByLabelText("Encryption"), "require");
    await save(panel);

    await waitFor(() => {
      expect(putBodies(api.calls).length).toBe(1);
    });
    expect(putBodies(api.calls)[0]).toMatchObject({ encryption: "require" });
  });

  it("queue limits are disabled when queueing is off", async () => {
    embeddedRoutes();
    const panel = await renderEngine();

    await userEvent.click(within(panel).getByLabelText("Torrent queueing"));

    for (const label of [
      "Max active checking torrents",
      "Max active downloads",
      "Max active uploads",
      "Max active torrents",
      "Do not count slow torrents in these limits",
    ]) {
      expect((within(panel).getByLabelText(label) as HTMLInputElement).disabled).toBe(true);
    }
  });

  it("slow-torrent fields are shown only when the checkbox is ticked", async () => {
    embeddedRoutes();
    const panel = await renderEngine();

    expect(within(panel).queryByLabelText("Download rate threshold (KiB/s)")).toBeNull();
    expect(within(panel).queryByLabelText("Upload rate threshold (KiB/s)")).toBeNull();
    expect(within(panel).queryByLabelText("Torrent inactivity timer (seconds)")).toBeNull();

    await userEvent.click(within(panel).getByLabelText("Do not count slow torrents in these limits"));

    expect(within(panel).getByLabelText("Download rate threshold (KiB/s)")).toBeTruthy();
    expect(within(panel).getByLabelText("Upload rate threshold (KiB/s)")).toBeTruthy();
    expect(within(panel).getByLabelText("Torrent inactivity timer (seconds)")).toBeTruthy();
  });

  it("slow-torrent fields are hidden again when the checkbox is unticked", async () => {
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => json(engineSettings({ dont_count_slow_torrents: true })),
    });
    const panel = await renderEngine();

    expect(within(panel).getByLabelText("Download rate threshold (KiB/s)")).toBeTruthy();

    await userEvent.click(within(panel).getByLabelText("Do not count slow torrents in these limits"));

    expect(within(panel).queryByLabelText("Download rate threshold (KiB/s)")).toBeNull();
    expect(within(panel).queryByLabelText("Upload rate threshold (KiB/s)")).toBeNull();
    expect(within(panel).queryByLabelText("Torrent inactivity timer (seconds)")).toBeNull();
  });

  it("shows the restart notice when restart_required is true", async () => {
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => json(engineSettings({ restart_required: true })),
    });
    const panel = await renderEngine();

    const notice = within(panel).getByText("Peer Exchange changes apply after the engine restarts.");
    expect(notice.getAttribute("role")).toBe("status");
  });

  it("does not show the restart notice when restart_required is false", async () => {
    embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => json(engineSettings({ restart_required: false })),
    });
    const panel = await renderEngine();

    expect(within(panel).queryByText("Peer Exchange changes apply after the engine restarts.")).toBeNull();
  });

  it("the PUT body contains every engine field and never restart_required", async () => {
    const api = embeddedRoutes({
      "GET /api/v1/download-client/engine-settings": () => json(engineSettings({ restart_required: true })),
      "PUT /api/v1/download-client/engine-settings": (req: FakeRequest) => json(req.body),
    });

    const panel = await renderEngine();
    await save(panel);

    await waitFor(() => {
      expect(putBodies(api.calls).length).toBe(1);
    });
    const body = putBodies(api.calls)[0];
    expect(body).toEqual({
      download_limit_kib: 0,
      upload_limit_kib: 0,
      max_active_downloads: 3,
      max_active_seeds: 5,
      max_active_torrents: 500,
      listen_port: 6881,
      dht: true,
      lsd: true,
      encryption: "prefer",
      pex: true,
      max_active_checking: 1,
      queueing_enabled: true,
      dont_count_slow_torrents: false,
      slow_download_kib: 2,
      slow_upload_kib: 2,
      inactivity_timer_seconds: 60,
    });
    expect(body).not.toHaveProperty("restart_required");
  });
});

/* ── Panel ordering ────────────────────────────────────────────────── */

describe("Panel ordering", () => {
  it("renders Download client < Engine torrent settings < Seeding rules < Remote path mappings", async () => {
    embeddedRoutes();

    renderPanel(<DownloadClientSection />);

    const dc = await screen.findByRole("heading", { name: "Download client" });
    // The mappings panel follows the unsaved Type select; the saved client here is embedded.
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.selectOptions(await within(dcPanel).findByRole("combobox", { name: "Type" }), "qbittorrent");
    const engine = await screen.findByRole("heading", { name: "Engine torrent settings" });
    const seeding = await screen.findByRole("heading", { name: "Seeding rules" });
    const rpm = await screen.findByRole("heading", { name: "Remote path mappings" });

    expect(dc.compareDocumentPosition(engine) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(engine.compareDocumentPosition(seeding) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(seeding.compareDocumentPosition(rpm) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(dc.compareDocumentPosition(rpm) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
