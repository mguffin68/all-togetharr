import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import TmdbSection from "./settings/TmdbSection";
import { fakeApi, json, type FakeRequest, type Handler } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const API_KEY = { key: "tmdb.api_key", value: null, secret: true, is_set: true };
const LANGUAGE = { key: "tmdb.language", value: "en-US", secret: false, is_set: true };
const REGION = { key: "tmdb.discover_region", value: null, secret: false, is_set: false };
const LANGUAGES = { key: "tmdb.discover_languages", value: [], secret: false, is_set: false };

function routes(extra: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET /api/v1/settings/tmdb.api_key": () => json(API_KEY),
    "GET /api/v1/settings/tmdb.language": () => json(LANGUAGE),
    "GET /api/v1/settings/tmdb.discover_region": () => json(REGION),
    "GET /api/v1/settings/tmdb.discover_languages": () => json(LANGUAGES),
    ...extra,
  };
}

async function renderSettings(extra: Record<string, Handler> = {}) {
  const api = fakeApi(routes(extra));
  vi.stubGlobal("fetch", api.fetchMock);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <TmdbSection />
    </QueryClientProvider>,
  );
  const panel = await screen.findByRole("region", { name: /TMDB/ });
  return { api, client, panel };
}

describe("TMDB panel — Discover settings rows", () => {
  it("renders the three rows with the reference wording", async () => {
    const { panel } = await renderSettings();

    expect(await within(panel).findByLabelText("Display Language")).toBeTruthy();
    expect(await within(panel).findByLabelText("Discover Region")).toBeTruthy();
    expect(await within(panel).findByLabelText("Discover Language")).toBeTruthy();
    expect(within(panel).getByText("Filter content by regional availability")).toBeTruthy();
    expect(within(panel).getByText("Filter content by original language")).toBeTruthy();
  });

  it("region options show a flag and the country name, with All first", async () => {
    const { panel } = await renderSettings();
    const select = (await within(panel).findByLabelText("Discover Region")) as HTMLSelectElement;

    const options = within(select).getAllByRole("option");
    expect(options[0].textContent).toBe("All");
    expect(within(select).getByRole("option", { name: "🇺🇸 United States" })).toBeTruthy();
    expect(within(select).getByRole("option", { name: "🇫🇷 France" })).toBeTruthy();
  });

  it("selecting a region PUTs its code", async () => {
    let putBody: unknown;
    const { panel } = await renderSettings({
      "PUT /api/v1/settings/tmdb.discover_region": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ...REGION, value: "US", is_set: true });
      },
    });
    const select = await within(panel).findByLabelText("Discover Region");

    await userEvent.selectOptions(select, "US");

    await waitFor(() => expect(putBody).toEqual({ value: "US" }));
  });

  it("choosing All sends DELETE for the region", async () => {
    let deleted = false;
    const { api, panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_region": () =>
        json({ ...REGION, value: "US", is_set: true }),
      "DELETE /api/v1/settings/tmdb.discover_region": () => {
        deleted = true;
        return new Response(null, { status: 204 });
      },
    });
    const select = (await within(panel).findByLabelText("Discover Region")) as HTMLSelectElement;

    await userEvent.selectOptions(select, "");

    await waitFor(() => expect(deleted).toBe(true));
    expect(api.calls.some((c) => c.method === "PUT" && c.path.endsWith("tmdb.discover_region"))).toBe(false);
    await waitFor(() => expect(select.value).toBe(""));
  });

  it("adding a language PUTs the code list", async () => {
    let putBody: unknown;
    const { panel } = await renderSettings({
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ...LANGUAGES, value: ["fr"], is_set: true });
      },
    });
    const add = await within(panel).findByLabelText("Discover Language");

    await userEvent.selectOptions(add, "fr");

    await waitFor(() => expect(putBody).toEqual({ value: ["fr"] }));
    expect(await within(panel).findByRole("button", { name: "Remove French" })).toBeTruthy();
  });

  it("a chip shows the language name without a flag and removes with PUT []", async () => {
    let putBody: unknown;
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["fr"], is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ...LANGUAGES, value: [], is_set: false });
      },
    });

    const remove = await within(panel).findByRole("button", { name: "Remove French" });
    expect(remove.textContent).toBe("×");
    expect(remove.closest("li")?.textContent).not.toMatch(/[\u{1F1E6}-\u{1F1FF}]/u);

    await userEvent.click(remove);

    await waitFor(() => expect(putBody).toEqual({ value: [] }));
  });

  it("changing the display language PUTs the locale", async () => {
    let putBody: unknown;
    const { panel } = await renderSettings({
      "PUT /api/v1/settings/tmdb.language": (req: FakeRequest) => {
        putBody = req.body;
        return json({ ...LANGUAGE, value: "fr-FR" });
      },
    });
    const select = await within(panel).findByLabelText("Display Language");

    await userEvent.selectOptions(select, "fr-FR");

    await waitFor(() => expect(putBody).toEqual({ value: "fr-FR" }));
  });

  it("shows a save error and goes back to the saved value", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_region": () =>
        json({ ...REGION, value: "US", is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_region": () =>
        json({ detail: "tmdb.discover_region must be a two-letter upper-case region code" }, 422),
    });
    const select = (await within(panel).findByLabelText("Discover Region")) as HTMLSelectElement;

    await userEvent.selectOptions(select, "FR");

    expect(
      await within(panel).findByText(
        "tmdb.discover_region must be a two-letter upper-case region code",
      ),
    ).toBeTruthy();
    await waitFor(() => expect(select.value).toBe("US"));
  });

  it("one row failing never hides the API key form or the other rows", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_region": () => json({ detail: "boom" }, 500),
    });

    expect(await within(panel).findByText(/Couldn't load discover region/)).toBeTruthy();
    expect(within(panel).getByLabelText("API key (v3)")).toBeTruthy();
    expect(within(panel).getByLabelText("Display Language")).toBeTruthy();
    expect(within(panel).getByLabelText("Discover Language")).toBeTruthy();
  });

  it("queues two quick language adds so neither is lost", async () => {
    const bodies: unknown[] = [];
    let stored: string[] = [];
    const { panel } = await renderSettings({
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) => {
        bodies.push(req.body);
        stored = (req.body as { value: string[] }).value;
        return json({ ...LANGUAGES, value: stored, is_set: true });
      },
    });
    const add = await within(panel).findByLabelText("Discover Language");

    await userEvent.selectOptions(add, "fr");
    await userEvent.selectOptions(add, "de");

    await waitFor(() => expect(stored).toEqual(["fr", "de"]));
    expect(bodies).toEqual([{ value: ["fr"] }, { value: ["fr", "de"] }]);
  });

  it("keeps a stored region that is not in the static list", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_region": () =>
        json({ ...REGION, value: "XX", is_set: true }),
    });
    const select = (await within(panel).findByLabelText("Discover Region")) as HTMLSelectElement;

    expect(select.value).toBe("XX");
    expect(within(select).getByRole("option", { name: "🇽🇽 XX" })).toBeTruthy();
  });

  it("keeps a stored language that is not in the static list", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["xx"], is_set: true }),
    });

    expect(await within(panel).findByRole("button", { name: "Remove XX" })).toBeTruthy();
  });

  it("keeps a stored display language that is not in the static list", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.language": () =>
        json({ ...LANGUAGE, value: "xx-YY", is_set: true }),
    });
    const select = (await within(panel).findByLabelText("Display Language")) as HTMLSelectElement;

    expect(select.value).toBe("xx-YY");
  });

  it("disables adding at five languages and says why", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["en", "fr", "de", "es", "it"], is_set: true }),
    });
    const add = (await within(panel).findByLabelText("Discover Language")) as HTMLSelectElement;

    expect(add.disabled).toBe(true);
    expect(within(panel).getByText("At most 5 languages. Remove one to add another.")).toBeTruthy();
  });

  it("invalidates Discover queries after a save", async () => {
    const { client, panel } = await renderSettings({
      "PUT /api/v1/settings/tmdb.discover_region": (req: FakeRequest) =>
        json({ ...REGION, value: (req.body as { value: string }).value, is_set: true }),
    });
    client.setQueryData(["discover", "trending"], { items: [], page: 1, total_pages: 1 });
    client.setQueryData(["discover-title", "movie", 603], { name: "The Matrix" });
    const select = await within(panel).findByLabelText("Discover Region");

    await userEvent.selectOptions(select, "US");

    await waitFor(() =>
      expect(client.getQueryState(["discover", "trending"])?.isInvalidated).toBe(true),
    );
    await waitFor(() =>
      expect(client.getQueryState(["discover-title", "movie", 603])?.isInvalidated).toBe(true),
    );
  });

  it("invalidates title extras after a region save and after a display-language save", async () => {
    const { client, panel } = await renderSettings({
      "PUT /api/v1/settings/tmdb.discover_region": (req: FakeRequest) =>
        json({ ...REGION, value: (req.body as { value: string }).value, is_set: true }),
      "PUT /api/v1/settings/tmdb.language": (req: FakeRequest) =>
        json({ ...LANGUAGE, value: (req.body as { value: string }).value, is_set: true }),
    });
    client.setQueryData(["title-extras", "movie", 603], { tagline: null });
    const region = await within(panel).findByLabelText("Discover Region");

    await userEvent.selectOptions(region, "US");

    await waitFor(() =>
      expect(client.getQueryState(["title-extras", "movie", 603])?.isInvalidated).toBe(true),
    );

    // Start again from a fresh, not-invalidated copy, then save the language.
    client.removeQueries({ queryKey: ["title-extras", "movie", 603] });
    client.setQueryData(["title-extras", "movie", 603], { tagline: null });
    expect(client.getQueryState(["title-extras", "movie", 603])?.isInvalidated).toBe(false);

    const language = await within(panel).findByLabelText("Display Language");
    await userEvent.selectOptions(language, "de-DE");

    await waitFor(() =>
      expect(client.getQueryState(["title-extras", "movie", 603])?.isInvalidated).toBe(true),
    );
  });

  it("refreshes open title previews after a chip removal is saved", async () => {
    const { client, panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["fr"], is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) =>
        json({ ...LANGUAGES, value: (req.body as { value: string[] }).value, is_set: true }),
    });
    client.setQueryData(["discover-title", "series", 1396], { name: "Breaking Bad" });
    const remove = await within(panel).findByRole("button", { name: "Remove French" });

    await userEvent.click(remove);

    await waitFor(() =>
      expect(client.getQueryState(["discover-title", "series", 1396])?.isInvalidated).toBe(true),
    );
  });

  it("moves focus to the next chip after removing the middle one", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["en", "fr", "de"], is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) =>
        json({ ...LANGUAGES, value: (req.body as { value: string[] }).value, is_set: true }),
    });
    const french = await within(panel).findByRole("button", { name: "Remove French" });

    french.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(panel).getByRole("button", { name: "Remove German" }),
      ),
    );
  });

  it("moves focus to the previous chip after removing the last one", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["en", "fr", "de"], is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) =>
        json({ ...LANGUAGES, value: (req.body as { value: string[] }).value, is_set: true }),
    });
    const german = await within(panel).findByRole("button", { name: "Remove German" });

    german.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(panel).getByRole("button", { name: "Remove French" }),
      ),
    );
  });

  it("moves focus to the add select after removing the only chip", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["fr"], is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_languages": (req: FakeRequest) =>
        json({ ...LANGUAGES, value: (req.body as { value: string[] }).value, is_set: true }),
    });
    const remove = await within(panel).findByRole("button", { name: "Remove French" });

    remove.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(panel).getByLabelText("Discover Language"),
      ),
    );
  });

  it("keeps focus out of the page body when a failed save undoes a removal", async () => {
    const { panel } = await renderSettings({
      "GET /api/v1/settings/tmdb.discover_languages": () =>
        json({ ...LANGUAGES, value: ["fr"], is_set: true }),
      "PUT /api/v1/settings/tmdb.discover_languages": () =>
        json({ detail: "Couldn't save" }, 500),
    });
    const remove = await within(panel).findByRole("button", { name: "Remove French" });

    remove.focus();
    await userEvent.keyboard("{Enter}");

    // The failed save brings the chip back.
    await within(panel).findByRole("button", { name: "Remove French" });
    expect(document.activeElement).not.toBe(document.body);
  });
});
