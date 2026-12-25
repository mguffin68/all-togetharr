import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import FanartSection from "./settings/FanartSection";
import { fakeApi, json, type FakeRequest } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "/");
});

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderSection() {
  return render(
    <QueryClientProvider client={makeClient()}>
      <FanartSection />
    </QueryClientProvider>,
  );
}

function enabledSetting(value: boolean, isSet = false) {
  return { key: "fanart.enabled", value, secret: false, is_set: isSet };
}

function secretSetting(key: string, isSet: boolean) {
  return { key, value: null, secret: true, is_set: isSet };
}

function fanartApi(overrides: Record<string, (req: FakeRequest) => Response> = {}) {
  return fakeApi({
    "GET /api/v1/settings/fanart.enabled": () => json(enabledSetting(false)),
    "GET /api/v1/settings/fanart.api_key": () => json(secretSetting("fanart.api_key", false)),
    "GET /api/v1/settings/fanart.client_key": () => json(secretSetting("fanart.client_key", false)),
    ...overrides,
  });
}

describe("FanartSection — status and write-only secrets", () => {
  it("shows Disabled by default with the enabled checkbox unchecked", async () => {
    const api = fanartApi();
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const tag = await screen.findByText("Disabled", { selector: ".tag" });
    expect(tag.className).toContain("tag--neutral");
    expect(tag.className).not.toContain("tag--bad");
    expect((screen.getByLabelText("Enabled") as HTMLInputElement).checked).toBe(false);
  });

  it("shows Enabled when the stored value is true", async () => {
    const api = fanartApi({
      "GET /api/v1/settings/fanart.enabled": () => json(enabledSetting(true, true)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const tag = await screen.findByText("Enabled", { selector: ".tag" });
    expect(tag.className).toContain("tag--ok");
    expect((screen.getByLabelText("Enabled") as HTMLInputElement).checked).toBe(true);
  });

  it("keeps both keys write-only with the leave-blank-to-keep placeholder", async () => {
    const api = fanartApi({
      "GET /api/v1/settings/fanart.api_key": () => json(secretSetting("fanart.api_key", true)),
      "GET /api/v1/settings/fanart.client_key": () => json(secretSetting("fanart.client_key", true)),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const apiKey = await screen.findByLabelText("API key");
    const clientKey = await screen.findByLabelText("Client key (optional)");
    expect((apiKey as HTMLInputElement).type).toBe("password");
    expect((clientKey as HTMLInputElement).type).toBe("password");
    expect((apiKey as HTMLInputElement).placeholder).toBe("Saved — leave blank to keep");
    expect((clientKey as HTMLInputElement).placeholder).toBe("Saved — leave blank to keep");
    // The secret value is never echoed into the field.
    expect((apiKey as HTMLInputElement).value).toBe("");
    expect((clientKey as HTMLInputElement).value).toBe("");
  });

  it("shows the helper text", async () => {
    const api = fanartApi();
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    expect(await screen.findByText(/Adds backgrounds and more poster choices/)).toBeTruthy();
  });
});

describe("FanartSection — Save", () => {
  it("PUTs enabled, api key and client key, then clears the fields", async () => {
    const puts: { key: string; value: unknown }[] = [];
    const api = fanartApi({
      "PUT /api/v1/settings/fanart.enabled": (req: FakeRequest) => {
        puts.push({ key: "fanart.enabled", value: (req.body as { value: unknown }).value });
        return json(enabledSetting(true, true));
      },
      "PUT /api/v1/settings/fanart.api_key": (req: FakeRequest) => {
        puts.push({ key: "fanart.api_key", value: (req.body as { value: unknown }).value });
        return json(secretSetting("fanart.api_key", true));
      },
      "PUT /api/v1/settings/fanart.client_key": (req: FakeRequest) => {
        puts.push({ key: "fanart.client_key", value: (req.body as { value: unknown }).value });
        return json(secretSetting("fanart.client_key", true));
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const enabled = await screen.findByLabelText("Enabled");
    await userEvent.click(enabled);
    const apiKey = screen.getByLabelText("API key");
    await userEvent.type(apiKey, "my-api-key");
    const clientKey = screen.getByLabelText("Client key (optional)");
    await userEvent.type(clientKey, "my-client-key");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(puts).toEqual([
        { key: "fanart.enabled", value: true },
        { key: "fanart.api_key", value: "my-api-key" },
        { key: "fanart.client_key", value: "my-client-key" },
      ]);
    });
    await waitFor(() => {
      expect((apiKey as HTMLInputElement).value).toBe("");
      expect((clientKey as HTMLInputElement).value).toBe("");
    });
  });

  it("keeps the stored key when the key fields are left blank", async () => {
    const api = fanartApi({
      "GET /api/v1/settings/fanart.api_key": () => json(secretSetting("fanart.api_key", true)),
      "PUT /api/v1/settings/fanart.api_key": () => {
        throw new Error("should not PUT the key");
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    // Nothing changed: Save is disabled.
    await screen.findByText("Disabled");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("only PUTs the enabled flag when the checkbox changed", async () => {
    const puts: string[] = [];
    const api = fanartApi({
      "PUT /api/v1/settings/fanart.enabled": () => {
        puts.push("fanart.enabled");
        return json(enabledSetting(true, true));
      },
      "PUT /api/v1/settings/fanart.api_key": () => {
        puts.push("fanart.api_key");
        return json(secretSetting("fanart.api_key", true));
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const apiKey = await screen.findByLabelText("API key");
    await userEvent.type(apiKey, "only-key");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(puts).toEqual(["fanart.api_key"]);
    });
  });
});

describe("FanartSection — Test", () => {
  it("sends the typed keys in the body and shows ok", async () => {
    let postBody: unknown = null;
    const api = fanartApi({
      "POST /api/v1/settings/fanart/test": (req: FakeRequest) => {
        postBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    const apiKey = await screen.findByLabelText("API key");
    await userEvent.type(apiKey, "typed-key-abc");
    const clientKey = screen.getByLabelText("Client key (optional)");
    await userEvent.type(clientKey, "typed-client-xyz");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("fanart.tv works.");
    expect(postBody).toEqual({ api_key: "typed-key-abc", client_key: "typed-client-xyz" });
  });

  it("sends no body when the fields are empty", async () => {
    let postBody: unknown = null;
    const api = fanartApi({
      "POST /api/v1/settings/fanart/test": (req: FakeRequest) => {
        postBody = req.body;
        return json({ ok: true });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Disabled");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("fanart.tv works.");
    expect(postBody).toBeUndefined();
  });

  it("shows the readable detail on failure", async () => {
    const api = fanartApi({
      "POST /api/v1/settings/fanart/test": () =>
        json({ ok: false, error_kind: "unauthorized", detail: "fanart.tv API authentication failed" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderSection();

    await screen.findByText("Disabled");
    await userEvent.click(screen.getByRole("button", { name: "Test" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("fanart.tv API authentication failed");
  });
});
