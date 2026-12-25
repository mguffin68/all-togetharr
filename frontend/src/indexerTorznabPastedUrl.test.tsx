import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import IndexersSection from "./settings/IndexersSection";
import { fakeApi, json } from "./test/fakeApi";

/* ── shared setup (copied from settingsIndexers.test.tsx) ── */

const fsDefault = {
  "GET /api/v1/settings/indexers.flaresolverr_url": () =>
    json({ key: "indexers.flaresolverr_url", value: null, secret: false, is_set: false }),
  "GET /api/v1/indexers/stats": () => json({ days: 7, items: [] }),
};

beforeEach(() => {
  localStorage.clear();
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

function renderSection() {
  const client = makeClient();
  return {
    ...render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <IndexersSection />
        </QueryClientProvider>
      </MemoryRouter>,
    ),
    client,
  };
}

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

/* ── "pasted URL carries the apikey" ── */

describe("Indexers — add with a pasted Torznab URL that carries the key", () => {
  it("creates with a blank key when the URL carries apikey", async () => {
    let postedBody: unknown = null;
    let posts = 0;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": (req) => { posts += 1; postedBody = req.body; return json({ ...indexerA, id: 99 }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "Prowlarr");
    await userEvent.type(screen.getByLabelText("Base URL"), "http://prowlarr:9696/1/api?apikey=K1&extended=1");

    // API key left blank
    await userEvent.click(screen.getByText("Add"));

    await new Promise((r) => setTimeout(r, 50)); // wait for request

    expect(posts).toBe(1);
    expect(postedBody).toEqual({
      name: "Prowlarr",
      base_url: "http://prowlarr:9696/1/api?apikey=K1&extended=1",
      categories: [2000],
      priority: 25,
      enabled: true,
    });
    expect("api_key" in (postedBody as object)).toBe(false);
    expect(screen.queryByText("API key is required.")).toBeNull();
  });

  it("still requires a key when the URL has none", async () => {
    let posts = 0;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": (req) => { posts += 1; return json({ ...indexerA, id: 99 }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "Prowlarr");
    await userEvent.type(screen.getByLabelText("Base URL"), "https://tracker.example.com");

    // API key left blank
    await userEvent.click(screen.getByText("Add"));

    await new Promise((r) => setTimeout(r, 50)); // wait for request

    await screen.findByText("API key is required.");
    expect(posts).toBe(0);
  });

  it("an empty apikey= value does not count", async () => {
    let posts = 0;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": (req) => { posts += 1; return json({ ...indexerA, id: 99 }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "Prowlarr");
    await userEvent.type(screen.getByLabelText("Base URL"), "http://prowlarr:9696/1/api?apikey=&extended=1");

    // API key left blank
    await userEvent.click(screen.getByText("Add"));

    await new Promise((r) => setTimeout(r, 50)); // wait for request

    await screen.findByText("API key is required.");
    expect(posts).toBe(0);
  });

  it("a typed key is still sent", async () => {
    let postedBody: unknown = null;
    let posts = 0;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": (req) => { posts += 1; postedBody = req.body; return json({ ...indexerA, id: 99 }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "Prowlarr");
    await userEvent.type(screen.getByLabelText("Base URL"), "http://prowlarr:9696/1/api?apikey=K1&extended=1");
    await userEvent.type(screen.getByLabelText("API key"), "K1");

    await userEvent.click(screen.getByText("Add"));

    await new Promise((r) => setTimeout(r, 50)); // wait for request

    expect(posts).toBe(1);
    expect((postedBody as { api_key?: string }).api_key).toBe("K1");
  });

  it("the parameter name is matched case-insensitively", async () => {
    let posts = 0;
    const api = fakeApi({ ...fsDefault,
      "GET /api/v1/indexers": () => json([indexerA]),
      "POST /api/v1/indexers": (req) => { posts += 1; return json({ ...indexerA, id: 99 }); },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Add custom Torznab");
    await userEvent.click(screen.getByText("Add custom Torznab"));

    await userEvent.type(screen.getByLabelText("Name"), "Prowlarr");
    await userEvent.type(screen.getByLabelText("Base URL"), "http://prowlarr:9696/1/api?APIKEY=K2");

    // API key left blank
    await userEvent.click(screen.getByText("Add"));

    await new Promise((r) => setTimeout(r, 50)); // wait for request

    expect(posts).toBe(1);
    expect(screen.queryByText("API key is required.")).toBeNull();
  });
});
