import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MemoryRouter, Route, Routes } from "react-router";

import RequestsSection from "./settings/RequestsSection";
import SettingsPage from "./settings/SettingsPage";
import { MONITOR_OPTIONS } from "./add/monitor";
import * as apiModule from "./api";

vi.mock("./api", () => ({
  fetchApi: vi.fn(),
}));

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function movieProfile(name: string, id = 1, extra: Record<string, unknown> = {}) {
  return { id, name, is_default: id === 1, ...extra };
}

function rootFolder(path: string, id = 10, extra: Record<string, unknown> = {}) {
  return { id, path, accessible: true, ...extra };
}

function defaultRoutes(): Record<string, unknown> {
  return {
    "/api/v1/requests/settings": {
      movie_quality_profile_id: 1,
      movie_root_folder_id: 10,
      series_quality_profile_id: 2,
      series_root_folder_id: 11,
      series_monitor: "all",
    },
    "/api/v1/quality-profiles": {
      items: [movieProfile("Same as title", 1), { ...movieProfile("UHQ", 2, { is_default: false }) }],
    },
    "/api/v1/root-folders": {
      items: [rootFolder("/movies", 10), rootFolder("/series", 11)],
    },
  };
}

function getFetchApiMock() {
  return vi.mocked(apiModule.fetchApi);
}

beforeEach(() => {
  localStorage.clear();
  desktopView();
  vi.mocked(apiModule.fetchApi).mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

// ── Rendering ──────────────────────────────────────────────────────

describe("Requests section rendering", () => {
  it("loads and shows saved values in selects", async () => {
    const routes = defaultRoutes();
    getFetchApiMock().mockImplementation(async (path: string) => routes[path] ?? {});

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    const movieProfileSel = await screen.findByLabelText("Movie quality profile") as HTMLSelectElement;
    expect(movieProfileSel.options[movieProfileSel.selectedIndex].value).toBe("1");
    const movieFolder = await screen.findByLabelText("Movie root folder") as HTMLSelectElement;
    expect(movieFolder.options[movieFolder.selectedIndex].value).toBe("10");
    const seriesProfile = await screen.findByLabelText("Series quality profile") as HTMLSelectElement;
    expect(seriesProfile.options[seriesProfile.selectedIndex].value).toBe("2");
    const seriesFolder = await screen.findByLabelText("Series root folder") as HTMLSelectElement;
    expect(seriesFolder.options[seriesFolder.selectedIndex].value).toBe("11");
    const seriesMonitor = await screen.findByLabelText("Series monitor") as HTMLSelectElement;
    expect(seriesMonitor.options[seriesMonitor.selectedIndex].value).toBe("all");
  });

  it('shows "Not set" for null ids', async () => {
    const nullSettings = {
      movie_quality_profile_id: null,
      movie_root_folder_id: null,
      series_quality_profile_id: null,
      series_root_folder_id: null,
      series_monitor: "all",
    };
    getFetchApiMock().mockImplementation(async (path: string) => {
      if (path === "/api/v1/requests/settings") return nullSettings;
      if (path === "/api/v1/quality-profiles") return { items: [movieProfile("Same as title", 1)] };
      if (path === "/api/v1/root-folders") return { items: [rootFolder("/movies", 10)] };
      return {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    const movieProfileSel = await screen.findByLabelText("Movie quality profile") as HTMLSelectElement;
    expect(movieProfileSel.options[movieProfileSel.selectedIndex].value).toBe("");
    const movieFolder = await screen.findByLabelText("Movie root folder") as HTMLSelectElement;
    expect(movieFolder.options[movieFolder.selectedIndex].value).toBe("");
    const seriesProfile = await screen.findByLabelText("Series quality profile") as HTMLSelectElement;
    expect(seriesProfile.options[seriesProfile.selectedIndex].value).toBe("");
    const seriesFolder = await screen.findByLabelText("Series root folder") as HTMLSelectElement;
    expect(seriesFolder.options[seriesFolder.selectedIndex].value).toBe("");
  });
});

// ── Save ────────────────────────────────────────────────────────────

describe("Save settings", () => {
  it("PUTs all five fields with numbers and shows Saved", async () => {
    let putBody: Record<string, unknown> | null = null;
    const routes = defaultRoutes();
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        putBody = JSON.parse(init.body as string);
        return routes["/api/v1/requests/settings"];
      }
      return routes[path] ?? {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByLabelText("Movie quality profile");
    const saveBtn = screen.getByRole("button", { name: "Save" });
    await userEvent.click(saveBtn);

    await waitFor(() => {
      expect(putBody).not.toBeNull();
      expect(putBody!.movie_quality_profile_id).toBe(1);
      expect(putBody!.movie_root_folder_id).toBe(10);
      expect(putBody!.series_quality_profile_id).toBe(2);
      expect(putBody!.series_root_folder_id).toBe(11);
      expect(putBody!.series_monitor).toBe("all");
    });

    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toContain("Saved.");
    });
  });

  it("sends null for Not set values", async () => {
    let putBody: Record<string, unknown> | null = null;
    const nullSettings = {
      movie_quality_profile_id: null,
      movie_root_folder_id: null,
      series_quality_profile_id: null,
      series_root_folder_id: null,
      series_monitor: "all",
    };
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        putBody = JSON.parse(init.body as string);
        return nullSettings;
      }
      if (path === "/api/v1/requests/settings") return nullSettings;
      if (path === "/api/v1/quality-profiles") return { items: [movieProfile("Same as title", 1)] };
      if (path === "/api/v1/root-folders") return { items: [rootFolder("/movies", 10)] };
      return {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByLabelText("Movie quality profile");
    const saveBtn = screen.getByRole("button", { name: "Save" });
    await userEvent.click(saveBtn);

    await waitFor(() => {
      expect(putBody).not.toBeNull();
      expect(putBody!.movie_quality_profile_id).toBeNull();
      expect(putBody!.movie_root_folder_id).toBeNull();
      expect(putBody!.series_quality_profile_id).toBeNull();
      expect(putBody!.series_root_folder_id).toBeNull();
    });
  });

  it("shows error message on failure", async () => {
    const routes = defaultRoutes();
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        throw new Error("Quality profile not found");
      }
      return routes[path] ?? {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByLabelText("Movie quality profile");
    const saveBtn = screen.getByRole("button", { name: "Save" });
    await userEvent.click(saveBtn);

    await waitFor(() => {
      expect(screen.getByText("Quality profile not found")).toBeTruthy();
    });
  });
});

// ── Draft isolation ────────────────────────────────────────────────

describe("Draft isolation from warnings", () => {
  it("change movie folder without saving, warning still reflects saved value", async () => {
    let putBody: Record<string, unknown> | null = null;
    let savedSettings: Record<string, unknown> = {
      movie_quality_profile_id: 1,
      movie_root_folder_id: null,
      series_quality_profile_id: 2,
      series_root_folder_id: 11,
      series_monitor: "all",
    };
    const savedRoutes: Record<string, unknown> = {
      "/api/v1/requests/settings": savedSettings,
      "/api/v1/quality-profiles": { items: [movieProfile("Same as title", 1)] },
      "/api/v1/root-folders": { items: [rootFolder("/movies", 10)] },
    };
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        putBody = JSON.parse(init.body as string);
        savedSettings = {
          movie_quality_profile_id: 1,
          movie_root_folder_id: 10,
          series_quality_profile_id: 2,
          series_root_folder_id: 11,
          series_monitor: "all",
        };
        savedRoutes["/api/v1/requests/settings"] = savedSettings;
        return savedSettings;
      }
      return savedRoutes[path] ?? {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByLabelText("Movie quality profile");

    // Saved setting has movie_root_folder_id=null, so warning shows
    expect(screen.getByText("Requesters can't request movies until both movie settings are set.")).toBeTruthy();

    // Change the movie folder in the draft (without saving)
    const movieFolder = await screen.findByLabelText("Movie root folder") as HTMLSelectElement;
    await userEvent.selectOptions(movieFolder, ["10"]);

    // Warning should STILL show because it uses saved settings, not draft
    expect(screen.getByText("Requesters can't request movies until both movie settings are set.")).toBeTruthy();

    // Now save
    const saveBtn = screen.getByRole("button", { name: "Save" });
    await userEvent.click(saveBtn);

    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toContain("Saved.");
    });

    // After save, warning should be gone
    expect(screen.queryByText("Requesters can't request movies until both movie settings are set.")).toBeNull();
  });
});

// ── Unready warnings ───────────────────────────────────────────────

describe("Unready warnings", () => {
  it('shows "can\'t request movies" when movie folder is null', async () => {
    const nullSettings = {
      movie_quality_profile_id: 1,
      movie_root_folder_id: null,
      series_quality_profile_id: 2,
      series_root_folder_id: 11,
      series_monitor: "all",
    };
    let savedSettings = { ...nullSettings };
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        savedSettings = JSON.parse(init.body as string);
        return savedSettings;
      }
      if (path === "/api/v1/requests/settings") return savedSettings;
      if (path === "/api/v1/quality-profiles") return { items: [movieProfile("Same as title", 1)] };
      if (path === "/api/v1/root-folders") return { items: [rootFolder("/movies", 10)] };
      return {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByText("Requesters can't request movies until both movie settings are set.");
  });

  it('shows "can\'t request series" when series profile is null', async () => {
    const nullSettings = {
      movie_quality_profile_id: 1,
      movie_root_folder_id: 10,
      series_quality_profile_id: null,
      series_root_folder_id: 11,
      series_monitor: "all",
    };
    let savedSettings = { ...nullSettings };
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        savedSettings = JSON.parse(init.body as string);
        return savedSettings;
      }
      if (path === "/api/v1/requests/settings") return savedSettings;
      if (path === "/api/v1/quality-profiles") return { items: [movieProfile("Same as title", 1)] };
      if (path === "/api/v1/root-folders") return { items: [rootFolder("/movies", 10)] };
      return {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByText("Requesters can't request series until both series settings are set.");
  });

  it("warnings go away after saving with all values set", async () => {
    let putBody: Record<string, unknown> | null = null;
    let savedSettings: Record<string, unknown> = {
      movie_quality_profile_id: null,
      movie_root_folder_id: null,
      series_quality_profile_id: null,
      series_root_folder_id: null,
      series_monitor: "all",
    };
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        putBody = JSON.parse(init.body as string);
        savedSettings = {
          movie_quality_profile_id: 1,
          movie_root_folder_id: 10,
          series_quality_profile_id: 1,
          series_root_folder_id: 10,
          series_monitor: "all",
        };
        return savedSettings;
      }
      if (path === "/api/v1/requests/settings") return savedSettings;
      if (path === "/api/v1/quality-profiles") return { items: [movieProfile("Same as title", 1)] };
      if (path === "/api/v1/root-folders") return { items: [rootFolder("/movies", 10)] };
      return {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByText("Requesters can't request movies until both movie settings are set.");
    await screen.findByText("Requesters can't request series until both series settings are set.");

    // Set all values in draft
    const movieProfileSel = await screen.findByLabelText("Movie quality profile") as HTMLSelectElement;
    await userEvent.selectOptions(movieProfileSel, ["1"]);
    const movieFolder = await screen.findByLabelText("Movie root folder") as HTMLSelectElement;
    await userEvent.selectOptions(movieFolder, ["10"]);
    const seriesProfile = await screen.findByLabelText("Series quality profile") as HTMLSelectElement;
    await userEvent.selectOptions(seriesProfile, ["1"]);
    const seriesFolder = await screen.findByLabelText("Series root folder") as HTMLSelectElement;
    await userEvent.selectOptions(seriesFolder, ["10"]);

    // Warnings should still show (draft not saved yet)
    expect(screen.getByText("Requesters can't request movies until both movie settings are set.")).toBeTruthy();
    expect(screen.getByText("Requesters can't request series until both series settings are set.")).toBeTruthy();

    // Save
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toContain("Saved.");
    });

    // After save, warnings should be gone
    expect(screen.queryByText("Requesters can't request movies until both movie settings are set.")).toBeNull();
    expect(screen.queryByText("Requesters can't request series until both series settings are set.")).toBeNull();
  });
});

// ── Profile and folder load errors ────────────────────────────────

describe("Profile and folder load errors", () => {
  it.each([
    ["/api/v1/quality-profiles", "Couldn't load quality profiles."],
    ["/api/v1/root-folders", "Couldn't load root folders."],
  ])("shows an error with Retry when %s fails, and Retry refetches it", async (failing, message) => {
    const routes = defaultRoutes();
    let fail = true;
    getFetchApiMock().mockImplementation(async (path: string) => {
      if (path === failing && fail) throw new Error("boom");
      return routes[path] ?? {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    expect(await screen.findByText(message, { exact: false })).toBeTruthy();
    const before = getFetchApiMock().mock.calls.filter(([p]) => p === failing).length;
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByLabelText("Movie quality profile")).toBeTruthy();
    const after = getFetchApiMock().mock.calls.filter(([p]) => p === failing).length;
    expect(after).toBe(before + 1);
  });
});

// ── Status line ────────────────────────────────────────────────────

describe("Status line", () => {
  it("clears Saved. when a select changes after saving", async () => {
    const routes = defaultRoutes();
    getFetchApiMock().mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/requests/settings" && init?.method === "PUT") {
        return routes["/api/v1/requests/settings"];
      }
      return routes[path] ?? {};
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <RequestsSection />
      </QueryClientProvider>,
    );

    await screen.findByLabelText("Movie quality profile");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toBe("Saved.");
    });

    await userEvent.selectOptions(screen.getByLabelText("Series monitor"), [MONITOR_OPTIONS[1].value]);
    expect(screen.getByRole("status").textContent).toBe("");
  });
});

// ── Tabs ───────────────────────────────────────────────────────────

describe("Settings tabs", () => {
  it("has a Requests tab at /settings/requests, and the other tabs still work", async () => {
    const routes: Record<string, unknown> = {
      ...defaultRoutes(),
      "/api/v1/auth/me": { id: 1, name: "alice", role: "admin", auth_source: "local", created_at: new Date().toISOString() },
      "/api/v1/users": { items: [] },
    };
    getFetchApiMock().mockImplementation(async (path: string) => routes[path] ?? { items: [] });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/settings/requests"]}>
          <Routes>
            <Route path="/settings/*" element={<SettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const tab = screen.getByRole("tab", { name: "Requests" });
    expect(tab.getAttribute("href")).toBe("/settings/requests");
    expect(await screen.findByRole("heading", { name: "Requests" })).toBeTruthy();

    await userEvent.click(screen.getByRole("tab", { name: "Users" }));
    expect(await screen.findByRole("heading", { name: "Users" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Requests" })).toBeNull();
  });
});
