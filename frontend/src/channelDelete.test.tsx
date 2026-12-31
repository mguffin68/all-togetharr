import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json, noContent } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// Settings > Notifications: a failed channel delete says why, in the row of that channel (#163).

const failures: Record<string, [Handler, string]> = {
  "it is already gone": [() => json({ detail: "Channel not found" }, 404), "Channel not found"],
  "the server answers 500": [() => json({ detail: "It broke" }, 500), "It broke"],
  "the network fails": [() => { throw new TypeError("Failed to fetch"); }, "Can't reach the server. Check that the backend is running."],
};
const gone = failures["it is already gone"][0];
const broken = failures["the server answers 500"][0];
const START = "Couldn't delete this channel: ";

const channel = (id: number, name: string, day = 1) => ({
  id, type: "webhook", name, enabled: true, events: [], settings: {}, secrets_set: ["url"], created_at: `2026-01-0${day}T00:00:00Z`,
});

const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });

/** Settings > Notifications with the channels Attic (1) and Kitchen (2). */
async function open() {
  const now = { channels: [channel(1, "Attic"), channel(2, "Kitchen")], sent: [] as number[], answer: {} as Record<number, Handler> };
  const remove = (id: number): Handler => (req) => {
    now.sent.push(id);
    if (now.answer[id]) return now.answer[id](req);
    now.channels = now.channels.filter((c) => c.id !== id);
    return noContent();
  };
  fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "ann", role: "admin", auth_source: "local", setup_state: "done" }),
    "GET /api/v1/notifications/settings": () => json({ ntfy_base_url: "https://ntfy.example", app_url: "" }),
    "GET /api/v1/notifications/channels": () => json({ items: now.channels }),
    "DELETE /api/v1/notifications/channels/1": remove(1),
    "DELETE /api/v1/notifications/channels/2": remove(2),
  });
  window.history.replaceState(null, "", "/settings/notifications");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
  await settle();
  await settle();
  return now;
}

const row = (name: string) => screen.getByRole("cell", { name }).closest("tr")!;
const press = async (name: string, button: string) => {
  fireEvent.click(within(row(name)).getByRole("button", { name: button }));
  await settle();
};
const remove = async (name: string) => {
  await press(name, "Delete");
  await press(name, "Confirm");
};
/** The message in the row right below a channel, or null. */
const message = (name: string) => {
  const next = row(name).nextElementSibling as HTMLElement | null;
  return (next && within(next).queryByRole("alert")?.textContent) ?? null;
};
const reload = async () => {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
};
/** An answer that waits until it is let go. */
function held(answer: Handler) {
  let letGo = () => {};
  const wait = new Promise<void>((resolve) => { letGo = resolve; });
  const handler: Handler = async (req) => { await wait; return answer(req); };
  return { handler, letGo: async () => { letGo(); await settle(); } };
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  window.history.replaceState(null, "", "/");
});

describe("a channel delete that fails", () => {
  it.each(Object.entries(failures))("says why below that channel when %s, and a later delete that works ends it", async (_how, [fail, reason]) => {
    const now = await open();
    expect(screen.queryByRole("alert")).toBeNull();
    now.answer[1] = fail;
    await remove("Attic");
    expect(message("Attic")).toBe(START + reason);
    expect(message("Kitchen")).toBeNull();
    expect(screen.getAllByRole("alert")).toHaveLength(1);

    // Confirm is still there. Failing again says it once.
    await press("Attic", "Confirm");
    expect(now.sent).toEqual([1, 1]);
    expect(screen.getAllByRole("alert")).toHaveLength(1);

    delete now.answer[1];
    await press("Attic", "Confirm");
    expect(screen.queryByText("Attic")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("goes away when another channel is deleted", async () => {
    const now = await open();
    now.answer[1] = broken;
    await remove("Attic");
    expect(message("Attic")).toBe(`${START}It broke`);
    await remove("Kitchen");
    expect(screen.queryByText("Kitchen")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("moves to the channel that fails next", async () => {
    const now = await open();
    now.answer = { 1: gone, 2: broken };
    await remove("Attic");
    await remove("Kitchen");
    expect(message("Attic")).toBeNull();
    expect(message("Kitchen")).toBe(`${START}It broke`);
  });

  it("goes away while trying again, and with Cancel", async () => {
    const now = await open();
    now.answer[1] = broken;
    await remove("Attic");
    const again = held(broken);
    now.answer[1] = again.handler;
    await press("Attic", "Confirm");
    expect(screen.queryByRole("alert")).toBeNull();
    await again.letGo();
    expect(message("Attic")).toBe(`${START}It broke`);
    await press("Attic", "Cancel");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(within(row("Attic")).getByRole("button", { name: "Delete" })).toBeTruthy();
  });

  it("is shown for each channel when two deletes run at once", async () => {
    const now = await open();
    const [first, second] = [held(gone), held(broken)];
    now.answer = { 1: first.handler, 2: second.handler };
    await remove("Attic");
    await remove("Kitchen");
    await first.letGo();
    expect(message("Attic")).toBe(`${START}Channel not found`);
    expect(message("Kitchen")).toBeNull();
    await second.letGo();
    expect(message("Attic")).toBe(`${START}Channel not found`);
    expect(message("Kitchen")).toBe(`${START}It broke`);
  });

  it("sends one delete for a double press", async () => {
    const now = await open();
    const slow = held(noContent);
    now.answer[1] = slow.handler;
    await press("Attic", "Delete");
    const confirm = within(row("Attic")).getByRole("button", { name: "Confirm" });
    fireEvent.click(confirm);
    await settle();
    fireEvent.click(confirm);
    await slow.letGo();
    expect(now.sent).toEqual([1]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("stays when the list loads again, and never shows for a new channel with the same id", async () => {
    const now = await open();
    now.answer[2] = gone;
    await remove("Kitchen");
    await reload();
    expect(message("Kitchen")).toBe(`${START}Channel not found`);
    now.channels = [channel(1, "Attic"), channel(2, "Garage", 2)];
    await reload();
    expect(screen.queryByText("Kitchen")).toBeNull();
    expect(row("Garage")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
