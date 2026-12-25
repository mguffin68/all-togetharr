import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, healthy, json, noContent } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const AT = "2026-11-21T08:00:00Z";

function adminUser() {
  return { id: 1, name: "alice", role: "admin", auth_source: "local" } as const;
}

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function baseRoutes() {
  return {
    "GET /api/health": healthy(),
    "GET /api/v1/auth/me": () => json(adminUser()),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/root-folders": () => json({ items: [] }),
  } as const;
}

function profile(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    name: `Profile ${id}`,
    must_contain: ["4K"],
    must_not_contain: ["CAM"],
    enabled: true,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    ...extra,
  };
}

function renderProfiles() {
  window.history.replaceState(null, "", "/settings/profiles");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("release profiles section", () => {
  it("lists release profiles", async () => {
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [profile(1, { name: "4K only" })] }),
      "GET /api/v1/delay-profile": () =>
        json({ delay_minutes: 0, bypass_if_highest_quality: false, updated_at: AT }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    await waitFor(() => screen.getByText("4K only"));
  });

  it("posts the profile with terms split from lines, trimmed, blanks dropped", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [] }),
      "GET /api/v1/delay-profile": () =>
        json({ delay_minutes: 0, bypass_if_highest_quality: false, updated_at: AT }),
      "POST /api/v1/release-profiles": (req) => {
        postedBody = req.body;
        return json(profile(1, { name: "4K" }));
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    await userEvent.click(await screen.findByText("Add release profile"));
    await userEvent.type(screen.getByLabelText("Name"), "4K");
    await userEvent.type(screen.getByLabelText(/Must contain/), " 4K \n\nHDR\n");
    await userEvent.type(screen.getByLabelText(/Must not contain/), "CAM\n\n");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() => {
      expect(postedBody).toEqual({
        name: "4K",
        must_contain: ["4K", "HDR"],
        must_not_contain: ["CAM"],
        enabled: true,
      });
    });
  });

  it("shows a 422 validation message after submitting", async () => {
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [] }),
      "GET /api/v1/delay-profile": () =>
        json({ delay_minutes: 0, bypass_if_highest_quality: false, updated_at: AT }),
      "POST /api/v1/release-profiles": () =>
        json({ detail: "Invalid regex in must_contain term 'badterm'" }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    await userEvent.click(await screen.findByText("Add release profile"));
    await userEvent.type(screen.getByLabelText("Name"), "Bad");
    await userEvent.type(screen.getByLabelText(/Must contain/), "badterm");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(await screen.findByText("Invalid regex in must_contain term 'badterm'")).toBeTruthy();
  });

  it("deletes a profile after confirmation", async () => {
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [profile(1, { name: "4K only" })] }),
      "GET /api/v1/delay-profile": () =>
        json({ delay_minutes: 0, bypass_if_highest_quality: false, updated_at: AT }),
      "DELETE /api/v1/release-profiles/1": () => noContent(),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    await screen.findByText("4K only");
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Delete 4K only?")).toBeTruthy();

    expect(
      api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/release-profiles/1"),
    ).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));

    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/release-profiles/1"),
      ).toBe(true);
    });
  });
});

describe("delay profile section", () => {
  it("loads the current values into the form", async () => {
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [] }),
      "GET /api/v1/delay-profile": () =>
        json({ delay_minutes: 45, bypass_if_highest_quality: true, updated_at: AT }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    const input = (await screen.findByLabelText("Delay (minutes)")) as HTMLInputElement;
    expect(input.value).toBe("45");
    const bypass = screen.getByLabelText(/Skip delay/) as HTMLInputElement;
    expect(bypass.checked).toBe(true);
  });

  it("sends edited values on save and shows Saved", async () => {
    let putBody: unknown;
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [] }),
      "GET /api/v1/delay-profile": () =>
        json({ delay_minutes: 45, bypass_if_highest_quality: true, updated_at: AT }),
      "PUT /api/v1/delay-profile": (req) => {
        putBody = req.body;
        return json({ delay_minutes: 90, bypass_if_highest_quality: false, updated_at: AT });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    const input = await screen.findByLabelText("Delay (minutes)");
    await userEvent.clear(input);
    await userEvent.type(input, "90");
    await userEvent.click(screen.getByLabelText(/Skip delay/));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(putBody).toEqual({ delay_minutes: 90, bypass_if_highest_quality: false });
    });
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });

  it("keeps Saved visible after the post-save refetch completes", async () => {
    let gets = 0;
    const api = fakeApi({
      ...baseRoutes(),
      "GET /api/v1/release-profiles": () => json({ items: [] }),
      "GET /api/v1/delay-profile": () =>
        json({
          delay_minutes: gets === 0 ? 45 : 90,
          bypass_if_highest_quality: false,
          updated_at: AT,
        }),
      "PUT /api/v1/delay-profile": () => {
        gets += 1;
        return json({ delay_minutes: 90, bypass_if_highest_quality: false, updated_at: AT });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderProfiles();

    const input = await screen.findByLabelText("Delay (minutes)");
    await userEvent.clear(input);
    await userEvent.type(input, "90");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Saved.")).toBeTruthy();

    await waitFor(() => {
      const delayGets = api.calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/delay-profile",
      );
      expect(delayGets.length).toBeGreaterThanOrEqual(2);
    });

    expect(screen.getByText("Saved.")).toBeTruthy();
  });
});
