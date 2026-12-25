import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { fetchApi } from "../api";
import type { Stage } from "../home/stage";

export interface DiscoverItem {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year: number | null;
  overview: string;
  poster_path: string | null;
  in_library: { title_id: number; stage: Stage } | null;
  requested: boolean;
}

export interface DiscoverPage {
  items: DiscoverItem[];
  page: number;
  total_pages: number;
}

export type DiscoverRowId =
  | "trending"
  | "popular-movies"
  | "popular-series"
  | "upcoming-movies"
  | "on-the-air";

export const DISCOVER_ROWS: { id: DiscoverRowId; title: string }[] = [
  { id: "trending", title: "Trending this week" },
  { id: "popular-movies", title: "Popular movies" },
  { id: "popular-series", title: "Popular series" },
  { id: "upcoming-movies", title: "Coming to cinemas" },
  { id: "on-the-air", title: "On the air" },
];

export function useDiscoverRow(row: DiscoverRowId, options: { enabled?: boolean } = {}) {
  return useQuery<DiscoverPage>({
    queryKey: ["discover", row],
    queryFn: () =>
      fetchApi(`/api/v1/discover/${row}?page=1`) as Promise<DiscoverPage>,
    enabled: options.enabled ?? true,
  });
}

export function nextDiscoverPage(last: DiscoverPage): number | undefined {
  return last.page < last.total_pages ? last.page + 1 : undefined;
}

/** Every item of the loaded pages, in order, without repeats (same type + tmdb_id). */
export function mergeDiscoverPages(pages: DiscoverPage[] | undefined): DiscoverItem[] {
  const seen = new Set<string>();
  const out: DiscoverItem[] = [];
  for (const p of pages ?? []) {
    for (const item of p.items ?? []) {
      const key = `${item.type}-${item.tmdb_id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(item);
    }
  }
  return out;
}

export function useDiscoverRowPages(row: DiscoverRowId, options: { enabled?: boolean } = {}) {
  return useInfiniteQuery({
    queryKey: ["discover", row, "pages"],
    queryFn: ({ pageParam }) =>
      fetchApi(`/api/v1/discover/${row}?page=${pageParam}`) as Promise<DiscoverPage>,
    initialPageParam: 1,
    getNextPageParam: nextDiscoverPage,
    enabled: options.enabled ?? true,
  });
}

export interface TitleSeason {
  season_number: number;
  episode_count: number;
  name: string;
}

export interface TitlePreview {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year: number | null;
  overview: string;
  poster_path: string | null;
  seasons: TitleSeason[];
  in_library: { title_id: number; stage: Stage } | null;
  requested: boolean;
  origin_country: string | null;
  vote_average?: number | null;
}

export function useTitlePreview(type: string, tmdbId: number) {
  return useQuery<TitlePreview>({
    queryKey: ["discover-title", type, tmdbId],
    queryFn: () =>
      fetchApi(`/api/v1/discover/title/${type}/${tmdbId}`) as Promise<TitlePreview>,
    enabled: type === "movie" || type === "series",
  });
}
