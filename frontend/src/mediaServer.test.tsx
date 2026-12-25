import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import { signInServer, useMediaServerName } from "./mediaServer";
import { fakeApi, json } from "./test/fakeApi";

function NameProbe() {
  const name = useMediaServerName();
  return <div>{name === null ? "none" : name}</div>;
}

function renderProbe(ui: ReactElement, client?: QueryClient) {
  const queryClient =
    client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
}

function setupCalls(calls: { method: string; path: string }[]) {
  return calls.filter((call) => call.method === "GET" && call.path === "/api/v1/auth/setup").length;
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("signInServer", () => {
  it("returns the media server when Jellyfin is active", () => {
    expect(
      signInServer({
        required: false,
        media_server: { kind: "jellyfin", name: "Jellyfin" },
      }),
    ).toEqual({ kind: "jellyfin", name: "Jellyfin" });
  });

  it("returns the media server when Silo is active", () => {
    expect(
      signInServer({
        required: false,
        media_server: { kind: "silo", name: "Silo" },
      }),
    ).toEqual({ kind: "silo", name: "Silo" });
  });

  it("uses a custom server name from the setup payload", () => {
    expect(
      signInServer({
        required: false,
        media_server: { kind: "silo", name: "Silo at home" },
      }),
    ).toEqual({ kind: "silo", name: "Silo at home" });
  });

  it("falls back to the kind name when media_server has no name", () => {
    expect(
      signInServer({ required: false, media_server: { kind: "silo" } }),
    ).toEqual({ kind: "silo", name: "Silo" });
    expect(
      signInServer({ required: false, media_server: { kind: "jellyfin", name: "" } }),
    ).toEqual({ kind: "jellyfin", name: "Jellyfin" });
  });

  it("returns null when media_server is an unknown kind even if jellyfin_enabled is true", () => {
    expect(
      signInServer({
        required: false,
        jellyfin_enabled: true,
        media_server: { kind: "emby", name: "Emby" },
      }),
    ).toBeNull();
  });

  it("returns null when media_server is null even if jellyfin_enabled is true", () => {
    expect(
      signInServer({ required: false, jellyfin_enabled: true, media_server: null }),
    ).toBeNull();
  });

  it("falls back to Jellyfin when media_server is missing and jellyfin_enabled is true", () => {
    expect(
      signInServer({ required: false, jellyfin_enabled: true }),
    ).toEqual({ kind: "jellyfin", name: "Jellyfin" });
  });

  it("returns null when media_server is missing and jellyfin_enabled is false or absent", () => {
    expect(signInServer({ required: false, jellyfin_enabled: false })).toBeNull();
    expect(signInServer({ required: false })).toBeNull();
  });

  it("returns null for a missing or non-object setup payload", () => {
    expect(signInServer(null)).toBeNull();
    expect(signInServer(undefined)).toBeNull();
    expect(signInServer("nope")).toBeNull();
  });
});

describe("useMediaServerName", () => {
  it("returns Silo when media_server is Silo", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderProbe(<NameProbe />);

    expect(await screen.findByText("Silo")).toBeTruthy();
  });

  it("returns Jellyfin when media_server names Jellyfin", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderProbe(<NameProbe />);

    expect(await screen.findByText("Jellyfin")).toBeTruthy();
  });

  it("returns null when media_server is null", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: null }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderProbe(<NameProbe />);

    expect(await screen.findByText("none")).toBeTruthy();
  });

  it("returns Jellyfin when the media_server field is missing", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () => json({ required: false }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderProbe(<NameProbe />);

    expect(await screen.findByText("Jellyfin")).toBeTruthy();
  });

  it("does not fetch again when the setup data is already cached", async () => {
    const api = fakeApi({
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["auth-setup"], {
      required: false,
      media_server: { kind: "silo", name: "Silo" },
    });

    renderProbe(<NameProbe />, client);

    expect(await screen.findByText("Silo")).toBeTruthy();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(setupCalls(api.calls)).toBe(0);
  });
});
