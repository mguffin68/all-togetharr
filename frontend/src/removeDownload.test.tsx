import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import type { ReactElement } from "react";

import RemoveDownloadDialog from "./components/RemoveDownloadDialog";
import QueuePage from "./queue/QueuePage";
import { fakeApi, json, noContent } from "./test/fakeApi";

const GRABBED_AT = "2026-11-20T12:30:00Z";

function renderWithProviders(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

/**
 * Renders a real opener button; clicking it mounts the dialog (and closing
 * it unmounts), so focus-restore behaviour matches production usage.
 */
function OpenableDialog({
  downloadState = "downloading",
  onInvalidated = () => {},
}: {
  downloadState?: string;
  onInvalidated?: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open dialog
      </button>
      {open && (
        <RemoveDownloadDialog
          releaseName="Test.Release.2024.1080p"
          downloadId={42}
          downloadState={downloadState}
          onClose={() => setOpen(false)}
          onInvalidated={onInvalidated}
        />
      )}
    </>
  );
}

/** Click the opener and return the dialog once it is mounted. */
async function openDialog() {
  await userEvent.click(screen.getByRole("button", { name: "Open dialog" }));
  return screen.getByRole("dialog");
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

describe("RemoveDownloadDialog defaults", () => {
  it("defaults delete-files ON for unfinished downloads", async () => {
    renderWithProviders(<OpenableDialog downloadState="downloading" />);
    const dialog = await openDialog();

    const deleteCheck = within(dialog).getByRole("checkbox", {
      name: /Also delete the downloaded data/i,
    }) as HTMLInputElement;
    expect(deleteCheck.checked).toBe(true);
    const blockCheck = within(dialog).getByRole("checkbox", {
      name: /Add the release to the blocklist/i,
    }) as HTMLInputElement;
    expect(blockCheck.checked).toBe(false);
  });

  it("defaults delete-files OFF for completed downloads", async () => {
    renderWithProviders(<OpenableDialog downloadState="completed" />);
    const dialog = await openDialog();

    const deleteCheck = within(dialog).getByRole("checkbox", {
      name: /Also delete the downloaded data/i,
    }) as HTMLInputElement;
    expect(deleteCheck.checked).toBe(false);
  });

  it("defaults blocklist OFF", async () => {
    renderWithProviders(<OpenableDialog />);
    const dialog = await openDialog();

    const blockCheck = within(dialog).getByRole("checkbox", {
      name: /Add the release to the blocklist/i,
    }) as HTMLInputElement;
    expect(blockCheck.checked).toBe(false);
  });
});

describe("RemoveDownloadDialog delete request", () => {
  it("sends the right query string on delete", async () => {
    const api = fakeApi({
      "DELETE /api/v1/downloads/42": () => noContent(),
    });
    renderWithProviders(<OpenableDialog />);
    const dialog = await openDialog();

    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const call = api.calls.find(
      (c) => c.path === "/api/v1/downloads/42" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
    expect(call!.search.get("delete_files")).toBe("true");
    expect(call!.search.get("blocklist")).toBe("false");
  });

  it("sends delete_files=true and blocklist=true when both checked", async () => {
    const api = fakeApi({
      "DELETE /api/v1/downloads/42": () => noContent(),
    });
    renderWithProviders(<OpenableDialog downloadState="completed" />);
    const dialog = await openDialog();

    const deleteCheck = within(dialog).getByRole("checkbox", {
      name: /Also delete the downloaded data/i,
    }) as HTMLInputElement;
    const blockCheck = within(dialog).getByRole("checkbox", {
      name: /Add the release to the blocklist/i,
    }) as HTMLInputElement;

    await userEvent.click(deleteCheck);
    await userEvent.click(blockCheck);

    expect(deleteCheck.checked).toBe(true);
    expect(blockCheck.checked).toBe(true);

    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const call = api.calls.find(
      (c) => c.path === "/api/v1/downloads/42" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
    expect(call!.search.get("delete_files")).toBe("true");
    expect(call!.search.get("blocklist")).toBe("true");
  });

  it("204 closes the dialog and invalidates queries", async () => {
    fakeApi({
      "DELETE /api/v1/downloads/42": () => noContent(),
    });
    const onInvalidated = vi.fn();
    renderWithProviders(<OpenableDialog onInvalidated={onInvalidated} />);
    const dialog = await openDialog();

    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(onInvalidated).toHaveBeenCalled();
  });

  it("502 shows the detail and stays open", async () => {
    fakeApi({
      "DELETE /api/v1/downloads/42": () =>
        json(
          {
            detail: "Download client failed — nothing removed.",
            error_kind: "client_unavailable",
          },
          502,
        ),
    });
    renderWithProviders(<OpenableDialog />);
    const dialog = await openDialog();

    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        "Download client failed — nothing removed.",
      );
    });
    // Dialog should still be open (button still visible)
    expect(screen.queryByRole("button", { name: "Remove" })).toBeTruthy();
  });
});

describe("RemoveDownloadDialog focus management", () => {
  it("moves focus into the dialog when it opens", async () => {
    renderWithProviders(<OpenableDialog />);
    const dialog = await openDialog();

    expect(document.activeElement).toBeTruthy();
    expect(dialog.contains(document.activeElement)).toBe(true);
    // Focus lands on the first checkbox.
    expect(document.activeElement).toBe(
      within(dialog).getAllByRole("checkbox")[0],
    );
  });

  it("Tab from the last control wraps to the first", async () => {
    renderWithProviders(<OpenableDialog />);
    const dialog = await openDialog();

    const removeBtn = within(dialog).getByRole("button", { name: "Remove" });
    removeBtn.focus();
    expect(document.activeElement).toBe(removeBtn);

    await userEvent.tab();

    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(within(dialog).getAllByRole("checkbox")[0]);
  });

  it("Shift+Tab from the first control wraps to the last", async () => {
    renderWithProviders(<OpenableDialog />);
    const dialog = await openDialog();

    const firstCheck = within(dialog).getAllByRole("checkbox")[0];
    firstCheck.focus();
    expect(document.activeElement).toBe(firstCheck);

    await userEvent.tab({ shift: true });

    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Remove" }),
    );
  });

  it("Cancel closes the dialog and restores focus to the opener", async () => {
    renderWithProviders(<OpenableDialog />);
    const opener = screen.getByRole("button", { name: "Open dialog" });
    const dialog = await openDialog();

    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(opener);
  });

  it("Escape closes the dialog and restores focus to the opener", async () => {
    renderWithProviders(<OpenableDialog />);
    const opener = screen.getByRole("button", { name: "Open dialog" });
    await openDialog();

    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(opener);
  });

  it("restores focus to the opener after a successful 204", async () => {
    fakeApi({
      "DELETE /api/v1/downloads/42": () => noContent(),
    });
    renderWithProviders(<OpenableDialog />);
    const opener = screen.getByRole("button", { name: "Open dialog" });
    const dialog = await openDialog();

    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(opener);
  });
});

describe("Queue page Remove… entry", () => {
  function queueItem(id: number) {
    return {
      id,
      title_id: 8,
      title_name: "Dune",
      title_year: 2021,
      release_name: `Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.${id}`,
      indexer_name: "NZBs",
      quality: "Remux-2160p",
      size_bytes: 1.5 * 1024 ** 3,
      state: "downloading",
      progress: 0.42,
      speed_bps: null,
      eta_seconds: null,
      error_kind: null,
      grabbed_at: GRABBED_AT,
    };
  }

  function makeQueueApi() {
    return fakeApi({
      // fakeApi keys by path only, so branch on the state query param to keep
      // the active and seeding fixtures from double-rendering in both sections.
      "GET /api/v1/downloads": (req) =>
        req.search.get("state") === "seeding"
          ? json({ items: [], client_kind: "embedded" })
          : json({ items: [queueItem(1)] }),
      "DELETE /api/v1/downloads/1": () => noContent(),
    });
  }

  it("shows Remove… in the overflow menu for admins and opens the dialog", async () => {
    makeQueueApi();
    renderWithProviders(<QueuePage role="admin" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    await userEvent.click(overflow);

    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });
    const removeBtn = within(menu).getByRole("menuitem", { name: "Remove…" });
    expect(removeBtn).toBeTruthy();

    await userEvent.click(removeBtn);

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeTruthy();

    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  it("completes the admin flow: open menu, click Remove, confirm, focus back to overflow", async () => {
    const api = makeQueueApi();
    renderWithProviders(<QueuePage role="admin" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });

    await userEvent.click(overflow);
    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });

    await userEvent.click(within(menu).getByRole("menuitem", { name: "Remove…" }));
    const dialog = await screen.findByRole("dialog");

    // Focus is inside the dialog; Tab cycles within it.
    expect(dialog.contains(document.activeElement)).toBe(true);
    await userEvent.tab();
    expect(dialog.contains(document.activeElement)).toBe(true);

    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const call = api.calls.find(
      (c) => c.path === "/api/v1/downloads/1" && c.method === "DELETE",
    );
    expect(call).toBeTruthy();
    expect(document.activeElement).toBe(overflow);
  });

  it("does not offer Remove… in the menu for non-admin users", async () => {
    makeQueueApi();
    renderWithProviders(<QueuePage role="manager" />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const overflow = await screen.findByRole("button", { name: "More actions for Dune" });
    await userEvent.click(overflow);

    const menu = await screen.findByRole("menu", { name: "Actions for Dune" });
    expect(screen.queryByRole("menuitem", { name: "Remove…" })).toBeNull();
  });
});
