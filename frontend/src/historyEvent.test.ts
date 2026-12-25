import { describe, expect, it } from "vitest";

import { historyEventDetails, historyTypeLabel } from "./titles/historyEvent";

describe("historyTypeLabel", () => {
  it("maps the requested type to Requested", () => {
    expect(historyTypeLabel("requested")).toBe("Requested");
  });

  it("maps seeding_done to Seeding stopped", () => {
    expect(historyTypeLabel("seeding_done")).toBe("Seeding stopped");
  });

  it("falls back to the raw key for an unknown type", () => {
    expect(historyTypeLabel("something_new")).toBe("something_new");
  });
});

describe("historyEventDetails", () => {
  it("prepends episode_label for grabbed with a label", () => {
    const result = historyEventDetails("grabbed", {
      episode_label: "S01E02",
      release_name: "Breaking.Bad.S01E02.1080p",
    });
    expect(result).toBe("S01E02 · Breaking.Bad.S01E02.1080p");
  });

  it("prepends episode_label for download_failed with a label", () => {
    const result = historyEventDetails("download_failed", {
      episode_label: "Season 1",
      reason: "stalled",
    });
    expect(result).toBe("Season 1 · stalled");
  });

  it("does not prepend when episode_label is empty", () => {
    const result = historyEventDetails("grabbed", {
      episode_label: "",
      release_name: "Some.Release.1080p",
    });
    expect(result).toBe("Some.Release.1080p");
  });

  it("does not prepend when episode_label is null", () => {
    const result = historyEventDetails("grabbed", {
      episode_label: null,
      release_name: "Some.Release.1080p",
    });
    expect(result).toBe("Some.Release.1080p");
  });

  it("does not prepend for non-series event types", () => {
    const result = historyEventDetails("added", {
      name: "Dune",
      episode_label: "S01E01",
    });
    expect(result).toBe("Dune");
  });

  it("omits episode_ids and episode_label from fallback text", () => {
    const result = historyEventDetails("grabbed", {
      episode_ids: [101, 102],
      episode_label: "S01E01",
      ignored_field: "value",
    });
    expect(result).toBe("S01E01 · ignored_field: value");
    expect(result).not.toContain("episode_ids");
    expect(result).not.toContain("episode_label:");
  });

  it("omits episode_ids from fallback for download_failed", () => {
    const result = historyEventDetails("download_failed", {
      episode_ids: [101],
      episode_label: "Season 1",
      reason: "client error",
    });
    expect(result).toBe(
      "Season 1 · client error",
    );
  });

  it("returns release_name for grabbed without episode_label", () => {
    const result = historyEventDetails("grabbed", {
      release_name: "Movie.2024.2160p",
    });
    expect(result).toBe("Movie.2024.2160p");
  });

  it("returns reason for download_failed without episode_label", () => {
    const result = historyEventDetails("download_failed", {
      reason: "disk full",
    });
    expect(result).toBe("disk full");
  });

  it("falls back to joining keys for grabbed when no preferred key exists", () => {
    const result = historyEventDetails("grabbed", {
      title_id: 42,
      indexer: "nzbs",
    });
    expect(result).toBe("title_id: 42, indexer: nzbs");
  });

  it("formats seeding_done with the pause action as Stop torrent", () => {
    const result = historyEventDetails("seeding_done", {
      download_id: 42,
      action: "pause",
      match: "any",
      ratio: 1.5,
      seeding_minutes: 120,
      inactive_minutes: 30,
    });
    expect(result).toBe("Seeding stopped · Stop torrent");
    expect(result).not.toContain("download_id");
    expect(result).not.toContain("seeding_minutes");
  });

  it("formats seeding_done with the remove action as Remove torrent", () => {
    const result = historyEventDetails("seeding_done", {
      download_id: 7,
      action: "remove",
    });
    expect(result).toBe("Seeding stopped · Remove torrent");
  });

  it("formats seeding_done with the remove_with_files action", () => {
    const result = historyEventDetails("seeding_done", {
      download_id: 7,
      action: "remove_with_files",
    });
    expect(result).toBe("Seeding stopped · Remove torrent and its files");
  });

  it("formats seeding_done without an action as the bare label", () => {
    const result = historyEventDetails("seeding_done", { download_id: 7 });
    expect(result).toBe("Seeding stopped");
  });
});
