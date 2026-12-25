import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import IndexerBulkToolbar, {
  type IndexerBulkToolbarProps,
} from "./settings/IndexerBulkToolbar";

type Props = IndexerBulkToolbarProps;

/* ── shared ── */

function makeProps(overrides: Partial<Props> = {}): Props {
  return {
    selectedCount: 2,
    pending: null,
    confirmDelete: false,
    error: null,
    onEnable: vi.fn(),
    onDisable: vi.fn(),
    onDeleteRequest: vi.fn(),
    onConfirmDelete: vi.fn(),
    onCancelDelete: vi.fn(),
    ...overrides,
  };
}

function renderToolbar(overrides: Partial<Props> = {}) {
  const props = makeProps(overrides);
  const rendered = render(<IndexerBulkToolbar {...props} />);
  return { ...rendered, ...props };
}

function toolbar() {
  return screen.getByRole("toolbar", { name: "Bulk actions" });
}

function button(name: string) {
  return within(toolbar()).getByRole("button", { name });
}

function disabled(name: string) {
  return (button(name) as HTMLButtonElement).disabled;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

/* ── normal state ── */

describe("indexer bulk toolbar — normal state", () => {
  it("shows the selection count", () => {
    renderToolbar({ selectedCount: 1 });

    expect(within(toolbar()).getByText("1 selected")).toBeTruthy();
    expect(within(toolbar()).queryByText("2 selected")).toBeNull();
  });

  it("shows the count for two indexers", () => {
    renderToolbar();

    expect(within(toolbar()).getByText("2 selected")).toBeTruthy();
  });

  it("clicking Enable calls onEnable and no other bulk callback", async () => {
    const { onEnable, onDisable, onDeleteRequest } = renderToolbar();

    await userEvent.click(button("Enable"));

    expect(onEnable).toHaveBeenCalledTimes(1);
    expect(onDisable).not.toHaveBeenCalled();
    expect(onDeleteRequest).not.toHaveBeenCalled();
  });

  it("clicking Disable calls onDisable and no other bulk callback", async () => {
    const { onEnable, onDisable, onDeleteRequest } = renderToolbar();

    await userEvent.click(button("Disable"));

    expect(onDisable).toHaveBeenCalledTimes(1);
    expect(onEnable).not.toHaveBeenCalled();
    expect(onDeleteRequest).not.toHaveBeenCalled();
  });

  it("clicking Delete calls onDeleteRequest and sends nothing else", async () => {
    const { onEnable, onDisable, onDeleteRequest } = renderToolbar();

    await userEvent.click(button("Delete"));

    expect(onDeleteRequest).toHaveBeenCalledTimes(1);
    expect(onEnable).not.toHaveBeenCalled();
    expect(onDisable).not.toHaveBeenCalled();
  });

  it("uses the bulk, ghost and danger classes", () => {
    renderToolbar();

    expect(toolbar().className).toContain("indexers-bulk");
    expect((button("Enable") as HTMLButtonElement).className).toContain("btn btn--ghost");
    expect((button("Delete") as HTMLButtonElement).className).toContain("btn btn--danger");
  });
});

/* ── delete confirm ── */

describe("indexer bulk toolbar — delete confirm", () => {
  it("shows the singular confirmation text for one indexer", () => {
    renderToolbar({ selectedCount: 1, confirmDelete: true });

    expect(
      within(toolbar()).getByText("Delete 1 indexer? This can't be undone."),
    ).toBeTruthy();
  });

  it("shows the plural confirmation text for two indexers", () => {
    renderToolbar({ confirmDelete: true });

    expect(
      within(toolbar()).getByText("Delete 2 indexers? This can't be undone."),
    ).toBeTruthy();
  });

  it("replaces the normal branch with the confirm branch", () => {
    renderToolbar({ confirmDelete: true });

    expect(within(toolbar()).queryByText("2 selected")).toBeNull();
    expect(within(toolbar()).queryByRole("button", { name: "Enable" })).toBeNull();
    expect(within(toolbar()).queryByRole("button", { name: "Disable" })).toBeNull();
    expect(within(toolbar()).getByRole("button", { name: "Confirm delete" })).toBeTruthy();
    expect(within(toolbar()).getByRole("button", { name: "Cancel" })).toBeTruthy();
  });

  it("clicking Confirm delete calls onConfirmDelete", async () => {
    const { onConfirmDelete, onCancelDelete } = renderToolbar({ confirmDelete: true });

    await userEvent.click(button("Confirm delete"));

    expect(onConfirmDelete).toHaveBeenCalledTimes(1);
    expect(onCancelDelete).not.toHaveBeenCalled();
  });

  it("clicking Cancel calls onCancelDelete and not onConfirmDelete", async () => {
    const { onConfirmDelete, onCancelDelete } = renderToolbar({ confirmDelete: true });

    await userEvent.click(button("Cancel"));

    expect(onCancelDelete).toHaveBeenCalledTimes(1);
    expect(onConfirmDelete).not.toHaveBeenCalled();
  });
});

/* ── pending states ── */

describe("indexer bulk toolbar — pending states", () => {
  it("pending enable shows Working… on the active button and disables the others", () => {
    renderToolbar({ pending: "enable" });

    const working = button("Working…");
    expect(working.textContent).toBe("Working…");
    expect((working as HTMLButtonElement).disabled).toBe(true);
    expect(disabled("Disable")).toBe(true);
    expect(disabled("Delete")).toBe(true);
  });

  it("pending disable shows Working… on the active button and disables the others", () => {
    renderToolbar({ pending: "disable" });

    const working = button("Working…");
    expect((working as HTMLButtonElement).disabled).toBe(true);
    expect(disabled("Enable")).toBe(true);
    expect(disabled("Delete")).toBe(true);
  });

  it("pending delete shows Working… on the confirm button and disables Cancel", () => {
    renderToolbar({ pending: "delete", confirmDelete: true });

    const working = button("Working…");
    expect((working as HTMLButtonElement).disabled).toBe(true);
    expect(disabled("Cancel")).toBe(true);
    expect(within(toolbar()).queryByRole("button", { name: "Confirm delete" })).toBeNull();
  });
});

/* ── error and empty states ── */

describe("indexer bulk toolbar — error and empty states", () => {
  it("renders the error text in an alert", () => {
    renderToolbar({ error: "Couldn't update Alpha, Beta: locked" });

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe("Couldn't update Alpha, Beta: locked");
    expect((alert as HTMLParagraphElement).className).toContain("panel-error");
    expect(screen.getByRole("toolbar", { name: "Bulk actions" })).toBeTruthy();
  });

  it("renders the error even when nothing is selected", () => {
    renderToolbar({ selectedCount: 0, error: "Couldn't delete Beta: locked" });

    expect(screen.getByRole("alert").textContent).toBe("Couldn't delete Beta: locked");
    expect(screen.queryByRole("toolbar", { name: "Bulk actions" })).toBeNull();
  });

  it("renders nothing when nothing is selected and there is no error", () => {
    const { container } = renderToolbar({ selectedCount: 0, error: null });

    expect(container.innerHTML).toBe("");
  });
});