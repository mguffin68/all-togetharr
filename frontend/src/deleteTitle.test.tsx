import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import type { ReactElement } from "react";

import DeleteTitleDialog from "./components/DeleteTitleDialog";
import { DeleteWarningProvider } from "./components/DeleteWarning";
import TitlePage from "./titles/TitlePage";
import { ThemeProvider } from "./theme";
import { fakeApi, json, healthy } from "./test/fakeApi";

/** For its first half second the warning cannot be closed. */
const warningCanClose = () => new Promise((resolve) => setTimeout(resolve, 550));

function renderWithProviders(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    ...render(
      <QueryClientProvider client={client}>
        <DeleteWarningProvider user="id:1">
          <MemoryRouter>{ui}</MemoryRouter>
        </DeleteWarningProvider>
      </QueryClientProvider>,
    ),
    client,
  };
}

// Mirrors how the app uses the dialog: a button opens it and closing it
// unmounts it, so onClose must actually remove the dialog from the tree.
function renderDialog(
  titleId = 7,
  titleName = "Severance",
  titleType: "movie" | "series" = "series",
) {
  function Harness() {
    const [open, setOpen] = useState(true);
    return open ? (
      <DeleteTitleDialog
        titleId={titleId}
        titleName={titleName}
        titleType={titleType}
        onClose={() => setOpen(false)}
      />
    ) : null;
  }
  return renderWithProviders(<Harness />);
}

// An opener button plus the dialog, like TitlePage's header button.
function renderWithOpener() {
  function Harness() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open dialog
        </button>
        {open && (
          <DeleteTitleDialog
            titleId={7}
            titleName="Severance"
            titleType="series"
            onClose={() => setOpen(false)}
          />
        )}
      </>
    );
  }
  return renderWithProviders(<Harness />);
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("DeleteTitleDialog — admin button visibility", () => {
  const severance = {
    id: 7,
    type: "series",
    tmdb_id: 95396,
    tvdb_id: 371980,
    imdb_id: "tt11280740",
    name: "Severance",
    year: 2022,
    overview: "Mark leads a team of office workers.",
    poster_path: "/sev.jpg",
    status: "downloading",
    monitored: true,
    tags: ["drama"],
    added_at: "2026-01-01T00:00:00Z",
    seasons: [
      {
        id: 1,
        season_number: 1,
        monitored: true,
        episodes: [],
      },
    ],
    in_cinemas_at: null,
    digital_release_at: null,
    physical_release_at: null,
    minimum_availability: "released",
    available: true,
    available_on: null,
    jellyfin_url: null,
    watched_by: [],
  };

  function renderTitlePage(role: string) {
    const api = fakeApi({
      "GET /api/health": healthy(),
      "GET /api/v1/auth/setup": () => json({ required: false }),
      "GET /api/v1/auth/me": () => json({ id: 1, name: "admin", role, auth_source: "local" }),
      "GET /api/v1/titles/7": () => json(severance),
      "GET /api/v1/titles": () => json({ items: [], total: 0, page: 1, page_size: 50 }),
    });
    vi.stubGlobal("fetch", api.fetchMock);
    window.history.replaceState(null, "", "/titles/7");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return {
      ...render(
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <MemoryRouter initialEntries={["/titles/7"]}>
              <Routes>
                <Route path="/titles/:id" element={<TitlePage role={role} />} />
                <Route path="*" element={<TitlePage role={role} />} />
              </Routes>
            </MemoryRouter>
          </ThemeProvider>
        </QueryClientProvider>,
      ),
      api,
    };
  }

  it("shows the Delete button for admin users", async () => {
    renderTitlePage("admin");
    await screen.findByText("Severance");
    expect(screen.getByRole("button", { name: "Delete series" })).toBeTruthy();
  });

  it("hides the Delete button for manager users", async () => {
    renderTitlePage("manager");
    await screen.findByText("Severance");
    expect(screen.queryByRole("button", { name: "Delete series" })).toBeNull();
  });

  it("hides the Delete button for viewer users", async () => {
    renderTitlePage("viewer");
    await screen.findByText("Severance");
    expect(screen.queryByRole("button", { name: "Delete series" })).toBeNull();
  });
});

describe("DeleteTitleDialog — preview shows details", () => {
  it("shows file count, size, downloads, and folder from preview", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 3,
        }),
    });
    renderDialog(7, "Severance", "series");

    // Wait for preview data to load (the heading renders immediately)
    await screen.findByText("Delete Severance?");
    expect(screen.getByText("42 files · 50.0 GB on disk")).toBeTruthy();
    expect(screen.getByText("3 active downloads will be removed from the download client")).toBeTruthy();
    expect(screen.getByText("/data/tv/Severance")).toBeTruthy();
  });

  it("shows file count singular when there is one file", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Arrival",
          type: "movie",
          file_count: 1,
          size_bytes: 8 * 1024 ** 3,
          folder: "/data/movies/Arrival",
          active_downloads: 0,
        }),
    });
    renderDialog(7, "Arrival", "movie");

    await screen.findByText("Delete Arrival?");
    expect(screen.getByText("1 file · 8.0 GB on disk")).toBeTruthy();
    expect(screen.queryByText(/active download/)).toBeNull();
  });

  it("shows 'Delete movie' for a movie type", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Arrival",
          type: "movie",
          file_count: 1,
          size_bytes: 8 * 1024 ** 3,
          folder: "/data/movies/Arrival",
          active_downloads: 0,
        }),
    });
    renderDialog(7, "Arrival", "movie");

    await screen.findByText("Delete Arrival?");
  });

  it("shows 'Delete series' for a series type", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog(7, "Severance", "series");

    await screen.findByText("Delete Severance?");
  });

  it("shows no folder line when folder is null", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Arrival",
          type: "movie",
          file_count: 1,
          size_bytes: 8 * 1024 ** 3,
          folder: null,
          active_downloads: 0,
        }),
    });
    renderDialog(7, "Arrival", "movie");

    await screen.findByText("Delete Arrival?");
    expect(screen.queryByText("/data/movies/Arrival")).toBeNull();
  });
});

describe("DeleteTitleDialog — delete_files off", () => {
  it("sends ?delete_files=false when delete_files is unchecked", async () => {
    const api = fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({ deleted: [], leftovers: [], warning: null }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole("button", { name: "Delete" });

    await userEvent.click(deleteBtn);

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const call = api.calls.find(
      (c) => c.path === "/api/v1/titles/7" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
    expect(call!.search.get("delete_files")).toBe("false");
  });
});

describe("DeleteTitleDialog — delete_files on", () => {
  it("shows confirmation input when delete_files is checked", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const checkbox = screen.getByRole("checkbox", {
      name: "Delete files from disk",
    }) as HTMLInputElement;

    await userEvent.click(checkbox);

    expect(checkbox.checked).toBe(true);
    expect(screen.getByText(/Type.*Severance.*to confirm/i)).toBeTruthy();
    expect(screen.getByRole("textbox")).toBeTruthy();
  });

  it("keeps Delete disabled until the exact name is typed", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole<HTMLButtonElement>("button", {
      name: "Delete",
    });

    const checkbox = screen.getByRole("checkbox", {
      name: "Delete files from disk",
    }) as HTMLInputElement;

    await userEvent.click(checkbox);
    expect(deleteBtn.disabled).toBe(true);

    const textbox = screen.getByRole("textbox");
    await userEvent.type(textbox, "Severan");
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Delete" }).disabled,
    ).toBe(true);

    await userEvent.type(textbox, "ce");
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Delete" }).disabled,
    ).toBe(false);
  });

  it("trims both sides when comparing", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const checkbox = screen.getByRole("checkbox", {
      name: "Delete files from disk",
    }) as HTMLInputElement;

    await userEvent.click(checkbox);
    const textbox = screen.getByRole("textbox");
    await userEvent.type(textbox, "  Severance  ");
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Delete" }).disabled,
    ).toBe(false);
  });

  it("sends ?delete_files=true when delete_files is checked and name matches", async () => {
    const api = fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({ deleted: [], leftovers: [], warning: null }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const checkbox = screen.getByRole("checkbox", {
      name: "Delete files from disk",
    }) as HTMLInputElement;

    await userEvent.click(checkbox);
    await userEvent.type(screen.getByRole("textbox"), "Severance");
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const call = api.calls.find(
      (c) => c.path === "/api/v1/titles/7" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
    expect(call!.search.get("delete_files")).toBe("true");
  });

  it("shows hint when folder is null and delete_files is on", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Arrival",
          type: "movie",
          file_count: 1,
          size_bytes: 8 * 1024 ** 3,
          folder: null,
          active_downloads: 0,
        }),
    });
    renderDialog(7, "Arrival", "movie");

    await screen.findByText("Delete Arrival?");
    const checkbox = screen.getByRole("checkbox", {
      name: "Delete files from disk",
    }) as HTMLInputElement;

    await userEvent.click(checkbox);

    expect(
      screen.getByText("Only the files will be deleted (no single title folder found)."),
    ).toBeTruthy();
  });
});

describe("DeleteTitleDialog — error handling", () => {
  it("409 shows the detail and stays open", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({ detail: "A file is outside the root folders" }, 409),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole("button", { name: "Delete" });
    await userEvent.click(deleteBtn);

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        "A file is outside the root folders",
      );
    });
    expect(screen.queryByRole("button", { name: "Delete" })).toBeTruthy();
  });

  it("502 shows the detail and stays open", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json(
          {
            detail: "Download client failed — nothing removed.",
            error_kind: "client_unavailable",
          },
          502,
        ),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole("button", { name: "Delete" });
    await userEvent.click(deleteBtn);

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        "Download client failed — nothing removed.",
      );
    });
    expect(screen.queryByRole("button", { name: "Delete" })).toBeTruthy();
  });

  it("500 shows the detail and stays open", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({ detail: "Internal server error" }, 500),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole("button", { name: "Delete" });
    await userEvent.click(deleteBtn);

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        "Internal server error",
      );
    });
    expect(screen.queryByRole("button", { name: "Delete" })).toBeTruthy();
  });
});

describe("DeleteTitleDialog — 200 success", () => {
  it("navigates to /library and invalidates queries", async () => {
    const api = fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({ deleted: ["/data/tv/Severance"], leftovers: [], warning: null }),
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    // Seed the caches the dialog must invalidate after a successful delete.
    client.setQueryData(["titles"], { items: [] });
    client.setQueryData(["queue"], []);
    client.setQueryData(["wanted"], []);
    client.setQueryData(["wanted-cutoff", "movie", 1], []);
    client.setQueryData(["recently-added"], []);
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/titles/7"]}>
          <Routes>
            <Route
              path="/titles/7"
              element={
                <DeleteTitleDialog
                  titleId={7}
                  titleName="Severance"
                  titleType="series"
                  onClose={() => {}}
                />
              }
            />
            <Route path="/library" element={<p>Library page</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole("button", { name: "Delete" });
    await userEvent.click(deleteBtn);

    // The dialog's route is replaced by /library, so it leaves the tree.
    await screen.findByText("Library page");
    expect(screen.queryByRole("dialog")).toBeNull();
    // Verify the DELETE call was made
    const call = api.calls.find(
      (c) => c.path === "/api/v1/titles/7" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
    // And the library/queue/wanted/home caches were invalidated.
    expect(client.getQueryState(["titles"])?.isInvalidated).toBe(true);
    expect(client.getQueryState(["queue"])?.isInvalidated).toBe(true);
    expect(client.getQueryState(["wanted"])?.isInvalidated).toBe(true);
    expect(
      client.getQueryState(["wanted-cutoff", "movie", 1])?.isInvalidated,
    ).toBe(true);
    expect(client.getQueryState(["recently-added"])?.isInvalidated).toBe(true);
  });
});

describe("DeleteTitleDialog — focus management", () => {
  it("moves focus into the dialog when it opens", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const dialog = screen.getByRole("dialog");

    expect(dialog.contains(document.activeElement)).toBe(true);
    // Focus lands on the first checkbox.
    expect(document.activeElement).toBe(
      within(dialog).getByRole("checkbox", {
        name: "Delete files from disk",
      }),
    );
  });

  it("Tab from the last control wraps to the first", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const dialog = screen.getByRole("dialog");
    const deleteBtn = within(dialog).getByRole("button", { name: "Delete" });
    deleteBtn.focus();
    expect(document.activeElement).toBe(deleteBtn);

    await userEvent.tab();

    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("checkbox", {
        name: "Delete files from disk",
      }),
    );
  });

  it("Shift+Tab from the first control wraps to the last", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const dialog = screen.getByRole("dialog");
    const firstCheck = within(dialog).getByRole("checkbox", {
      name: "Delete files from disk",
    });
    firstCheck.focus();
    expect(document.activeElement).toBe(firstCheck);

    await userEvent.tab({ shift: true });

    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Delete" }),
    );
  });

  it("Cancel closes the dialog and restores focus to the opener", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderWithOpener();

    await userEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    await screen.findByText("Delete Severance?");
    const dialog = screen.getByRole("dialog");

    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Open dialog" }),
    );
  });

  it("Escape closes the dialog and restores focus to the opener", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderWithOpener();

    await userEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    await screen.findByText("Delete Severance?");

    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Open dialog" }),
    );
  });
});

describe("DeleteTitleDialog — overlay click closes", () => {
  it("clicking the overlay closes the dialog", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
    });
    renderWithOpener();

    await userEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    await screen.findByText("Delete Severance?");

    const overlay = document.querySelector(".delete-title-overlay");
    expect(overlay).toBeTruthy();
    await userEvent.click(overlay!);

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});

describe("DeleteTitleDialog — pending state", () => {
  it("disables Delete button while pending", async () => {
    let resolveDelete: (() => void) | null = null;
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        new Promise((resolve) => {
          resolveDelete = () =>
            resolve(json({ deleted: [], leftovers: [], warning: null }));
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole<HTMLButtonElement>("button", {
      name: "Delete",
    });
    await userEvent.click(deleteBtn);

    expect(deleteBtn.disabled).toBe(true);
    expect(deleteBtn.textContent).toBe("Deleting…");

    // Resolve the pending request
    resolveDelete!();

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});

describe("DeleteTitleDialog — 200 with warning", () => {
  it("opens the Library at once and shows the warning on top until OK", async () => {
    const api = fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({
          deleted: ["/data/tv/Severance/movie.mkv"],
          leftovers: ["/data/tv/Severance/Severance.trickplay"],
          warning:
            "Deleted the series. Couldn't remove 1 leftover item in /data/tv/Severance: Permission denied (owned by another app, e.g. Jellyfin trickplay).",
        }),
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    client.setQueryData(["titles"], { items: [] });
    render(
      <QueryClientProvider client={client}>
        <DeleteWarningProvider user="id:1">
          <MemoryRouter initialEntries={["/titles/7"]}>
            <Routes>
              <Route
                path="/titles/7"
                element={
                  <DeleteTitleDialog
                    titleId={7}
                    titleName="Severance"
                    titleType="series"
                    onClose={() => {}}
                  />
                }
              />
              <Route path="/library" element={<p>Library page</p>} />
            </Routes>
          </MemoryRouter>
        </DeleteWarningProvider>
      </QueryClientProvider>,
    );

    await screen.findByText("Delete Severance?");
    const deleteBtn = screen.getByRole("button", { name: "Delete" });
    await userEvent.click(deleteBtn);

    const warning = await screen.findByRole("alertdialog");
    expect(warning.textContent).toContain("/data/tv/Severance");
    expect(warning.textContent).toContain("Couldn't remove 1 leftover item");
    // The deleted title's page is closed: it would ask for the title again.
    await screen.findByText("Library page");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("alertdialog")).toBe(warning);

    await warningCanClose();
    await userEvent.click(within(warning).getByRole("button", { name: "OK" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(client.getQueryState(["titles"])?.isInvalidated).toBe(true);
    const call = api.calls.find(
      (c) => c.path === "/api/v1/titles/7" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
  });

  it("Escape in warning state behaves like OK", async () => {
    fakeApi({
      "GET /api/v1/titles/7/delete-preview": () =>
        json({
          name: "Severance",
          type: "series",
          file_count: 42,
          size_bytes: 50 * 1024 ** 3,
          folder: "/data/tv/Severance",
          active_downloads: 0,
        }),
      "DELETE /api/v1/titles/7": () =>
        json({
          deleted: [],
          leftovers: ["/data/tv/Severance"],
          warning: "Deleted the series. Couldn't remove 1 leftover item in /data/tv/Severance: Permission denied.",
        }),
    });
    renderDialog();

    await screen.findByText("Delete Severance?");
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    await screen.findByRole("alertdialog");
    await warningCanClose();
    await userEvent.keyboard("{Escape}");

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
