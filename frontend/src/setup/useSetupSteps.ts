import { useQuery } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { useRootFolders } from "../sharedQueries";

export type SetupStepId =
  | "tmdb"
  | "download-client"
  | "indexers"
  | "root-folders"
  | "media-server";

export interface SetupStep {
  id: SetupStepId;
  title: string;
  required: boolean;
  done: boolean;
}

interface TmdbSettingResponse {
  is_set: boolean;
}

interface DownloadClientResponse {
  enabled: boolean;
}

interface IndexerResponse {
  enabled: boolean;
}

interface MediaServerResponse {
  enabled: boolean;
  is_active: boolean;
}

export function useSetupSteps({ enabled = true }: { enabled?: boolean } = {}) {
  const tmdb = useQuery<TmdbSettingResponse>({
    queryKey: ["settings", "tmdb.api_key"],
    queryFn: () =>
      fetchApi("/api/v1/settings/tmdb.api_key") as Promise<TmdbSettingResponse>,
    enabled,
  });

  const downloadClient = useQuery<DownloadClientResponse | null>({
    queryKey: ["download-client"],
    queryFn: async () => {
      try {
        return (await fetchApi(
          "/api/v1/download-client",
        )) as DownloadClientResponse;
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
    enabled,
  });

  const indexers = useQuery<IndexerResponse[]>({
    queryKey: ["indexers"],
    queryFn: () => fetchApi("/api/v1/indexers") as Promise<IndexerResponse[]>,
    enabled,
  });

  const rootFolders = useRootFolders({ enabled });

  const mediaServers = useQuery<MediaServerResponse[]>({
    queryKey: ["media-server", "servers"],
    queryFn: () =>
      fetchApi("/api/v1/media-server/servers") as Promise<MediaServerResponse[]>,
    enabled,
  });

  const steps: SetupStep[] = [
    {
      id: "tmdb",
      title: "TMDB key",
      required: true,
      done: tmdb.data?.is_set === true,
    },
    {
      id: "download-client",
      title: "Download client",
      required: true,
      done: downloadClient.data != null && downloadClient.data.enabled === true,
    },
    {
      id: "indexers",
      title: "Indexers",
      required: true,
      done:
        Array.isArray(indexers.data) &&
        indexers.data.some((indexer) => indexer.enabled === true),
    },
    {
      id: "root-folders",
      title: "Root folders",
      required: true,
      done: Array.isArray(rootFolders.data) && rootFolders.data.length > 0,
    },
    {
      id: "media-server",
      title: "Media server",
      required: false,
      done:
        Array.isArray(mediaServers.data) &&
        mediaServers.data.some(
          (server) => server.is_active === true && server.enabled === true,
        ),
    },
  ];

  const isPending =
    tmdb.isPending ||
    downloadClient.isPending ||
    indexers.isPending ||
    rootFolders.isPending ||
    mediaServers.isPending;

  const isError =
    tmdb.isError ||
    downloadClient.isError ||
    indexers.isError ||
    rootFolders.isError ||
    mediaServers.isError;

  const hasData =
    tmdb.data !== undefined &&
    downloadClient.data !== undefined &&
    indexers.data !== undefined &&
    rootFolders.data !== undefined &&
    mediaServers.data !== undefined;

  // The four required steps can be shown as soon as they have answered, even
  // if the optional media server list failed on its first load.
  const hasRequiredData =
    tmdb.data !== undefined &&
    downloadClient.data !== undefined &&
    indexers.data !== undefined &&
    rootFolders.data !== undefined;

  const requiredSteps = steps.filter((step) => step.required);
  const requiredDone = requiredSteps.filter((step) => step.done).length;
  const requiredTotal = requiredSteps.length;
  const allRequiredDone = requiredDone === requiredTotal;
  const firstUnfinished =
    requiredSteps.find((step) => !step.done)?.id ?? null;

  return {
    steps,
    isPending,
    isError,
    hasData,
    hasRequiredData,
    requiredDone,
    requiredTotal,
    allRequiredDone,
    firstUnfinished,
  };
}
