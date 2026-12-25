/**
 * Pure at-a-glance badge state for a season header (Task 97b).
 *
 * The badge shows "have / total" over every episode in the season (Specials
 * included): the number of episodes with a file, over the number of episodes
 * in the season, e.g. "3 / 10". State and colour:
 *   - complete   (every episode has a file, or every counted aired episode has a file): green, "✓ 10 / 10"
 *   - missing    (a monitored, aired episode has no file): red, "⚠ 0 / 10"
 *   - downloading (at least one episode in the season is in activeEpisodeIds):
 *     yellow with "↓", Station Blue text on yellow
 *   - neutral (no counted aired episodes, or season unmonitored): grey
 * Precedence: downloading > missing > complete > neutral.
 */

export type SeasonBadgeState = "complete" | "missing" | "downloading" | "neutral";

export interface BadgeEpisode {
  id: number;
  monitored: boolean;
  air_date: string | null;
  file_id: number | null;
}

export interface SeasonBadgeInput {
  seasonMonitored: boolean;
  episodes: BadgeEpisode[];
  activeEpisodeIds: Set<number>;
  /** YYYY-MM-DD; defaults to today (local date). */
  today?: string;
}

export interface SeasonBadge {
  state: SeasonBadgeState;
  /** e.g. "✓ 10 / 10", "⚠ 0 / 10", "↓ 3 / 10", "0 / 10" */
  text: string;
  /** title attr — e.g. "8 of 10 episodes downloaded · 2 aired episodes missing · 8 of 10 monitored" */
  tooltip: string;
  /** aria-label — e.g. "8 of 10 episodes available" */
  ariaLabel: string;
  /** Episodes with a file (any season, Specials included). */
  downloaded: number;
  /** Monitored, aired episodes without a file. */
  missing: number;
  monitoredCount: number;
  total: number;
}

function todayLocal(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function seasonBadge(input: SeasonBadgeInput): SeasonBadge {
  const today = input.today ?? todayLocal();
  const total = input.episodes.length;
  const monitoredCount = input.episodes.filter((ep) => ep.monitored).length;
  const downloaded = input.episodes.filter((ep) => ep.file_id != null);
  const counted = input.episodes.filter(
    (ep) => ep.monitored && ep.air_date != null && ep.air_date <= today,
  );
  const missing = counted.filter((ep) => ep.file_id == null);
  const downloading = input.episodes.some((ep) => input.activeEpisodeIds.has(ep.id));

  let state: SeasonBadgeState;
  if (downloading) {
    state = "downloading";
  } else if (!input.seasonMonitored) {
    state = "neutral";
  } else if (missing.length > 0) {
    state = "missing";
  } else if (
    (counted.length > 0 && missing.length === 0) ||
    (downloaded.length === total && total > 0)
  ) {
    state = "complete";
  } else {
    state = "neutral";
  }

  const icon = state === "complete" ? "✓" : state === "missing" ? "⚠" : state === "downloading" ? "↓" : "";
  const text = `${icon ? `${icon} ` : ""}${downloaded.length} / ${total}`;

  const parts: string[] = [];
  if (!input.seasonMonitored) {
    parts.push("Season unmonitored");
  } else if (downloaded.length > 0 || missing.length > 0) {
    parts.push(`${downloaded.length} of ${total} episodes downloaded`);
    if (missing.length > 0) {
      parts.push(
        `${missing.length} aired episode${missing.length === 1 ? "" : "s"} missing`,
      );
    }
  } else {
    parts.push("Not aired yet");
  }
  parts.push(`${monitoredCount} of ${total} monitored`);

  return {
    state,
    text,
    tooltip: parts.join(" · "),
    ariaLabel: `${downloaded.length} of ${total} episodes available`,
    downloaded: downloaded.length,
    missing: missing.length,
    monitoredCount,
    total,
  };
}
