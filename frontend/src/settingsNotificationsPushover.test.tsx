import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

function adminUser() {
  return { id: 1, name: "alice", role: "admin", auth_source: "local" } as const;
}

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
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

function renderNotifications() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  window.history.replaceState(null, "", "/settings/notifications");
  render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
  return client;
}

async function openAddForm() {
  await userEvent.click(
    await screen.findByRole("tab", { name: "Notifications" }),
  );
  await waitFor(() => {
    return screen.getByText("No channels yet.");
  });
  await userEvent.click(await screen.findByText("Add channel"));
  const form = screen.getByLabelText("Name").closest("form")!;
  return form;
}

// ── Type select options ────────────────────────────────────────────

describe("Channel type options", () => {
  it("lists the types in order Discord, ntfy, Pushover, Webhook", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    const form = await openAddForm();
    const typeSelect = within(form).getByLabelText("Type") as HTMLSelectElement;
    const labels = within(typeSelect)
      .getAllByRole("option")
      .map((opt) => opt.textContent);
    expect(labels).toEqual(["Discord", "ntfy", "Pushover", "Webhook"]);
  });
});

// ── Adding a Pushover channel ──────────────────────────────────────

describe("Adding a Pushover channel", () => {
  it("shows the pushover fields and sends POST with the exact body shape", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "POST /api/v1/notifications/channels": (req) => {
        postedBody = req.body;
        return json({
          id: 3,
          type: "pushover",
          name: "Phone",
          enabled: true,
          events: ["available"],
          settings: {},
          secrets_set: ["user_key", "app_token"],
          created_at: "2026-12-09T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    const form = await openAddForm();
    const typeSelect = within(form).getByLabelText("Type") as HTMLSelectElement;
    await userEvent.selectOptions(typeSelect, "pushover");

    // Key fields render as password inputs
    const userKey = within(form).getByLabelText(
      "User or group key",
    ) as HTMLInputElement;
    const appToken = within(form).getByLabelText(
      "Application API token",
    ) as HTMLInputElement;
    expect(userKey.type).toBe("password");
    expect(appToken.type).toBe("password");

    // Device and sound render as text inputs
    const device = within(form).getByLabelText(
      "Devices (optional)",
    ) as HTMLInputElement;
    const sound = within(form).getByLabelText(
      "Sound (optional)",
    ) as HTMLInputElement;
    expect(device.type).toBe("text");
    expect(sound.type).toBe("text");

    // Priority renders as a select with the four levels
    const priority = within(form).getByLabelText(
      "Priority",
    ) as HTMLSelectElement;
    expect(priority.tagName).toBe("SELECT");
    const priorityValues = within(priority)
      .getAllByRole("option")
      .map((opt) => (opt as HTMLOptionElement).value);
    expect(priorityValues).toEqual(["", "-2", "-1", "1"]);

    // The Discord-only field is gone
    expect(
      within(form).queryByLabelText("Discord webhook URL"),
    ).toBeNull();

    await userEvent.type(userKey, "u".repeat(30));
    await userEvent.type(appToken, "a".repeat(30));
    await userEvent.type(device, "phone");
    await userEvent.selectOptions(priority, "1");
    await userEvent.type(
      within(form).getByLabelText("Name"),
      "Phone",
    );
    await userEvent.click(
      within(form).getByRole("checkbox", { name: "Available" }),
    );
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => {
      expect(postedBody).toEqual({
        type: "pushover",
        name: "Phone",
        enabled: true,
        events: ["available"],
        settings: {
          user_key: "u".repeat(30),
          app_token: "a".repeat(30),
          device: "phone",
          priority: "1",
        },
      });
    });
  });
});

// ── Editing a saved Pushover channel ───────────────────────────────

describe("Editing a saved Pushover channel", () => {
  it("sends the saved keys as '' and the untouched public fields back", async () => {
    let putBody: unknown;
    const saved = {
      id: 3,
      type: "pushover",
      name: "Phone",
      enabled: true,
      events: ["available"],
      settings: { priority: "-1", sound: "magic" },
      secrets_set: ["user_key", "app_token"],
      created_at: "2026-12-09T12:00:00Z",
    };
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [saved] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "PUT /api/v1/notifications/channels/3": (req) => {
        putBody = req.body;
        return json(saved);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Phone");
    });
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row");
    const getEditForm = () =>
      screen.getByLabelText("User or group key").closest("form")!;
    await userEvent.click(
      within(rows[rows.length - 1]).getByRole("button", { name: "Edit" }),
    );

    // Key inputs are empty with the "kept" placeholder
    const userKey = screen.getByLabelText(
      "User or group key",
    ) as HTMLInputElement;
    const appToken = screen.getByLabelText(
      "Application API token",
    ) as HTMLInputElement;
    expect(userKey.value).toBe("");
    expect(appToken.value).toBe("");
    expect(userKey.placeholder).toBe("Saved. Leave blank to keep.");
    expect(appToken.placeholder).toBe("Saved. Leave blank to keep.");

    // Public fields show the saved values
    const priority = screen.getByLabelText("Priority") as HTMLSelectElement;
    const sound = screen.getByLabelText(
      "Sound (optional)",
    ) as HTMLInputElement;
    expect(priority.value).toBe("-1");
    expect(sound.value).toBe("magic");

    await userEvent.click(
      within(getEditForm()).getByRole("button", { name: "Save" }),
    );
    await waitFor(() => {
      expect(putBody).toEqual({
        name: "Phone",
        enabled: true,
        events: ["available"],
        settings: {
          user_key: "",
          app_token: "",
          priority: "-1",
          sound: "magic",
        },
      });
    });
    // The table row shows the type text "Pushover"
    await waitFor(() => {
      expect(within(screen.getByRole("table")).getByText("Pushover")).toBeTruthy();
    });
  });
});

// ── Adding a Discord channel with the new fields ───────────────────

describe("Adding a Discord channel with username and avatar", () => {
  it("shows the new optional fields and sends only the filled ones", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "POST /api/v1/notifications/channels": (req) => {
        postedBody = req.body;
        return json({
          id: 1,
          type: "discord",
          name: "D",
          enabled: true,
          events: ["available"],
          settings: {},
          secrets_set: [],
          created_at: "2026-12-09T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    const form = await openAddForm();

    const username = within(form).getByLabelText(
      "Bot name (optional)",
    ) as HTMLInputElement;
    const avatar = within(form).getByLabelText(
      "Avatar image URL (optional)",
    ) as HTMLInputElement;
    expect(username.type).toBe("text");
    expect(avatar.type).toBe("text");

    await userEvent.type(
      within(form).getByLabelText("Discord webhook URL"),
      "https://discord.com/api/webhooks/abc",
    );
    await userEvent.type(within(form).getByLabelText("Name"), "D");
    await userEvent.type(username, "Bot");
    await userEvent.click(
      within(form).getByRole("checkbox", { name: "Available" }),
    );
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => {
      expect(postedBody).toEqual({
        type: "discord",
        name: "D",
        enabled: true,
        events: ["available"],
        settings: {
          webhook_url: "https://discord.com/api/webhooks/abc",
          username: "Bot",
        },
      });
    });
  });
});