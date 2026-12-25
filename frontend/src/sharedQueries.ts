import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "./api";

// ── Types ──────────────────────────────────────────────────

export interface RootFolder {
  id: number;
  path: string;
  accessible: boolean;
  free_space: number | null;
  total_space: number | null;
}

interface RootFoldersResponse {
  items: RootFolder[];
}

export interface QualityProfile {
  id: number;
  name: string;
  qualities: string[];
  cutoff: string;
  is_default: boolean;
  format_scores: Record<string, number>;
  min_format_score: number;
  cutoff_format_score: number;
}

interface QualityProfilesResponse {
  items: QualityProfile[];
}

// ── Hooks ──────────────────────────────────────────────────

export function useRootFolders(options?: { enabled?: boolean }) {
  return useQuery<RootFolder[]>({
    queryKey: ["root-folders"],
    queryFn: () =>
      (fetchApi("/api/v1/root-folders") as Promise<RootFoldersResponse>).then(
        (res) => res.items,
      ),
    ...options,
  });
}

export function useQualityProfiles(options?: { enabled?: boolean }) {
  return useQuery<QualityProfile[]>({
    queryKey: ["quality-profiles"],
    queryFn: () =>
      (fetchApi("/api/v1/quality-profiles") as Promise<QualityProfilesResponse>).then(
        (res) => res.items,
      ),
    ...options,
  });
}
