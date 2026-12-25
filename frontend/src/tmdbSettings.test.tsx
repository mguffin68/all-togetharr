import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { within } from "@testing-library/react";

import TmdbSection from "./settings/TmdbSection";
import { fakeApi, json, noContent, type FakeRequest } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderSection(props: { compact?: boolean } = {}) {
  return render(
    <QueryClientProvider client={makeClient()}>
      <TmdbSection {...props} />
    </QueryClientProvider>,
  );
}

function setting(isSet: boolean) {
  return { key: "tmdb.api_key", value: null, secret: true, is_set: isSet };
}

/** Default stubs for the Discover settings rows below the API key form. */
function discoverSettings(): Record<string, () => Response> {
  return {
    "GET /api/v1/settings/tmdb.language": () =>
      json({ key: "tmdb.language", value: "en-US", secret: false, is_set: false }),
    "GET /api/v1/settings/tmdb.discover_region": () =>
      json({ key: "tmdb.discover_region", value: null, secret: false, is_set: false }),
    "GET /api/v1/settings/tmdb.discover_languages": () =>
      json({ key: "tmdb.discover_languages", value: [], secret: false, is_set: false }),
  };
}

describe("TmdbSection — status tag", () => {
  it("shows Not set when is_set is false", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(false)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const tag = await screen.findByText("Not set");
    expect(tag.className).toContain("tag--neutral");
    expect(tag.className).not.toContain("tag--bad");
  });

  it("shows Key set when is_set is true", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const tag = await screen.findByText("Key set");
    expect(tag.className).toContain("tag--ok");
  });

  it("uses a password input", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(false)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = await screen.findByLabelText("API key (v3)");
    expect((input as HTMLInputElement).type).toBe("password");
  });
});

describe("TmdbSection — Save", () => {
  it("sends the typed value in the PUT body and clears the field", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(false)),
      "PUT /api/v1/settings/tmdb.api_key": (req: FakeRequest) => {
        putBody = req.body;
        return json(setting(true));
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = await screen.findByLabelText("API key (v3)");
    await userEvent.type(input, "my-secret-key");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(putBody).toEqual({ value: "my-secret-key" });
    });
    await waitFor(() => {
      expect((input as HTMLInputElement).value).toBe("");
    });
  });

  it("keeps the placeholder when a key is set", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = await screen.findByLabelText("API key (v3)");
    expect((input as HTMLInputElement).placeholder).toBe("••••••••");
  });
});

describe("TmdbSection — Test", () => {
  it("sends the typed key in the body and shows Key works.", async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(false)),
      "POST /api/v1/settings/tmdb/test": (req: FakeRequest) => {
        postBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = await screen.findByLabelText("API key (v3)");
    await userEvent.type(input, "typed-key-abc");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("Key works.");
    expect(postBody).toEqual({ api_key: "typed-key-abc" });
  });

  it("shows the mapped error for an unauthorized key", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(false)),
      "POST /api/v1/settings/tmdb/test": () => json({ ok: false, error: "unauthorized" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const input = await screen.findByLabelText("API key (v3)");
    await userEvent.type(input, "bad-key");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("Failed: TMDB rejected this key");
  });

  it("sends no body key when the field is empty", async () => {
    let postBody: unknown = null;
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
      "POST /api/v1/settings/tmdb/test": (req: FakeRequest) => {
        postBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Key set");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("Key works.");
    expect(postBody).toBeUndefined();
  });
});

describe("TmdbSection — Remove", () => {
  it("requires the confirm step, then sends DELETE", async () => {
    let deleteCalled = false;
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
      "DELETE /api/v1/settings/tmdb.api_key": () => {
        deleteCalled = true;
        return noContent();
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Key set");
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));

    const panel = screen.getByRole("region");
    expect(within(panel).getByText("Remove the key? Adding movies will stop working.")).toBeTruthy();
    expect(deleteCalled).toBe(false);

    await userEvent.click(within(panel).getByRole("button", { name: "Confirm" }));

    await waitFor(() => {
      expect(deleteCalled).toBe(true);
    });
  });

  it("cancels the confirm step without sending DELETE", async () => {
    let deleteCalled = false;
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
      "DELETE /api/v1/settings/tmdb.api_key": () => {
        deleteCalled = true;
        return noContent();
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Key set");
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.getByRole("button", { name: "Remove" })).toBeTruthy();
    expect(deleteCalled).toBe(false);
  });

  it("hides Remove when no key is set", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(false)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Not set");
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });
});

describe("TmdbSection — compact", () => {
  it("hides the Discover settings and sends no requests for them", async () => {
    const api = fakeApi({
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection({ compact: true });

    expect(await screen.findByLabelText("API key (v3)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
    expect(screen.queryByLabelText("Display Language")).toBeNull();
    expect(screen.queryByLabelText("Discover Region")).toBeNull();
    expect(screen.queryByLabelText("Discover Language")).toBeNull();
    expect(screen.queryByRole("form", { name: "Discover settings" })).toBeNull();
    const paths = api.calls.map((c) => c.path);
    expect(paths).not.toContain("/api/v1/settings/tmdb.language");
    expect(paths).not.toContain("/api/v1/settings/tmdb.discover_region");
    expect(paths).not.toContain("/api/v1/settings/tmdb.discover_languages");
  });

  it("still shows the Discover settings without compact", async () => {
    const api = fakeApi({
      ...discoverSettings(),
      "GET /api/v1/settings/tmdb.api_key": () => json(setting(true)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    expect(await screen.findByLabelText("Display Language")).toBeTruthy();
    expect(screen.getByLabelText("Discover Region")).toBeTruthy();
    expect(screen.getByLabelText("Discover Language")).toBeTruthy();
    expect(screen.getByRole("form", { name: "Discover settings" })).toBeTruthy();
  });
});
