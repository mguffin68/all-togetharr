import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SystemPage from "./system/SystemPage";
import { fakeApi, json, type Handler } from "./test/fakeApi";

const item = (
  source: string,
  level: "warning" | "error",
  message = `${source} problem`,
  fix = `fix ${source}`,
) => ({ source, level, message, fix });

const checkEntry = (
  source: string,
  status: "error" | "warning" | "passed" | "not_set_up" | "not_needed" | "not_checked",
  problems: ReturnType<typeof item>[] = [],
  detail: string | null = null,
  name = source,
  description = `Checks ${source}.`,
) => ({ source, name, description, status, detail, problems });

function makeApi(opts: Partial<Record<string, Handler>> = {}) {
  return fakeApi({
    "GET /api/health": () => json({ status: "ok", version: "1.2.3" }),
    "GET /api/v1/health/checks": () =>
      json({ items: [], checked_at: "2026-01-01T12:00:00Z" }),
    "GET /api/v1/logs": () =>
      json({ components: ["indexers"], entries: [] }),
    "GET /api/v1/history": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/blocklist": () =>
      json({ items: [], total: 0, page: 1, page_size: 50 }),
    "GET /api/v1/sessions": () =>
      json({ configured: true, items: [] }),
    ...opts,
  });
}

async function openSection(name: string) {
  await userEvent.click(screen.getByRole("button", { name: new RegExp(`^${name}`) }));
}

function renderSystem(role: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <SystemPage role={role} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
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

describe("SystemPage health panel", () => {
  it("renders rows with level tags, message and fix", async () => {
    makeApi({
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            item("indexers", "error", "Indexer down", "Check the indexer."),
            item("media_server", "warning", "Jellyfin slow", "Check Jellyfin."),
          ],
          checks: [
            checkEntry(
              "indexers",
              "error",
              [item("indexers", "error", "Indexer down", "Check the indexer.")],
              null,
              "Indexers",
              "Checks that at least one indexer is enabled.",
            ),
            checkEntry(
              "media_server",
              "warning",
              [item("media_server", "warning", "Jellyfin slow", "Check Jellyfin.")],
              null,
              "Media server",
              "Checks that the last contact with the active server worked.",
            ),
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    renderSystem("admin");

    expect(await screen.findByText("Indexer down")).toBeTruthy();
    const healthPanel = screen.getByRole("heading", { name: "Health" }).closest(".panel")! as HTMLElement;
    expect(healthPanel).toBeTruthy();
    expect(healthPanel.querySelector('.issue-tag--error')).toBeTruthy();
    const health = within(healthPanel);
    expect(health.getByText("Check the indexer.")).toBeTruthy();
    expect(health.getByText("Warning")).toBeTruthy();
    expect(health.getByText("Jellyfin slow")).toBeTruthy();
    expect(health.getByText("Check Jellyfin.")).toBeTruthy();
  });

  it("shows settings links per source to admins", async () => {
    makeApi({
      "GET /api/v1/health/checks": () =>
        json({
          items: [
            item("indexers", "error"),
            item("download_client", "warning"),
            item("root_folders", "error"),
            item("hardlinks", "warning"),
            item("media_server", "error"),
          ],
          checks: [
            checkEntry("indexers", "error", [item("indexers", "error")]),
            checkEntry("download_client", "warning", [item("download_client", "warning")]),
            checkEntry("root_folders", "error", [item("root_folders", "error")]),
            checkEntry("hardlinks", "warning", [item("hardlinks", "warning")]),
            checkEntry("media_server", "error", [item("media_server", "error")]),
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    renderSystem("admin");

    const links = await screen.findAllByRole("link", { name: "Settings" });
    const hrefs = links.map((l) => l.getAttribute("href"));
    expect(hrefs).toContain("/settings/indexers");
    expect(hrefs).toContain("/settings/download-client");
    expect(hrefs).toContain("/settings/media");
    expect(hrefs).toContain("/settings/media-server");
    expect(hrefs.filter((h) => h === "/settings/media")).toHaveLength(2);
  });

  it("shows no settings links to viewers and managers", async () => {
    makeApi({
      "GET /api/v1/health/checks": () =>
        json({
          items: [item("indexers", "error"), item("media_server", "warning")],
          checks: [
            checkEntry("indexers", "error", [item("indexers", "error")]),
            checkEntry("media_server", "warning", [item("media_server", "warning")]),
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });

    for (const role of ["viewer", "manager"]) {
      cleanup();
      renderSystem(role);
      expect(await screen.findByText("indexers problem")).toBeTruthy();
      expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
    }
  });

  it("shows the empty state when there are no items", async () => {
    makeApi();
    renderSystem("admin");

    expect(await screen.findByText("No problems found.")).toBeTruthy();
  });

  it("shows the checked time and refetches with refresh=true on Check again", async () => {
    const { calls } = makeApi({
      "GET /api/v1/health/checks": () =>
        json({
          items: [item("indexers", "error")],
          checks: [checkEntry("indexers", "error", [item("indexers", "error")])],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    renderSystem("admin");

    expect(await screen.findByText(/Checked /)).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => {
      const refreshCalls = calls.filter(
        (c) => c.path === "/api/v1/health/checks" && c.search.get("refresh") === "true",
      );
      expect(refreshCalls).toHaveLength(1);
    });
  });

  it("shows one row per check in API order for problem, passed and grey checks", async () => {
    makeApi({
      "GET /api/v1/health/checks": () =>
        json({
          items: [item("indexers", "error", "Indexer down", "Check the indexer.")],
          checks: [
            checkEntry(
              "indexers",
              "error",
              [item("indexers", "error", "Indexer down", "Check the indexer.")],
              null,
              "Indexers",
              "Checks that at least one is enabled and that none was paused or failing at its last contact.",
            ),
            checkEntry(
              "download_client",
              "passed",
              [],
              null,
              "Download client",
              "Checks that one is set up and enabled, and that the last contact with it worked.",
            ),
            checkEntry(
              "flaresolverr",
              "not_set_up",
              [],
              "No FlareSolverr address is saved.",
              "FlareSolverr",
              "Checks that it can be reached at its saved address.",
            ),
          ],
          checked_at: "2026-01-01T12:00:00Z",
        }),
    });
    renderSystem("admin");

    expect(await screen.findByText("Indexer down")).toBeTruthy();
    const healthPanel = screen.getByRole("heading", { name: "Health" }).closest(".panel")! as HTMLElement;
    const health = within(healthPanel);
    const rows = health.getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0].textContent).toContain("Indexers");
    expect(rows[0].textContent).toContain("Indexer down");
    expect(rows[1].textContent).toContain("Download client");
    expect(rows[1].textContent).toContain("Passed");
    expect(rows[2].textContent).toContain("FlareSolverr");
    expect(rows[2].textContent).toContain("Not set up");
    expect(rows[2].textContent).toContain("No FlareSolverr address is saved.");
    expect(health.getByText(/Checked /)).toBeTruthy();
    expect(health.getByRole("button", { name: "Check again" })).toBeTruthy();
    expect(health.queryByText("No problems found.")).toBeNull();
  });

  it("Check again replaces the rows with the new response", async () => {
    makeApi({
      "GET /api/v1/health/checks": (req) => {
        if (req.search.get("refresh") === "true") {
          return json({
            items: [item("indexers", "error", "Indexer down", "Check the indexer.")],
            checks: [
              checkEntry(
                "indexers",
                "error",
                [item("indexers", "error", "Indexer down", "Check the indexer.")],
                null,
                "Indexers",
                "Checks that at least one is enabled.",
              ),
            ],
            checked_at: "2026-01-01T13:00:00Z",
          });
        }
        return json({
          items: [],
          checks: [
            checkEntry("tmdb", "passed", [], null, "TMDB", "Checks that an API key is saved."),
          ],
          checked_at: "2026-01-01T12:00:00Z",
        });
      },
    });
    renderSystem("admin");

    expect(await screen.findByText("TMDB")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => {
      expect(screen.getByText("Indexer down")).toBeTruthy();
    });
    const healthPanel = screen.getByRole("heading", { name: "Health" }).closest(".panel")! as HTMLElement;
    const health = within(healthPanel);
    expect(health.queryByText("TMDB")).toBeNull();
    expect(health.queryByText("No problems found.")).toBeNull();
  });

  it("shows Checking... and disables the button while refreshing", async () => {
    let resolveRefresh: (r: Response) => void = () => {};
    makeApi({
      "GET /api/v1/health/checks": (req) => {
        if (req.search.get("refresh") === "true") {
          return new Promise((res) => {
            resolveRefresh = res;
          }) as Promise<Response>;
        }
        return json({ items: [], checked_at: "2026-01-01T12:00:00Z" });
      },
    });
    renderSystem("admin");

    const button = await screen.findByRole("button", { name: "Check again" });
    await userEvent.click(button);

    const checking = await screen.findByRole("button", { name: "Checking..." });
    expect(checking).toHaveProperty("disabled", true);

    resolveRefresh(json({ items: [], checked_at: "2026-01-01T12:00:00Z" }));
    await waitFor(() => {
      return screen.getByRole("button", { name: "Check again" });
    });
  });

  it("shows an alert on API error", async () => {
    makeApi({
      "GET /api/v1/health/checks": () => json({ detail: "boom" }, 500),
    });
    renderSystem("admin");

    expect(await screen.findByRole("alert")).toBeTruthy();
  });

  it("shows loading text while pending", async () => {
    makeApi({
      "GET /api/v1/health/checks": () => new Promise(() => {}) as Promise<Response>,
    });
    renderSystem("admin");

    expect(screen.getByText("Loading...")).toBeTruthy();
  });
});

describe("SystemPage about panel", () => {
  it("shows the version and API online", async () => {
    makeApi();
    renderSystem("admin");

    await openSection("About");
    expect(await screen.findByText("Version 1.2.3")).toBeTruthy();
    expect(await screen.findByText("API online")).toBeTruthy();
  });

  it("shows API offline when the health check fails", async () => {
    makeApi({
      "GET /api/health": () => json({ status: "ok", version: "1.2.3" }, 503),
    });
    renderSystem("admin");

    await openSection("About");
    const aboutPanel = screen.getByRole("heading", { name: "About" }).closest(".panel")! as HTMLElement;
    const about = within(aboutPanel);
    expect(await about.findByText("API offline")).toBeTruthy();
  });

  it("shows the build commit when present", async () => {
    makeApi({
      "GET /api/health": () =>
        json({ status: "ok", version: "1.2.3", commit: "abc1234" }),
    });
    renderSystem("admin");

    await openSection("About");
    expect(await screen.findByText("Build abc1234")).toBeTruthy();
  });

  it("shows 'Build dev' when commit is null", async () => {
    makeApi({
      "GET /api/health": () =>
        json({ status: "ok", version: "1.2.3", commit: null }),
    });
    renderSystem("admin");

    await openSection("About");
    expect(await screen.findByText("Build dev")).toBeTruthy();
  });

  it("shows 'Build dev' when commit key is missing", async () => {
    makeApi({
      "GET /api/health": () =>
        json({ status: "ok", version: "1.2.3" }),
    });
    renderSystem("admin");

    await openSection("About");
    expect(await screen.findByText("Build dev")).toBeTruthy();
  });

  it("shows the copyright sentence and license, source and third-party links", async () => {
    makeApi();
    renderSystem("admin");

    await openSection("About");
    const aboutPanel = screen.getByRole("heading", { name: "About" }).closest(".panel")! as HTMLElement;
    const about = within(aboutPanel);

    expect(
      about.getByText(
        "Copyright © 2026 Mike Guffin. Free software: you may redistribute it under the GNU GPL version 3, with no warranty.",
      ),
    ).toBeTruthy();

    const license = about.getByRole("link", { name: "License" });
    expect(license.getAttribute("href")).toBe(
      "https://github.com/mguffin68/all-togetharr/blob/main/LICENSE",
    );
    expect(license.getAttribute("target")).toBe("_blank");
    expect(license.getAttribute("rel")).toBe("noreferrer");
    expect(license.className).toContain("link");

    const sourceCode = about.getByRole("link", { name: "Source code" });
    expect(sourceCode.getAttribute("href")).toBe("https://github.com/mguffin68/all-togetharr");
    expect(sourceCode.getAttribute("target")).toBe("_blank");
    expect(sourceCode.getAttribute("rel")).toBe("noreferrer");
    expect(sourceCode.className).toContain("link");

    const thirdParty = about.getByRole("link", { name: "Third-party licenses" });
    expect(thirdParty.getAttribute("href")).toBe("/third-party-licenses.txt");
    expect(thirdParty.getAttribute("target")).toBe("_blank");
    expect(thirdParty.getAttribute("rel")).toBe("noreferrer");
    expect(thirdParty.className).toContain("link");
  });

  it("shows the TMDB sentence and logo", async () => {
    makeApi();
    renderSystem("admin");

    await openSection("About");
    const aboutPanel = screen.getByRole("heading", { name: "About" }).closest(".panel")! as HTMLElement;
    const about = within(aboutPanel);

    expect(
      about.getByText("This product uses the TMDB API but is not endorsed or certified by TMDB."),
    ).toBeTruthy();
    expect(about.getByRole("img", { name: "TMDB" })).toBeTruthy();
  });

  it("still shows the copyright, links, TMDB sentence and logo when health answers 503", async () => {
    makeApi({
      "GET /api/health": () => json({ status: "ok", version: "1.2.3" }, 503),
    });
    renderSystem("admin");

    await openSection("About");
    const aboutPanel = screen.getByRole("heading", { name: "About" }).closest(".panel")! as HTMLElement;
    const about = within(aboutPanel);

    expect(
      about.getByText(
        "Copyright © 2026 Mike Guffin. Free software: you may redistribute it under the GNU GPL version 3, with no warranty.",
      ),
    ).toBeTruthy();
    expect(about.getByRole("link", { name: "License" }).getAttribute("href")).toBe(
      "https://github.com/mguffin68/all-togetharr/blob/main/LICENSE",
    );
    expect(about.getByRole("link", { name: "Source code" }).getAttribute("href")).toBe(
      "https://github.com/mguffin68/all-togetharr",
    );
    expect(about.getByRole("link", { name: "Third-party licenses" }).getAttribute("href")).toBe(
      "/third-party-licenses.txt",
    );
    expect(
      about.getByText("This product uses the TMDB API but is not endorsed or certified by TMDB."),
    ).toBeTruthy();
    expect(about.getByRole("img", { name: "TMDB" })).toBeTruthy();
  });
});

describe("SystemPage logs panel", () => {
  it("shows the Logs panel for admins", async () => {
    makeApi();
    renderSystem("admin");

    expect(await screen.findByRole("heading", { name: "Logs" })).toBeTruthy();
  });

  it("hides the Logs panel for managers", async () => {
    makeApi();
    renderSystem("manager");

    expect(
      screen.queryByRole("heading", { name: "Logs" }),
    ).toBeNull();
  });

  it("hides the Logs panel for viewers", async () => {
    makeApi();
    renderSystem("viewer");

    expect(
      screen.queryByRole("heading", { name: "Logs" }),
    ).toBeNull();
  });
});

describe("SystemPage sections", () => {
  it("renders Health, About, Logs and Activity as real headings for admins", async () => {
    makeApi();
    renderSystem("admin");

    expect(await screen.findByRole("heading", { name: "Health" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "About" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Logs" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Activity" })).toBeTruthy();
  });

  it("renders Health, About and Activity for managers (no Logs)", async () => {
    makeApi();
    renderSystem("manager");

    expect(await screen.findByRole("heading", { name: "Health" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "About" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Activity" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Logs" })).toBeNull();
  });

  it("opens Health by default and closes About, Logs and Activity", async () => {
    makeApi();
    renderSystem("admin");

    expect(screen.getByRole("button", { name: /Health/ }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /About/ }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("button", { name: /Logs/ }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("button", { name: /Activity/ }).getAttribute("aria-expanded")).toBe("false");
  });

  it("persists open/closed state per id across remounts", async () => {
    makeApi();
    const { unmount } = renderSystem("admin");

    const activityBtn = screen.getByRole("button", { name: /Activity/ });
    await userEvent.click(activityBtn);
    expect(activityBtn.getAttribute("aria-expanded")).toBe("true");

    unmount();

    renderSystem("admin");
    expect(screen.getByRole("button", { name: /Activity/ }).getAttribute("aria-expanded")).toBe("true");
  });

  it("toggles a section with Enter and Space keys", async () => {
    makeApi();
    renderSystem("admin");

    const aboutBtn = screen.getByRole("button", { name: /About/ });
    aboutBtn.focus();
    await userEvent.keyboard("{Enter}");
    expect(aboutBtn.getAttribute("aria-expanded")).toBe("true");
    await userEvent.keyboard(" ");
    expect(aboutBtn.getAttribute("aria-expanded")).toBe("false");
  });

  it("issues no Logs or Activity requests while collapsed, and fires them on open", async () => {
    const { calls } = makeApi();
    renderSystem("admin");

    // Health settles at page level; Logs and Activity stay silent.
    await screen.findByText("No problems found.");
    expect(calls.some((c) => c.path === "/api/v1/logs")).toBe(false);
    expect(calls.some((c) => c.path === "/api/v1/history")).toBe(false);
    expect(calls.some((c) => c.path === "/api/v1/blocklist")).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: /Activity/ }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/history")).toBe(true));

    await userEvent.click(screen.getByRole("button", { name: /Logs/ }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/logs")).toBe(true));
  });

  it("renders the Activity tabs and History tab inside the Activity section", async () => {
    makeApi();
    renderSystem("admin");

    await userEvent.click(screen.getByRole("button", { name: /Activity/ }));

    expect(await screen.findByRole("tab", { name: "History" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Blocklist" })).toBeTruthy();
    expect(await screen.findByText("No activity yet.")).toBeTruthy();
  });
});
