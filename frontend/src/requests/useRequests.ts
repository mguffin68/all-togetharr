import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "../api";
import type { Stage } from "../home/stage";

export interface RequestUser {
  id: number;
  name: string;
}

export interface RequestItem {
  id: number;
  title_id: number;
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year: number | null;
  poster_path: string | null;
  poster_url: string | null;
  seasons: number[] | null;
  status: "requested" | "available" | "failed";
  stage: Stage;
  user: RequestUser;
  created_at: string;
  available_at: string | null;
}

export interface RequestsResponse {
  items: RequestItem[];
  total: number;
  page: number;
}

export function useRequests() {
  return useQuery<RequestsResponse>({
    queryKey: ["requests"],
    queryFn: () => fetchApi("/api/v1/requests?page=1&page_size=50") as Promise<RequestsResponse>,
  });
}
