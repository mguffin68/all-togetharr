import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SetupReady from "./setup/SetupReady";
import { type Handler, fakeApi, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const TMDB_SET = { key: "tmdb.api_key", value: null, secret: true, is_set: true };
const CLIENT_ENABLED = {
  id: 1,
  kind: "qbittorrent",
  base_url: "http://localhost:8080",
  username: "admin",
  has_password: true,
  category: "all-togetharr",
  enabled: true,
};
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
    "GET /api/v1/indexers": () => json([INDEXER_ENABLED]),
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

function Probe({ name }: { name: string }) {
  return <p>{name}</p>;
}

function renderReady(
  handlers: Record<string, Handler> = {},
  options: { initialSetupState?: string | null } = {},
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  if (options.initialSetupState !== null) {
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      name: "alice",
      role: "admin",
      setup_state: options.initialSetupState ?? "guide",
    });
  }
  const api = fakeApi({ ...baseHandlers(), ...handlers });
  render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <MemoryRouter initialEntries={["/setup/ready"]}>
          <Routes>
            <Route path="/setup/ready" element={<SetupReady onLogout={vi.fn()} />} />
            <Route path="/" element={<HomeProbe />} />
            <Route path="/movies/add" element={<Probe name="Add movie page" />} />
            <Route path="/movies/import" element={<Probe name="Import movies page" />} />
            <Route path="/series/import" element={<Probe name="Import series page" />} />
          </Routes>
          <LocationProbe />
        </MemoryRouter>
      </ThemeProvider>
    </QueryClientProvider>,
  );
  return { api, queryClient };
}

function locationText() {
  return screen.getByTestId("location").textContent;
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
});

describe("SetupReady content", () => {
  it("shows All set with the first-arrival text, actions and links when all four required steps are done", async () => {
    renderReady();

    expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
    expect(
      screen.getByText(
        "TMDB, downloads, indexers and folders are connected. Time for the first arrival.",
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Almost there" })).toBeNull();

    expect(screen.getByRole("button", { name: "Go to Home" })).toBeTruthy();
    const add = screen.getByRole("link", { name: "Add your first movie" });
    expect(add.getAttribute("href")).toBe("/movies/add");

    expect(
      screen.getByText(/Already have movies or series on disk\?/),
    ).toBeTruthy();
    const imports = screen.getByRole("link", { name: "Import movies" });
    expect(imports.getAttribute("href")).toBe("/movies/import");
    const series = screen.getByRole("link", { name: "Import series" });
    expect(series.getAttribute("href")).toBe("/series/import");

    const later = screen.getByText("Later, in Settings: Users, Requests, Notifications.");
    expect(later.closest("a")).toBeNull();
    expect(screen.queryByRole("link", { name: /Users, Requests, Notifications/ })).toBeNull();

    expect(screen.getByRole("heading", { level: 1, name: "Set up All-Togetharr" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    const heading = screen.getByRole("heading", { level: 2, name: "All set" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
  });

  it("shows Almost there with the unfinished required steps and only Go to Home", async () => {
    renderReady({
      "GET /api/v1/indexers": () => json([]),
      "GET /api/v1/root-folders": () => json(ROOT_EMPTY),
    });

    expect(await screen.findByRole("heading", { level: 2, name: "Almost there" })).toBeTruthy();
    expect(screen.getByText("Still to do: Indexers, Root folders.")).toBeTruthy();
    expect(screen.getByText("They wait for you on Home.")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "All set" })).toBeNull();
    expect(screen.getByRole("button", { name: "Go to Home" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Add your first movie" })).toBeNull();
    expect(screen.getByRole("link", { name: "Import movies" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Import series" })).toBeTruthy();
    const heading = screen.getByRole("heading", { level: 2, name: "Almost there" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
  });

  it("does not count the optional media server as still to do", async () => {
    renderReady({
      "GET /api/v1/media-server/servers": () =>
        json([
          {
            id: 1,
            kind: "jellyfin",
            base_url: "http://localhost:8096",
            has_api_key: true,
            enabled: false,
            path_mappings: [],
            public_url: null,
            is_active: false,
            native_url: null,
          },
        ]),
    });

    expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
    expect(screen.queryByText(/Still to do/)).toBeNull();
  });

  it("lists only the unfinished required steps in order", async () => {
    renderReady({
      "GET /api/v1/download-client": () => json({ detail: "not found" }, 404),
      "GET /api/v1/indexers": () => json([]),
    });

    await screen.findByRole("heading", { level: 2, name: "Almost there" });
    const panel = screen.getByRole("heading", { level: 2, name: "Almost there" }).closest("section")!;
    expect(within(panel).getByText("Still to do: Download client, Indexers.")).toBeTruthy();
    expect(within(panel).queryByText(/TMDB|Root folders/)).toBeNull();
  });
});

describe("SetupReady leaving", () => {
  const actions: Array<{
    name: string;
    role: "button" | "link";
    path: string;
    page: string;
  }> = [
    { name: "Go to Home", role: "button", path: "/", page: "Home page" },
    { name: "Add your first movie", role: "link", path: "/movies/add", page: "Add movie page" },
    { name: "Import movies", role: "link", path: "/movies/import", page: "Import movies page" },
    { name: "Import series", role: "link", path: "/series/import", page: "Import series page" },
  ];

  it.each(actions)(
    "$name saves done first, then navigates to $path when all four required steps are done",
    async ({ name, role, path, page }) => {
      const gate = deferred<Response>();
      const { api } = renderReady({
        "PUT /api/v1/setup": () => gate.promise,
      });
      await screen.findByRole("heading", { level: 2, name: "All set" });

      await userEvent.click(screen.getByRole(role, { name }));

      const put = api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup");
      expect(put?.body).toEqual({ state: "done" });
      expect(locationText()).toBe("/setup/ready");
      expect(screen.queryByText(page)).toBeNull();

      await act(async () => {
        gate.resolve(json({ state: "done" }));
      });

      expect(await screen.findByText(page)).toBeTruthy();
      expect(locationText()).toBe(path);
      if (path === "/") {
        expect(screen.getByTestId("home-setup-state").textContent).toBe("none");
      }
    },
  );

  it("saves checklist when a required step is unfinished, and Home sees checklist", async () => {
    const gate = deferred<Response>();
    const { api } = renderReady({
      "GET /api/v1/root-folders": () => json(ROOT_EMPTY),
      "PUT /api/v1/setup": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "Almost there" });

    await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

    expect(
      api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
    ).toEqual({ state: "checklist" });
    expect(locationText()).toBe("/setup/ready");

    await act(async () => {
      gate.resolve(json({ state: "checklist" }));
    });

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(screen.getByTestId("home-setup-state").textContent).toBe("checklist");
  });

  it("Import movies and Import series save checklist first when unfinished", async () => {
    for (const { name, path } of [
      { name: "Import movies", path: "/movies/import" },
      { name: "Import series", path: "/series/import" },
    ]) {
      const { api } = renderReady({
        "GET /api/v1/indexers": () => json([]),
        "PUT /api/v1/setup": () => json({ state: "checklist" }),
      });
      await screen.findByRole("heading", { level: 2, name: "Almost there" });
      await userEvent.click(screen.getByRole("link", { name }));
      await waitFor(() => expect(locationText()).toBe(path));
      expect(
        api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
      ).toEqual({ state: "checklist" });
      cleanup();
    }
  });

  it("stays on the last screen and says Couldn't save. Try again. when saving fails", async () => {
    const { api } = renderReady({
      "PUT /api/v1/setup": () => json({ detail: "boom" }, 500),
    });
    await screen.findByRole("heading", { level: 2, name: "All set" });

    await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/ready");
    expect(screen.queryByText("Home page")).toBeNull();
    expect(api.calls.filter((c) => c.method === "PUT")).toHaveLength(1);
  });

  it.each([
    ["guide", { state: "guide" }],
    ["an empty body", {}],
  ])("stays on the last screen with the save error when the server answers %s", async (_label, body) => {
    const { api, queryClient } = renderReady({
      "PUT /api/v1/setup": () => json(body),
    });
    await screen.findByRole("heading", { level: 2, name: "All set" });

    await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/ready");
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

  it("sends one save for a double click", async () => {
    const gate = deferred<Response>();
    const { api } = renderReady({
      "PUT /api/v1/setup": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "All set" });
    const button = screen.getByRole("button", { name: "Go to Home" });

    await userEvent.dblClick(button);
    await userEvent.click(button);

    expect(api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup")).toHaveLength(1);

    await act(async () => {
      gate.resolve(json({ state: "done" }));
    });
    await screen.findByText("Home page");
  });

  it.each(actions)(
    "$name leaves for $path after Sign out when all four required steps are done",
    async ({ name, role, path, page }) => {
      const { api } = renderReady({
        "PUT /api/v1/setup": () => json({ state: "done" }),
      });
      await screen.findByRole("heading", { level: 2, name: "All set" });

      await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
      await userEvent.click(screen.getByRole(role, { name }));

      expect(await screen.findByText(page)).toBeTruthy();
      expect(locationText()).toBe(path);
      expect(
        api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
      ).toHaveLength(1);
    },
  );

  it("leaves for Import movies after Sign out when a required step is unfinished", async () => {
    const { api } = renderReady({
      "GET /api/v1/root-folders": () => json(ROOT_EMPTY),
      "PUT /api/v1/setup": () => json({ state: "checklist" }),
    });
    await screen.findByRole("heading", { level: 2, name: "Almost there" });

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await userEvent.click(screen.getByRole("link", { name: "Import movies" }));

    expect(await screen.findByText("Import movies page")).toBeTruthy();
    expect(locationText()).toBe("/movies/import");
    expect(
      api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
    ).toEqual({ state: "checklist" });
  });

  it("sends one save for a double click on Go to Home after Sign out", async () => {
    const gate = deferred<Response>();
    const { api } = renderReady({
      "PUT /api/v1/setup": () => gate.promise,
    });
    await screen.findByRole("heading", { level: 2, name: "All set" });

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    const button = screen.getByRole("button", { name: "Go to Home" });
    await userEvent.dblClick(button);
    await userEvent.click(button);

    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
    expect(locationText()).toBe("/setup/ready");

    await act(async () => {
      gate.resolve(json({ state: "done" }));
    });

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(1);
  });

  it("works on the next click after a failed save on the last screen following Sign out", async () => {
    let fail = true;
    const { api } = renderReady({
      "PUT /api/v1/setup": () =>
        fail ? json({ detail: "boom" }, 500) : json({ state: "done" }),
    });
    await screen.findByRole("heading", { level: 2, name: "All set" });

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/ready");
    expect(screen.queryByText("Home page")).toBeNull();

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

    expect(await screen.findByText("Home page")).toBeTruthy();
    expect(locationText()).toBe("/");
    expect(
      api.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/setup"),
    ).toHaveLength(2);
  });
});

describe("SetupReady step load errors", () => {
  it("shows the steps error with Retry when there is no earlier answer, and Retry recovers", async () => {
    let fail = true;
    renderReady({
      "GET /api/v1/settings/tmdb.api_key": () =>
        fail ? json({ detail: "boom" }, 500) : json(TMDB_SET),
    });

    expect(await screen.findByText("Couldn't load the setup steps.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2, name: "All set" })).toBeNull();
    expect(screen.queryByRole("heading", { level: 2, name: "Almost there" })).toBeNull();

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
  });

  it("shows Couldn't save. Try again. when saving fails on the steps-error screen", async () => {
    const { api } = renderReady({
      "GET /api/v1/settings/tmdb.api_key": () => json({ detail: "boom" }, 500),
      "PUT /api/v1/setup": () => json({ detail: "boom" }, 500),
    });

    expect(await screen.findByText("Couldn't load the setup steps.")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Go to Home" }));

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Couldn't save. Try again.",
    );
    expect(locationText()).toBe("/setup/ready");
    expect(
      api.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/setup")?.body,
    ).toEqual({ state: "checklist" });
  });

  it("keeps the last screen when a background refetch fails after an earlier answer", async () => {
    let fail = false;
    const { api, queryClient } = renderReady({
      "GET /api/v1/root-folders": () =>
        fail ? json({ detail: "boom" }, 500) : json(ROOT_ONE),
    });
    expect(await screen.findByRole("heading", { level: 2, name: "All set" })).toBeTruthy();

    fail = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["root-folders"] });
    });
    await waitFor(() =>
      expect(api.calls.filter((c) => c.path === "/api/v1/root-folders").length).toBeGreaterThan(1),
    );

    expect(screen.queryByText("Couldn't load the setup steps.")).toBeNull();
    expect(screen.getByRole("heading", { level: 2, name: "All set" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Go to Home" })).toBeTruthy();
  });
});
