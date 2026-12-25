import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import FilesPanel from "./titles/FilesPanel";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

// Kept in its own file on purpose: React logs the missing-key warning only
// once per component for the life of the module, so any earlier FilesPanel
// render in the same file would use it up and hide a regression here.

function file(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    path: `/movies/Arrival 2016/Arrival.2016.1080p.BluRay.x264-GROUP.${id}.mkv`,
    size: 8 * 1024 ** 3,
    quality: "Bluray-1080p",
    video_codec: null,
    resolution: null,
    hdr: null,
    audio: null,
    subtitle_languages: null,
    ...extra,
  };
}

function makeApi(files: Handler, overrides: Record<string, Handler> = {}) {
  return fakeApi({
    "GET /api/v1/titles/8/files": files,
    "GET /api/v1/titles/8/downloads": () => json({ items: [] }),
    "DELETE /api/v1/titles/8/files/1": () => noContent(),
    ...overrides,
  });
}

function renderPanel(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { client, ...render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>,
  ) };
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("files panel keys", () => {
  it("does not produce a duplicate key warning with two files", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      makeApi(() =>
        json({
          items: [
            file(1, {
              video_codec: "hevc",
              resolution: "2160p",
              hdr: null,
              audio: null,
              subtitle_languages: null,
            }),
            file(2, {
              video_codec: "av1",
              resolution: "1080p",
              hdr: "DV",
              audio: [{ codec: "aac", channels: 2, language: "eng" }],
              subtitle_languages: ["eng"],
            }),
          ],
        }),
      );

      renderPanel(<FilesPanel titleId="8" />);

      expect(await screen.findByText("HEVC · 2160p")).toBeTruthy();
      expect(await screen.findByText("AV1 · 1080p · Dolby Vision")).toBeTruthy();
      const keyWarnings = spy.mock.calls.filter((c) =>
        c
          .filter((arg): arg is string => typeof arg === "string")
          .join(" ")
          .includes("unique \"key\""),
      );
      expect(keyWarnings).toHaveLength(0);
    } finally {
      spy.mockRestore();
    }
  });
});

describe("files panel delete", () => {
  it("admin deletes a file with no download", async () => {
    const { calls } = makeApi(() => json({ items: [file(1)] }));

    const { client } = renderPanel(<FilesPanel titleId="8" role="admin" />);

    const invalidatedKeys: string[] = [];
    const unsubscribe = client.getQueryCache().subscribe((event) => {
      if (event.type === "updated" && event.action?.type === "invalidate") {
        invalidatedKeys.push(event.query.queryKey.join("|"));
      }
    });

    // The two mounted queries refetch on invalidation and reset isInvalidated
    // on success, so the durable signal is the cache's "invalidate" event.
    const titleIdKeys = [
      ["title", "8"],
      ["title-files", "8"],
      ["title-downloads", "8"],
      ["title-history", "8"],
    ] as const;
    client.setQueryData(["title", "8"], { id: 8 });
    client.setQueryData(["title-files", "8"], { items: [file(1)] });
    client.setQueryData(["title-downloads", "8"], { items: [] });
    client.setQueryData(["title-history", "8"], { items: [] });

    await userEvent.click(await screen.findByRole("button", { name: /Delete file/ }));

    const dialog = await screen.findByRole("dialog", { name: "Delete file" });
    expect(within(dialog).getByText(file(1).path)).toBeTruthy();
    expect(within(dialog).getByText("8.0 GB will be removed from disk.")).toBeTruthy();

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    await vi.waitFor(() =>
      expect(
        calls.filter((c) => c.method === "DELETE" && c.path === "/api/v1/titles/8/files/1"),
      ).toHaveLength(1),
    );
    expect(screen.queryByRole("dialog", { name: "Delete file" })).toBeNull();

    try {
      for (const key of titleIdKeys) {
        await waitFor(() =>
          expect(invalidatedKeys).toContain(key.join("|")),
        );
      }
      // The unmounted caches stay invalidated once marked.
      for (const key of [["title", "8"], ["title-history", "8"]] as const) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(true);
      }
    } finally {
      unsubscribe();
    }
  });

  it("the files query refetches after a delete", async () => {
    const { calls } = makeApi(() => json({ items: [file(1)] }));

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    await userEvent.click(await screen.findByRole("button", { name: /Delete file/ }));
    const dialog = await screen.findByRole("dialog", { name: "Delete file" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    await vi.waitFor(() =>
      expect(
        calls.filter((c) => c.method === "GET" && c.path === "/api/v1/titles/8/files"),
      ).toHaveLength(2),
    );
  });

  it("a live download keeps Remove and both dialogs are distinguishable", async () => {
    makeApi(
      () => json({ items: [file(1, { download_id: 5 })] }),
      {
        "GET /api/v1/titles/8/downloads": () =>
          json({
            items: [
              {
                id: 5,
                release_name: "Arrival.2016",
                episode_label: null,
                state: "downloading",
                episode_ids: [],
              },
            ],
          }),
      },
    );

    renderPanel(<FilesPanel titleId="8" role="admin" />);

    await screen.findByRole("button", { name: /Remove file/ });
    expect(screen.getByRole("button", { name: /Delete file/ })).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: /Remove file/ }));
    const removeDialog = await screen.findByRole("dialog", { name: "Remove download" });
    await userEvent.click(within(removeDialog).getByRole("button", { name: "Cancel" }));

    await userEvent.click(screen.getByRole("button", { name: /Delete file/ }));
    const deleteDialog = await screen.findByRole("dialog", { name: "Delete file" });
    expect(within(deleteDialog).getByRole("button", { name: "Delete" })).toBeTruthy();
  });

  it("non-admins see no Delete", async () => {
    makeApi(() => json({ items: [file(1)] }));

    renderPanel(<FilesPanel titleId="8" role="viewer" />);

    await screen.findByText(file(1).path);
    expect(screen.queryByRole("button", { name: /Delete file/ })).toBeNull();
  });
});
