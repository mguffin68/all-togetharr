import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "../api";

export interface ExtrasPerson {
  id: number;
  name: string;
  roles: string[];
  photo_path: string | null;
}

export interface ExtrasTrailer {
  youtube_id: string;
  name: string;
  kind: "trailer" | "teaser";
  language: string | null;
  thumbnail_url: string;
}

export interface TitleExtrasData {
  tagline: string | null;
  certification: { rating: string; country: string } | null;
  runtime_minutes: number | null;
  genres: string[];
  score: number | null;
  people: ExtrasPerson[];
  trailers: ExtrasTrailer[];
}

export function useTitleExtras(type: "movie" | "series", tmdbId: number) {
  return useQuery<TitleExtrasData>({
    queryKey: ["title-extras", type, tmdbId],
    queryFn: () =>
      fetchApi(`/api/v1/discover/title/${type}/${tmdbId}/extras`) as Promise<TitleExtrasData>,
    staleTime: 3_600_000,
    refetchOnWindowFocus: false,
  });
}
