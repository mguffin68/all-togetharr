import { describe, expect, it } from "vitest";

import {
  actionWord,
  downloadingSummary,
  mergeQueueRows,
  seedingSummary,
  statusWordForRow,
  type QueueItem,
  type SeedingItem,
} from "./queue/useQueue";

const GRABBED_AT = "2026-11-20T12:30:00Z";

function activeItem(id: number, extra: Partial<QueueItem> = {}): QueueItem {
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
    ...extra,
  };
}

function seedingItem(id: number, extra: Partial<SeedingItem> = {}): SeedingItem {
  return {
    id,
    title_id: 8,
    title_name: "Dune",
    title_year: 2021,
    episode_label: null,
    release_name: `Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.${id}`,
    indexer_name: "NZBs",
    quality: "Remux-2160p",
    size_bytes: 1.5 * 1024 ** 3,
    state: "completed",
    progress: 1,
    error_kind: null,
    grabbed_at: GRABBED_AT,
    speed_bps: null,
    eta_seconds: null,
    ratio: null,
    seeding_seconds: null,
    inactive_seconds: null,
    uploaded_bytes: null,
    upload_bps: null,
    num_peers: null,
    paused: false,
    client_kind: "embedded",
    rule: null,
    ...extra,
  };
}

describe("mergeQueueRows", () => {
  it("puts the downloading group first, then the seeding group, in input order", () => {
    const rows = mergeQueueRows(
      [activeItem(5), activeItem(2)],
      [seedingItem(9), seedingItem(1)],
    );
    expect(rows.map((row) => row.kind)).toEqual([
      "downloading",
      "downloading",
      "seeding",
      "seeding",
    ]);
    expect(rows.map((row) => row.item.id)).toEqual([5, 2, 9, 1]);
  });

  it("preserves within-group order instead of sorting by id", () => {
    const rows = mergeQueueRows([activeItem(7), activeItem(3), activeItem(11)], [
      seedingItem(4),
      seedingItem(6),
    ]);
    expect(rows.map((row) => row.item.id)).toEqual([7, 3, 11, 4, 6]);
  });

  it("renders an id present in both lists once, as the seeding copy", () => {
    const rows = mergeQueueRows([activeItem(1), activeItem(2)], [seedingItem(1)]);
    expect(rows.map((row) => row.kind)).toEqual(["downloading", "seeding"]);
    expect(rows.map((row) => row.item.id)).toEqual([2, 1]);
    expect(rows[1]).toEqual({ kind: "seeding", item: seedingItem(1) });
  });

  it("returns an empty list when both inputs are empty", () => {
    expect(mergeQueueRows([], [])).toEqual([]);
  });

  it("does not mutate the input arrays", () => {
    const active = [activeItem(5), activeItem(2)];
    const seeding = [seedingItem(9), seedingItem(1)];
    mergeQueueRows(active, seeding);
    expect(active.map((row) => row.id)).toEqual([5, 2]);
    expect(seeding.map((row) => row.id)).toEqual([9, 1]);
  });
});

describe("statusWordForRow", () => {
  it("uses STATE_WORDS for downloading rows", () => {
    const words: [string, string][] = [
      ["queued", "Queued"],
      ["downloading", "Downloading"],
      ["paused", "Paused"],
      ["stalled", "Stalled"],
      ["error", "Error"],
    ];
    for (const [state, word] of words) {
      expect(
        statusWordForRow({ kind: "downloading", item: activeItem(1, { state }) }),
      ).toBe(word);
    }
  });

  it("falls back to the raw state string for an unknown downloading state", () => {
    expect(
      statusWordForRow({
        kind: "downloading",
        item: activeItem(1, { state: "uploading" }),
      }),
    ).toBe("uploading");
  });

  it("shows Error on a seeding row when error_kind is set, even while paused", () => {
    expect(
      statusWordForRow({
        kind: "seeding",
        item: seedingItem(1, { error_kind: "missing_files", paused: true }),
      }),
    ).toBe("Error");
  });

  it("shows Paused on a seeding row that is paused without an error", () => {
    expect(
      statusWordForRow({ kind: "seeding", item: seedingItem(1, { paused: true }) }),
    ).toBe("Paused");
  });

  it("shows Seeding on an unpaused seeding row, never its state", () => {
    expect(statusWordForRow({ kind: "seeding", item: seedingItem(1) })).toBe("Seeding");
    expect(
      statusWordForRow({
        kind: "seeding",
        item: seedingItem(1, { state: "completed", paused: false }),
      }),
    ).toBe("Seeding");
  });
});

describe("actionWord", () => {
  it("maps the three known rule actions", () => {
    expect(actionWord("pause")).toBe("Stop torrent");
    expect(actionWord("remove")).toBe("Remove torrent");
    expect(actionWord("remove_with_files")).toBe("Remove torrent and its files");
  });

  it("falls back to the raw action word", () => {
    expect(actionWord("quarantine")).toBe("quarantine");
  });
});

describe("downloadingSummary", () => {
  it("lists exactly Release and Quality, in order, with the input values", () => {
    const summary = downloadingSummary(activeItem(1, { quality: "1080p" }));
    expect(summary).toEqual([
      { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1" },
      { label: "Quality", value: "1080p" },
    ]);
  });

  it("shows a dash for a null quality", () => {
    const summary = downloadingSummary(activeItem(1, { quality: null }));
    expect(summary).toHaveLength(2);
    expect(summary[1]).toEqual({ label: "Quality", value: "—" });
  });
});

describe("seedingSummary", () => {
  it("lists the seven entries in order with the formatted values", () => {
    const summary = seedingSummary(
      seedingItem(1, {
        ratio: 1.25,
        seeding_seconds: 3725,
        inactive_seconds: 3661,
        uploaded_bytes: 5 * 1024 ** 3,
        upload_bps: 2048,
        num_peers: 5,
        rule: {
          ratio: { reached: false, remaining: null },
          seeding_time: { reached: false, remaining: null },
          inactive_time: { reached: false, remaining: null },
          reached: false,
          action: "remove",
          ratio_limit: 2.0,
          time_limit_minutes: 90,
          inactive_time_limit_minutes: 120,
        },
      }),
    );
    expect(summary.map((entry) => entry.label)).toEqual([
      "Release",
      "Quality",
      "Inactive time",
      "Upload speed",
      "Uploaded",
      "Peers",
      "Rule",
    ]);
    expect(summary.map((entry) => entry.value)).toEqual([
      "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1",
      "Remux-2160p",
      "1h 01m",
      "2.0 KiB/s",
      "5.0 GB",
      "5",
      [
        "Ratio: 1.25 / 2.00",
        "Seeding time: 1h 02m / 1h 30m",
        "Inactive time: 1h 01m / 2h 00m",
        "Then: Remove torrent",
      ].join("\n"),
    ]);
  });

  it("shows dashes for every null value", () => {
    const summary = seedingSummary(
      seedingItem(1, {
        quality: null,
        ratio: null,
        seeding_seconds: null,
        inactive_seconds: null,
        uploaded_bytes: null,
        upload_bps: null,
        num_peers: null,
      }),
    );
    expect(summary.map((entry) => entry.value)).toEqual([
      "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.1",
      "—",
      "—",
      "—",
      "—",
      "—",
      "—",
    ]);
  });
});

describe("seedingSummary rule lines", () => {
  const ruleValue = (item: SeedingItem) =>
    seedingSummary(item).find((entry) => entry.label === "Rule")?.value;

  it("renders all three limits with the Then line and no Rule reached", () => {
    const value = ruleValue(
      seedingItem(1, {
        ratio: 1.25,
        seeding_seconds: 3725,
        inactive_seconds: 3661,
        rule: {
          ratio: { reached: false, remaining: null },
          seeding_time: { reached: false, remaining: null },
          inactive_time: { reached: false, remaining: null },
          reached: false,
          action: "remove",
          ratio_limit: 2.0,
          time_limit_minutes: 90,
          inactive_time_limit_minutes: 120,
        },
      }),
    );
    expect(value).toBe(
      [
        "Ratio: 1.25 / 2.00",
        "Seeding time: 1h 02m / 1h 30m",
        "Inactive time: 1h 01m / 2h 00m",
        "Then: Remove torrent",
      ].join("\n"),
    );
    expect(value).not.toContain("Rule reached");
  });

  it("includes Rule reached and the pause wording when the rule is reached", () => {
    const value = ruleValue(
      seedingItem(1, {
        ratio: 3,
        rule: {
          ratio: { reached: true, remaining: null },
          seeding_time: null,
          inactive_time: null,
          reached: true,
          action: "pause",
          ratio_limit: 2.0,
          time_limit_minutes: null,
          inactive_time_limit_minutes: null,
        },
      }),
    );
    expect(value).toContain("Rule reached");
    expect(value).toContain("Then: Stop torrent");
    expect(value).toContain("Ratio: 3.00 / 2.00");
  });

  it("renders the remove_with_files wording", () => {
    const value = ruleValue(
      seedingItem(1, {
        inactive_seconds: 3661,
        rule: {
          ratio: null,
          seeding_time: null,
          inactive_time: { reached: false, remaining: null },
          reached: false,
          action: "remove_with_files",
          ratio_limit: null,
          time_limit_minutes: null,
          inactive_time_limit_minutes: 30,
        },
      }),
    );
    expect(value).toContain("Then: Remove torrent and its files");
  });

  it("falls back to the raw action word for an unknown action", () => {
    const value = ruleValue(
      seedingItem(1, {
        inactive_seconds: 3661,
        rule: {
          ratio: null,
          seeding_time: null,
          inactive_time: { reached: false, remaining: null },
          reached: false,
          action: "quarantine",
          ratio_limit: null,
          time_limit_minutes: null,
          inactive_time_limit_minutes: 120,
        },
      }),
    );
    expect(value).toBe("Inactive time: 1h 01m / 2h 00m\nThen: quarantine");
  });

  it("shows a single dash when the rule has no limits, with no Then line", () => {
    const value = ruleValue(
      seedingItem(1, {
        rule: {
          ratio: null,
          seeding_time: null,
          inactive_time: null,
          reached: false,
          action: "remove",
          ratio_limit: null,
          time_limit_minutes: null,
          inactive_time_limit_minutes: null,
        },
      }),
    );
    expect(value).toBe("—");
  });

  it("shows a single dash when the rule is null", () => {
    expect(ruleValue(seedingItem(1, { rule: null }))).toBe("—");
  });

  it("shows a dash for each null half of a limit line", () => {
    const value = ruleValue(
      seedingItem(1, {
        ratio: 1.25,
        seeding_seconds: 3725,
        inactive_seconds: 3661,
        rule: {
          ratio: { reached: false, remaining: null },
          seeding_time: { reached: false, remaining: null },
          inactive_time: { reached: false, remaining: null },
          reached: false,
          action: "remove",
          ratio_limit: null,
          time_limit_minutes: null,
          inactive_time_limit_minutes: null,
        },
      }),
    );
    expect(value).toBe(
      [
        "Ratio: 1.25 / —",
        "Seeding time: 1h 02m / —",
        "Inactive time: 1h 01m / —",
        "Then: Remove torrent",
      ].join("\n"),
    );
  });
});