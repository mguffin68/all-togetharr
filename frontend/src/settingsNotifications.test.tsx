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

// ── Tab renders and lists channels ─────────────────────────────────

describe("Notifications tab", () => {
  it("renders the notifications tab", async () => {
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
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
  });

  it("lists channels from the API", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "discord",
              name: "Household Discord",
              enabled: true,
              events: ["available", "download_failed"],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Household Discord");
    });
  });

  it("shows empty state text", async () => {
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
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
  });

  // Bug 9: if channels GET fails, show only error + Retry
  it("shows error and Retry when channels GET fails", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({ detail: "Not found" }, 500),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Couldn't load channels.");
    });
    expect(screen.getByText("Retry")).toBeTruthy();
  });
});

// ── Adding a Discord channel ───────────────────────────────────────

describe("Adding a Discord channel", () => {
  it("sends POST with the exact body shape", async () => {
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
          name: "Test Discord",
          enabled: true,
          events: ["available"],
          settings: {},
          secrets_set: [],
          created_at: "2026-11-28T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));
    await userEvent.type(
      screen.getByLabelText("Name"),
      "Test Discord",
    );
    // Locate event checkboxes by their readable labels within the form; an
    // index-based lookup would break whenever the event list changes.
    const form = screen.getByLabelText("Name").closest("form")!;
    await userEvent.click(
      within(form).getByRole("checkbox", { name: "Available" }),
    );
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      expect(postedBody).toEqual({
        type: "discord",
        name: "Test Discord",
        enabled: true,
        events: ["available"],
        settings: {},
      });
    });
  });

  // Bug 3: pick ntfy, type topic, switch to Discord, fill webhook URL, save
  // POST body settings must be exactly {webhook_url: ...}
  it("type change resets settings so POST body has only the new type's fields", async () => {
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
          name: "Discord channel",
          enabled: true,
          events: [],
          settings: { webhook_url: "https://discord.com/api/webhooks/abc" },
          secrets_set: [],
          created_at: "2026-11-28T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));
    // Pick ntfy
    await userEvent.selectOptions(
      screen.getByLabelText("Type"),
      "ntfy",
    );
    // Type a topic
    await userEvent.type(screen.getByLabelText("Topic"), "my-topic");
    // Switch to Discord — settings should reset
    await userEvent.selectOptions(
      screen.getByLabelText("Type"),
      "discord",
    );
    // Fill webhook URL
    await userEvent.type(
      screen.getByLabelText("Discord webhook URL"),
      "https://discord.com/api/webhooks/abc",
    );
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      expect(postedBody).toEqual({
        type: "discord",
        name: "",
        enabled: true,
        events: [],
        settings: { webhook_url: "https://discord.com/api/webhooks/abc" },
      });
    });
  });

  // Labels must be human words, not raw setting keys
  it("labels every type's settings fields with a readable name", async () => {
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
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));

    // discord is the default type
    expect(screen.getByLabelText("Discord webhook URL")).toBeTruthy();
    expect(screen.queryByLabelText("webhook url")).toBeNull();

    // ntfy has topic + token
    await userEvent.selectOptions(screen.getByLabelText("Type"), "ntfy");
    const topicInput = screen.getByLabelText("Topic") as HTMLInputElement;
    expect(topicInput.placeholder).toBe("family-media");
    expect(screen.getByLabelText("Access token (optional)")).toBeTruthy();
    expect(
      (screen.getByLabelText("Access token (optional)") as HTMLInputElement)
        .placeholder,
    ).toBe("Optional");
    expect(screen.queryByLabelText("Discord webhook URL")).toBeNull();

    // webhook has a generic URL field
    await userEvent.selectOptions(screen.getByLabelText("Type"), "webhook");
    const urlInput = screen.getByLabelText("Webhook URL") as HTMLInputElement;
    expect(urlInput.placeholder).toBe("https://example.com/hook");
    expect(screen.queryByLabelText("Topic")).toBeNull();
  });
});

// ── Event checkboxes (Task 123: upgrade / deleted / download_warning) ───

describe("Event checkboxes", () => {
  it("renders the ten event checkboxes in backend order with readable labels", async () => {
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
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));
    const form = screen.getByLabelText("Name").closest("form")!;
    const checkboxes = within(form).getAllByRole("checkbox");
    // The first checkbox is "Enabled"; the remaining ten are the events, in the
    // exact order the backend exposes them.
    const eventLabels = checkboxes
      .map((cb) => cb.closest("label")?.textContent?.trim() ?? "")
      .slice(1);
    expect(eventLabels).toEqual([
      "Requested",
      "Grabbed",
      "Imported",
      "Upgrade",
      "Available",
      "Download failed",
      "Download warning",
      "Import failed",
      "Deleted",
      "Health issue",
    ]);
  });

  it("round-trips the three new events in the POST body when they are selected", async () => {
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
          name: "New events",
          enabled: true,
          events: ["upgrade", "download_warning", "deleted"],
          settings: {},
          secrets_set: [],
          created_at: "2026-12-17T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));
    await userEvent.type(screen.getByLabelText("Name"), "New events");
    const form = screen.getByLabelText("Name").closest("form")!;
    // Select the three new events in the order they appear in the form.
    await userEvent.click(
      within(form).getByRole("checkbox", { name: "Upgrade" }),
    );
    await userEvent.click(
      within(form).getByRole("checkbox", { name: "Download warning" }),
    );
    await userEvent.click(
      within(form).getByRole("checkbox", { name: "Deleted" }),
    );
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => {
      expect(postedBody).toEqual({
        type: "discord",
        name: "New events",
        enabled: true,
        events: ["upgrade", "download_warning", "deleted"],
        settings: {},
      });
    });
  });
});

// ── Editing an ntfy channel with a saved token ─────────────────────

describe("Editing an ntfy channel with a saved token", () => {
  it("shows the 'Saved. Leave blank to keep.' placeholder and sends token: '' when left blank", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "ntfy",
              name: "Household ntfy",
              enabled: true,
              events: ["available", "download_failed"],
              settings: { topic: "family-media" },
              secrets_set: ["token"],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "PUT /api/v1/notifications/channels/1": (req) => {
        postedBody = req.body;
        return json({
          id: 1,
          type: "ntfy",
          name: "Household ntfy",
          enabled: true,
          events: ["available", "download_failed"],
          settings: { topic: "family-media" },
          secrets_set: ["token"],
          created_at: "2026-11-28T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Household ntfy");
    });
    await userEvent.click(screen.getByText("Edit"));
    const tokenInput = screen.getByLabelText(
      "Access token (optional)",
    ) as HTMLInputElement;
    expect(tokenInput.placeholder).toBe(
      "Saved. Leave blank to keep.",
    );
    // Leave token blank (it starts empty for secrets)
    const saveBtn = document.querySelector<HTMLElement>(
      ".settings-add-form .btn--primary",
    );
    expect(saveBtn).toBeTruthy();
    await userEvent.click(saveBtn!);
    await waitFor(() => {
      expect(postedBody).toEqual({
        name: "Household ntfy",
        enabled: true,
        events: ["available", "download_failed"],
        settings: { topic: "family-media", token: "" },
      });
    });
  });

  // Bug 1: Edit A, then Edit B: the form shows B's name
  it("remounts form per channel so editing B shows B's name", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "discord",
              name: "Channel A",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
            {
              id: 2,
              type: "ntfy",
              name: "Channel B",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Channel A");
    });
    // Edit channel A
    const rowA = Array.from(document.querySelectorAll<HTMLTableRowElement>("tr")).find(
      (tr) => tr.textContent?.includes("Channel A"),
    );
    expect(rowA).toBeTruthy();
    const editBtnA = rowA!.querySelector<HTMLButtonElement>("button");
    expect(editBtnA).toBeTruthy();
    await userEvent.click(editBtnA!);
    await waitFor(() => {
      const nameInput = document.querySelector<HTMLInputElement>(
        '#channel-name',
      );
      expect(nameInput?.value).toBe("Channel A");
    });
    // Cancel
    await userEvent.click(screen.getByText("Cancel"));
    // Edit channel B
    const rowB = Array.from(document.querySelectorAll<HTMLTableRowElement>("tr")).find(
      (tr) => tr.textContent?.includes("Channel B"),
    );
    expect(rowB).toBeTruthy();
    const editBtnB = rowB!.querySelector<HTMLButtonElement>("button");
    expect(editBtnB).toBeTruthy();
    await userEvent.click(editBtnB!);
    await waitFor(() => {
      const nameInput = document.querySelector<HTMLInputElement>(
        '#channel-name',
      );
      // Bug 1: form remounts so it shows B's name, not A's
      expect(nameInput?.value).toBe("Channel B");
    });
  });
});

// ── 422 detail from POST is shown in the form ──────────────────────

describe("422 detail from POST is shown in the form", () => {
  it("displays the error message", async () => {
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
      "POST /api/v1/notifications/channels": () =>
        json({ detail: "webhook_url must start with https://discord.com/api/webhooks/" }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));
    await userEvent.type(screen.getByLabelText("Name"), "Bad webhook");
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      const form = document.querySelector<HTMLElement>(
        ".settings-add-form",
      );
      expect(form).toBeTruthy();
      expect(form!.textContent).toContain(
        "webhook_url must start with https://discord.com/api/webhooks/",
      );
    });
  });

  // Bug 5: 422 on POST, then Cancel, then Add channel again: old error is gone
  it("error is cleared after Cancel and re-Add", async () => {
    let callCount = 0;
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
      "POST /api/v1/notifications/channels": () => {
        callCount++;
        // First call fails, second succeeds
        if (callCount === 1) {
          return json({ detail: "Bad webhook URL" }, 422);
        }
        return json({
          id: 1, type: "discord", name: "Good", enabled: true,
          events: [], settings: { webhook_url: "https://discord.com/api/webhooks/ok" },
          secrets_set: [], created_at: "2026-11-28T12:00:00Z",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("No channels yet.");
    });
    await userEvent.click(await screen.findByText("Add channel"));
    await userEvent.type(screen.getByLabelText("Name"), "Bad");
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      expect(screen.getByText("Bad webhook URL")).toBeTruthy();
    });
    // Cancel
    await userEvent.click(screen.getByText("Cancel"));
    // Add channel again
    await userEvent.click(await screen.findByText("Add channel"));
    // Error must be gone before submitting again
    expect(screen.queryByText("Bad webhook URL")).toBeNull();
    await userEvent.type(screen.getByLabelText("Name"), "Good");
    await userEvent.type(
      screen.getByLabelText("Discord webhook URL"),
      "https://discord.com/api/webhooks/ok",
    );
    await userEvent.click(screen.getByText("Add"));
    await waitFor(() => {
      // Should succeed without the old error
      expect(screen.queryByText("Bad webhook URL")).toBeNull();
    });
  });
});

// ── Test button: success and failure ───────────────────────────────

describe("Test button", () => {
  it("shows 'Test sent.' on success", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "discord",
              name: "Test Discord",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "POST /api/v1/notifications/channels/1/test": () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Test Discord");
    });
    const testBtn = document.querySelectorAll<HTMLElement>(
      ".settings-table .btn",
    )[1];
    await userEvent.click(testBtn);
    await waitFor(() => {
      return screen.getByText("Test sent.");
    });
  });

  // Updated: assert "Connection refused" is in Channel B's row and "Test sent." in Channel A's row
  it("shows the 502 detail on failure, on the right row only", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "discord",
              name: "Channel A",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
            {
              id: 2,
              type: "ntfy",
              name: "Channel B",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "POST /api/v1/notifications/channels/1/test": () =>
        json({ ok: true }),
      "POST /api/v1/notifications/channels/2/test": () =>
        json({ detail: "Connection refused" }, 502),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Channel A");
    });

    // Find all table rows
    const rows = Array.from(
      document.querySelectorAll<HTMLTableRowElement>(
        ".settings-table tbody tr",
      ),
    );
    expect(rows.length).toBe(2);

    // Test channel 1 (success) — first row
    const rowA = rows[0];
    const editBtnA = rowA.querySelector<HTMLButtonElement>("button");
    expect(editBtnA).toBeTruthy();
    await userEvent.click(editBtnA!);
    // The first row's buttons: Edit, Test, Delete
    const buttonsA = rowA.querySelectorAll<HTMLButtonElement>("button");
    await userEvent.click(buttonsA[1]); // Test button
    await waitFor(() => {
      // Bug 7: "Test sent." uses mute class
      expect(within(rowA).getByText("Test sent.")).toBeTruthy();
    });

    // Test channel 2 (failure) — second row
    const rowB = rows[1];
    const buttonsB = rowB.querySelectorAll<HTMLButtonElement>("button");
    await userEvent.click(buttonsB[1]); // Test button
    await waitFor(() => {
      // "Connection refused" should be in Channel B's row
      expect(within(rowB).getByText("Connection refused")).toBeTruthy();
      // And NOT in Channel A's row
      expect(within(rowA).queryByText("Connection refused")).toBeNull();
    });
  });

  // After a Test finishes, that row's Edit button is enabled again (catches bug 2)
  it("row re-enables after Test completes", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "discord",
              name: "Test Channel",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "POST /api/v1/notifications/channels/1/test": () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("Test Channel");
    });

    const rows = Array.from(
      document.querySelectorAll<HTMLTableRowElement>(
        ".settings-table tbody tr",
      ),
    );
    const row = rows[0];
    const testBtn = row.querySelectorAll<HTMLButtonElement>("button")[1];

    // Click Test
    await userEvent.click(testBtn);

    // Wait for the test result to appear (mutation completed)
    await waitFor(() => {
      return screen.getByText("Test sent.");
    });

    // After Test completes, Edit should be enabled again
    // Re-query the button since React may have replaced the DOM node
    const editBtn = row.querySelectorAll<HTMLButtonElement>("button")[0];
    expect(editBtn.disabled).toBe(false);
  });
});

// ── Delete needs Confirm before DELETE ─────────────────────────────

describe("Delete needs Confirm before DELETE request", () => {
  it("does not DELETE until Confirm is clicked", async () => {
    let deleteCalled = false;
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () =>
        json({
          items: [
            {
              id: 1,
              type: "discord",
              name: "ToDelete",
              enabled: true,
              events: [],
              settings: {},
              secrets_set: [],
              created_at: "2026-11-28T12:00:00Z",
            },
          ],
        }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.sh" }),
      "DELETE /api/v1/notifications/channels/1": () => {
        deleteCalled = true;
        return new Response(null, { status: 204 });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ToDelete");
    });
    // Click Delete to show Confirm/Cancel
    await userEvent.click(screen.getByText("Delete"));
    // Confirm should now be visible
    expect(screen.getByText("Confirm")).toBeTruthy();
    // Click Cancel
    await userEvent.click(screen.getByText("Cancel"));
    // Confirm should be gone
    expect(() => screen.getByText("Confirm")).toThrow();
    expect(deleteCalled).toBe(false);
    // Click Delete again and Confirm
    await userEvent.click(screen.getByText("Delete"));
    await userEvent.click(screen.getByText("Confirm"));
    await waitFor(() => {
      expect(deleteCalled).toBe(true);
    });
  });
});

// ── ntfy server save sends PUT ─────────────────────────────────────

describe("ntfy server save", () => {
  it("sends PUT with ntfy_base_url", async () => {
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
      "PUT /api/v1/notifications/settings": (req) => {
        postedBody = req.body;
        return json({
          ntfy_base_url: "https://ntfy.example.com",
          app_url: "",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    const urlInput = screen.getByLabelText("Base URL");
    await userEvent.clear(urlInput);
    await userEvent.type(urlInput, "https://ntfy.example.com");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect(postedBody).toEqual({
        ntfy_base_url: "https://ntfy.example.com",
        app_url: "",
      });
    });
  });

  it("loads an empty App URL field when the settings response has no app_url", async () => {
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
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    const appUrlInput = screen.getByLabelText(
      "App URL for links in notifications",
    ) as HTMLInputElement;
    expect(appUrlInput.type).toBe("url");
    expect(appUrlInput.value).toBe("");
    expect(appUrlInput.placeholder).toBe("https://media.example.com");
    expect(
      screen.getByText("notification links (e.g. in Discord embeds) point here", {
        exact: false,
      }),
    ).toBeTruthy();
  });

  it("sends PUT with the typed App URL alongside the ntfy base URL", async () => {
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
        json({
          ntfy_base_url: "https://ntfy.sh",
          app_url: "https://media.example.com",
        }),
      "PUT /api/v1/notifications/settings": (req) => {
        postedBody = req.body;
        return json({
          ntfy_base_url: "https://ntfy.sh",
          app_url: "https://media.example.com",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    const appUrlInput = screen.getByLabelText(
      "App URL for links in notifications",
    ) as HTMLInputElement;
    expect(appUrlInput.value).toBe("https://media.example.com");
    await userEvent.clear(appUrlInput);
    await userEvent.type(appUrlInput, "https://home.example.net");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect(postedBody).toEqual({
        ntfy_base_url: "https://ntfy.sh",
        app_url: "https://home.example.net",
      });
    });
  });

  it("sends an empty App URL in the PUT body when the field is cleared", async () => {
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
        json({
          ntfy_base_url: "https://ntfy.sh",
          app_url: "https://media.example.com",
        }),
      "PUT /api/v1/notifications/settings": (req) => {
        postedBody = req.body;
        return json({
          ntfy_base_url: "https://ntfy.sh",
          app_url: "",
        });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    const appUrlInput = screen.getByLabelText(
      "App URL for links in notifications",
    ) as HTMLInputElement;
    await userEvent.clear(appUrlInput);
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect(postedBody).toEqual({
        ntfy_base_url: "https://ntfy.sh",
        app_url: "",
      });
    });
  });

  it("shows 'Saved.' and keeps the value after saving", async () => {
    let saved = "https://ntfy.sh";
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: saved }),
      "PUT /api/v1/notifications/settings": (req) => {
        saved = (req.body as { ntfy_base_url: string }).ntfy_base_url;
        return json({ ntfy_base_url: saved });
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    const urlInput = screen.getByLabelText("Base URL") as HTMLInputElement;
    await userEvent.clear(urlInput);
    await userEvent.type(urlInput, "https://ntfy.example.com");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      return screen.getByText("Saved.");
    });
    expect(urlInput.value).toBe("https://ntfy.example.com");
  });

  // Bug 16: help-text shown for self-hosted URL, hidden for ntfy.sh
  it("shows help-text for a self-hosted ntfy URL", async () => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: "https://ntfy.example.com" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    expect(screen.getByText(/Self-hosted server and iPhone/)).toBeTruthy();
    expect(screen.getByText(/upstream-base-url/)).toBeTruthy();
    expect(
      screen.getByLabelText("Base URL").getAttribute("aria-describedby"),
    ).toBe("ntfy-server-help");
    const link = screen.getByRole("link", { name: "ntfy docs" });
    expect(link.getAttribute("href")).toBe(
      "https://docs.ntfy.sh/config/#ios-instant-notifications",
    );
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noreferrer");
  });

  it.each([
    "https://ntfy.sh/",
    "http://ntfy.sh",
    "HTTPS://NTFY.SH",
    "  https://ntfy.sh  ",
  ])("hides help-text and aria-describedby for %s", async (baseUrl) => {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/me": () => json(adminUser()),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/root-folders": () => json({ items: [] }),
      "GET /api/v1/settings/tmdb.api_key": () =>
        json({ key: "tmdb.api_key", value: null, secret: true, is_set: false }),
      "GET /api/v1/notifications/channels": () => json({ items: [] }),
      "GET /api/v1/notifications/settings": () =>
        json({ ntfy_base_url: baseUrl }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderNotifications();
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    expect(
      screen.queryByText(/Self-hosted server and iPhone/),
    ).toBeNull();
    expect(
      screen.getByLabelText("Base URL").getAttribute("aria-describedby"),
    ).toBeNull();
  });

  it("hides help-text while user types (draft differs from loaded)", async () => {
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
    await userEvent.click(
      await screen.findByRole("tab", { name: "Notifications" }),
    );
    await waitFor(() => {
      return screen.getByText("ntfy server");
    });
    // Initially hidden for ntfy.sh
    expect(
      screen.queryByText(/Self-hosted server and iPhone/),
    ).toBeNull();
    // Type a self-hosted URL
    const urlInput = screen.getByLabelText("Base URL") as HTMLInputElement;
    await userEvent.clear(urlInput);
    expect(
      screen.queryByText(/Self-hosted server and iPhone/),
    ).toBeNull();
    expect(urlInput.getAttribute("aria-describedby")).toBeNull();
    await userEvent.type(urlInput, "https://ntfy.example.com");
    // Help should now appear
    expect(screen.getByText(/Self-hosted server and iPhone/)).toBeTruthy();
    expect(urlInput.getAttribute("aria-describedby")).toBe("ntfy-server-help");
  });
});
