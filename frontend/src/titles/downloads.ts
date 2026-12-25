import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "../api";

export interface Download {
  id: number;
  release_name: string;
  indexer_name: string;
  quality: string | null;
  size_bytes: number;
  state: string;
  progress: number;
  error_kind: string | null;
  manual_override: boolean;
  grabbed_at: string;
  imported_at: string | null;
  episode_label?: string | null;
  episode_ids?: number[];
}

export interface DownloadsResponse {
  items: Download[];
}

export const ACTIVE_DOWNLOAD_STATES: string[] = ["queued", "downloading", "stalled"];

export function isActiveDownload(download: Download): boolean {
  return ACTIVE_DOWNLOAD_STATES.includes(download.state);
}

/** The newest downloads of a title, shared by the panels. */
export function useTitleDownloads(titleId: string, enabled = true) {
  return useQuery<DownloadsResponse>({
    queryKey: ["title-downloads", titleId],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${titleId}/downloads`) as Promise<DownloadsResponse>,
    enabled,
    refetchInterval: (q) =>
      (q.state.data?.items ?? []).some(isActiveDownload) ? 5000 : false,
  });
}
