import type { DiscoverItem } from "../discover/useDiscover";
import type { Stage } from "../home/stage";

export interface SearchMetadataItem {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year: number | null;
  overview: string;
  poster_path: string | null;
  in_library: boolean;
  title_id: number | null;
}

export interface PhoneSheetSeed {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year: number | null;
  overview: string;
  poster_path: string | null;
  in_library: { title_id: number; stage: Stage } | null;
  requested: boolean;
  inLibraryFlag?: boolean;
}

export function discoverItemToSeed(item: DiscoverItem): PhoneSheetSeed {
  return {
    tmdb_id: item.tmdb_id,
    type: item.type,
    name: item.name,
    year: item.year,
    overview: item.overview,
    poster_path: item.poster_path,
    in_library: item.in_library,
    requested: item.requested,
  };
}

export function searchItemToSeed(item: SearchMetadataItem): PhoneSheetSeed {
  return {
    tmdb_id: item.tmdb_id,
    type: item.type,
    name: item.name,
    year: item.year,
    overview: item.overview,
    poster_path: item.poster_path,
    in_library: null,
    requested: false,
    inLibraryFlag: item.in_library,
  };
}

export function phonePosterProxyUrl(posterPath: string | null | undefined): string | null {
  if (!posterPath || !posterPath.startsWith("/")) {
    return null;
  }
  const tmdbSrc = `https://image.tmdb.org/t/p/w342${posterPath}`;
  return `/api/v1/images?src=${encodeURIComponent(tmdbSrc)}&size=preview`;
}

export function resolveDiscoverStatus(
  inLibrary: { stage: Stage } | null | undefined,
  requested: boolean | undefined,
): Stage | null {
  if (inLibrary) return inLibrary.stage;
  if (requested) return "requested";
  return null;
}

export function formatVoteAverage(voteAverage: number | null | undefined): string | null {
  if (typeof voteAverage !== "number" || !Number.isFinite(voteAverage) || voteAverage <= 0) {
    return null;
  }
  return `${voteAverage.toFixed(1)} / 10`;
}
