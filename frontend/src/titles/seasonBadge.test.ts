import { describe, expect, it } from "vitest";

import { seasonBadge } from "./seasonBadge";

const TODAY = "2026-06-01";

function ep(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    monitored: true,
    air_date: "2022-02-18",
    file_id: null,
    ...extra,
  };
}

describe("seasonBadge", () => {
  it("complete: all counted aired episodes have a file", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [
        ep(1, { file_id: 10 }),
        ep(2, { file_id: 11 }),
        ep(3, { file_id: 12 }),
      ],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("complete");
    expect(badge.text).toBe("✓ 3 / 3");
    expect(badge.tooltip).toBe("3 of 3 episodes downloaded · 3 of 3 monitored");
    expect(badge.ariaLabel).toBe("3 of 3 episodes available");
  });

  it("missing: some counted aired episodes have no file", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [
        ep(1, { file_id: 10 }),
        ep(2, { file_id: 11 }),
        ep(3),
        ep(4),
      ],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("missing");
    expect(badge.text).toBe("⚠ 2 / 4");
    expect(badge.tooltip).toBe("2 of 4 episodes downloaded · 2 aired episodes missing · 4 of 4 monitored");
  });

  it("downloading: an episode in the season is in activeEpisodeIds", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { file_id: 10 }), ep(2)],
      activeEpisodeIds: new Set([2]),
      today: TODAY,
    });
    expect(badge.state).toBe("downloading");
    expect(badge.text).toBe("↓ 1 / 2");
    expect(badge.tooltip).toBe("1 of 2 episodes downloaded · 1 aired episode missing · 2 of 2 monitored");
  });

  it("not aired yet: no counted aired episodes", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [
        ep(1, { air_date: null }),
        ep(2, { air_date: "2027-01-01" }),
        ep(3, { monitored: false }),
      ],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("neutral");
    expect(badge.text).toBe("0 / 3");
    expect(badge.tooltip).toBe("Not aired yet · 2 of 3 monitored");
  });

  it("unmonitored season: neutral grey even with counted episodes", () => {
    const badge = seasonBadge({
      seasonMonitored: false,
      episodes: [ep(1, { monitored: true, file_id: 10 }), ep(2, { monitored: true })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("neutral");
    expect(badge.tooltip).toBe("Season unmonitored · 2 of 2 monitored");
  });

  it("unmonitored season with nothing monitored: neutral", () => {
    const badge = seasonBadge({
      seasonMonitored: false,
      episodes: [ep(1, { monitored: false })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("neutral");
    expect(badge.text).toBe("0 / 1");
    expect(badge.tooltip).toBe("Season unmonitored · 0 of 1 monitored");
  });

  it("downloading wins over missing", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { file_id: 10 }), ep(2)],
      activeEpisodeIds: new Set([2]),
      today: TODAY,
    });
    expect(badge.state).toBe("downloading");
  });

  it("downloading wins over complete", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { file_id: 10 })],
      activeEpisodeIds: new Set([1]),
      today: TODAY,
    });
    expect(badge.state).toBe("downloading");
  });

  it("missing wins over complete", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { file_id: 10 }), ep(2)],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("missing");
  });

  it("unmonitored wins over missing", () => {
    const badge = seasonBadge({
      seasonMonitored: false,
      episodes: [ep(1, { monitored: true })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("neutral");
  });

  it("null air_date episode still counts toward have", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { air_date: null, file_id: 10 })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.downloaded).toBe(1);
    expect(badge.total).toBe(1);
    expect(badge.state).toBe("complete");
  });

  it("monitored episode with null air_date is not missing", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { air_date: null })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.missing).toBe(0);
    expect(badge.state).toBe("neutral");
  });

  it("air_date equal to today counts as aired", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { air_date: TODAY, file_id: 10 })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.downloaded).toBe(1);
    expect(badge.state).toBe("complete");
  });

  it("unmonitored episodes still count toward have", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { monitored: false, file_id: 10 }), ep(2, { file_id: 11 })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.downloaded).toBe(2);
    expect(badge.total).toBe(2);
    expect(badge.monitoredCount).toBe(1);
    expect(badge.state).toBe("complete");
  });

  it("tooltip includes the N of M monitored part", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { file_id: 10 }), ep(2, { monitored: false })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.tooltip).toContain("1 of 2 monitored");
  });

  it("text has no icon for neutral", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [ep(1, { air_date: null })],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.text).toBe("0 / 1");
  });

  it("3/10: three episodes with a file out of ten", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: Array.from({ length: 10 }, (_, i) =>
        ep(i + 1, { file_id: i < 3 ? 100 + i : null }),
      ),
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("missing");
    expect(badge.text).toBe("⚠ 3 / 10");
    expect(badge.ariaLabel).toBe("3 of 10 episodes available");
    expect(badge.tooltip).toBe("3 of 10 episodes downloaded · 7 aired episodes missing · 10 of 10 monitored");
  });

  it("0/10: no episodes with a file out of ten", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: Array.from({ length: 10 }, (_, i) => ep(i + 1)),
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("missing");
    expect(badge.text).toBe("⚠ 0 / 10");
    expect(badge.ariaLabel).toBe("0 of 10 episodes available");
  });

  it("10/10: every episode has a file", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: Array.from({ length: 10 }, (_, i) => ep(i + 1, { file_id: 100 + i })),
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("complete");
    expect(badge.text).toBe("✓ 10 / 10");
    expect(badge.ariaLabel).toBe("10 of 10 episodes available");
  });

  it("complete also holds when every episode has a file, even if not aired", () => {
    const badge = seasonBadge({
      seasonMonitored: true,
      episodes: [
        ep(1, { air_date: null, file_id: 10 }),
        ep(2, { air_date: "2027-01-01", file_id: 11 }),
      ],
      activeEpisodeIds: new Set(),
      today: TODAY,
    });
    expect(badge.state).toBe("complete");
    expect(badge.text).toBe("✓ 2 / 2");
  });
});
