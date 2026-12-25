import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import ImportListsSection from "./settings/ImportListsSection";
import { fakeApi, json, noContent } from "./test/fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ImportListsSection />
    </QueryClientProvider>,
  );
}

function tmdbList(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: "Top picks",
    kind: "tmdb_list",
    enabled: true,
    source: "8227",
    quality_profile_id: null,
    movie_root_folder_id: null,
    series_root_folder_id: null,
    monitor: "all",
    minimum_availability: "released",
    search_on_add: false,
    sync_interval_hours: 12,
    last_synced_at: null,
    last_error: null,
    last_added: 0,
    created_at: "2026-12-01T12:00:00Z",
    ...overrides,
  };
}

const profiles = {
  items: [
    { id: 1, name: "SD", qualities: [], cutoff: "", is_default: true, format_scores: {}, min_format_score: 0, cutoff_format_score: 0 },
    { id: 2, name: "HD", qualities: [], cutoff: "", is_default: false, format_scores: {}, min_format_score: 0, cutoff_format_score: 0 },
  ],
};

const folders = {
  items: [
    { id: 1, path: "/movies", accessible: true, free_space: null, total_space: null },
    { id: 2, path: "/tv", accessible: true, free_space: null, total_space: null },
  ],
};

function baseRoutes(lists: unknown) {
  return {
    "GET /api/v1/import-lists": () => json({ items: lists }),
    "GET /api/v1/quality-profiles": () => json(profiles),
    "GET /api/v1/root-folders": () => json(folders),
    "GET /api/v1/auth/setup": () =>
      json({ required: false, media_server: { kind: "jellyfin", name: "Jellyfin" } }),
  };
}

function siloRoutes(lists: unknown) {
  return {
    ...baseRoutes(lists),
    "GET /api/v1/auth/setup": () =>
      json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
  };
}

function rowFor(name: string): HTMLElement {
  const row = screen.getByText(name).closest("tr");
  if (!row) throw new Error(`no row for ${name}`);
  return row as HTMLElement;
}

// ── 1. Table rows, source labels, last sync, mapped errors ────────

describe("Import lists table", () => {
  it("shows the empty state", async () => {
    fakeApi({ ...baseRoutes([]) });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
  });

  it("shows TMDB source, Never, and the mapped Jellyfin error", async () => {
    fakeApi({
      ...baseRoutes([
        tmdbList(),
        tmdbList({
          id: 2,
          name: "Jellyfin loves",
          kind: "jellyfin_favorites",
          source: "user-7",
          last_error: "jellyfin_unreachable",
        }),
      ]),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("TMDB list 8227")).toBeTruthy();
    });
    const tmdbRow = rowFor("Top picks");
    expect(within(tmdbRow).getByText("Never")).toBeTruthy();
    const jfRow = rowFor("Jellyfin loves");
    expect(within(jfRow).getByText("Jellyfin favourites")).toBeTruthy();
    expect(within(jfRow).getByText("Jellyfin unreachable")).toBeTruthy();
    // The raw error kind must never be shown.
    expect(screen.queryByText("jellyfin_unreachable")).toBeNull();
  });

  it("keeps the error on one line with the full text in the title", async () => {
    fakeApi({
      ...baseRoutes([
        tmdbList({ last_added: 4 }),
        tmdbList({
          id: 2,
          name: "Jellyfin loves",
          kind: "jellyfin_favorites",
          source: "user-7",
          last_error: "jellyfin_unreachable",
        }),
      ]),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("TMDB list 8227")).toBeTruthy();
    });
    const jfRow = rowFor("Jellyfin loves");
    const errorCell = within(jfRow)
      .getByText("Jellyfin unreachable")
      .closest("td");
    expect(errorCell).toBeTruthy();
    expect((errorCell as HTMLTableCellElement).title).toBe(
      "Jellyfin unreachable",
    );
    expect((errorCell as HTMLTableCellElement).style.whiteSpace).toBe("");
    // The cell itself is red plain text: a span would be an atomic
    // inline-flex box (index.css) and break the td's ellipsis (Gitea #112).
    expect((errorCell as HTMLTableCellElement).className).toContain(
      "text-danger",
    );
    expect(errorCell?.querySelector("span")).toBeNull();
    const tmdbRow = rowFor("Top picks");
    const addedCell = within(tmdbRow).getByText("Added 4").closest("td");
    expect(addedCell).toBeTruthy();
    expect((addedCell as HTMLTableCellElement).hasAttribute("title")).toBe(
      false,
    );
    expect((addedCell as HTMLTableCellElement).className).not.toContain(
      "text-danger",
    );
  });
});

// ── 2. Add a TMDB list ─────────────────────────────────────────────

describe("Add a TMDB list", () => {
  it("POSTs the exact body and never fetches jellyfin-users", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      ...baseRoutes([]),
      "POST /api/v1/import-lists": (req) => {
        postedBody = req.body;
        return json(tmdbList({ name: "Family movies", source: "https://www.themoviedb.org/list/8227" }), 201);
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.type(screen.getByLabelText("Name"), "Family movies");
    await userEvent.type(
      screen.getByLabelText("TMDB list ID or URL"),
      "https://www.themoviedb.org/list/8227",
    );
    await userEvent.selectOptions(screen.getByLabelText("Quality profile"), "2");
    await userEvent.selectOptions(screen.getByLabelText("Movie root folder"), "1");
    await userEvent.click(screen.getByLabelText("Search on add"));
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect(postedBody).toEqual({
        name: "Family movies",
        kind: "tmdb_list",
        source: "https://www.themoviedb.org/list/8227",
        enabled: true,
        quality_profile_id: 2,
        movie_root_folder_id: 1,
        series_root_folder_id: null,
        monitor: "all",
        minimum_availability: "released",
        search_on_add: true,
        sync_interval_hours: 12,
      });
    });
    // The jellyfin-users endpoint must not be fetched for a TMDB list.
    expect(
      api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
    ).toBe(false);
  });
});

// ── 3. Jellyfin kind: user select, and the 409 message ────────────

describe("Jellyfin favourites kind", () => {
  it("loads users and sends the chosen user id as source", async () => {
    let postedBody: unknown;
    const api = fakeApi({
      ...baseRoutes([]),
      "GET /api/v1/import-lists/jellyfin-users": () =>
        json({ items: [{ id: "u1", name: "alice" }, { id: "u2", name: "bob" }] }),
      "POST /api/v1/import-lists": (req) => {
        postedBody = req.body;
        return json(tmdbList({ kind: "jellyfin_favorites", source: "u2" }), 201);
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.selectOptions(screen.getByLabelText("Type"), "jellyfin_favorites");
    await waitFor(() => {
      expect(screen.getByLabelText("Jellyfin user")).toBeTruthy();
    });
    expect(
      api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
    ).toBe(true);
    await userEvent.type(screen.getByLabelText("Name"), "Bob's loves");
    await userEvent.selectOptions(screen.getByLabelText("Jellyfin user"), "u2");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect((postedBody as { source: string }).source).toBe("u2");
      expect((postedBody as { kind: string }).kind).toBe("jellyfin_favorites");
    });
  });

  it("shows the set-up message when jellyfin-users answers 409", async () => {
    fakeApi({
      ...baseRoutes([]),
      "GET /api/v1/import-lists/jellyfin-users": () =>
        json({ detail: "Jellyfin is not configured" }, 409),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.selectOptions(screen.getByLabelText("Type"), "jellyfin_favorites");
    await waitFor(() => {
      expect(
        screen.getByText("Set up Jellyfin in Settings → Media Server first."),
      ).toBeTruthy();
    });
    expect(screen.queryByLabelText("Jellyfin user")).toBeNull();
  });

  it("never requests jellyfin-users while Silo is the active server", async () => {
    const api = fakeApi({
      ...siloRoutes([]),
      "GET /api/v1/media-server/servers": () =>
        json([{ kind: "silo", is_active: true, enabled: true }]),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.selectOptions(screen.getByLabelText("Type"), "jellyfin_favorites");
    expect(
      await screen.findByText(
        "Jellyfin favourites work only while Jellyfin is the active server.",
      ),
    ).toBeTruthy();
    expect(
      api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
    ).toBe(false);
  });

  it("shows the paused message for an active Silo that is switched off without requesting users", async () => {
    const api = fakeApi({
      ...baseRoutes([]),
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: null }),
      "GET /api/v1/media-server/servers": () =>
        json([{ kind: "silo", is_active: true, enabled: false }]),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.selectOptions(screen.getByLabelText("Type"), "jellyfin_favorites");
    expect(
      await screen.findByText(
        "Jellyfin favourites work only while Jellyfin is the active server.",
      ),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Jellyfin user")).toBeNull();
    expect(
      screen.queryByText("Set up Jellyfin in Settings → Media Server first."),
    ).toBeNull();
    expect(
      api.calls.some((c) => c.path === "/api/v1/import-lists/jellyfin-users"),
    ).toBe(false);
  });

  it("shows the paused message when Silo is the active server", async () => {
    fakeApi({
      ...siloRoutes([]),
      "GET /api/v1/import-lists/jellyfin-users": () =>
        json({ detail: "Jellyfin is not the active media server" }, 409),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.selectOptions(screen.getByLabelText("Type"), "jellyfin_favorites");
    expect(
      await screen.findByText(
        "Jellyfin favourites work only while Jellyfin is the active server.",
      ),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Jellyfin user")).toBeNull();
    expect(
      screen.queryByText("Set up Jellyfin in Settings → Media Server first."),
    ).toBeNull();
  });
});

describe("Paused Jellyfin favourites", () => {
  it("shows jellyfin_not_active as information, not an error", async () => {
    fakeApi({
      ...siloRoutes([
        tmdbList({
          id: 2,
          name: "Jellyfin loves",
          kind: "jellyfin_favorites",
          source: "user-7",
          last_error: "jellyfin_not_active",
        }),
      ]),
    });
    renderSection();
    const fullText = await screen.findByText(
      "Paused until Jellyfin is the active server",
    );
    const cell = fullText.closest("td") as HTMLTableCellElement;
    expect(cell).toBeTruthy();
    expect(cell.title).toBe("Paused until Jellyfin is the active server");
    expect(cell.className).not.toContain("text-danger");
    expect(cell.className).toContain("mute");
    expect(fullText.className).toBe("sr-only");
    const visible = within(cell).getByText("Paused");
    expect(visible.getAttribute("aria-hidden")).toBe("true");
    expect(screen.queryByText("jellyfin_not_active")).toBeNull();
  });

  it("edits a saved Jellyfin list while paused without losing its saved user", async () => {
    let putBody: Record<string, unknown> | undefined;
    fakeApi({
      ...siloRoutes([
        tmdbList({
          id: 2,
          name: "Jellyfin loves",
          kind: "jellyfin_favorites",
          source: "user-7",
          enabled: true,
        }),
      ]),
      "GET /api/v1/import-lists/jellyfin-users": () =>
        json({ detail: "Jellyfin is not the active media server" }, 409),
      "PUT /api/v1/import-lists/2": (req) => {
        putBody = req.body as Record<string, unknown>;
        return json(
          tmdbList({
            id: 2,
            name: "Jellyfin loves",
            kind: "jellyfin_favorites",
            source: "user-7",
            enabled: false,
          }),
        );
      },
    });
    renderSection();
    await screen.findByText("Jellyfin loves");
    await userEvent.click(within(rowFor("Jellyfin loves")).getByText("Edit"));
    expect(
      await screen.findByText(
        "Jellyfin favourites work only while Jellyfin is the active server.",
      ),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Jellyfin user")).toBeNull();

    const nameInput = screen.getByLabelText("Name") as HTMLInputElement;
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, "Jellyfin paused");
    await userEvent.click(screen.getByLabelText("Enabled"));
    await userEvent.click(screen.getByText("Save"));

    await waitFor(() => expect(putBody).toBeTruthy());
    expect(putBody!.source).toBe("user-7");
    expect(putBody!.enabled).toBe(false);
    expect(putBody!.name).toBe("Jellyfin paused");
    expect(putBody).not.toHaveProperty("kind");
  });

  it("removes a saved Jellyfin list while paused", async () => {
    const api = fakeApi({
      ...siloRoutes([
        tmdbList({
          id: 2,
          name: "Jellyfin loves",
          kind: "jellyfin_favorites",
          source: "user-7",
        }),
      ]),
      "GET /api/v1/import-lists/jellyfin-users": () =>
        json({ detail: "Jellyfin is not the active media server" }, 409),
      "DELETE /api/v1/import-lists/2": () => noContent(),
    });
    renderSection();
    await screen.findByText("Jellyfin loves");
    await userEvent.click(within(rowFor("Jellyfin loves")).getByText("Delete"));
    await userEvent.click(within(rowFor("Jellyfin loves")).getByText("Confirm"));
    await waitFor(() => {
      expect(
        api.calls.some(
          (c) => c.method === "DELETE" && c.path === "/api/v1/import-lists/2",
        ),
      ).toBe(true);
    });
  });
});

// ── 4. Edit: Type is text, Default sends null, no kind on PUT ─────

describe("Edit a list", () => {
  it("shows Type as text and PUTs null profile without kind", async () => {
    let putBody: Record<string, unknown> | undefined;
    fakeApi({
      ...baseRoutes([
        tmdbList({ quality_profile_id: 2, movie_root_folder_id: 1 }),
      ]),
      "PUT /api/v1/import-lists/1": (req) => {
        putBody = req.body as Record<string, unknown>;
        return json(tmdbList({ quality_profile_id: null }));
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("Top picks")).toBeTruthy();
    });
    await userEvent.click(within(rowFor("Top picks")).getByText("Edit"));
    // Type is plain text, not a select.
    expect(screen.queryByLabelText("Type")).toBeNull();
    expect(screen.getByText("TMDB list")).toBeTruthy();
    // Profile starts at HD (2); change back to Default.
    await userEvent.selectOptions(screen.getByLabelText("Quality profile"), "");
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect(putBody).toBeTruthy();
      expect(putBody!.quality_profile_id).toBeNull();
      expect(putBody).not.toHaveProperty("kind");
    });
  });
});

// ── 5. Sync now ────────────────────────────────────────────────────

describe("Sync now", () => {
  it("POSTs /sync and shows the new result", async () => {
    let state: Record<string, unknown> = tmdbList();
    const api = fakeApi({
      "GET /api/v1/import-lists": () => json({ items: [state] }),
      "GET /api/v1/quality-profiles": () => json(profiles),
      "GET /api/v1/root-folders": () => json(folders),
      "POST /api/v1/import-lists/1/sync": () => {
        state = { ...state, last_added: 3, last_synced_at: new Date().toISOString(), last_error: null };
        return json(state);
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("Top picks")).toBeTruthy();
    });
    expect(within(rowFor("Top picks")).getByText("Added 0")).toBeTruthy();
    await userEvent.click(within(rowFor("Top picks")).getByText("Sync now"));
    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "POST" && c.path === "/api/v1/import-lists/1/sync"),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(within(rowFor("Top picks")).getByText("Added 3")).toBeTruthy();
    });
  });
});

// ── 6. Delete needs Confirm ────────────────────────────────────────

describe("Delete", () => {
  it("Cancel sends nothing; Confirm sends DELETE", async () => {
    const api = fakeApi({
      ...baseRoutes([tmdbList()]),
      "DELETE /api/v1/import-lists/1": () => noContent(),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("Top picks")).toBeTruthy();
    });
    const row = rowFor("Top picks");
    await userEvent.click(within(row).getByText("Delete"));
    await waitFor(() => {
      expect(within(rowFor("Top picks")).getByText("Confirm")).toBeTruthy();
    });
    await userEvent.click(within(rowFor("Top picks")).getByText("Cancel"));
    await waitFor(() => {
      expect(screen.queryByText("Confirm")).toBeNull();
    });
    expect(
      api.calls.some((c) => c.method === "DELETE"),
    ).toBe(false);
    await userEvent.click(within(rowFor("Top picks")).getByText("Delete"));
    await userEvent.click(within(rowFor("Top picks")).getByText("Confirm"));
    await waitFor(() => {
      expect(
        api.calls.some((c) => c.method === "DELETE" && c.path === "/api/v1/import-lists/1"),
      ).toBe(true);
    });
  });
});

// ── 8. Type switch must not carry a stale source ─────────────────

describe("Type switch clears the stale source", () => {
  const jellyfinUsers = {
    items: [
      { id: "u1", name: "alice" },
      { id: "u2", name: "bob" },
    ],
  };

  function formEl(): HTMLElement {
    const form = screen.getByRole("button", { name: "Save" }).closest("form");
    if (!form) throw new Error("no add/edit form open");
    return form as HTMLElement;
  }

  it("clears a TMDB URL typed before switching to Jellyfin favourites", async () => {
    let postedBody: unknown;
    fakeApi({
      ...baseRoutes([]),
      "GET /api/v1/import-lists/jellyfin-users": () => json(jellyfinUsers),
      "POST /api/v1/import-lists": (req) => {
        postedBody = req.body;
        return json(
          tmdbList({ name: "Alice's loves", kind: "jellyfin_favorites", source: "u1" }),
          201,
        );
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.type(within(formEl()).getByLabelText("Name"), "Alice's loves");
    await userEvent.type(
      within(formEl()).getByLabelText("TMDB list ID or URL"),
      "https://www.themoviedb.org/list/8227",
    );
    await userEvent.selectOptions(
      within(formEl()).getByLabelText("Type"),
      "jellyfin_favorites",
    );
    const userSelect = within(formEl()).getByLabelText(
      "Jellyfin user",
    ) as HTMLSelectElement;
    // Wait for the users to load, then the stale TMDB URL must be gone.
    await waitFor(() => {
      expect(userSelect.textContent).toContain("alice");
    });
    expect(userSelect.value).not.toBe("https://www.themoviedb.org/list/8227");
    await userEvent.selectOptions(userSelect, "u1");
    await userEvent.click(within(formEl()).getByText("Save"));
    await waitFor(() => {
      expect((postedBody as { source: string }).source).toBe("u1");
    });
  });

  it("clears a picked Jellyfin user before switching to a TMDB list", async () => {
    let postedBody: unknown;
    fakeApi({
      ...baseRoutes([]),
      "GET /api/v1/import-lists/jellyfin-users": () => json(jellyfinUsers),
      "POST /api/v1/import-lists": (req) => {
        postedBody = req.body;
        return json(tmdbList({ name: "Switched", source: "8227" }), 201);
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.selectOptions(
      within(formEl()).getByLabelText("Type"),
      "jellyfin_favorites",
    );
    const userSelect = within(formEl()).getByLabelText(
      "Jellyfin user",
    ) as HTMLSelectElement;
    await waitFor(() => {
      expect(userSelect.textContent).toContain("alice");
    });
    await userEvent.selectOptions(userSelect, "u1");
    await userEvent.selectOptions(
      within(formEl()).getByLabelText("Type"),
      "tmdb_list",
    );
    // The user id must not survive the switch: the field starts empty.
    expect(
      (within(formEl()).getByLabelText("TMDB list ID or URL") as HTMLInputElement)
        .value,
    ).toBe("");
    await userEvent.type(
      within(formEl()).getByLabelText("TMDB list ID or URL"),
      "8227",
    );
    await userEvent.click(within(formEl()).getByText("Save"));
    await waitFor(() => {
      expect((postedBody as { source: string }).source).toBe("8227");
    });
  });

  it("never posts the old URL when switching TMDB → Jellyfin and saving untouched", async () => {
    let postedBody: unknown;
    fakeApi({
      ...baseRoutes([]),
      "GET /api/v1/import-lists/jellyfin-users": () => json(jellyfinUsers),
      "POST /api/v1/import-lists": (req) => {
        postedBody = req.body;
        return json(
          tmdbList({ name: "Untouched", kind: "jellyfin_favorites", source: "" }),
          201,
        );
      },
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.type(
      within(formEl()).getByLabelText("TMDB list ID or URL"),
      "https://www.themoviedb.org/list/8227",
    );
    await userEvent.selectOptions(
      within(formEl()).getByLabelText("Type"),
      "jellyfin_favorites",
    );
    const userSelect = within(formEl()).getByLabelText(
      "Jellyfin user",
    ) as HTMLSelectElement;
    await waitFor(() => {
      expect(userSelect.textContent).toContain("alice");
    });
    // The posted source must equal what the select shows, never the old URL.
    const shown = userSelect.value;
    await userEvent.click(within(formEl()).getByText("Save"));
    await waitFor(() => {
      expect((postedBody as { source: string }).source).toBe(shown);
    });
    expect((postedBody as { source: string }).source).not.toBe(
      "https://www.themoviedb.org/list/8227",
    );
  });
});

// ── 7. 422 on save shows the detail ───────────────────────────────

describe("Save error", () => {
  it("shows the ApiError detail in panel-error", async () => {
    fakeApi({
      ...baseRoutes([]),
      "POST /api/v1/import-lists": () => json({ detail: "Name is required" }, 422),
    });
    renderSection();
    await waitFor(() => {
      expect(screen.getByText("No lists yet.")).toBeTruthy();
    });
    await userEvent.click(screen.getByText("Add list"));
    await userEvent.click(screen.getByText("Save"));
    await waitFor(() => {
      expect(screen.getByText("Name is required")).toBeTruthy();
    });
  });
});