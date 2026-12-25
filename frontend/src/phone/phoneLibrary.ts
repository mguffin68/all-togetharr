import type { Stage } from "../home/stage";
import { historyTypeLabel } from "../titles/historyEvent";
import { phonePosterProxyUrl } from "./phonePoster";

export const PAGE_SIZE = 48;

export type LibraryTypeFilter = "" | "movie" | "series";
export type LibraryStatusFilter =
  | ""
  | "available"
  | "downloading"
  | "missing"
  | "requested";

export interface PhoneLibraryLatestActivity {
  kind: string;
  at: string;
  progress: number | null;
  state: string | null;
  episode_label: string | null;
}

export interface PhoneLibraryTitle {
  id: number;
  type: "movie" | "series";
  tmdb_id: number;
  name: string;
  year: number | null;
  overview: string | null;
  poster_path: string | null;
  poster_url: string | null;
  status: Stage;
  added_at: string;
  origin_country: string | null;
  jellyfin_url: string | null;
  watched_by?: string[];
  series_status: string | null;
  episode_count: number | null;
  episode_file_count: number | null;
}

export interface PhoneLibraryListResponse {
  items: PhoneLibraryTitle[];
  total: number;
  page: number;
  page_size: number;
}

export interface PhoneLibraryEpisode {
  id: number;
  season_number: number;
  episode_number: number;
  name: string | null;
  air_date: string | null;
  monitored: boolean;
  file_id: number | null;
  jellyfin_url?: string | null;
}

export interface PhoneLibrarySeason {
  id: number;
  season_number: number;
  monitored: boolean;
  episodes: PhoneLibraryEpisode[];
}

export interface PhoneLibraryTitleDetail extends PhoneLibraryTitle {
  jellyfin_item_id: string | null;
  seasons: PhoneLibrarySeason[];
  latest_activity: PhoneLibraryLatestActivity | null;
}

export interface PlayInJellyfinLink {
  url: string;
  label: string;
}

const VALID_TYPES = new Set<LibraryTypeFilter>(["", "movie", "series"]);
const VALID_STATUSES = new Set<LibraryStatusFilter>([
  "",
  "available",
  "downloading",
  "missing",
  "requested",
]);

const MAX_LIBRARY_PAGE = 1_000_000;

export function parseLibraryPage(raw: string | null | undefined): number {
  if (!raw) return 1;
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return 1;
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(parsed) || parsed < 1) return 1;
  return Math.min(parsed, MAX_LIBRARY_PAGE);
}

export function parseLibraryType(raw: string | null | undefined): LibraryTypeFilter {
  const value = (raw ?? "") as LibraryTypeFilter;
  return VALID_TYPES.has(value) ? value : "";
}

export function parseLibraryStatus(raw: string | null | undefined): LibraryStatusFilter {
  const value = (raw ?? "") as LibraryStatusFilter;
  return VALID_STATUSES.has(value) ? value : "";
}

export function libraryPosterUrl(
  posterUrl: string | null | undefined,
  posterPath: string | null | undefined,
): string | null {
  if (typeof posterUrl === "string" && posterUrl.startsWith("/api/v1/images?")) {
    return posterUrl;
  }
  return phonePosterProxyUrl(posterPath);
}

export function formatActivityLabel(
  kind: string,
  state: string | null | undefined,
): string {
  if (kind === "downloading") {
    switch (state) {
      case "queued":
        return "Queued";
      case "stalled":
        return "Stalled";
      case "paused":
        return "Paused";
      default:
        return "Downloading";
    }
  }
  if (kind === "download_removed") {
    return "Download removed";
  }
  return historyTypeLabel(kind);
}

export function clampDownloadProgress(progress: number | null | undefined): number | null {
  if (typeof progress !== "number" || !Number.isFinite(progress)) {
    return null;
  }
  return Math.max(0, Math.min(1, progress));
}

export function formatDownloadPercent(progress: number | null | undefined): string | null {
  const clamped = clampDownloadProgress(progress);
  if (clamped === null) return null;
  return `${Math.round(clamped * 100)}%`;
}

function isSafeHttpUrl(raw: string | null | undefined): raw is string {
  if (typeof raw !== "string") return false;
  const trimmed = raw.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function formatEpisodeCode(seasonNumber: number, episodeNumber: number): string {
  const s = String(Math.max(0, seasonNumber)).padStart(2, "0");
  const e = String(Math.max(0, episodeNumber)).padStart(2, "0");
  return `S${s}E${e}`;
}

export function resolvePlayInJellyfin(
  seed: Pick<PhoneLibraryTitle, "type" | "jellyfin_url">,
  detail?: Pick<PhoneLibraryTitleDetail, "type" | "jellyfin_url" | "seasons"> | null,
  serverName = "Jellyfin",
): PlayInJellyfinLink | null {
  const topCandidate = detail ? detail.jellyfin_url : seed.jellyfin_url;
  if (isSafeHttpUrl(topCandidate)) {
    return { url: topCandidate.trim(), label: `Play in ${serverName}` };
  }

  const titleType = detail?.type ?? seed.type;
  if (titleType === "series" && detail?.seasons?.length) {
    // Prefer regular seasons (season_number > 0) ascending before Specials (season_number === 0).
    const sortedSeasons = [...detail.seasons].sort((a, b) => {
      const aSpecial = a.season_number === 0 ? 1 : 0;
      const bSpecial = b.season_number === 0 ? 1 : 0;
      if (aSpecial !== bSpecial) return aSpecial - bSpecial;
      return a.season_number - b.season_number;
    });

    for (const season of sortedSeasons) {
      const sortedEpisodes = [...season.episodes].sort(
        (a, b) => a.episode_number - b.episode_number,
      );
      for (const ep of sortedEpisodes) {
        if (isSafeHttpUrl(ep.jellyfin_url)) {
          const code = formatEpisodeCode(season.season_number, ep.episode_number);
          return {
            url: ep.jellyfin_url.trim(),
            label: `Play ${code} in ${serverName}`,
          };
        }
      }
    }
  }

  return null;
}
