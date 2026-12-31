import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SetupPage from "./setup/SetupPage";
import { type Handler, fakeApi, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const TMDB_SET = { key: "tmdb.api_key", value: null, secret: true, is_set: true };
const TMDB_NOT_SET = { key: "tmdb.api_key", value: null, secret: true, is_set: false };
const CLIENT_ENABLED = {
  id: 1,
  kind: "qbittorrent",
  base_url: "http://localhost:8080",
  username: "admin",
  has_password: true,
  category: "all-togetharr",
  enabled: true,
};
const CLIENT_EMBEDDED = {
  ...CLIENT_ENABLED,
  kind: "embedded",
  base_url: "http://engine:8081",
  username: "",
};
const CLIENT_DISABLED = { ...CLIENT_ENABLED, enabled: false };
const INDEXER_ENABLED = {
  id: 1,
  name: "Indexer",
  base_url: "http://tracker",
  has_api_key: true,
  categories: [2000],
  priority: 25,
  enabled: true,
  last_success_at: null,
  last_error_kind: null,
  consecutive_failures: 0,
  query_limit_per_day: null,
  grab_limit_per_day: null,
  disabled_until: null,
};
const ROOT_ONE = {
  items: [{ id: 1, path: "/data/media/movies", accessible: true, free_space: null, total_space: null }],
};
const ROOT_EMPTY = { items: [] };

function baseHandlers(): Record<string, Handler> {
  return {
    "GET /api/v1/settings/tmdb.api_key": () => json(TMDB_SET),
    "GET /api/v1/download-client": () => json(CLIENT_ENABLED),
    "GET /api/v1/download-client/engine-token": () => json({ available: false }),
    "GET /api/v1/remote-path-mappings": () => json([]),
    "GET /api/v1/indexers": () => json([INDEXER_ENABLED]),
    "GET /api/v1/indexers/stats": () => json({ days: 7, items: [] }),
    "GET /api/v1/settings/indexers.flaresolverr_url": () =>
      json({ key: "indexers.flaresolverr_url", value: null, secret: false, is_set: false }),
    "GET /api/v1/root-folders": () => json(ROOT_ONE),
    "GET /api/v1/media-server/servers": () => json([]),
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function LocationProbe() {
  return <div data-testid="location">{useLocation().pathname}</div>;
}

function HomeProbe() {
  const qc = useQueryClient();
  const me = qc.getQueryData<{ setup_state?: string } | null>(["auth-me"]);
  return (
    <div>
      <p>Home page</p>
      <div data-testid="home-setup-state">{me?.setup_state ?? "none"}</div>
    </div>
  );
}

function renderSetup(
  initialEntry: string,
  handlers: Record<string, Handler> = {},
  options: { onLogout?: () => void; queryClient?: QueryClient } = {},
) {
  const queryClient =
    options.queryClient ??
    new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
  const api = fakeApi({ ...baseHandlers(), ...handlers });
  const onLogout = options.onLogout ?? vi.fn();
  const result = render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <MemoryRouter initialEntries={[initialEntry]}>
          <Routes>
            <Route path="/setup" element={<SetupPage onLogout={onLogout} />} />
            <Route path="/setup/:step" element={<SetupPage onLogout={onLogout} />} />
            <Route path="/" element={<HomeProbe />} />
          </Routes>
          <LocationProbe />
        </MemoryRouter>
      </ThemeProvider>
    </QueryClientProvider>,
  );
  return { ...result, api, queryClient, onLogout };
}

function locationText() {
  return screen.getByTestId("location").textContent;
}

const NOT_DONE_HANDLERS: Record<string, Record<string, Handler>> = {
  tmdb: { "GET /api/v1/settings/tmdb.api_key": () => json(TMDB_NOT_SET) },
  "download-client": { "GET /api/v1/download-client": () => json(CLIENT_DISABLED) },
  indexers: { "GET /api/v1/indexers": () => json([]) },
  "root-folders": { "GET /api/v1/root-folders": () => json(ROOT_EMPTY) },
  "media-server": { "GET /api/v1/media-server/servers": () => json([]) },
};

const STEP_COPY: Array<{
  id: string;
  number: number;
  title: string;
  intro: string;
  line: string;
  hasSkip: boolean;
  hasBack: boolean;
}> = [
  {
    id: "tmdb",
    number: 2,
    title: "TMDB key",
    intro: "TMDB supplies the titles, posters and release dates.",
    line: "Save a key to continue, or skip this step for now.",
    hasSkip: true,
    hasBack: false,
  },
  {
    id: "download-client",
    number: 3,
    title: "Download client",
    intro:
      "This is what downloads your files. The built-in engine is already running next to the app if you used the example compose file.",
    line: "Save a download client to continue, or skip this step for now.",
    hasSkip: true,
    hasBack: true,
  },
  {
    id: "indexers",
    number: 4,
    title: "Indexers",
    intro: "Indexers are the sites the app searches for releases. One is enough to start.",
    line: "Add an indexer to continue, or skip this step for now.",
    hasSkip: true,
    hasBack: true,
  },
  {
    id: "root-folders",
    number: 5,
    title: "Root folders",
    intro:
      "Root folders are where your movies and series end up. Use the path as this container sees it. With the example compose file: /data/media/movies and /data/media/tv.",
    line: "Add a root folder to continue, or skip this step for now.",
    hasSkip: true,
    hasBack: true,
  },
  {
    id: "media-server",
    number: 6,
    title: "Media server",
    intro: "Optional. Connect Jellyfin or Silo to play titles and keep track of what you watched.",
    line: "Nothing here is needed for your first download.",
    hasSkip: false,
    hasBack: true,
  },
];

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
});

describe("SetupPage routing", () => {
  it("/setup waits for the steps, then opens the first unfinished required step", async () => {
    const gate = deferred<Response>();
    const { api } = renderSetup("/setup", {
      "GET /api/v1/settings/tmdb.api_key": () => gate.promise,
    });

    expect(locationText()).toBe("/setup");
    expect(screen.queryByRole("heading", { name: /Step \d of 6/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Finish later" })).toBeTruthy();

    await act(async () => {
      gate.resolve(json(TMDB_NOT_SET));
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    await waitFor(() => expect(locationText()).toBe("/setup/tmdb"));
    expect(api.calls.some((c) => c.path === "/api/v1/setup" && c.method === "PUT")).toBe(false);
  });

  it("/setup skips ahead to the first unfinished step when earlier ones are done", async () => {
    renderSetup("/setup", {
      "GET /api/v1/download-client": () => json(CLIENT_DISABLED),
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/download-client");
  });

  it("/setup goes to /setup/ready when all four required steps are done", async () => {
    renderSetup("/setup");

    await waitFor(() => expect(locationText()).toBe("/setup/ready"));
  });

  it("/setup/:step stays put while loading and is not replaced by the first unfinished step", async () => {
    const gate = deferred<Response>();
    renderSetup("/setup/root-folders", {
      "GET /api/v1/settings/tmdb.api_key": () => gate.promise,
    });

    expect(locationText()).toBe("/setup/root-folders");
    expect(
      screen.getByRole("heading", { level: 2, name: "Step 5 of 6: Root folders" }),
    ).toBeTruthy();

    await act(async () => {
      gate.resolve(json(TMDB_NOT_SET));
    });

    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", false));
    expect(locationText()).toBe("/setup/root-folders");
    expect(
      screen.getByRole("heading", { level: 2, name: "Step 5 of 6: Root folders" }),
    ).toBeTruthy();
  });

  it("an unknown step name goes to /setup and then to the first unfinished step", async () => {
    renderSetup("/setup/bogus", {
      "GET /api/v1/settings/tmdb.api_key": () => json(TMDB_NOT_SET),
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/tmdb");
  });
});

describe("SetupPage rail", () => {
  it("lists Admin account Done, then linked steps with Done or Optional and aria-current on the current one", async () => {
    renderSetup("/setup/download-client", {
      "GET /api/v1/root-folders": () => json(ROOT_EMPTY),
    });

    const nav = await screen.findByRole("navigation", { name: "Setup steps" });
    const adminItem = within(nav).getByText("Admin account").closest("li")!;
    expect(adminItem.textContent).toContain("Done");
    expect(within(nav).queryByRole("link", { name: /Admin account/ })).toBeNull();

    expect(within(nav).getAllByRole("link")).toHaveLength(5);
    const tmdb = within(nav).getByRole("link", { name: /TMDB key/ });
    expect(tmdb.getAttribute("href")).toBe("/setup/tmdb");
    await waitFor(() => expect(within(tmdb).getByText("Done")).toBeTruthy());

    const current = within(nav).getByRole("link", { name: /Download client/ });
    expect(current.getAttribute("href")).toBe("/setup/download-client");
    expect(current.getAttribute("aria-current")).toBe("step");
    expect(current.closest("li")?.getAttribute("aria-current")).toBe("step");

    const media = within(nav).getByRole("link", { name: /Media server/ });
    expect(media.getAttribute("href")).toBe("/setup/media-server");
    await waitFor(() => expect(within(media).getByText("Optional")).toBeTruthy());

    const rootFolders = within(nav).getByRole("link", { name: /Root folders/ });
    expect(within(rootFolders).queryByText(/Done|Optional/)).toBeNull();

    await waitFor(() =>
      expect(within(nav).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
        "1 Admin account Done",
        "2 TMDB key Done",
        "3 Download client Done",
        "4 Indexers Done",
        "5 Root folders",
        "6 Media server Optional",
      ]),
    );
  });

  it("marks the media server Done when it is active and enabled, otherwise Optional", async () => {
    const activeServer = [
      {
        id: 1,
        kind: "jellyfin",
        base_url: "http://localhost:8096",
        has_api_key: true,
        enabled: true,
        path_mappings: [],
        public_url: null,
        is_active: true,
        native_url: null,
      },
    ];
    renderSetup("/setup/indexers", {
      "GET /api/v1/media-server/servers": () => json(activeServer),
    });

    const nav = await screen.findByRole("navigation", { name: "Setup steps" });
    const media = within(nav).getByRole("link", { name: /Media server/ });
    await waitFor(() => expect(within(media).getByText("Done")).toBeTruthy());
  });
});

describe("SetupPage steps", () => {
  it("gives the step section its own class instead of sharing the rail's setup-step class", async () => {
    const { container } = renderSetup("/setup/tmdb");
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });

    const section = container.querySelector(".setup-step-body");
    expect(section?.tagName).toBe("SECTION");
    expect(section?.classList.contains("setup-step")).toBe(false);
    expect(container.querySelectorAll(".setup-step-body")).toHaveLength(1);

    const railItems = container.querySelectorAll(".setup-step-list > .setup-step");
    expect(railItems).toHaveLength(6);
    expect(container.querySelectorAll(".setup-step-list > .setup-step.setup-step-body")).toHaveLength(0);
  });

  it.each(STEP_COPY)(
    "step $number ($id) has its heading, intro, hint and buttons",
    async ({ id, number, title, intro, line, hasSkip, hasBack }) => {
      renderSetup(`/setup/${id}`, NOT_DONE_HANDLERS[id]);

      const heading = await screen.findByRole("heading", {
        level: 2,
        name: `Step ${number} of 6: ${title}`,
      });
      await waitFor(() => expect(document.activeElement).toBe(heading));
      await waitFor(() => expect(screen.getByText(line)).toBeTruthy());
      expect(screen.getByText(intro)).toBeTruthy();
      expect(screen.getByText(line)).toBeTruthy();
      if (hasBack) {
        expect(screen.getByRole("button", { name: "Back" })).toBeTruthy();
      } else {
        expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
      }
      if (hasSkip) {
        expect(screen.getByRole("button", { name: "Skip for now" })).toBeTruthy();
      } else {
        expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
      }
      expect(screen.getByRole("button", { name: "Continue" })).toBeTruthy();
    },
  );

  it("shows the Prowlarr panel in a closed section on step 4", async () => {
    renderSetup("/setup/indexers");
    await screen.findByRole("heading", { level: 2, name: "Step 4 of 6: Indexers" });

    const toggle = screen.getByRole("button", { name: "Moving from Prowlarr?" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByLabelText("Prowlarr URL")).toBeNull();

    await userEvent.click(toggle);
    expect(screen.getByRole("heading", { name: "Indexers from Prowlarr" })).toBeTruthy();
    expect(screen.getByLabelText("Prowlarr URL")).toBeTruthy();
  });

  it("shows the Radarr/Sonarr panel in a closed section on step 5", async () => {
    renderSetup("/setup/root-folders");
    await screen.findByRole("heading", { level: 2, name: "Step 5 of 6: Root folders" });

    const toggle = screen.getByRole("button", { name: "Moving from Radarr or Sonarr?" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByLabelText("Radarr URL")).toBeNull();

    await userEvent.click(toggle);
    expect(
      screen.getByRole("heading", { name: "Root folders from Radarr and Sonarr" }),
    ).toBeTruthy();
    expect(screen.getByLabelText("Radarr URL")).toBeTruthy();
  });

  it("TMDB shows its extra sentence about copying indexers and folders", async () => {
    renderSetup("/setup/tmdb");
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    expect(
      screen.getByText(
        "Coming from Radarr, Sonarr or Prowlarr? Steps 4 and 5 can copy your indexers and root folders.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Nothing here is needed for your first download.")).toBeNull();
  });

  it("moves focus to the new heading when moving between steps", async () => {
    renderSetup("/setup/download-client", {
      "GET /api/v1/settings/tmdb.api_key": () => json(TMDB_NOT_SET),
    });
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "Step 3 of 6: Download client",
    });
    await waitFor(() => expect(document.activeElement).toBe(heading));

    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    const next = await screen.findByRole("heading", {
      level: 2,
      name: "Step 2 of 6: TMDB key",
    });
    await waitFor(() => expect(document.activeElement).toBe(next));
    expect(locationText()).toBe("/setup/tmdb");
  });

  it("media server has only Continue, always enabled, and no hint line when done", async () => {
    const activeServer = [
      {
        id: 1,
        kind: "jellyfin",
        base_url: "http://localhost:8096",
        has_api_key: true,
        enabled: true,
        path_mappings: [],
        public_url: null,
        is_active: true,
        native_url: null,
      },
    ];
    renderSetup("/setup/media-server", {
      "GET /api/v1/media-server/servers": () => json(activeServer),
    });
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "Step 6 of 6: Media server",
    });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", false);
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
    await waitFor(() =>
      expect(screen.queryByText("Nothing here is needed for your first download.")).toBeNull(),
    );

    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(locationText()).toBe("/setup/ready"));
  });

  it("media server Continue is enabled while not done and says the hint line", async () => {
    renderSetup("/setup/media-server");
    await screen.findByRole("heading", { level: 2, name: "Step 6 of 6: Media server" });
    expect(
      screen.getByText("Nothing here is needed for your first download."),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", false);
  });

  it("Continue is disabled until the step is done", async () => {
    renderSetup("/setup/tmdb", {
      "GET /api/v1/settings/tmdb.api_key": () => json(TMDB_NOT_SET),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", true));
    expect(screen.getByRole("button", { name: "Continue" }).className).not.toContain("btn--primary");
  });

  it("shows Continue as the primary button once the step is done", async () => {
    renderSetup("/setup/tmdb");
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    expect(button.className).toContain("btn--primary");
    expect(screen.queryByText("Save a key to continue, or skip this step for now.")).toBeNull();
  });
});

describe("SetupPage Continue checks", () => {
  it("TMDB Continue posts the test, shows Checking… and sends one test for a double click", async () => {
    const gate = deferred<Response>();
    const { api } = renderSetup("/setup/tmdb", {
      "POST /api/v1/settings/tmdb/test": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));

    await userEvent.click(button);
    const checking = await screen.findByRole("button", { name: "Checking…" });
    expect(checking).toHaveProperty("disabled", true);
    await userEvent.click(button);
    expect(
      api.calls.filter((c) => c.method === "POST" && c.path === "/api/v1/settings/tmdb/test"),
    ).toHaveLength(1);
    expect(locationText()).toBe("/setup/tmdb");

    await act(async () => {
      gate.resolve(json({ ok: true }));
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/download-client");
  });

  it("TMDB Continue stays on the step with the rejection sentence when the test fails", async () => {
    renderSetup("/setup/tmdb", {
      "POST /api/v1/settings/tmdb/test": () => json({ ok: false, error: "unauthorized" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));

    await userEvent.click(button);

    expect(
      (await screen.findByRole("alert")).textContent,
    ).toContain("TMDB rejected this key. Save another key, or skip this step for now.");
    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", false);
  });

  it.each([
    ["a rate-limit answer", () => json({ ok: false, error: "rate_limited" })],
    ["a server error", () => json({ detail: "boom" }, 500)],
    ["a network failure", () => {
      throw new TypeError("Failed to fetch");
    }],
  ])("TMDB Continue says it couldn't reach TMDB for %s", async (_label, handler) => {
    renderSetup("/setup/tmdb", {
      "POST /api/v1/settings/tmdb/test": handler,
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));

    await userEvent.click(button);

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't reach TMDB. Try again, or skip this step for now.",
    );
    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", false);
  });

  it("clears the failed-check message when changing step", async () => {
    renderSetup("/setup/tmdb", {
      "POST /api/v1/settings/tmdb/test": () => json({ ok: false, error: "unauthorized" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    await userEvent.click(button);
    await screen.findByRole("alert");

    await userEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" });
    expect(screen.queryByRole("alert")).toBeNull();

    await userEvent.click(screen.getByRole("link", { name: /TMDB key/ }));
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("an answer arriving after leaving the step does not move the user", async () => {
    const gate = deferred<Response>();
    const { api } = renderSetup("/setup/tmdb", {
      "POST /api/v1/settings/tmdb/test": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    await userEvent.click(button);
    await screen.findByRole("button", { name: "Checking…" });

    await userEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" });

    await act(async () => {
      gate.resolve(json({ ok: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(locationText()).toBe("/setup/download-client");
    expect(
      screen.getByRole("heading", { level: 2, name: "Step 3 of 6: Download client" }),
    ).toBeTruthy();
    expect(api.calls.filter((c) => c.path === "/api/v1/settings/tmdb/test")).toHaveLength(1);
  });

  it("download client Continue posts the test and uses failureSentence with the saved client kind", async () => {
    const { api } = renderSetup("/setup/download-client", {
      "GET /api/v1/download-client": () => json(CLIENT_EMBEDDED),
      "POST /api/v1/download-client/test": () =>
        json({ ok: false, error_kind: "unauthorized", detail: "bad token" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));

    await userEvent.click(button);

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "The built-in engine rejected the login.",
    );
    expect(locationText()).toBe("/setup/download-client");
    expect(
      api.calls.filter((c) => c.method === "POST" && c.path === "/api/v1/download-client/test"),
    ).toHaveLength(1);
  });

  it("download client Continue navigates to step 4 when the test passes", async () => {
    renderSetup("/setup/download-client", {
      "POST /api/v1/download-client/test": () => json({ ok: true, version: "1.0" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" });
    const button = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    await userEvent.click(button);

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 4 of 6: Indexers" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/indexers");
  });

  it("indexers and root folders Continue navigate without any test request", async () => {
    const first = renderSetup("/setup/indexers");
    await screen.findByRole("heading", { level: 2, name: "Step 4 of 6: Indexers" });
    const continueIndexers = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(continueIndexers).toHaveProperty("disabled", false));
    await userEvent.click(continueIndexers);
    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 5 of 6: Root folders" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/root-folders");
    expect(first.api.calls.some((c) => c.method === "POST")).toBe(false);
    cleanup();

    const second = renderSetup("/setup/root-folders");
    await screen.findByRole("heading", { level: 2, name: "Step 5 of 6: Root folders" });
    const continueRoot = screen.getByRole("button", { name: "Continue" });
    await waitFor(() => expect(continueRoot).toHaveProperty("disabled", false));
    await userEvent.click(continueRoot);
    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 6 of 6: Media server" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/media-server");
    expect(second.api.calls.some((c) => c.method === "POST")).toBe(false);
  });
});

describe("SetupPage leaving", () => {
  it("Skip for now stores nothing and moves to the next step on every skippable step", async () => {
    const cases: Array<[string, string]> = [
      ["tmdb", "/setup/download-client"],
      ["download-client", "/setup/indexers"],
      ["indexers", "/setup/root-folders"],
      ["root-folders", "/setup/media-server"],
    ];
    for (const [id, next] of cases) {
      const { api, unmount } = renderSetup(`/setup/${id}`);
      await screen.findByRole("heading", { level: 2, name: /Step \d of 6/ });
      await userEvent.click(screen.getByRole("button", { name: "Skip for now" }));
      await waitFor(() => expect(locationText()).toBe(next));
      expect(api.calls.some((c) => c.path === "/api/v1/setup")).toBe(false);
      expect(api.calls.some((c) => c.method === "POST" || c.method === "PUT")).toBe(false);
      unmount();
    }
  });

  it("Finish later saves checklist only then goes Home, with the cache updated first", async () => {
    const gate = deferred<Response>();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      name: "alice",
      role: "admin",
      setup_state: "guide",
    });
    const { api } = renderSetup(
      "/setup/tmdb",
      { "PUT /api/v1/setup": () => gate.promise },
      { queryClient },
    );
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup");
    expect(put?.body).toEqual({ state: "checklist" });
    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.queryByText("Home page")).toBeNull();

    await act(async () => {
      gate.resolve(json({ state: "checklist" }));
    });

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(screen.getByTestId("home-setup-state").textContent).toBe("checklist");
  });

  it("says Couldn't save. Try again. and stays when Finish later fails", async () => {
    const { api } = renderSetup("/setup/download-client", {
      "PUT /api/v1/setup": () => json({ detail: "boom" }, 500),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" });

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/download-client");
    expect(screen.queryByText("Home page")).toBeNull();
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
  });

  it("stays on the step with Couldn't save. Try again. when the server answers an unexpected state", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      name: "alice",
      role: "admin",
      setup_state: "guide",
    });
    const { api } = renderSetup(
      "/setup/tmdb",
      { "PUT /api/v1/setup": () => json({ state: "guide" }) },
      { queryClient },
    );
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.queryByText("Home page")).toBeNull();
    expect(queryClient.getQueryData(["auth-me"])).toEqual({
      id: 1,
      name: "alice",
      role: "admin",
      setup_state: "guide",
    });
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
  });

  it("does not leave when a pending save finishes after Sign out was clicked", async () => {
    const gate = deferred<Response>();
    const { api } = renderSetup("/setup/tmdb", {
      "PUT /api/v1/setup": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
    await act(async () => {
      gate.resolve(json({ state: "checklist" }));
    });
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.queryByText("Home page")).toBeNull();
    expect(
      api.calls.some((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toBe(true);
  });

  it("Sign out is in the top bar and calls the logout callback", async () => {
    const onLogout = vi.fn();
    renderSetup("/setup/tmdb", {}, { onLogout });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);
  });

  it("leaves for Home when Finish later succeeds after Sign out", async () => {
    const { api, onLogout } = renderSetup("/setup/tmdb", {
      "PUT /api/v1/setup": () => json({ state: "checklist" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
  });

  it("leaves for Home when Finish later succeeds after Sign out and Skip for now", async () => {
    const { api, onLogout } = renderSetup("/setup/tmdb", {
      "PUT /api/v1/setup": () => json({ state: "checklist" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" }),
    ).toBeTruthy();
    expect(locationText()).toBe("/setup/download-client");

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
  });

  it("sends one save for a double click on Finish later after Sign out", async () => {
    const gate = deferred<Response>();
    const { api, onLogout } = renderSetup("/setup/tmdb", {
      "PUT /api/v1/setup": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);

    const button = screen.getByRole("button", { name: "Finish later" });
    await userEvent.dblClick(button);
    await userEvent.click(button);

    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
    expect(locationText()).toBe("/setup/tmdb");

    await act(async () => {
      gate.resolve(json({ state: "checklist" }));
    });

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
  });

  it("stays with Couldn't save. Try again. after Sign out when Finish later fails, then leaves on a retry", async () => {
    let fail = true;
    const { api, onLogout } = renderSetup("/setup/tmdb", {
      "PUT /api/v1/setup": () =>
        fail ? json({ detail: "boom" }, 500) : json({ state: "checklist" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const header = screen.getByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.queryByText("Home page")).toBeNull();

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(2);
  });
});

describe("SetupPage step load errors", () => {
  it("/setup says the steps could not be loaded with Retry, and Retry recovers", async () => {
    let fail = true;
    renderSetup("/setup", {
      "GET /api/v1/settings/tmdb.api_key": () =>
        fail ? json({ detail: "boom" }, 500) : json(TMDB_NOT_SET),
    });

    expect(await screen.findByText("Couldn't load the setup steps.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2, name: /Step 2 of 6/ })).toBeNull();

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    await waitFor(() => expect(locationText()).toBe("/setup/tmdb"));
    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
  });

  it("Finish later still works when the steps cannot be loaded", async () => {
    const { api } = renderSetup("/setup", {
      "GET /api/v1/settings/tmdb.api_key": () => json({ detail: "boom" }, 500),
      "PUT /api/v1/setup": () => json({ state: "checklist" }),
    });

    expect(await screen.findByText("Couldn't load the setup steps.")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Finish later" }));

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(
      api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
    ).toEqual({ state: "checklist" });
    await waitFor(() => expect(locationText()).toBe("/"));
  });

  it("keeps the form and the step's own error on /setup/:step when a request fails", async () => {
    renderSetup("/setup/media-server", {
      "GET /api/v1/media-server/servers": () => json({ detail: "boom" }, 500),
    });

    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "Step 6 of 6: Media server",
    });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(await screen.findByText("Couldn't load the media server settings.")).toBeTruthy();
    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
    expect(screen.getByText("Nothing here is needed for your first download.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Continue" })).toHaveProperty("disabled", false);
    expect(screen.queryByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("keeps the form and what was typed when a background refetch fails", async () => {
    let fail = false;
    const { api, queryClient } = renderSetup("/setup/media-server", {
      "GET /api/v1/media-server/servers": () =>
        fail ? json({ detail: "boom" }, 500) : json([]),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 6 of 6: Media server" });
    await screen.findByText("No server is set up.");
    const input = screen.getByLabelText("Base URL");
    await userEvent.type(input, "http://typed.example");

    fail = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["media-server", "servers"] });
    });
    await waitFor(() =>
      expect(
        api.calls.filter((c) => c.path === "/api/v1/media-server/servers").length,
      ).toBeGreaterThan(1),
    );

    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
    expect(screen.queryByText("Couldn't load the media server settings.")).toBeNull();
    expect(screen.getByLabelText("Base URL")).toHaveProperty("value", "http://typed.example");
  });

  it("keeps the TMDB form and typed key when a background refetch fails", async () => {
    let fail = false;
    const { api, queryClient } = renderSetup("/setup/tmdb", {
      "GET /api/v1/settings/tmdb.api_key": () =>
        fail ? json({ detail: "boom" }, 500) : json(TMDB_NOT_SET),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" });
    const input = await screen.findByLabelText("API key (v3)");
    await userEvent.type(input, "made-up-key");

    fail = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["settings", "tmdb.api_key"] });
    });
    await waitFor(() =>
      expect(
        api.calls.filter((c) => c.path === "/api/v1/settings/tmdb.api_key").length,
      ).toBeGreaterThan(1),
    );

    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
    expect(screen.queryByText("Couldn't load the TMDB settings.")).toBeNull();
    expect(screen.getByLabelText("API key (v3)")).toHaveProperty("value", "made-up-key");
  });

  it("keeps the download client form and typed password when a background refetch fails", async () => {
    let fail = false;
    const { api, queryClient } = renderSetup("/setup/download-client", {
      "GET /api/v1/download-client": () =>
        fail ? json({ detail: "boom" }, 500) : json(CLIENT_ENABLED),
    });
    await screen.findByRole("heading", { level: 2, name: "Step 3 of 6: Download client" });
    const input = await screen.findByLabelText("Password");
    await userEvent.type(input, "made-up-token");

    fail = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["download-client"] });
    });
    await waitFor(() =>
      expect(api.calls.filter((c) => c.path === "/api/v1/download-client").length).toBeGreaterThan(1),
    );

    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
    expect(screen.queryByText("Couldn't load the download client.")).toBeNull();
    expect(screen.getByLabelText("Password")).toHaveProperty("value", "made-up-token");
  });

  it("keeps a step with the earlier answer when a background refetch fails on /setup", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    queryClient.setQueryData(["settings", "tmdb.api_key"], TMDB_NOT_SET);
    queryClient.setQueryData(["download-client"], null);
    queryClient.setQueryData(["indexers"], []);
    queryClient.setQueryData(["root-folders"], ROOT_EMPTY);
    queryClient.setQueryData(["media-server", "servers"], []);
    const fail: Record<string, Handler> = {
      "GET /api/v1/settings/tmdb.api_key": () => json({ detail: "boom" }, 500),
      "GET /api/v1/download-client": () => json({ detail: "boom" }, 500),
      "GET /api/v1/indexers": () => json({ detail: "boom" }, 500),
      "GET /api/v1/root-folders": () => json({ detail: "boom" }, 500),
      "GET /api/v1/media-server/servers": () => json({ detail: "boom" }, 500),
    };
    const { api } = renderSetup("/setup", fail, { queryClient });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Step 2 of 6: TMDB key" }),
    ).toBeTruthy();
    await waitFor(() =>
      expect(api.calls.filter((c) => c.method === "GET").length).toBeGreaterThanOrEqual(5),
    );
    expect(locationText()).toBe("/setup/tmdb");
    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
    expect(screen.getByRole("button", { name: "Continue" })).toBeTruthy();
  });
});
