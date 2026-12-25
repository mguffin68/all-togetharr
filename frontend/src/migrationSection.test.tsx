import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import MigrationSection, { ProwlarrPanel, RootFoldersPanel } from "./settings/MigrationSection";
import { type Handler, fakeApi, json } from "./test/fakeApi";

const ARR_ROUTE = "POST /api/v1/root-folders/import/arr";
const PROWLARR_ROUTE = "POST /api/v1/indexers/import/prowlarr";

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <MigrationSection />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function panel(title: string): HTMLElement {
  return screen.getByRole("heading", { name: title }).closest("section")!;
}

function buttons(section: HTMLElement) {
  const preview = within(section).getByRole("button", { name: "Preview" }) as HTMLButtonElement;
  const import_ = within(section).getByRole("button", { name: "Import" }) as HTMLButtonElement;
  return { preview, import_ };
}

function field(section: HTMLElement, label: string): HTMLInputElement {
  return within(section).getByLabelText(label);
}

let user: ReturnType<typeof userEvent.setup>;

beforeEach(() => {
  user = userEvent.setup();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("MigrationSection root folders panel", () => {
  it("disables both buttons until one app is fully filled in", async () => {
    fakeApi({});
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    const { preview, import_ } = buttons(section);
    expect(preview.disabled).toBe(true);
    expect(import_.disabled).toBe(true);

    // Radarr URL only: still disabled.
    await user.type(field(section, "Radarr URL"), "http://radarr:7878");
    expect(preview.disabled).toBe(true);
    expect(import_.disabled).toBe(true);

    // URL + key: Preview enabled, Import still disabled (no preview yet).
    await user.type(field(section, "Radarr API key"), "rk");
    expect(preview.disabled).toBe(false);
    expect(import_.disabled).toBe(true);
  });

  it("preview posts dry_run true and renders the rows", async () => {
    const api = fakeApi({
      [ARR_ROUTE]: () =>
        json({
          rows: [
            { path: "/data/movies", sources: ["radarr"], status: "add" },
            { path: "/data/movies", sources: ["radarr", "sonarr"], status: "exists" },
            { path: "/data/series", sources: ["sonarr"], status: "missing_here" },
            { path: "/data/other", sources: ["sonarr"], status: "not_writable" },
          ],
          added: [],
          errors: [],
        }),
    });
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    await user.type(field(section, "Radarr URL"), "http://radarr:7878");
    await user.type(field(section, "Radarr API key"), "rk");
    await user.type(field(section, "Sonarr URL"), "http://sonarr:8989");
    await user.type(field(section, "Sonarr API key"), "sk");
    await user.click(buttons(section).preview);

    await screen.findByText("Will be added");
    const call = api.calls.find((c) => c.path === "/api/v1/root-folders/import/arr");
    expect(call?.body).toEqual({
      apps: [
        { kind: "radarr", base_url: "http://radarr:7878", api_key: "rk" },
        { kind: "sonarr", base_url: "http://sonarr:8989", api_key: "sk" },
      ],
      dry_run: true,
    });

    const table = within(section).getByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("/data/movies");
    expect(rows[0].textContent).toContain("Will be added");
    expect(rows[1].textContent).toContain("Already here");
    // Two-source row shows "Radarr, Sonarr".
    expect(rows[1].textContent).toContain("Radarr, Sonarr");
    expect(rows[2].textContent).toContain(
      "Not found here: add it by hand with this app's path",
    );
    expect(rows[3].textContent).toContain("Not writable here");
  });

  it("preview omits an app that is only half filled", async () => {
    const api = fakeApi({
      [ARR_ROUTE]: () => json({ rows: [], added: [], errors: [] }),
    });
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    await user.type(field(section, "Radarr URL"), "http://radarr:7878");
    await user.type(field(section, "Radarr API key"), "rk");
    await user.type(field(section, "Sonarr URL"), "http://sonarr:8989");
    // Sonarr key left blank -> Sonarr omitted.
    await user.click(buttons(section).preview);
    await vi.waitFor(() => {
      expect(api.calls.length).toBe(1);
    });
    expect(api.calls[0].body).toEqual({
      apps: [{ kind: "radarr", base_url: "http://radarr:7878", api_key: "rk" }],
      dry_run: true,
    });
  });

  it("import after preview posts dry_run false, clears keys, keeps URLs", async () => {
    const api = fakeApi({
      [ARR_ROUTE]: (_req) => {
        const body = _req.body as { dry_run: boolean };
        if (body.dry_run) {
          return json({
            rows: [{ path: "/data/movies", sources: ["radarr"], status: "add" }],
            added: [],
            errors: [],
          });
        }
        return json({
          rows: [{ path: "/data/movies", sources: ["radarr"], status: "add" }],
          added: ["/data/movies"],
          errors: [],
        });
      },
    });
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    const radarrUrl = field(section, "Radarr URL");
    const radarrKey = field(section, "Radarr API key");
    await user.type(radarrUrl, "http://radarr:7878");
    await user.type(radarrKey, "rk");
    await user.click(buttons(section).preview);
    await screen.findByText("Will be added");

    await user.click(buttons(section).import_);
    await screen.findByText("Added");

    const importCall = api.calls.find(
      (c) => (c.body as { dry_run: boolean }).dry_run === false,
    );
    expect(importCall?.body).toEqual({
      apps: [{ kind: "radarr", base_url: "http://radarr:7878", api_key: "rk" }],
      dry_run: false,
    });
    // Keys cleared, URLs kept.
    expect(radarrKey.value).toBe("");
    expect(radarrUrl.value).toBe("http://radarr:7878");
  });

  it("editing an input after a preview disables Import again", async () => {
    fakeApi({
      [ARR_ROUTE]: () =>
        json({
          rows: [{ path: "/data/movies", sources: ["radarr"], status: "add" }],
          added: [],
          errors: [],
        }),
    });
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    const radarrKey = field(section, "Radarr API key");
    await user.type(field(section, "Radarr URL"), "http://radarr:7878");
    await user.type(radarrKey, "rk");
    await user.click(buttons(section).preview);
    await screen.findByText("Will be added");
    expect(buttons(section).import_.disabled).toBe(false);

    await user.type(radarrKey, "x");
    expect(buttons(section).import_.disabled).toBe(true);
  });

  it("shows one error line per app error with the right text", async () => {
    fakeApi({
      [ARR_ROUTE]: () =>
        json({
          rows: [],
          added: [],
          errors: [
            { app: "sonarr", kind: "unauthorized" },
            { app: "radarr", kind: "unreachable" },
            { app: "sonarr", kind: "bad_response" },
          ],
        }),
    });
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    await user.type(field(section, "Radarr URL"), "http://radarr:7878");
    await user.type(field(section, "Radarr API key"), "rk");
    await user.type(field(section, "Sonarr URL"), "http://sonarr:8989");
    await user.type(field(section, "Sonarr API key"), "sk");
    await user.click(buttons(section).preview);

    await screen.findByText("Sonarr rejected the API key.");
    expect(within(section).getByText("Couldn't reach Radarr.")).toBeDefined();
    expect(within(section).getByText("Sonarr sent an unexpected reply.")).toBeDefined();
  });

  it("shows a thrown ApiError message", async () => {
    fakeApi({
      [ARR_ROUTE]: () => json({ detail: "prowlarr: connection refused" }, 502),
    });
    renderSection();
    const section = panel("Root folders from Radarr and Sonarr");
    await user.type(field(section, "Radarr URL"), "http://radarr:7878");
    await user.type(field(section, "Radarr API key"), "rk");
    await user.click(buttons(section).preview);
    await screen.findByText("prowlarr: connection refused");
  });

  it("uses password inputs for API keys", () => {
    fakeApi({});
    renderSection();
    const rootSection = panel("Root folders from Radarr and Sonarr");
    const prowlarrSection = panel("Indexers from Prowlarr");
    expect(field(rootSection, "Radarr API key").type).toBe("password");
    expect(field(rootSection, "Sonarr API key").type).toBe("password");
    expect(field(prowlarrSection, "Prowlarr API key").type).toBe("password");
  });
});

describe("MigrationSection Prowlarr panel", () => {
  it("preview posts the body and shows the summary and unsupported rows", async () => {
    const api = fakeApi({
      [PROWLARR_ROUTE]: () =>
        json({
          dry_run: true,
          created: [
            { name: "Indexer A", kind: "newznab" },
            { name: "Indexer B", kind: "torznab" },
          ],
          present: ["Indexer C"],
          unsupported: [{ name: "Indexer D", reason: "no Prowlarr definition" }],
          dropped: [],
        }),
    });
    renderSection();
    const section = panel("Indexers from Prowlarr");
    const { preview, import_ } = buttons(section);
    expect(preview.disabled).toBe(true);
    expect(import_.disabled).toBe(true);

    await user.type(field(section, "Prowlarr URL"), "http://prowlarr:9696");
    expect(preview.disabled).toBe(true);
    await user.type(field(section, "Prowlarr API key"), "pk");
    expect(preview.disabled).toBe(false);
    expect(import_.disabled).toBe(true);

    await user.click(preview);
    await screen.findByText("2 to add, 1 already here, 1 not supported");
    expect(api.calls[0].body).toEqual({
      base_url: "http://prowlarr:9696",
      api_key: "pk",
      dry_run: true,
    });
    expect(within(section).getByText("Indexer D: no Prowlarr definition")).toBeDefined();
  });

  it("shows the ApiError message from a 422", async () => {
    fakeApi({
      [PROWLARR_ROUTE]: () => json({ detail: "api_key: Prowlarr rejected the key" }, 422),
    });
    renderSection();
    const section = panel("Indexers from Prowlarr");
    await user.type(field(section, "Prowlarr URL"), "http://prowlarr:9696");
    await user.type(field(section, "Prowlarr API key"), "pk");
    await user.click(buttons(section).preview);
    await screen.findByText("api_key: Prowlarr rejected the key");
  });
});

describe("MigrationSection library panel", () => {
  it("links to the movie and series import pages", () => {
    fakeApi({});
    renderSection();
    const section = panel("Library");
    const moviesLink = within(section).getByRole("link", { name: "Import movies" });
    expect(moviesLink.getAttribute("href")).toBe("/movies/import");
    expect(moviesLink.className).toContain("link");
    const seriesLink = within(section).getByRole("link", { name: "Import series" });
    expect(seriesLink.getAttribute("href")).toBe("/series/import");
    expect(seriesLink.className).toContain("link");
  });
});
describe("MigrationSection exported panels", () => {
  function renderPanel(ui: React.ReactNode) {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter>{ui}</MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it("renders the root folders import panel on its own with the same look", () => {
    fakeApi({});
    renderPanel(<RootFoldersPanel />);
    const section = panel("Root folders from Radarr and Sonarr");
    expect(section.className).toBe("panel settings-panel");
    expect(within(section).getByLabelText("Radarr URL")).toBeTruthy();
    expect(within(section).getByRole("button", { name: "Preview" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Indexers from Prowlarr" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Library" })).toBeNull();
  });

  it("renders the Prowlarr panel on its own with the same look", () => {
    fakeApi({});
    renderPanel(<ProwlarrPanel />);
    const section = panel("Indexers from Prowlarr");
    expect(section.className).toBe("panel settings-panel");
    expect(within(section).getByLabelText("Prowlarr URL")).toBeTruthy();
    expect(within(section).getByRole("button", { name: "Preview" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Root folders from Radarr and Sonarr" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Library" })).toBeNull();
  });

  it("keeps all three panels in the default section", () => {
    fakeApi({});
    renderSection();
    expect(panel("Root folders from Radarr and Sonarr")).toBeTruthy();
    expect(panel("Indexers from Prowlarr")).toBeTruthy();
    expect(panel("Library")).toBeTruthy();
  });
});
