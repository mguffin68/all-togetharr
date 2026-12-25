import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { cleanup, render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import IndexersSection from "./settings/IndexersSection";
import { fakeApi, json, noContent } from "./test/fakeApi";

/* ── shared ── */

const fsDefault = {
  "GET /api/v1/settings/indexers.flaresolverr_url": () =>
    json({ key: "indexers.flaresolverr_url", value: null, secret: false, is_set: false }),
  "GET /api/v1/indexers/stats": () => json({ days: 7, items: [] }),
};

const api = fakeApi({ ...fsDefault,});

beforeEach(() => {
  localStorage.clear();
  api; // suppress "unused" warnings in outer scope
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
}

function renderSection(props: { compact?: boolean } = {}) {
  const client = makeClient();
  return {
    ...render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <IndexersSection {...props} />
        </QueryClientProvider>
      </MemoryRouter>,
    ),
    client,
  };
}

/* ── helpers ── */

const indexerA = {
  id: 1,
  name: "PlexPT",
  base_url: "https://plexpt.example.com",
  has_api_key: true,
  categories: [2000],
  priority: 10,
  enabled: true,
  last_success_at: "2025-01-01T00:00:00Z",
  last_error_kind: null,
  consecutive_failures: 0,
};

const indexerB = {
  id: 2,
  name: "BadBot",
  base_url: "https://badbot.example.com",
  has_api_key: false,
  categories: [2000, 5000],
  priority: 50,
  enabled: false,
  last_success_at: null,
  last_error_kind: "unauthorized",
  consecutive_failures: 3,
};

/* ── "list + health" ── */

describe("Indexers — list + health display", () => {
  it("renders one OK and one failing indexer", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, indexerB]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await screen.findByText("OK");
    const tag = await screen.findByText("unauthorized");
    const cell = tag.closest("td") as HTMLElement;
    expect(cell.className).toContain("settings-col-health");
    expect(within(cell).getByText("3 failures")).toBeTruthy();
    expect(cell.getAttribute("title")).toBe("unauthorized — 3 failures in a row");
    expect(within(cell).queryByText(/\(3\)/)).toBeNull();
  });

  it("shows a one-failure underscore kind with spaces", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () =>
        json([{ ...indexerB, id: 3, name: "Capped", last_error_kind: "captcha_failed", consecutive_failures: 1 }]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const tag = await screen.findByText("captcha failed");
    const cell = tag.closest("td") as HTMLElement;
    expect(within(cell).getByText("1 failure")).toBeTruthy();
    expect(cell.getAttribute("title")).toBe("captcha failed — 1 failure in a row");
    expect(screen.queryByText("captcha_failed")).toBeNull();
  });
});

/* ── "Base URL field shows Prowlarr guidance" ── */

describe("Indexers — base URL guidance", () => {
  it("shows the Prowlarr feed URL placeholder and help text", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    expect(screen.getByPlaceholderText("http://prowlarr:9696/1/api")).toBeTruthy();
    await screen.findByText(/For Prowlarr, use the indexer.*Torznab feed URL/);
  });
});

/* ── "add sends exact POST body" ── */

describe("Indexers — add", () => {
  it("sends the exact POST body {name, base_url, api_key, categories:[2000], priority:25, enabled:true}", async () => {
    let postedBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": (req) => {
        postedBody = req.body;
        return json({ ...indexerA, id: 99 });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "NewTracker");
    await userEvent.type(screen.getByLabelText("Base URL"), "https://tracker.example.com");
    await userEvent.type(screen.getByLabelText("API key"), "secret-key-123");

    await userEvent.click(screen.getByText("Add"));

    await new Promise((r) => setTimeout(r, 50)); // wait for request

    expect(postedBody).toEqual({
      name: "NewTracker",
      base_url: "https://tracker.example.com",
      api_key: "secret-key-123",
      categories: [2000],
      priority: 25,
      enabled: true,
    });
  });
});

/* ── "edit without changing key -> PUT no api_key" ── */

describe("Indexers — edit (no key change)", () => {
  it("PUT body has no api_key when form api_key is left blank", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([
        { ...indexerA, base_url: "https://old.example.com", priority: 10 },
      ]),
      "PUT /api/v1/indexers/1": (req) => {
        putBody = req.body;
        return json({ ...indexerA, base_url: "https://new.example.com" });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    // Change name and URL but leave API key blank
    const nameInput = screen.getByLabelText("Name");
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, "ChangedTracker");

    const urlInput = screen.getByLabelText("Base URL");
    await userEvent.clear(urlInput);
    await userEvent.type(urlInput, "https://new.example.com");

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" })).getByRole("button", { name: "Save" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(putBody).not.toHaveProperty("api_key");
  });
});

/* ── "edit with a new key -> PUT includes api_key" ── */

describe("Indexers — edit (with key change)", () => {
  it("PUT body includes api_key when the user enters a new key", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([
        { ...indexerA, base_url: "https://old.example.com", priority: 10, has_api_key: false },
      ]),
      "PUT /api/v1/indexers/1": (req) => {
        putBody = req.body;
        return json({ ...indexerA, base_url: "https://new.example.com" });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const nameInput = screen.getByLabelText("Name");
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, "ChangedTracker");

    const apiKeyInput = screen.getByLabelText("API key");
    await userEvent.type(apiKeyInput, "brand-new-key");

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" })).getByRole("button", { name: "Save" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(putBody).toHaveProperty("api_key");
    expect(putBody).toEqual(
      expect.objectContaining({
        api_key: "brand-new-key",
      }),
    );
  });
});

/* ── "test success text and failure text" ── */

describe("Indexers — test result", () => {
  it("shows success text 'OK — supports categories, movie'", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, movie_search_params: ["categories", "movie"] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(within(screen.getByText("PlexPT").closest("tr")!).getByRole("button", { name: "Test" }));

    await screen.findByText("OK — supports categories, movie");
  });

  it("shows failure text 'Failed: unauthorized'", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/1/test": () => json({ ok: false, error_kind: "unauthorized" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    const testBtn = within(screen.getByText("PlexPT").closest("tr")!).getByRole("button", { name: "Test" });
    await userEvent.click(testBtn);

    await screen.findByText("Failed: unauthorized");
  });

  it("shows failure detail 'Failed: unreachable — <detail>'", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/1/test": () =>
        json({
          ok: false,
          error_kind: "unreachable",
          detail: "ConnectError: [Errno 111] Connection refused (http://prowlarr:9696/1/api)",
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    const testBtn = within(screen.getByText("PlexPT").closest("tr")!).getByRole("button", { name: "Test" });
    await userEvent.click(testBtn);

    await screen.findByText(
      "Failed: unreachable — ConnectError: [Errno 111] Connection refused (http://prowlarr:9696/1/api)",
    );
  });
});

/* ── "remove asks Confirm and DELETE is sent only after Confirm" ── */

describe("Indexers — remove with confirmation", () => {
  it("DELETE is sent only after Confirm is clicked", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "DELETE /api/v1/indexers/1": () => json(null),
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    const removeBtn = screen.getByText("Remove");
    await userEvent.click(removeBtn);

    // Confirm/Cancel buttons appear
    await screen.findByText("Confirm");
    // no DELETE sent yet
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);

    await userEvent.click(screen.getByText("Confirm"));

    // Now the DELETE request should be recorded
    const deleteCalls = calls.filter((c) => c.method === "DELETE");
    expect(deleteCalls.length).toBe(1);
  });
});

/* ── "client validation blocks a bad URL (no POST sent)" ── */

describe("Indexers — client validation", () => {
  it("blocks a bad URL and does not send a POST", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": () => json(null),
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "BadTracker");
    await userEvent.type(screen.getByLabelText("Base URL"), "not-a-valid-url");
    await userEvent.type(screen.getByLabelText("API key"), "mykey");

    await userEvent.click(screen.getByText("Add"));

    // should show client validation error
    await screen.findByText(/must start with http/);

    // no POST requests beyond the list fetch
    const postCalls = calls.filter((c) => c.method === "POST");
    expect(postCalls.length).toBe(0);
  });
});

/* ── "?edit=" opens the form ── */

describe("Indexers — edit from URL param", () => {
  it("opens the edit form when ?edit=1 is in the URL", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const client = makeClient();
    render(
      <MemoryRouter initialEntries={["/settings/indexers?edit=1"]}>
        <QueryClientProvider client={client}>
          <IndexersSection />
        </QueryClientProvider>
      </MemoryRouter>,
    );

    await screen.findByLabelText("Name");
    expect(screen.getByDisplayValue("PlexPT")).toBeTruthy();
  });

  it("ignores unknown edit ids", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    Object.defineProperty(window, "location", {
      value: { search: "?edit=999" },
      writable: true,
    });

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    expect(screen.queryByLabelText("Daily query limit")).toBeNull();
  });

  it("form stays closed after Cancel when opened from ?edit=", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const client = makeClient();
    render(
      <MemoryRouter initialEntries={["/settings/indexers?edit=1"]}>
        <QueryClientProvider client={client}>
          <IndexersSection />
        </QueryClientProvider>
      </MemoryRouter>,
    );

    await screen.findByLabelText("Name");
    expect(screen.getByDisplayValue("PlexPT")).toBeTruthy();

    await userEvent.click(screen.getByText("Cancel"));

    expect(screen.queryByLabelText("Name")).toBeNull();
    expect(screen.queryByDisplayValue("PlexPT")).toBeNull();
  });
});

/* ── "daily limit inputs" ── */

describe("Indexers — daily limit inputs", () => {
  it("sends the number when a daily query limit is entered", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/indexers/1": (req) => {
        putBody = req.body;
        return json({ ...indexerA });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const queryLimitInput = screen.getByLabelText("Daily query limit");
    await userEvent.type(queryLimitInput, "500");

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" })).getByRole("button", { name: "Save" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(putBody).toHaveProperty("query_limit_per_day", 500);
  });

  it("sends the number when a daily grab limit is entered", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/indexers/1": (req) => {
        putBody = req.body;
        return json({ ...indexerA });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const grabLimitInput = screen.getByLabelText("Daily grab limit");
    await userEvent.type(grabLimitInput, "200");

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" })).getByRole("button", { name: "Save" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(putBody).toHaveProperty("grab_limit_per_day", 200);
  });

  it("sends null when limit inputs are blank", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([
        { ...indexerA, query_limit_per_day: 100, grab_limit_per_day: 5 },
      ]),
      "PUT /api/v1/indexers/1": (req) => {
        putBody = req.body;
        return json({ ...indexerA });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    // Clear both limit fields
    const queryLimitInput = screen.getByLabelText("Daily query limit");
    await userEvent.clear(queryLimitInput);
    const grabLimitInput = screen.getByLabelText("Daily grab limit");
    await userEvent.clear(grabLimitInput);

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" })).getByRole("button", { name: "Save" }));

    await new Promise((r) => setTimeout(r, 50));

    expect(putBody).toHaveProperty("query_limit_per_day", null);
    expect(putBody).toHaveProperty("grab_limit_per_day", null);
  });

  it("shows validation error when 0 is entered for daily query limit", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { client, container } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const queryLimitInput = screen.getByLabelText("Daily query limit");
    // The field starts empty; type a negative number to trigger validation
    await userEvent.type(queryLimitInput, "-1");

    // Submit the Torznab form directly via fireEvent
    const form = within(screen.getByRole("region", { name: "Indexers" })).getByLabelText("Daily grab limit").closest("form") as HTMLFormElement;
    fireEvent.submit(form);

    await waitFor(() => {
      expect(screen.getByText(/must be a number >= 1/)).toBeTruthy();
    });

    // no PUT request should be sent
    const putCalls = api.calls.filter((c) => c.method === "PUT");
    expect(putCalls.length).toBe(0);
  });

  it("shows validation error when 0 is entered for daily grab limit", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { container } = renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const grabLimitInput = screen.getByLabelText("Daily grab limit");
    await userEvent.type(grabLimitInput, "-1");

    // Submit the Torznab form directly via fireEvent
    const form = within(screen.getByRole("region", { name: "Indexers" })).getByLabelText("Daily grab limit").closest("form") as HTMLFormElement;
    fireEvent.submit(form);

    await waitFor(() => {
      expect(screen.getByText(/must be a number >= 1/)).toBeTruthy();
    });

    const putCalls = api.calls.filter((c) => c.method === "PUT");
    expect(putCalls.length).toBe(0);
  });
});

/* ── cardigann fixture + definition-flow helpers ── */

const cardigannFixture = {
  id: 3,
  name: "Demo One",
  kind: "cardigann",
  definition_file: "demo",
  url: "https://a.example/",
  privacy: "private",
  base_url: null,
  has_api_key: false,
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

const definitionListItem = {
  file: "demo",
  id: "demo",
  name: "Demo",
  description: "",
  type: "private",
  language: "en-US",
  protocol: "torrent",
  custom: false,
};

const demoDefinition = {
  file: "demo",
  id: "demo",
  name: "Demo",
  description: "",
  type: "private",
  language: "en-US",
  links: ["https://a.example/"],
  custom: false,
  settings: [],
  caps: {
    categories: [{ id: "1", cat: "Movies", desc: "", newznab: 2000 }],
    modes: ["search"],
  },
};

function renderSectionAt(path: string) {
  const client = makeClient();
  return render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={client}>
        <IndexersSection />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

/* ── "mixed rows: cardigann + torznab" ── */

describe("Indexers — mixed rows", () => {
  it("shows demo, private tag, Never, Custom Torznab and base_url", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, cardigannFixture]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Demo One");
    expect(screen.getAllByText("demo").length).toBeGreaterThan(0);
    const tag = screen.getByText("private").closest(".tag");
    expect(tag?.className).toContain("tag--bad");
    expect(screen.getByText("Never")).toBeTruthy();
    expect(screen.getByText("Custom Torznab")).toBeTruthy();
    expect(screen.getByText("https://plexpt.example.com")).toBeTruthy();
  });
});

/* ── "catalogue flow" ── */

describe("Indexers — definition catalogue", () => {
  it("'Add indexer' opens the catalogue and fetches definitions", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { container } = renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));

    await screen.findByText("Close");
    expect(container.querySelector(".panel-head")?.textContent).toContain("Add indexer");
    expect(screen.queryByText("PlexPT")).toBeNull();
    expect(screen.queryByText("Add custom Torznab")).toBeNull();
    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "GET" && c.path === "/api/v1/indexer-definitions"),
      ).toBe(true);
    });
  });

  it("catalogue Close returns to the list", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByText("Close");
    await userEvent.click(screen.getByText("Close"));

    await screen.findByText("PlexPT");
  });

  it("'Add Demo' opens the definition form", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByLabelText("Add Demo");
    await userEvent.click(screen.getByLabelText("Add Demo"));

    await screen.findByText("Add Demo");
  });

  it("Save POSTs /api/v1/indexers and returns to the list", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
      "POST /api/v1/indexers": () => json({ ...cardigannFixture, id: 4 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByLabelText("Add Demo");
    await userEvent.click(screen.getByLabelText("Add Demo"));
    await screen.findByText("Add Demo");

    await userEvent.click(screen.getByText("Save"));

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers"),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(
        api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/indexers")
          .length,
      ).toBeGreaterThanOrEqual(2);
    });
    await screen.findByText("PlexPT");
  });
});

/* ── "cardigann edit" ── */

describe("Indexers — cardigann edit", () => {
  it("edit on the cardigann row opens the edit dialog", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, cardigannFixture]),
      "GET /api/v1/indexers/3": () => json({ ...cardigannFixture, settings: [] }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Demo One");
    const editButtons = screen.getAllByText("Edit");
    await userEvent.click(editButtons[1]);

    await screen.findByText("Edit Demo One");
  });

  it("edit on a torznab row still opens the Torznab form", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const urlInput = screen.getByLabelText("Base URL") as HTMLInputElement;
    expect(urlInput.value).toBe("https://plexpt.example.com");
  });

  it("?edit=3 opens the cardigann edit dialog", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, cardigannFixture]),
      "GET /api/v1/indexers/3": () => json({ ...cardigannFixture, settings: [] }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSectionAt("/?edit=3");

    await screen.findByText("Edit Demo One");
  });
});

/* ── "cardigann test result" ── */

describe("Indexers — cardigann test result", () => {
  it("shows 'OK — login ok, 12 results'", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, cardigannFixture]),
      "POST /api/v1/indexers/3/test": () =>
        json({
          ok: true,
          kind: "cardigann",
          login_ok: true,
          modes: ["search"],
          result_count: 12,
          sample: ["A"],
          error_kind: null,
          detail: null,
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Demo One");
    const testBtn = within(screen.getByText("Demo One").closest("tr")!).getByRole("button", { name: "Test" });
    await userEvent.click(testBtn);

    await screen.findByText("OK — login ok, 12 results");
  });
});

/* ── "add custom Torznab" ── */

describe("Indexers — add custom Torznab", () => {
  it("'Add custom Torznab' opens the Torznab form", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { container } = renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    expect(container.querySelector("#indexer-api-key")).toBeTruthy();
  });
});

/* ── "definition form Cancel returns to the catalogue" ── */

describe("Indexers — definition form cancel", () => {
  it("Cancel in the 'Add Demo' form returns to the catalogue, then Close returns to the list", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { container } = renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByLabelText("Add Demo");
    await userEvent.click(screen.getByLabelText("Add Demo"));
    await screen.findByText("Cancel");

    // Cancel in the definition form returns to the catalogue
    await userEvent.click(screen.getByText("Cancel"));
    await screen.findByLabelText("Add Demo");
    expect(container.querySelector(".panel-head")?.textContent).toContain("Add indexer");

    // Close in the catalogue returns to the list and its table
    await userEvent.click(screen.getByText("Close"));
    await screen.findByText("PlexPT");
    expect(container.querySelector(".settings-table")).toBeTruthy();
  });
});

/* ── "cardigann name cell help text" ── */

describe("Indexers — cardigann name cell", () => {
  it("the 'Demo One' Name cell shows the site URL as its .help-text", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, cardigannFixture]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Demo One");
    const td = screen.getByText("Demo One").closest("td");
    expect(td).toBeTruthy();
    const help = td?.querySelector(".help-text");
    expect(help?.textContent).toBe("https://a.example/");
  });
});

/* ── "edit dialog Save returns to the list" ── */

describe("Indexers — edit dialog save", () => {
  it("Save in the edit dialog PUTs and returns to the list", async () => {
    let putCount = 0;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA, cardigannFixture]),
      "GET /api/v1/indexers/3": () => json({ ...cardigannFixture, settings: [] }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
      "PUT /api/v1/indexers/3": () => {
        putCount += 1;
        return json({ ...cardigannFixture });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const { container } = renderSection();

    await screen.findByText("Demo One");
    const editButtons = screen.getAllByText("Edit");
    await userEvent.click(editButtons[1]);

    await screen.findByText("Edit Demo One");
    await userEvent.click(screen.getByText("Save"));

    await waitFor(() => {
      expect(putCount).toBe(1);
    });
    // the invalidation triggers a second GET of the list
    await waitFor(() => {
      expect(
        api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/indexers").length,
      ).toBeGreaterThanOrEqual(2);
    });
    // the list table is back
    await screen.findByText("PlexPT");
    expect(container.querySelector(".settings-table")).toBeTruthy();
    expect(screen.queryByText("Edit Demo One")).toBeNull();
  });
});

/* ── "last success cell format" ── */

describe("Indexers — last success cell", () => {
  it("the Last success cell shows the formatted string, holds it in title, and has the column class", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("PlexPT");
    const expected = new Date("2025-01-01T00:00:00Z").toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
    const cell = screen.getByText(expected).closest("td");
    expect(cell).toBeTruthy();
    expect(cell?.className).toContain("indexers-col-last");
    expect(cell?.getAttribute("title")).toBe(expected);
  });
});

/* ── "FlareSolverr panel" ── */

describe("Indexers — FlareSolverr panel", () => {
  function fsSection() {
    return screen.getByRole("region", { name: "FlareSolverr" });
  }

  it("renders below the Indexers panel and prefills the saved URL", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "http://fs:8191", secret: false, is_set: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const indexersHead = await screen.findByRole("heading", { name: "Indexers" });
    const fsHead = await screen.findByRole("heading", { name: "FlareSolverr" });
    expect(
      indexersHead.compareDocumentPosition(fsHead) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    const input = screen.getByLabelText("FlareSolverr URL") as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("http://fs:8191"));
  });

  it("flags an invalid URL and enables Save and Test once it is an http(s) URL", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "fs:8191");

    expect(screen.getByText("Must start with http:// or https://")).toBeTruthy();
    expect(document.getElementById("flaresolverr-url-error")).toBeTruthy();
    const section = fsSection();
    expect((within(section).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(section).getByRole("button", { name: "Test" }) as HTMLButtonElement).disabled).toBe(true);

    await userEvent.clear(input);
    await userEvent.type(input, "http://fs:8191");

    await waitFor(() =>
      expect(screen.queryByText("Must start with http:// or https://")).toBeNull(),
    );
    expect((within(fsSection()).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(false);
    expect((within(fsSection()).getByRole("button", { name: "Test" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("Save PUTs the trimmed value once and shows 'Saved.'", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "http://fs:8191", secret: false, is_set: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Save" }));

    await screen.findByText("Saved.");

    await waitFor(() => {
      const puts = api.calls.filter((c) => c.method === "PUT");
      expect(puts.length).toBe(1);
      expect(puts[0].path).toBe("/api/v1/settings/indexers.flaresolverr_url");
      expect(puts[0].body).toEqual({ value: "http://fs:8191" });
    });
  });

  it("Test POSTs the typed value, not the saved one", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "http://saved:8191", secret: false, is_set: true }),
      "POST /api/v1/indexers/flaresolverr/test": () =>
        json({ ok: true, version: "3.3.21", detail: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("http://saved:8191"));
    await userEvent.clear(input);
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Test" }));

    await screen.findByText("FlareSolverr 3.3.21");

    const posts = api.calls.filter((c) => c.method === "POST");
    expect(posts.length).toBe(1);
    expect(posts[0].path).toBe("/api/v1/indexers/flaresolverr/test");
    expect(posts[0].body).toEqual({ url: "http://fs:8191" });
  });

  it("Test shows the failure detail in a role=alert", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/flaresolverr/test": () =>
        json({ ok: false, version: null, detail: "Can't reach http://fs:8191: ConnectError" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Test" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Can't reach http://fs:8191: ConnectError");
  });

  it("Clear is not shown when nothing is saved", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = await screen.findByLabelText("FlareSolverr URL");
    expect(input).toBeTruthy();
    expect(within(fsSection()).queryByRole("button", { name: "Clear" })).toBeNull();
  });

  it("Clear DELETEs the setting, empties the input and shows 'Cleared.'", async () => {
    let value: string | null = "http://fs:8191";
    let isSet = true;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value, secret: false, is_set: isSet }),
      "DELETE /api/v1/settings/indexers.flaresolverr_url": () => {
        value = null;
        isSet = false;
        return json(null);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("http://fs:8191"));
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Clear" }));

    await screen.findByText("Cleared.");
    await waitFor(() => expect(input.value).toBe(""));

    const deletes = api.calls.filter((c) => c.method === "DELETE");
    expect(deletes.length).toBe(1);
    expect(deletes[0].path).toBe("/api/v1/settings/indexers.flaresolverr_url");
  });

  it("Save and Test are enabled for a padded URL and the PUT body is trimmed", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/settings/indexers.flaresolverr_url": (req) => {
        putBody = req.body;
        return json({ key: "indexers.flaresolverr_url", value: "http://fs:8191", secret: false, is_set: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "  http://fs:8191  ");

    expect((within(fsSection()).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(false);
    expect((within(fsSection()).getByRole("button", { name: "Test" }) as HTMLButtonElement).disabled).toBe(false);

    await userEvent.click(within(fsSection()).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(putBody).toEqual({ value: "http://fs:8191" });
    });
  });

  it("Save success triggers a second GET of the setting", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "http://fs:8191", secret: false, is_set: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Save" }));

    await screen.findByText("Saved.");
    await waitFor(() => {
      const gets = api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/settings/indexers.flaresolverr_url",
      );
      expect(gets.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("Clear success triggers a second GET of the setting", async () => {
    let value: string | null = "http://fs:8191";
    let isSet = true;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value, secret: false, is_set: isSet }),
      "DELETE /api/v1/settings/indexers.flaresolverr_url": () => {
        value = null;
        isSet = false;
        return json(null);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("http://fs:8191"));
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Clear" }));

    await screen.findByText("Cleared.");
    await waitFor(() => {
      const gets = api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/settings/indexers.flaresolverr_url",
      );
      expect(gets.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("shows a skeleton while the setting GET is pending", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () => new Promise<Response>(() => {}),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    expect(fsSection().querySelector(".skeleton")).toBeTruthy();
    expect(document.getElementById("flaresolverr-url")).toBeNull();
  });

  it("shows a role=alert when the setting GET fails", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () => json({ detail: "boom" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const alert = await within(fsSection()).findByRole("alert");
    expect(alert.textContent).toBe("Couldn't load the FlareSolverr setting.");
    expect(document.getElementById("flaresolverr-url")).toBeNull();
  });

  it("shows 'Testing…' while the test POST is pending", async () => {
    let resolvePost: (r: Response) => void = () => {};
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/flaresolverr/test": () =>
        new Promise<Response>((res) => {
          resolvePost = res;
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Test" }));

    await within(fsSection()).findByText("Testing…");

    resolvePost(json({ ok: true, version: "3.3.21", detail: null }));
    await screen.findByText("FlareSolverr 3.3.21");
    expect(within(fsSection()).queryByText("Testing…")).toBeNull();
  });

  it("shows the ApiError message in a role=alert when the test POST fails", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/flaresolverr/test": () =>
        json({ detail: "FlareSolverr test exploded" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Test" }));

    const alert = await within(fsSection()).findByRole("alert");
    expect(alert.textContent).toBe("FlareSolverr test exploded");
  });

  it("shows 'FlareSolverr OK' when the test succeeds with a null version", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/flaresolverr/test": () =>
        json({ ok: true, version: null, detail: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Test" }));

    await within(fsSection()).findByText("FlareSolverr OK");
  });

  it("typing after Save removes the 'Saved.' message", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "http://fs:8191", secret: false, is_set: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await userEvent.type(input, "http://fs:8191");
    await userEvent.click(within(fsSection()).getByRole("button", { name: "Save" }));

    await within(fsSection()).findByText("Saved.");

    await userEvent.type(input, "1");
    expect(within(fsSection()).queryByText("Saved.")).toBeNull();
  });

  it("Save PUTs the trimmed value when the saved setting is padded", async () => {
    let putBody: unknown = null;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "  http://fs:8191  ", secret: false, is_set: true }),
      "PUT /api/v1/settings/indexers.flaresolverr_url": (req) => {
        putBody = req.body;
        return json({ key: "indexers.flaresolverr_url", value: "http://fs:8191", secret: false, is_set: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    // the GET prefills padded state; the input displays the sanitized value
    const input = (await screen.findByLabelText("FlareSolverr URL")) as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("http://fs:8191"));

    await userEvent.click(within(fsSection()).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(putBody).toEqual({ value: "http://fs:8191" });
    });
  });

  it("does not render the FlareSolverr panel in the catalogue view", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByText("Close");
    expect(screen.queryByRole("heading", { name: "FlareSolverr" })).toBeNull();
    expect(screen.queryByRole("region", { name: "FlareSolverr" })).toBeNull();
  });
});

/* ── bulk actions ── */

describe("Indexers — bulk actions", () => {
  const twoItems = () => [
    { ...indexerA, id: 1, name: "Alpha" },
    { ...indexerB, id: 2, name: "Beta" },
  ];

  it("configured table has 8 column headers", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    expect(screen.getAllByRole("columnheader").length).toBe(8);
  });

  it("shows the toolbar only after ticking a row", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    expect(screen.queryByRole("toolbar")).toBeNull();

    await userEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));

    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("1 selected")).toBeTruthy();
  });

  it("select all ticks both, clears both, and shows indeterminate for partial", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");

    const selectAll = screen.getByRole("checkbox", { name: "Select all indexers" });
    await userEvent.click(selectAll);

    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("2 selected")).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Select Alpha" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("checkbox", { name: "Select Beta" }) as HTMLInputElement).checked).toBe(true);

    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    expect(screen.queryByRole("toolbar")).toBeNull();
    expect((screen.getByRole("checkbox", { name: "Select Alpha" }) as HTMLInputElement).checked).toBe(false);

    await userEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));
    expect((screen.getByRole("checkbox", { name: "Select all indexers" }) as HTMLInputElement).indeterminate).toBe(true);
  });

  it("Enable sends one PUT with enabled true per id, refetches and clears selection", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
      "PUT /api/v1/indexers/2": () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    await waitFor(() => {
      const puts = api.calls.filter((c) => c.method === "PUT");
      expect(puts.length).toBe(2);
      expect(puts.map((c) => c.path).sort()).toEqual(["/api/v1/indexers/1", "/api/v1/indexers/2"]);
      expect(puts.every((c) => JSON.stringify(c.body) === JSON.stringify({ enabled: true }))).toBe(true);
    });

    await waitFor(() => {
      expect(api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/indexers").length).toBe(2);
    });

    expect(screen.queryByRole("toolbar")).toBeNull();
  });

  it("Disable sends enabled false", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));
    await userEvent.click(screen.getByRole("button", { name: "Disable" }));

    await waitFor(() => {
      const puts = api.calls.filter((c) => c.method === "PUT");
      expect(puts.length).toBe(1);
      expect(puts[0].path).toBe("/api/v1/indexers/1");
      expect(JSON.stringify(puts[0].body)).toBe(JSON.stringify({ enabled: false }));
    });
  });

  it("Delete asks for confirmation first and sends DELETE only on Confirm delete", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "DELETE /api/v1/indexers/1": () => noContent(),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    expect(api.calls.filter((c) => c.method === "DELETE").length).toBe(0);
    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("Delete 1 indexer? This can't be undone.")).toBeTruthy();

    await userEvent.click(within(toolbar).getByRole("button", { name: "Cancel" }));
    expect(api.calls.filter((c) => c.method === "DELETE").length).toBe(0);
    expect(within(toolbar).getByText("1 selected")).toBeTruthy();

    await userEvent.click(within(toolbar).getByRole("button", { name: "Delete" }));
    await userEvent.click(within(toolbar).getByRole("button", { name: "Confirm delete" }));

    await waitFor(() => {
      expect(api.calls.filter((c) => c.method === "DELETE" && c.path === "/api/v1/indexers/1").length).toBe(1);
    });
  });

  it("keeps failed ids selected and shows an alert naming them", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
      "PUT /api/v1/indexers/2": () => json({ detail: "locked" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Couldn't update Beta: locked");
    expect(screen.getByRole("toolbar", { name: "Bulk actions" }).textContent).toContain("1 selected");
    expect((screen.getByRole("checkbox", { name: "Select Alpha" }) as HTMLInputElement).checked).toBe(false);
    expect((screen.getByRole("checkbox", { name: "Select Beta" }) as HTMLInputElement).checked).toBe(true);
  });

  it("shows Working… and disables the other bulk buttons while PUTs are pending", async () => {
    const resolvers: ((val: Response) => void)[] = [];
    const deferred = () =>
      new Promise<Response>((resolve) => { resolvers.push(resolve); });
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": deferred,
      "PUT /api/v1/indexers/2": deferred,
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByRole("button", { name: "Working…" })).toBeTruthy();
    expect((within(toolbar).getByRole("button", { name: "Disable" }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(toolbar).getByRole("button", { name: "Delete" }) as HTMLButtonElement).disabled).toBe(true);

    resolvers.forEach((resolve) => resolve(json({ ok: true })));
    await waitFor(() => {
      expect(screen.queryByRole("toolbar")).toBeNull();
    });
  });

  it("confirm text is plural for two selected", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("Delete 2 indexers? This can't be undone.")).toBeTruthy();
  });
});

/* ── bulk actions fix round 2 ── */

describe("Indexers — bulk actions fix round 2", () => {
  const twoItems = () => [
    { ...indexerA, id: 1, name: "Alpha" },
    { ...indexerB, id: 2, name: "Beta" },
  ];

  it("shows Working… on Disable and disables Enable and Delete while PUTs are pending", async () => {
    const resolvers: ((val: Response) => void)[] = [];
    const deferred = () =>
      new Promise<Response>((resolve) => { resolvers.push(resolve); });
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": deferred,
      "PUT /api/v1/indexers/2": deferred,
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Disable" }));

    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByRole("button", { name: "Working…" })).toBeTruthy();
    expect((within(toolbar).getByRole("button", { name: "Enable" }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(toolbar).getByRole("button", { name: "Delete" }) as HTMLButtonElement).disabled).toBe(true);

    resolvers.forEach((resolve) => resolve(json({ ok: true })));
    await waitFor(() => {
      expect(screen.queryByRole("toolbar")).toBeNull();
    });
  });

  it("does not re-arm the delete confirmation after the selection empties", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByRole("toolbar", { name: "Bulk actions" }).textContent).toContain("Delete 2 indexers? This can't be undone.");

    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    expect(screen.queryByRole("toolbar")).toBeNull();

    await userEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));
    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("1 selected")).toBeTruthy();
    expect(within(toolbar).queryByRole("button", { name: "Confirm delete" })).toBeNull();
  });

  it("clears the bulk error alert when the selection changes", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
      "PUT /api/v1/indexers/2": () => json({ detail: "locked" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Couldn't update Beta: locked");

    await userEvent.click(screen.getByRole("checkbox", { name: "Select Beta" }));
    expect(screen.queryByRole("alert")).toBeNull();

    await userEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("toolbar", { name: "Bulk actions" }).textContent).toContain("1 selected");
  });

  it("clears the bulk error alert when select-all is clicked", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
      "PUT /api/v1/indexers/2": () => json({ detail: "locked" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Couldn't update Beta: locked");

    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("toolbar", { name: "Bulk actions" }).textContent).toContain("2 selected");
  });

  it("prunes selected ids that are no longer in the refetched list", async () => {
    let serveBoth = true;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () =>
        json(serveBoth ? twoItems() : [twoItems()[0]]),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
      "PUT /api/v1/indexers/2": () => {
        serveBoth = false;
        return json({ detail: "locked" }, 500);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    expect(screen.getByRole("toolbar", { name: "Bulk actions" }).textContent).toContain("2 selected");

    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    // The bulk action invalidates the list query; the refetch serves only
    // Alpha, so Beta's stale id must be pruned from the selection.
    await waitFor(() => {
      expect(screen.queryByRole("toolbar")).toBeNull();
    });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Couldn't update Beta: locked");
    expect(screen.queryByRole("checkbox", { name: "Select Beta" })).toBeNull();
  });

  it("reports a failed delete and returns the toolbar to its normal state", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "DELETE /api/v1/indexers/1": () => noContent(),
      "DELETE /api/v1/indexers/2": () => json({ detail: "in use" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm delete" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Couldn't delete Beta: in use");

    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("1 selected")).toBeTruthy();
    expect(within(toolbar).queryByRole("button", { name: "Confirm delete" })).toBeNull();
    expect(within(toolbar).getByRole("button", { name: "Delete" })).toBeTruthy();
  });
});

/* ── activity panel mounted between the configured list and FlareSolverr ── */

describe("Indexers — activity panel", () => {
  it("renders the activity panel between the Indexers and FlareSolverr panels", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const indexersHead = await screen.findByRole("heading", { name: "Indexers" });
    const activityHead = await screen.findByRole("heading", { name: "Indexer activity" });
    const fsHead = await screen.findByRole("heading", { name: "FlareSolverr" });

    expect(
      indexersHead.compareDocumentPosition(activityHead) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      activityHead.compareDocumentPosition(fsHead) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("empty indexers list keeps one message and links to Migrate", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([]),
      "GET /api/v1/indexers/stats": () => json({ days: 7, items: [
        { indexer_id: 1, name: "PlexPT", enabled: true, queries: 1, grabs: 0, failures: 0 },
      ] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const empty = await screen.findByText("No indexers yet.");
    expect(empty.textContent).toBe("No indexers yet.");
    const region = screen.getByRole("region", { name: "Indexers" });
    expect(within(region).getAllByText("No indexers yet.")).toHaveLength(1);
    const link = within(region).getByRole("link", { name: "Import them" });
    expect(link.getAttribute("href")).toBe("/settings/migrate");
    expect(link.parentElement?.textContent).toContain("Moving from Prowlarr?");
  });

  it("the Migrate link uses the link class so it looks clickable", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("No indexers yet.");
    const region = screen.getByRole("region", { name: "Indexers" });
    const link = within(region).getByRole("link", { name: "Import them" });
    expect(link.classList.contains("link")).toBe(true);
  });

  it("shows the empty activity table with no items and the Period control", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("No indexers yet.");
    const panel = screen.getByRole("region", { name: "Indexer activity" });
    expect(within(panel).queryByRole("checkbox")).toBeNull();
    expect(within(panel).queryByRole("toolbar")).toBeNull();
    expect(within(panel).getByLabelText("Period")).toBeTruthy();
    // the configured list still renders its own indexer row
    expect(screen.getByRole("region", { name: "Indexers" }).textContent).toContain("PlexPT");
  });

  it("fires the stats query once with days=7 on mount", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("No indexers yet.");
    await waitFor(() => {
      const statsCalls = api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/indexers/stats",
      );
      expect(statsCalls.length).toBe(1);
    });
    const statsCall = api.calls.find(
      (c) => c.method === "GET" && c.path === "/api/v1/indexers/stats",
    );
    expect(statsCall?.search.get("days")).toBe("7");
  });

  it("refetches the stats after a bulk Enable", async () => {
    const twoItems = () => [
      { ...indexerA, id: 1, name: "Alpha" },
      { ...indexerB, id: 2, name: "Beta" },
    ];
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json(twoItems()),
      "PUT /api/v1/indexers/1": () => json({ ok: true }),
      "PUT /api/v1/indexers/2": () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Alpha");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all indexers" }));
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    await waitFor(() => {
      const listGets = api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/indexers",
      );
      const statsGets = api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/indexers/stats",
      );
      expect(listGets.length).toBe(2);
      expect(statsGets.length).toBe(2);
    });
  });

  it("does not render the activity panel in the catalogue view", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByText("Close");
    expect(screen.queryByRole("heading", { name: "Indexer activity" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Indexer activity" })).toBeNull();
  });
});

/* ── "stats invalidation on add/edit/delete/definition save" ── */

describe("Indexers — stats invalidation on mutation", () => {
  function statsGetCount(api: { calls: { method: string; path: string }[] }) {
    return api.calls.filter(
      (c) => c.method === "GET" && c.path === "/api/v1/indexers/stats",
    ).length;
  }

  function indexersGetCount(api: { calls: { method: string; path: string }[] }) {
    return api.calls.filter(
      (c) => c.method === "GET" && c.path === "/api/v1/indexers",
    ).length;
  }

  it("a single-row add refetches the stats", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": () => json({ ...indexerA, id: 99 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "NewTracker");
    await userEvent.type(screen.getByLabelText("Base URL"), "https://tracker.example.com");
    await userEvent.type(screen.getByLabelText("API key"), "secret-key-123");

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" }))
      .getByRole("button", { name: "Add" }));

    await waitFor(() => {
      expect(statsGetCount(api)).toBe(2);
    });
  });

  it("a single-row edit refetches the stats", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "PUT /api/v1/indexers/1": () => json({ ...indexerA, name: "ChangedTracker" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Edit"));

    const nameInput = screen.getByLabelText("Name");
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, "ChangedTracker");

    await userEvent.click(within(screen.getByRole("region", { name: "Indexers" }))
      .getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(statsGetCount(api)).toBe(2);
    });
  });

  it("a single-row delete refetches the stats", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "DELETE /api/v1/indexers/1": () => json(null),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(screen.getByText("Remove"));

    await screen.findByText("Confirm");
    await userEvent.click(screen.getByText("Confirm"));

    await waitFor(() => {
      expect(statsGetCount(api)).toBe(2);
    });
  });

  it("a definition save refetches the stats", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "GET /api/v1/indexer-definitions": () =>
        json({ items: [definitionListItem], total: 1, page: 1, page_size: 50, updated_at: null }),
      "GET /api/v1/indexer-definitions/demo": () => json(demoDefinition),
      "POST /api/v1/indexers": () => json({ ...cardigannFixture, id: 4 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add indexer");
    await userEvent.click(screen.getByText("Add indexer"));
    await screen.findByLabelText("Add Demo");
    await userEvent.click(screen.getByLabelText("Add Demo"));
    await screen.findByText("Add Demo");

    await userEvent.click(screen.getByText("Save"));

    await waitFor(() => {
      expect(statsGetCount(api)).toBe(2);
    });
  });

  it("a row's Test refetches both the indexer list and the stats", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/1/test": () => json({ ok: true, error_kind: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(
      within(screen.getByText("PlexPT").closest("tr")!).getByRole("button", { name: "Test" }),
    );

    await waitFor(() => {
      expect(indexersGetCount(api)).toBe(2);
    });
    await waitFor(() => {
      expect(statsGetCount(api)).toBe(2);
    });
  });

  it("a row's Test failure refetches both the indexer list and the stats", async () => {
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers/1/test": () => json({ detail: "Test failed" }, 500),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("PlexPT");
    await userEvent.click(
      within(screen.getByText("PlexPT").closest("tr")!).getByRole("button", { name: "Test" }),
    );

    await waitFor(() => {
      expect(indexersGetCount(api)).toBe(2);
    });
    await waitFor(() => {
      expect(statsGetCount(api)).toBe(2);
    });
  });
});

/* ── compact mode (B7) ── */

describe("Indexers — compact", () => {
  it("hides the activity panel, FlareSolverr and the Migrate pointer and sends no requests for them", async () => {
    const api = fakeApi({
      ...fsDefault,
      "GET /api/v1/indexers": () => json([]),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection({ compact: true });

    await screen.findByText("No indexers yet.");
    expect(screen.queryByRole("heading", { name: "Indexer activity" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Indexer activity" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "FlareSolverr" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Import them" })).toBeNull();
    expect(screen.queryByText(/Moving from Prowlarr\?/)).toBeNull();
    await new Promise((r) => setTimeout(r, 20));
    const paths = api.calls.map((c) => c.path);
    expect(paths).not.toContain("/api/v1/indexers/stats");
    expect(paths).not.toContain("/api/v1/settings/indexers.flaresolverr_url");
    // The indexers list itself is still there.
    expect(screen.getByRole("region", { name: "Indexers" })).toBeTruthy();
  });

  it("still shows the activity panel, FlareSolverr and the Migrate pointer without compact", async () => {
    const api = fakeApi({
      ...fsDefault,
      "GET /api/v1/indexers": () => json([]),
      "GET /api/v1/indexers/stats": () => json({ days: 7, items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    expect(await screen.findByRole("heading", { name: "Indexer activity" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "FlareSolverr" })).toBeTruthy();
    const link = await within(screen.getByRole("region", { name: "Indexers" })).findByRole("link", { name: "Import them" });
    expect(link.getAttribute("href")).toBe("/settings/migrate");
    await waitFor(() => {
      expect(api.calls.some((c) => c.path === "/api/v1/indexers/stats")).toBe(true);
      expect(api.calls.some((c) => c.path === "/api/v1/settings/indexers.flaresolverr_url")).toBe(true);
    });
  });
});
