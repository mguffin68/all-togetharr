import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import CustomFormatsSection from "./settings/CustomFormatsSection";
import QualityProfilesSection from "./settings/QualityProfilesSection";
import { fakeApi, json, noContent } from "./test/fakeApi";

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

/* ── fixtures ── */

const hdFormat = {
  id: 1,
  name: "HD-1080p",
  include_when_renaming: true,
  specifications: [{ name: "1080p", kind: "resolution", negate: false, required: true, value: 1080 }],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const webdlFormat = {
  id: 2,
  name: "WEB-DL",
  include_when_renaming: false,
  specifications: [{ name: "web", kind: "source", negate: false, required: false, value: "WEB-DL" }],
  created_at: "2026-01-02T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

function renderSection(ui: React.ReactNode) {
  const client = makeClient();
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

// userEvent.type() cannot type a leading "{" (it parses key sequences), so set the
// controlled textarea through React's native value setter instead.
function setImportText(value: string) {
  const textarea = screen.getByLabelText("Import from TRaSH JSON");
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value")!.set!;
  setter.call(textarea, value);
  fireEvent.change(textarea, { bubbles: true });
}

/* ── "list" ── */

describe("Custom formats — list", () => {
  it("renders each format with its spec count", async () => {
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [hdFormat, webdlFormat] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection(<CustomFormatsSection />);

    await screen.findByText("HD-1080p");
    await screen.findByText("WEB-DL");
    expect(screen.getAllByText("1").length).toBe(2);
  });

  it("shows the empty state when there are no formats", async () => {
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [] }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection(<CustomFormatsSection />);

    await screen.findByText("No custom formats yet.");
  });
});

/* ── "add sends exact POST body" ── */

describe("Custom formats — add", () => {
  it("sends the POST body {name, include_when_renaming, specifications}", async () => {
    let postedBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [] }),
      "POST /api/v1/custom-formats": (req) => {
        postedBody = req.body;
        return json({ ...hdFormat, id: 99, name: "Big" }, 201);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const user = userEvent.setup();
    renderSection(<CustomFormatsSection />);

    await user.click(await screen.findByText("Add custom format"));

    await user.type(screen.getByLabelText("Name"), "Big");
    await user.click(screen.getByLabelText("Include when renaming"));
    await user.type(screen.getByLabelText("Condition 1 value"), "x265");
    await user.click(screen.getByText("Add"));

    await waitFor(() => expect(postedBody).not.toBeNull());
    expect(postedBody).toEqual({
      name: "Big",
      include_when_renaming: true,
      specifications: [
        { name: "release_title", kind: "release_title", negate: false, required: false, value: "x265" },
      ],
    });
  });

  it("shows the API error message when the POST is rejected", async () => {
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [hdFormat] }),
      "POST /api/v1/custom-formats": () => json({ detail: "Format name must be unique." }, 422),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const user = userEvent.setup();
    renderSection(<CustomFormatsSection />);

    await user.click(await screen.findByText("Add custom format"));
    await user.type(screen.getByLabelText("Name"), "HD-1080p");
    await user.click(screen.getByText("Add"));

    await screen.findByText("Format name must be unique.");
  });
});

/* ── "edit: switching kind to size sends min_gb/max_gb" ── */

describe("Custom formats — edit", () => {
  it("sends {min_gb, max_gb} as the value when the kind is switched to size", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [hdFormat] }),
      "PUT /api/v1/custom-formats/1": (req) => {
        putBody = req.body;
        return json(hdFormat);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const user = userEvent.setup();
    renderSection(<CustomFormatsSection />);

    await screen.findByText("HD-1080p");
    await user.click(screen.getByText("Edit"));

    await user.selectOptions(screen.getByLabelText("Condition 1 kind"), "size");
    await user.type(screen.getByLabelText("Condition 1 min GB"), "7");
    await user.type(screen.getByLabelText("Condition 1 max GB"), "15");
    await user.click(screen.getByText("Save"));

    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toEqual({
      name: "HD-1080p",
      include_when_renaming: true,
      specifications: [
        { name: "1080p", kind: "size", negate: false, required: true, value: { min_gb: 7, max_gb: 15 } },
      ],
    });
  });
});

/* ── "remove asks Confirm and DELETE is sent only after Confirm" ── */

describe("Custom formats — remove with confirmation", () => {
  it("DELETE is sent only after Confirm is clicked", async () => {
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [hdFormat] }),
      "DELETE /api/v1/custom-formats/1": () => noContent(),
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);
    const user = userEvent.setup();
    renderSection(<CustomFormatsSection />);

    await screen.findByText("HD-1080p");
    await user.click(screen.getByText("Delete"));

    await screen.findByText("Delete HD-1080p?");
    expect(calls.filter((c) => c.method === "DELETE").length).toBe(0);

    await user.click(screen.getByText("Confirm"));

    await waitFor(() =>
      expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1),
    );
  });
});

/* ── "import" ── */

describe("Custom formats — import", () => {
  it("rejects invalid JSON without calling the API", async () => {
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [] }),
      "POST /api/v1/custom-formats/import": () => json({ items: [], skipped: [] }),
    });
    const { calls } = api;
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection(<CustomFormatsSection />);

    await screen.findByText("No custom formats yet.");
    setImportText("{not json");
    fireEvent.click(screen.getByText("Import"));

    await screen.findByText("Not valid JSON.");
    expect(calls.some((c) => c.path === "/api/v1/custom-formats/import")).toBe(false);
  });

  it("reports imported and skipped formats", async () => {
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [webdlFormat] }),
      "POST /api/v1/custom-formats/import": () =>
        json({
          items: [{ id: 5, name: "HD-1080p", created: true }],
          skipped: [{ format: "Source", name: "DVD", implementation: "SourceFormat" }],
        }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection(<CustomFormatsSection />);

    await screen.findByText("WEB-DL");
    setImportText(JSON.stringify({ label: "HD-1080p", implementations: [] }));
    fireEvent.click(screen.getByText("Import"));

    await screen.findByText(/Imported 1 format/);
    await screen.findByText(/Skipped: Source – DVD \(SourceFormat\)/);
  });
});

/* ── "export" ── */

describe("Custom formats — export", () => {
  it("copies the exported TRaSH JSON to the clipboard", async () => {
    const exportData = {
      label: "HD-1080p",
      implementations: [{ name: "ResolutionFormat", fields: { resolution: 1080 } }],
    };
    const api = fakeApi({
      "GET /api/v1/custom-formats": () => json({ items: [hdFormat] }),
      "GET /api/v1/custom-formats/1/export": () => json(exportData),
    });
    const writeText = vi.fn(async () => {});
    // userEvent.setup() would replace navigator.clipboard with its own stub, so
    // use fireEvent for the click to keep this mock in place.
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    vi.stubGlobal("fetch", api.fetchMock);
    renderSection(<CustomFormatsSection />);

    await screen.findByText("HD-1080p");
    fireEvent.click(screen.getByText("Export"));

    await screen.findByText("Copied");
    expect(writeText).toHaveBeenCalledWith(JSON.stringify(exportData, null, 2));
  });
});

/* ── "quality profiles: format score editor" ── */

describe("Quality profiles — format score editor", () => {
  const profile = {
    id: 1,
    name: "Default",
    qualities: ["HDTV-720p", "Bluray-1080p"],
    cutoff: "HDTV-720p",
    is_default: true,
    format_scores: { "2": 100 },
    min_format_score: 0,
    cutoff_format_score: 0,
  };

  it("saves the full profile body with zeros dropped from format_scores", async () => {
    let putBody: unknown = null;
    const api = fakeApi({
      "GET /api/v1/quality-profiles": () => json({ items: [profile] }),
      "GET /api/v1/custom-formats": () => json({ items: [hdFormat, webdlFormat] }),
      "PUT /api/v1/quality-profiles/1": (req) => {
        putBody = req.body;
        return json(profile);
      },
    });
    vi.stubGlobal("fetch", api.fetchMock);
    const user = userEvent.setup();
    renderSection(<QualityProfilesSection />);

    await screen.findByText("Default");
    expect(screen.getByText("1")).toBeTruthy(); // Formats column: one non-zero score

    await user.click(screen.getByText("Edit scores"));

    const hdInput = screen.getByLabelText("HD-1080p") as HTMLInputElement;
    expect(hdInput.value).toBe("0");
    await user.clear(hdInput);
    await user.type(hdInput, "50");
    expect((screen.getByLabelText("WEB-DL") as HTMLInputElement).value).toBe("100");

    await user.click(screen.getByText("Save"));

    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toEqual({
      name: "Default",
      qualities: ["HDTV-720p", "Bluray-1080p"],
      cutoff: "HDTV-720p",
      format_scores: { "1": 50, "2": 100 },
      min_format_score: 0,
      cutoff_format_score: 0,
    });
  });
});
