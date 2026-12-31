import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type Handler, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

// An indexer form that fails to load offers Retry and Cancel (#162).

const failures: Record<string, [Handler, string]> = {
  "the network fails": [() => { throw new TypeError("Failed to fetch"); }, "Can't reach the server. Check that the backend is running."],
  "the server answers 500": [() => json({ detail: "It broke" }, 500), "It broke"],
  "a proxy answers 404": [() => new Response("<h1>Not found</h1>", { status: 404 }), "API error"],
};

const saved = {
  id: 7, name: "My Demo", kind: "cardigann", definition_file: "demo", url: "https://a.example/", base_url: null,
  categories: [2000], priority: 10, enabled: true, query_limit_per_day: null, grab_limit_per_day: null,
  last_success_at: null, last_error_kind: null, consecutive_failures: 0, disabled_until: null,
  settings: [{ name: "username", secret: false, has_value: true, value: "ann" }],
};
const definition = {
  file: "demo", id: "demo", name: "Demo", description: "", type: "private", language: "en-US", links: ["https://a.example/"], custom: false,
  settings: [{ name: "username", type: "text", label: "Username", default: null, options: null }],
  caps: { categories: [{ id: "1", cat: "Movies", desc: "", newznab: 2000 }], modes: ["search"] },
};

const settle = () =>
  act(async () => {
    for (let turn = 0; turn < 10; turn++) await new Promise((resolve) => setTimeout(resolve));
  });

/** The whole app. While `now.fail` is set, the form of an indexer cannot be loaded. */
async function open(path: string) {
  const now = { fail: null as Handler | null, loads: 0 };
  fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "ann", role: "admin", auth_source: "local", setup_state: path.startsWith("/setup") ? "guide" : "done" }),
    "GET /api/v1/indexers": () => json([saved]),
    "GET /api/v1/indexers/7": () => json(saved),
    "GET /api/v1/indexer-definitions": () => json({ items: [definition], total: 1, updated_at: null }),
    "GET /api/v1/indexer-definitions/demo": (req) => { now.loads++; return now.fail ? now.fail(req) : json(definition); },
  });
  window.history.replaceState(null, "", path);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ThemeProvider><App /></ThemeProvider></QueryClientProvider>);
  await settle();
  await settle();
  return now;
}

const button = (name: string) => screen.getByRole("button", { name });
const press = async (name: string) => {
  fireEvent.click(button(name));
  await settle();
};

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

/** How to open the form, its heading while it failed and after, the name it fills in, and what Cancel leads to. */
const forms = {
  new: { steps: ["Add indexer", "Add Demo"], failed: "Add indexer", loaded: "Add Demo", name: "Demo", back: "Add Demo" },
  saved: { steps: ["Edit"], failed: "Edit My Demo", loaded: "Edit My Demo", name: "My Demo", back: "Edit" },
};

describe.each(["/setup/indexers", "/settings/indexers"])("%s", (path) => {
  describe.each(Object.entries(forms))("a %s indexer", (_which, form) => {
    /** Opens the form while it cannot be loaded. */
    async function openFailing(fail: Handler) {
      const now = await open(path);
      now.fail = fail;
      for (const step of form.steps) await press(step);
      return now;
    }

    it.each(Object.entries(failures))("Retry loads the form after several failures when %s", async (_how, [fail, reason]) => {
      const now = await openFailing(fail);
      for (let failed = 1; failed <= 3; failed++) {
        expect(now.loads).toBe(failed);
        expect(screen.getAllByRole("alert").map((el) => el.textContent)).toEqual([reason]);
        expect(screen.getByRole("heading", { name: form.failed })).toBeTruthy();
        expect(document.getElementById("idx-name")).toBeNull();
        expect(button("Cancel")).toBeTruthy();
        if (failed === 3) now.fail = null;
        await press("Retry");
      }
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
      expect(screen.getByRole("heading", { name: form.loaded })).toBeTruthy();
      expect(document.querySelector<HTMLInputElement>("#idx-name")!.value).toBe(form.name);
    });

    it("Cancel goes back, and the form can be opened again", async () => {
      const now = await openFailing(failures["the server answers 500"][0]);
      await press("Cancel");
      expect(screen.queryByText("It broke")).toBeNull();
      expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
      expect(button(form.back)).toBeTruthy();
      now.fail = null;
      await press(form.back);
      expect(document.querySelector<HTMLInputElement>("#idx-name")!.value).toBe(form.name);
    });

    it("a double press on Retry loads once", async () => {
      const now = await openFailing(failures["the server answers 500"][0]);
      const retry = button("Retry");
      fireEvent.click(retry);
      fireEvent.click(retry);
      await settle();
      expect(now.loads).toBe(2);
    });
  });
});
