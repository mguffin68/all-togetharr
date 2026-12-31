import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import IndexerCatalogue from "./indexers/IndexerCatalogue";
import { fakeApi, json } from "./test/fakeApi";
import type { FakeRequest, Handler } from "./test/fakeApi";

/* ── shared ── */

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
}

interface ItemOverrides {
  file?: string;
  id?: string;
  name?: string;
  description?: string;
  type?: "public" | "semi-private" | "private" | null;
  language?: string | null;
  protocol?: string | null;
  custom?: boolean;
  families?: ("Movies" | "TV")[];
  needs_login?: boolean;
  captcha?: boolean;
}

function makeItem(overrides: ItemOverrides = {}) {
  return {
    file: "1337x",
    id: "1337x",
    name: "1337x",
    description: "A test indexer",
    type: "private" as "public" | "semi-private" | "private" | null,
    language: "en" as string | null,
    protocol: null,
    custom: false,
    ...overrides,
  };
}

function pageOf(
  items: ReturnType<typeof makeItem>[],
  total: number,
  page: number,
  updated_at?: string | null,
) {
  const body: Record<string, unknown> = { items, total, page, page_size: 50 };
  if (updated_at !== undefined) body.updated_at = updated_at;
  return body;
}

/** GET handler that pages a catalogue of `total` definitions, 50 per page. */
function paged(total: number): Handler {
  return (req: FakeRequest) => {
    const page = Number(req.search.get("page") ?? "1");
    const start = (page - 1) * 50;
    const items = Array.from({ length: Math.max(0, Math.min(50, total - start)) }, (_, i) =>
      makeItem({ file: `file-${start + i}`, id: `id-${start + i}`, name: `Indexer ${start + i}` }),
    );
    return json(pageOf(items, total, page));
  };
}

function renderCatalogue(props?: { onAdd?: (file: string) => void; onClose?: () => void }) {
  const client = makeClient();
  const onAdd = props?.onAdd ?? vi.fn();
  const onClose = props?.onClose ?? vi.fn();
  const { container } = render(
    <QueryClientProvider client={client}>
      <IndexerCatalogue onAdd={onAdd} onClose={onClose} />
    </QueryClientProvider>,
  );
  return { onAdd, onClose, container };
}

function listCalls(api: { calls: FakeRequest[] }) {
  return api.calls.filter((c) => c.method === "GET" && c.path === "/api/v1/indexer-definitions");
}

function lastCall(api: { calls: FakeRequest[] }) {
  const calls = listCalls(api);
  return calls[calls.length - 1];
}

describe("IndexerCatalogue", () => {
  /* ── 1. header ── */

  it("renders the title and Close button inside an h2.panel-head", () => {
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf([makeItem()], 1, 1)),
    });

    renderCatalogue();

    const heading = document.querySelector("h2.panel-head");
    expect(heading?.textContent).toContain("Add indexer");
    expect(heading?.querySelector("button")?.textContent).toBe("Close");
    expect(document.querySelector("div.panel-head")).toBeNull();
  });

  /* ── 2. table structure + 50 rows + Showing text ── */

  it("renders the definitions as rows of a single settings table", async () => {
    const items = [
      makeItem({ file: "alpha.yml", id: "alpha", name: "Alpha" }),
      makeItem({ file: "beta.yml", id: "beta", name: "Beta" }),
    ];
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 2, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–2 of 2");
    const table = container.querySelector("table.settings-table");
    expect(table).not.toBeNull();
    const rows = table?.querySelectorAll("tbody tr");
    expect(rows).toHaveLength(2);
    for (const row of Array.from(rows ?? [])) {
      expect(row.querySelectorAll("td")).toHaveLength(5);
    }
    expect(api.calls.length).toBeGreaterThanOrEqual(1);
  });

  it("renders 50 rows and the Showing text", async () => {
    const items = Array.from({ length: 50 }, (_, i) =>
      makeItem({ file: `file-${i}`, id: `id-${i}`, name: `Indexer ${i}` }),
    );
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 582, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–50 of 582");
    const addButtons = screen.getAllByRole("button", { name: /^Add / });
    expect(addButtons).toHaveLength(50);
    expect(container.querySelectorAll("table.settings-table tbody tr")).toHaveLength(50);
    expect(lastCall(api)?.search.get("page_size")).toBe("50");
  });

  /* ── 3. skeleton rows while loading ── */

  it("shows five skeleton rows while the list loads", async () => {
    let resolveList: (r: Response) => void = () => {};
    fakeApi({
      "GET /api/v1/indexer-definitions": () =>
        new Promise<Response>((resolve) => {
          resolveList = resolve;
        }),
    });

    const { container } = renderCatalogue();

    expect(container.querySelectorAll(".settings-row")).toHaveLength(5);
    expect(container.querySelectorAll(".settings-row .skeleton")).toHaveLength(5);

    resolveList(json(pageOf([makeItem()], 1, 1)));
    await screen.findByText("Showing 1–1 of 1");
  });

  /* ── 4. Next/Previous ── */

  it("navigates pages and disables Previous/Next at the ends", async () => {
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": paged(60),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–50 of 60");
    expect((screen.getByRole("button", { name: "Previous" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled).toBe(false);

    await user.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(lastCall(api)?.search.get("page")).toBe("2");
    });
    await screen.findByText("Showing 51–60 of 60");
    expect((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps the page when the debounce window after mount passes", async () => {
    fakeApi({
      "GET /api/v1/indexer-definitions": paged(200),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–50 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Showing 51–100 of 200");

    await new Promise((r) => setTimeout(r, 400));

    expect(screen.getByText("Showing 51–100 of 200")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Previous" }) as HTMLButtonElement).disabled).toBe(false);
  });

  /* ── 5. Search debounce ── */

  it("sends q and page=1 after the debounce", async () => {
    const items = [makeItem()];
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");
    await user.type(screen.getByLabelText("Search"), "1337");

    await waitFor(() => {
      expect(lastCall(api)?.search.get("q")).toBe("1337");
      expect(lastCall(api)?.search.get("page")).toBe("1");
    });
  });

  it("resets to page 1 and sends exactly one q when the search commits", async () => {
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": paged(200),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–50 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Showing 51–100 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Showing 101–150 of 200");

    // Let the mount-time debounce window pass so only the typing can move us.
    await new Promise((r) => setTimeout(r, 400));
    expect(screen.getByText("Showing 101–150 of 200")).toBeTruthy();

    await user.type(screen.getByLabelText("Search"), "1337");

    await waitFor(() => {
      expect(lastCall(api)?.search.get("q")).toBe("1337");
      expect(lastCall(api)?.search.get("page")).toBe("1");
    });
    const qValues = listCalls(api)
      .map((c) => c.search.get("q"))
      .filter((q): q is string => Boolean(q));
    expect(qValues).toEqual(["1337"]);

    await screen.findByText("Showing 1–50 of 200");
  });

  /* ── 6. Privacy and Language filters ── */

  it("sends type and language params", async () => {
    const items = [makeItem()];
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    await user.selectOptions(screen.getByLabelText("Privacy"), "private");
    await waitFor(() => {
      expect(lastCall(api)?.search.get("type")).toBe("private");
    });

    await user.type(screen.getByLabelText("Language"), "fr-FR");
    await waitFor(() => {
      expect(lastCall(api)?.search.get("language")).toBe("fr-FR");
    });
  });

  it("resets to page 1 when the privacy filter changes", async () => {
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": paged(200),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–50 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Showing 51–100 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Showing 101–150 of 200");

    // Past the mount debounce window, so only the select can reset the page.
    await new Promise((r) => setTimeout(r, 400));
    expect(screen.getByText("Showing 101–150 of 200")).toBeTruthy();

    await user.selectOptions(screen.getByLabelText("Privacy"), "private");

    await waitFor(() => {
      expect(lastCall(api)?.search.get("type")).toBe("private");
      expect(lastCall(api)?.search.get("page")).toBe("1");
    });
    await screen.findByText("Showing 1–50 of 200");
  });

  it("treats a language filter as a filter in the empty state", async () => {
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf([], 0, 1)),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("The definition catalogue has not been downloaded yet.");

    await user.type(screen.getByLabelText("Language"), "fr");

    await screen.findByText("No definitions match these filters.");
    expect(
      screen.queryByText("The definition catalogue has not been downloaded yet."),
    ).toBeNull();
    expect(lastCall(api)?.search.get("language")).toBe("fr");
  });

  /* ── 7. Add / Close ── */

  it("calls onAdd with the file and onClose on Close", async () => {
    const items = [makeItem({ file: "1337x", name: "1337x" })];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const onAdd = vi.fn();
    const onClose = vi.fn();
    const user = userEvent.setup();
    renderCatalogue({ onAdd, onClose });

    await screen.findByText("Showing 1–1 of 1");

    await user.click(screen.getByRole("button", { name: "Add 1337x" }));
    expect(onAdd).toHaveBeenCalledWith("1337x");

    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("adds by file, not id, and labels the button with the name", async () => {
    const items = [makeItem({ file: "1337x.yml", id: "1337x", name: "1337x" })];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const onAdd = vi.fn();
    const user = userEvent.setup();
    renderCatalogue({ onAdd });

    await screen.findByText("Showing 1–1 of 1");

    await user.click(screen.getByRole("button", { name: "Add 1337x" }));
    expect(onAdd).toHaveBeenCalledWith("1337x.yml");
    expect(onAdd).not.toHaveBeenCalledWith("1337x");
  });

  /* ── 8. Tags ── */

  it("renders the private tag and the custom tag", async () => {
    const items = [makeItem({ type: "private", custom: true })];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    const privateTag = screen.getByText("private");
    expect(privateTag.className).toContain("tag--bad");
    expect(screen.getByText("custom")).toBeTruthy();
  });

  it("maps semi-private, public and missing types to the right tags", async () => {
    const items = [
      makeItem({ file: "semi.yml", id: "semi", name: "Semi", type: "semi-private" }),
      makeItem({ file: "pub.yml", id: "pub", name: "Pub", type: "public" }),
      makeItem({ file: "none.yml", id: "none", name: "None", type: null }),
    ];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 3, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–3 of 3");

    expect(screen.getByText("semi-private").className).toContain("tag--warn");
    expect(screen.getByText("public").className).toContain("tag--ok");
    expect(container.querySelectorAll(".tag--bad")).toHaveLength(0);
    const rows = container.querySelectorAll("table.settings-table tbody tr");
    expect(rows[2]?.querySelector(".tag")).toBeNull();
  });

  /* ── 9. Empty states ── */

  it("shows the not-downloaded empty state and the filtered empty state", async () => {
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf([], 0, 1)),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("The definition catalogue has not been downloaded yet.");
    expect(
      screen.getByText("Use Refresh definitions, or check System > Health."),
    ).toBeTruthy();

    await user.type(screen.getByLabelText("Search"), "xyz");
    await screen.findByText("No definitions match these filters.");
  });

  /* ── 10. Error state + Retry ── */

  it("shows the server detail on a 500 and Retry refetches", async () => {
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json({ detail: "boom" }, 500),
    });

    const user = userEvent.setup();
    renderCatalogue();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("boom");
    const before = listCalls(api).length;

    await user.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(listCalls(api).length).toBeGreaterThanOrEqual(before + 1);
    });
  });

  /* ── 11. Refresh ── */

  it("POSTs refresh, shows the result, and refetches the list", async () => {
    const items = [makeItem()];
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
      "POST /api/v1/indexer-definitions/refresh": async () => {
        await new Promise((r) => setTimeout(r, 200));
        return json({ ok: true, skipped: false, updated: 3, unchanged: 579, refused: 0, error: null });
      },
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    await user.click(screen.getByRole("button", { name: "Refresh definitions" }));

    const refreshing = await screen.findByRole("button", { name: "Refreshing…" });
    expect((refreshing as HTMLButtonElement).disabled).toBe(true);

    await screen.findByText("Updated 3, unchanged 579, refused 0.");

    const postCalls = api.calls.filter((c) => c.method === "POST");
    expect(postCalls).toHaveLength(1);
    await waitFor(() => {
      expect(listCalls(api).length).toBeGreaterThanOrEqual(2);
    });
  });

  it("shows the error text when refresh is refused", async () => {
    const items = [makeItem()];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
      "POST /api/v1/indexer-definitions/refresh": () =>
        json({ ok: false, skipped: false, updated: 0, unchanged: 0, refused: 0, error: "network down" }),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    await user.click(screen.getByRole("button", { name: "Refresh definitions" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("network down");
  });

  it("says the catalogue is already being refreshed when the refresh was skipped", async () => {
    const items = [makeItem()];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
      "POST /api/v1/indexer-definitions/refresh": () =>
        json({ ok: true, skipped: true, updated: 0, unchanged: 0, refused: 0, error: null }),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    await user.click(screen.getByRole("button", { name: "Refresh definitions" }));

    await screen.findByText("The catalogue is already being refreshed.");
    expect(screen.queryByText(/Updated \d+, unchanged \d+, refused \d+\./)).toBeNull();
  });

  /* ── 12. Clamp when the catalogue shrinks ── */

  it("clamps to the last page when the total shrinks below it", async () => {
    let shrunk = false;
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": (req: FakeRequest) => {
        const page = Number(req.search.get("page") ?? "1");
        if (page >= 3) shrunk = true;
        const total = shrunk ? 60 : 200;
        const start = (page - 1) * 50;
        const items = Array.from({ length: Math.max(0, Math.min(50, total - start)) }, (_, i) =>
          makeItem({ file: `file-${start + i}`, id: `id-${start + i}`, name: `Indexer ${start + i}` }),
        );
        return json(pageOf(items, total, page));
      },
    });

    // Watch every committed render so a backwards "Showing x–y" never slips out.
    // Nor may an old total or an empty table show once the catalogue has shrunk.
    let sawBackwards = false;
    const wrongAfterShrink: string[] = [];
    const observer = new MutationObserver(() => {
      const match = document.body.textContent?.match(/Showing (\d+)–(\d+) of (\d+)/);
      if (!match) return;
      if (Number(match[1]) > Number(match[2])) sawBackwards = true;
      const rows = document.querySelectorAll("table.settings-table tbody tr").length;
      const shownRows = Number(match[2]) - Number(match[1]) + 1;
      if (shrunk && (match[3] !== "60" || rows !== shownRows)) {
        wrongAfterShrink.push(`${match[0]}, ${rows} rows`);
      }
    });

    const user = userEvent.setup();
    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–50 of 200");
    observer.observe(container, { childList: true, subtree: true, characterData: true });

    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Showing 51–100 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));

    // Page 3 came back shrunken: the range falls back to the last page…
    await screen.findByText("Showing 51–60 of 60");
    expect((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Previous" }) as HTMLButtonElement).disabled).toBe(false);

    // …and the component refetches that last page for real.
    await waitFor(() => {
      expect(lastCall(api)?.search.get("page")).toBe("2");
    });
    expect(container.querySelectorAll("table.settings-table tbody tr")).toHaveLength(10);

    observer.disconnect();
    expect(sawBackwards).toBe(false);
    expect(wrongAfterShrink).toEqual([]);
  });

  it("shows only the error when a later page fails to load", async () => {
    const answer = paged(200);
    fakeApi({
      "GET /api/v1/indexer-definitions": (req: FakeRequest) =>
        req.search.get("page") === "2" ? json({ detail: "Boom" }, 500) : answer(req),
    });

    const user = userEvent.setup();
    const { container } = renderCatalogue();
    await screen.findByText("Showing 1–50 of 200");
    await user.click(screen.getByRole("button", { name: "Next" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Boom");
    expect(container.querySelectorAll(".skeleton")).toHaveLength(0);
  });

  /* ── 13. Table header + wrapping name column ── */

  it("renders a five-column header matching the body rows, with a wrapping name cell", async () => {
    const description = "General purpose public tracker with a large catalogue of movies and TV";
    const items = [makeItem({ name: "1337x", description, type: "semi-private" })];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    const headers = container.querySelectorAll("table.settings-table thead th");
    expect(headers).toHaveLength(5);
    expect(headers[0]?.className).toContain("settings-col-name");
    expect(headers[1]?.className).toContain("indexer-catalogue-col-privacy");
    expect(headers[2]?.className).toContain("settings-col-status");
    expect(headers[4]?.className).toContain("settings-col-actions--sm");

    const nameCell = container.querySelector("td.indexer-catalogue-name");
    expect(nameCell).not.toBeNull();
    expect(nameCell?.getAttribute("title")).toBe(description);
    expect(nameCell?.querySelector(".help-text")?.textContent).toBe(description);

    const rows = container.querySelectorAll("table.settings-table tbody tr");
    expect(rows).toHaveLength(1);
    for (const row of Array.from(rows)) {
      expect(row.querySelectorAll("td")).toHaveLength(headers.length);
    }

    expect(screen.getByText("semi-private").className).toContain("tag--warn");
  });

  /* ── 14. Filters use the form convention, not settings-field ── */

  it("renders the filters as a settings-stack search form with label-linked controls", async () => {
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf([makeItem()], 1, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    expect(container.querySelectorAll(".settings-field")).toHaveLength(0);
    const form = container.querySelector('form.settings-stack[role="search"]');
    expect(form).not.toBeNull();
    expect(screen.getByLabelText("Search")).toBe(container.querySelector("#indexer-catalogue-search"));
    expect(screen.getByLabelText("Privacy")).toBe(container.querySelector("#indexer-catalogue-privacy"));
    expect(screen.getByLabelText("Language")).toBe(container.querySelector("#indexer-catalogue-language"));
  });

  /* ── 15. Submitting the search form does not navigate ── */

  it("prevents the search form's submit: no navigation, no extra request", async () => {
    const items = [makeItem()];
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");
    const before = listCalls(api).length;

    // Pressing Enter in Search submits the form; onSubmit prevents it.
    await user.type(screen.getByLabelText("Search"), "13{Enter}37");
    await waitFor(() => {
      expect(lastCall(api)?.search.get("q")).toBe("1337");
    });

    // Only the debounced fetch with q=1337 happened, nothing more.
    await new Promise((r) => setTimeout(r, 400));
    expect(listCalls(api).filter((c) => c.search.get("q") === "1337")).toHaveLength(1);
    expect(listCalls(api).length).toBe(before + 1);
    expect(screen.getByText("Showing 1–1 of 1")).toBeTruthy();
  });
  /* ── 16. New catalogue fields + last-updated ── */

  it("renders one neutral tag per family inside the name cell", async () => {
    const items = [makeItem({ families: ["Movies", "TV"] })];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    const nameCell = container.querySelector("td.indexer-catalogue-name");
    const meta = nameCell?.querySelector(".indexer-catalogue-meta");
    expect(meta).not.toBeNull();
    const neutrals = meta?.querySelectorAll(".tag--neutral");
    expect(neutrals).toHaveLength(2);
    expect(neutrals?.[0]?.textContent).toBe("Movies");
    expect(neutrals?.[1]?.textContent).toBe("TV");
  });

  it("shows Needs login for needs_login without captcha, and Captcha instead when both", async () => {
    const items = [
      makeItem({ file: "login.yml", id: "login", name: "Login", needs_login: true, captcha: false }),
      makeItem({ file: "captcha.yml", id: "captcha", name: "Captcha", needs_login: true, captcha: true }),
    ];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 2, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–2 of 2");

    const rows = container.querySelectorAll("table.settings-table tbody tr");
    const loginRow = rows[0];
    expect(loginRow?.querySelector(".tag--info")?.textContent).toBe("Needs login");
    expect(loginRow?.querySelector(".tag--warn")).toBeNull();

    const captchaRow = rows[1];
    expect(captchaRow?.querySelector(".tag--warn")?.textContent).toBe("Captcha");
    expect(captchaRow?.querySelector(".tag--info")).toBeNull();
  });

  it("renders no meta span for an item with both flags false and empty families", async () => {
    const items = [makeItem({ needs_login: false, captcha: false, families: [] })];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    const row = container.querySelector("table.settings-table tbody tr");
    expect(row?.querySelector(".indexer-catalogue-meta")).toBeNull();
  });

  it("renders an old fixture without the new fields: no meta span, no error", async () => {
    const items = [makeItem()];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1)),
    });

    const { container } = renderCatalogue();

    await screen.findByText("Showing 1–1 of 1");

    const row = container.querySelector("table.settings-table tbody tr");
    expect(row?.querySelector(".indexer-catalogue-meta")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows Last updated with the updated_at time", async () => {
    const items = [makeItem()];
    fakeApi({
      "GET /api/v1/indexer-definitions": () =>
        json(pageOf(items, 1, 1, "2026-12-04T12:00:00+00:00")),
    });

    renderCatalogue();

    await screen.findByText(/Last updated .*2026/);
  });

  it("shows the never-downloaded text when updated_at is null", async () => {
    const items = [makeItem()];
    fakeApi({
      "GET /api/v1/indexer-definitions": () => json(pageOf(items, 1, 1, null)),
    });

    renderCatalogue();

    await screen.findByText("Definitions have never been downloaded.");
  });

  it("replaces the Last updated text after a successful refresh", async () => {
    const items = [makeItem()];
    let getCount = 0;
    const api = fakeApi({
      "GET /api/v1/indexer-definitions": () => {
        getCount += 1;
        const updated_at = getCount === 1 ? "2025-06-15T10:00:00+00:00" : "2026-12-04T12:00:00+00:00";
        return json(pageOf(items, 1, 1, updated_at));
      },
      "POST /api/v1/indexer-definitions/refresh": () =>
        json({ ok: true, skipped: false, updated: 1, unchanged: 0, refused: 0, error: null }),
    });

    const user = userEvent.setup();
    renderCatalogue();

    await screen.findByText(/Last updated .*2025/);

    await user.click(screen.getByRole("button", { name: "Refresh definitions" }));

    await screen.findByText(/Last updated .*2026/);
    expect(screen.queryByText(/Last updated .*2025/)).toBeNull();
    await waitFor(() => {
      expect(listCalls(api).length).toBeGreaterThanOrEqual(2);
    });
  });

  /* ── 17. Custom definitions entry ── */

  describe("custom definitions entry", () => {
    it("opens the Custom definitions dialog on click and fetches the custom list", async () => {
      const api = fakeApi({
        "GET /api/v1/indexer-definitions": () => json(pageOf([makeItem()], 1, 1)),
        "GET /api/v1/indexer-definitions/custom": () => json({ items: [] }),
      });

      const user = userEvent.setup();
      renderCatalogue();

      await screen.findByText("Showing 1–1 of 1");
      expect(screen.queryByRole("dialog")).toBeNull();

      await user.click(screen.getByRole("button", { name: "Custom definitions" }));

      const dialog = await screen.findByRole("dialog", { name: "Custom definitions" });
      expect(dialog).toBeTruthy();
      await waitFor(() => {
        const customCalls = api.calls.filter(
          (c) => c.method === "GET" && c.path === "/api/v1/indexer-definitions/custom",
        );
        expect(customCalls).toHaveLength(1);
      });
    });

    it("closes the dialog without calling the catalogue's onClose", async () => {
      fakeApi({
        "GET /api/v1/indexer-definitions": () => json(pageOf([makeItem()], 1, 1)),
        "GET /api/v1/indexer-definitions/custom": () => json({ items: [] }),
      });

      const onClose = vi.fn();
      const user = userEvent.setup();
      renderCatalogue({ onClose });

      await screen.findByText("Showing 1–1 of 1");
      await user.click(screen.getByRole("button", { name: "Custom definitions" }));

      const dialog = await screen.findByRole("dialog", { name: "Custom definitions" });
      await user.click(within(dialog).getByRole("button", { name: "Close" }));

      expect(screen.queryByRole("dialog", { name: "Custom definitions" })).toBeNull();
      expect(onClose).not.toHaveBeenCalled();
    });

    it("the catalogue's own Close button in the h2 still calls onClose", async () => {
      fakeApi({
        "GET /api/v1/indexer-definitions": () => json(pageOf([makeItem()], 1, 1)),
      });

      const onClose = vi.fn();
      const user = userEvent.setup();
      renderCatalogue({ onClose });

      await screen.findByText("Showing 1–1 of 1");
      const heading = screen.getByRole("heading", { name: /Add indexer/ });
      await user.click(within(heading).getByRole("button", { name: "Close" }));

      expect(onClose).toHaveBeenCalled();
    });
  });
});

