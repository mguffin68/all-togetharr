import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "./api";

export interface SignInServer {
  kind: "jellyfin" | "silo";
  name: string;
}

/**
 * The server a user can sign in with, from the setup payload.
 * Returns `media_server` when its `kind` is "jellyfin" or "silo".
 * When `media_server` is missing altogether and `jellyfin_enabled`
 * is true, falls back to Jellyfin. Otherwise returns null.
 */
export function signInServer(setup: unknown): SignInServer | null {
  if (!setup || typeof setup !== "object") return null;
  const mediaServer = (setup as { media_server?: unknown }).media_server;
  if (mediaServer && typeof mediaServer === "object") {
    const kind = (mediaServer as { kind?: unknown }).kind;
    if (kind === "jellyfin" || kind === "silo") {
      const name = (mediaServer as { name?: unknown }).name;
      return {
        kind,
        name: typeof name === "string" && name ? name : kind === "silo" ? "Silo" : "Jellyfin",
      };
    }
    return null;
  }
  if (
    mediaServer === undefined &&
    (setup as { jellyfin_enabled?: unknown }).jellyfin_enabled === true
  ) {
    return { kind: "jellyfin", name: "Jellyfin" };
  }
  return null;
}

/**
 * Name of the active media server from the setup payload.
 * Returns null when the payload explicitly says media_server is null
 * (no media server is in use). When the field is missing or the setup
 * has not loaded yet, keeps the "Jellyfin" fallback.
 */
export function mediaServerName(setup: unknown): string | null {
  if (!setup || typeof setup !== "object") return "Jellyfin";
  const hasMediaServer = "media_server" in setup;
  const mediaServer = (setup as { media_server?: unknown }).media_server;
  if (!hasMediaServer || mediaServer === undefined) return "Jellyfin";
  if (mediaServer === null) return null;
  if (typeof mediaServer === "object") {
    const kind = (mediaServer as { kind?: unknown }).kind;
    const name = (mediaServer as { name?: unknown }).name;
    if (typeof name === "string" && name) return name;
    return kind === "silo" ? "Silo" : "Jellyfin";
  }
  return "Jellyfin";
}

export interface SavedMediaServer {
  kind: string;
  is_active: boolean;
  enabled: boolean;
}

/** Saved media servers for admin-only pages, sharing the settings query. */
export function useSavedMediaServers() {
  return useQuery({
    queryKey: ["media-server", "servers"],
    queryFn: () => fetchApi("/api/v1/media-server/servers") as Promise<SavedMediaServer[]>,
  });
}

/**
 * The saved active media server, even when it is switched off. Falls back
 * to the setup payload while the saved-servers query is loading or failed.
 */
export function resolveActiveServer(
  setup: unknown,
  servers: SavedMediaServer[] | undefined,
): SignInServer | null {
  const savedActive = Array.isArray(servers)
    ? servers.find((server) => server.is_active)
    : undefined;
  if (savedActive) {
    const fromSetup = signInServer(setup);
    if (savedActive.kind === "jellyfin" || savedActive.kind === "silo") {
      return {
        kind: savedActive.kind,
        name:
          fromSetup?.kind === savedActive.kind
            ? fromSetup.name
            : savedActive.kind === "silo"
              ? "Silo"
              : "Jellyfin",
      };
    }
  }
  return signInServer(setup);
}

/** Name of the active media server, or null when none is in use. */
export function useMediaServerName(): string | null {
  const { data } = useQuery({
    queryKey: ["auth-setup"],
    queryFn: async () => fetchApi("/api/v1/auth/setup"),
    staleTime: Infinity,
  });
  return mediaServerName(data);
}
