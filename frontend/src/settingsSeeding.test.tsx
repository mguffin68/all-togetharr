import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DownloadClientSection from "./settings/DownloadClientSection";
import SeedingSection from "./settings/SeedingSection";
import { fakeApi, json, type FakeRequest } from "./test/fakeApi";

const RATIO_ERROR = "Ratio must be greater than 0 and at most 100.";
const TIME_ERROR = "Time must be between 1 minute and 1 year.";
const INVALID_SAVE_ERROR = "One or more values are not valid.";

const NO_RULES = {
  ratio_limit: null,
  time_limit_minutes: null,
  inactive_time_limit_minutes: null,
  match: "any" as const,
  action: "pause" as const,
};

const seedingRules = (rules: unknown = NO_RULES) => () => json(rules);

function desktopView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderPanel(ui: React.ReactElement = <SeedingSection />) {
  return render(<QueryClientProvider client={makeClient()}>{ui}</QueryClientProvider>);
}

async function findInputs() {
  const ratio = (await screen.findByLabelText("Ratio")) as HTMLInputElement;
  const hours = (await screen.findByLabelText("Total seeding time (hours)")) as HTMLInputElement;
  const inactiveHours = (await screen.findByLabelText("Inactive seeding time (hours)")) as HTMLInputElement;
  return { ratio, hours, inactiveHours };
}

/** Tick the limit's checkbox so its number input becomes editable. */
async function enableLimit(label: string) {
  await userEvent.click(await screen.findByLabelText(label));
}

function setValue(input: HTMLInputElement, value: string) {
  fireEvent.change(input, { target: { value } });
}

function putBodies(calls: FakeRequest[]) {
  return calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/seeding-rules").map((c) => c.body as Record<string, unknown>);
}

beforeEach(() => {
  localStorage.clear();
  desktopView();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ── Rendering ──────────────────────────────────────────────────────

describe("Seeding section rendering", () => {
  it("loads and shows the saved values (ratio 2, 1440 min = 24 h, action remove)", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: 2.0,
        time_limit_minutes: 1440,
        inactive_time_limit_minutes: null,
        match: "any",
        action: "remove",
      }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { ratio, hours } = await findInputs();
    expect(ratio.value).toBe("2");
    expect(hours.value).toBe("24");

    const actionSelect = (await screen.findByLabelText("Then")) as HTMLSelectElement;
    expect(actionSelect.value).toBe("remove");
  });

  it("shows 90 minutes as 1.5 hours (no rounding to whole hours)", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: null,
        time_limit_minutes: 90,
        inactive_time_limit_minutes: null,
        match: "any",
        action: "pause",
      }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { hours } = await findInputs();
    expect(hours.value).toBe("1.5");
  });

  it("shows 15 minutes as 0.25 h and saves it back as 15 minutes", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: null,
        time_limit_minutes: 15,
        inactive_time_limit_minutes: null,
        match: "any",
        action: "pause",
      }),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) =>
        json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { hours } = await findInputs();
    expect(hours.value).toBe("0.25");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].time_limit_minutes).toBe(15);
    });
  });

  it("shows a loading message and marks the panel busy while the rules load", async () => {
    let release: (r: Response) => void = () => {};
    const api = fakeApi({
      "GET /api/v1/seeding-rules": () => new Promise<Response>((res) => { release = res; }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    expect(await screen.findByText("Loading seeding rules…")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Seeding rules" }).getAttribute("aria-busy")).toBe("true");

    release(json(NO_RULES));
    await findInputs();
    expect(screen.queryByText("Loading seeding rules…")).toBeNull();
  });
});

// ── Saving ─────────────────────────────────────────────────────────

describe("Saving", () => {
  it("empty inputs send null for both limits", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].ratio_limit).toBeNull();
      expect(bodies[0].time_limit_minutes).toBeNull();
      expect(bodies[0].action).toBe("pause");
    });
  });

  it("hours convert to minutes (1.5 h -> 90)", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { hours } = await findInputs();
    await enableLimit("When total seeding time reaches (hours)");
    setValue(hours, "1.5");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].time_limit_minutes).toBe(90);
    });
  });

  it("pressing Enter in a field saves", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules(),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) => json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { ratio } = await findInputs();
    await enableLimit("When ratio reaches");
    await userEvent.type(ratio, "2.5{Enter}");

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].ratio_limit).toBe(2.5);
    });
  });

  it("shows Saved. as a status message after a successful save", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules(),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) => json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();
    expect(screen.getByRole("status").textContent).toBe("");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toBe("Saved.");
    });
  });
});

// ── Client-side validation ─────────────────────────────────────────

describe("Client-side validation", () => {
  it("rejects ratio 0 with an alert and sends nothing", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { ratio } = await findInputs();
    await enableLimit("When ratio reaches");
    setValue(ratio, "0");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(RATIO_ERROR);
    expect(document.getElementById("seeding-ratio-error")).toBe(alert);
    expect(ratio.getAttribute("aria-invalid")).toBe("true");
    expect(ratio.getAttribute("aria-describedby")).toBe("seeding-ratio-error");
    expect(putBodies(api.calls).length).toBe(0);
  });

  it("rejects ratio above 100 with the message and sends nothing", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { ratio } = await findInputs();
    await enableLimit("When ratio reaches");
    setValue(ratio, "150");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect((await screen.findByRole("alert")).textContent).toBe(RATIO_ERROR);
    expect(putBodies(api.calls).length).toBe(0);
  });

  it("accepts a small ratio (0.05) and sends it", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules(),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) => json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { ratio } = await findInputs();
    await enableLimit("When ratio reaches");
    setValue(ratio, "0.05");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].ratio_limit).toBe(0.05);
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("rejects hours 0 with the time message and sends nothing", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { hours } = await findInputs();
    await enableLimit("When total seeding time reaches (hours)");
    setValue(hours, "0");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(TIME_ERROR);
    expect(document.getElementById("seeding-hours-error")).toBe(alert);
    expect(hours.getAttribute("aria-invalid")).toBe("true");
    expect(hours.getAttribute("aria-describedby")).toBe("seeding-hours-error");
    expect(putBodies(api.calls).length).toBe(0);
  });

  it("rejects hours that round to 0 minutes (0.005) and never sends them", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { hours } = await findInputs();
    await enableLimit("When total seeding time reaches (hours)");
    setValue(hours, "0.005");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect((await screen.findByRole("alert")).textContent).toBe(TIME_ERROR);
    expect(putBodies(api.calls).length).toBe(0);
  });
});

// ── API errors ─────────────────────────────────────────────────────

describe("API errors", () => {
  it("a 422 with a detail list shows the generic invalid-values message", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules(),
      "PUT /api/v1/seeding-rules": () =>
        json({ detail: [{ loc: ["body", "time_limit_minutes"], msg: "Input should be a valid integer", type: "int_parsing" }] }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(INVALID_SAVE_ERROR);
    expect(screen.queryByText("Check the name and password.")).toBeNull();
  });

  it("editing a field clears a stale save error", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules(),
      "PUT /api/v1/seeding-rules": () => json({ detail: [{ loc: ["body"], msg: "bad" }] }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { ratio } = await findInputs();
    await enableLimit("When ratio reaches");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("alert");

    setValue(ratio, "3");

    await waitFor(() => {
      expect(screen.queryByRole("alert")).toBeNull();
    });
  });

  it("a GET failure shows the error and Retry loads the rules", async () => {
    let failing = true;
    const api = fakeApi({
      "GET /api/v1/seeding-rules": () =>
        failing
          ? json({ detail: "boom" }, 500)
          : json({ ratio_limit: 2.0, time_limit_minutes: 1440, inactive_time_limit_minutes: null, match: "any", action: "pause" }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await screen.findByText(/Couldn't load seeding rules\./);

    failing = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    const { ratio, hours } = await findInputs();
    expect(ratio.value).toBe("2");
    expect(hours.value).toBe("24");
    expect(screen.queryByText(/Couldn't load seeding rules\./)).toBeNull();
  });
});

// ── New limits and match (Task 99c) ─────────────────────────────────

describe("New limits and match", () => {
  it("loads and saves the inactive limit", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: null,
        time_limit_minutes: null,
        inactive_time_limit_minutes: 120,
        match: "any",
        action: "pause",
      }),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) =>
        json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    const { inactiveHours } = await findInputs();
    expect(inactiveHours.value).toBe("2");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].inactive_time_limit_minutes).toBe(120);
    });
  });

  it("the match select is disabled with fewer than two limits on", async () => {
    const api = fakeApi({ "GET /api/v1/seeding-rules": seedingRules() });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();

    const match = (await screen.findByLabelText("Match")) as HTMLSelectElement;
    expect(match.disabled).toBe(true);

    // One limit on: still disabled.
    await enableLimit("When ratio reaches");
    expect(match.disabled).toBe(true);

    // Two limits on: enabled.
    await enableLimit("When total seeding time reaches (hours)");
    expect(match.disabled).toBe(false);
  });

  it("the match select sends the chosen value", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: 2.0,
        time_limit_minutes: 1440,
        inactive_time_limit_minutes: null,
        match: "any",
        action: "pause",
      }),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) =>
        json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();

    const match = (await screen.findByLabelText("Match")) as HTMLSelectElement;
    expect(match.disabled).toBe(false);

    await userEvent.selectOptions(match, "all");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0].match).toBe("all");
    });
  });

  it("the three actions send the right values", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: 2.0,
        time_limit_minutes: 1440,
        inactive_time_limit_minutes: null,
        match: "any",
        action: "pause",
      }),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) =>
        json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();

    const action = (await screen.findByLabelText("Then")) as HTMLSelectElement;
    expect(within(action).getByRole("option", { name: "Stop torrent" })).toBeTruthy();
    expect(within(action).getByRole("option", { name: "Remove torrent" })).toBeTruthy();
    expect(within(action).getByRole("option", { name: "Remove torrent and its files" })).toBeTruthy();

    for (const [label, value] of [
      ["Stop torrent", "pause"],
      ["Remove torrent", "remove"],
      ["Remove torrent and its files", "remove_with_files"],
    ] as const) {
      await userEvent.selectOptions(action, value);
      await userEvent.click(screen.getByRole("button", { name: "Save" }));

      await waitFor(() => {
        const bodies = putBodies(api.calls);
        expect(bodies.length).toBe(1);
        expect(bodies[0].action).toBe(value);
      });

      api.calls.length = 0;
    }
  });

  it("round trip sends only the new fields, never legacy keys", async () => {
    const api = fakeApi({
      "GET /api/v1/seeding-rules": seedingRules({
        ratio_limit: 2.0,
        time_limit_minutes: 1440,
        inactive_time_limit_minutes: 60,
        match: "all",
        action: "remove_with_files",
      }),
      "PUT /api/v1/seeding-rules": (req: FakeRequest) =>
        json({ ...NO_RULES, ...(req.body as object) }),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel();
    await findInputs();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const bodies = putBodies(api.calls);
      expect(bodies.length).toBe(1);
      expect(bodies[0]).toEqual({
        ratio_limit: 2.0,
        time_limit_minutes: 1440,
        inactive_time_limit_minutes: 60,
        match: "all",
        action: "remove_with_files",
      });
    });
  });
});

// ── Panel ordering ─────────────────────────────────────────────────

describe("Panel ordering", () => {
  it("renders Download client, then Seeding rules, then Remote path mappings", async () => {
    const api = fakeApi({
      "GET /api/v1/download-client": () => json({ id: 1, kind: "embedded", base_url: "http://engine:8081", username: "", has_password: true, category: "all-togetharr", enabled: true }),
      "GET /api/v1/remote-path-mappings": () => json([]),
      "GET /api/v1/seeding-rules": seedingRules(),
    });
    vi.stubGlobal("fetch", api.fetchMock);

    renderPanel(<DownloadClientSection />);

    const dc = await screen.findByRole("heading", { name: "Download client" });
    // The mappings panel follows the unsaved Type select; the saved client here is embedded.
    const dcPanel = screen.getByRole("region", { name: "Download client" });
    await userEvent.selectOptions(await within(dcPanel).findByRole("combobox", { name: "Type" }), "qbittorrent");
    const seeding = await screen.findByRole("heading", { name: "Seeding rules" });
    const rpm = await screen.findByRole("heading", { name: "Remote path mappings" });

    expect(dc.compareDocumentPosition(seeding) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(seeding.compareDocumentPosition(rpm) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(dc.compareDocumentPosition(rpm) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
