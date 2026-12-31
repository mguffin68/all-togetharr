import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

// ── Types (from the API contract) ─────────────────────────────────

export const EVENT_OPTIONS = [
  "requested",
  "grabbed",
  "imported",
  "upgrade",
  "available",
  "download_failed",
  "download_warning",
  "import_failed",
  "deleted",
  "health_issue",
] as const;

export type EventName = (typeof EVENT_OPTIONS)[number];

export const EVENT_LABELS: Record<EventName, string> = {
  requested: "Requested",
  grabbed: "Grabbed",
  imported: "Imported",
  upgrade: "Upgrade",
  available: "Available",
  download_failed: "Download failed",
  download_warning: "Download warning",
  import_failed: "Import failed",
  deleted: "Deleted",
  health_issue: "Health issue",
};

export type ChannelType = "discord" | "ntfy" | "pushover" | "webhook";

export interface Channel {
  id: number;
  type: ChannelType;
  name: string;
  enabled: boolean;
  events: EventName[];
  settings: Record<string, string>;
  secrets_set: string[];
  created_at: string;
}

export interface ChannelsResponse {
  items: Channel[];
}

export interface SettingsResponse {
  ntfy_base_url: string;
  app_url?: string;
}

export type SettingsForm = Required<SettingsResponse>;

// ── Query keys ─────────────────────────────────────────────────────

export const CHANNELS_KEY = ["notifications", "channels"] as const;
export const SETTINGS_KEY = ["notifications", "settings"] as const;

// ── Channels query ─────────────────────────────────────────────────

export function useChannels() {
  return useQuery<Channel[]>({
    queryKey: CHANNELS_KEY,
    queryFn: () =>
      (fetchApi("/api/v1/notifications/channels") as Promise<ChannelsResponse>).then(
        (res) => res.items,
      ),
  });
}

// ── Settings query ─────────────────────────────────────────────────

export function useSettings() {
  return useQuery<SettingsResponse>({
    queryKey: SETTINGS_KEY,
    queryFn: () =>
      fetchApi("/api/v1/notifications/settings") as Promise<SettingsResponse>,
  });
}

// ── Save settings mutation ─────────────────────────────────────────

export function useSaveSettings(onSaved: (answer: SettingsResponse, sent: SettingsForm) => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: SettingsForm) =>
      fetchApi("/api/v1/notifications/settings", {
        method: "PUT",
        body: JSON.stringify(body),
      }) as Promise<SettingsResponse>,
    onSuccess: (answer, sent) => {
      qc.setQueryData(SETTINGS_KEY, answer);
      qc.invalidateQueries({ queryKey: SETTINGS_KEY });
      onSaved(answer, sent);
    },
  });
}

// ── Create channel mutation ────────────────────────────────────────

export function useCreateChannel(onSuccess?: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      type: ChannelType;
      name: string;
      enabled: boolean;
      events: EventName[];
      settings: Record<string, string>;
    }) =>
      fetchApi("/api/v1/notifications/channels", {
        method: "POST",
        body: JSON.stringify(body),
      }) as Promise<Channel>,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: CHANNELS_KEY });
      onSuccess?.();
    },
  });
}

// ── Update channel mutation ────────────────────────────────────────

export function useUpdateChannel(onSuccess?: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      id,
      body,
    }: {
      id: number;
      body: {
        name: string;
        enabled: boolean;
        events: EventName[];
        settings: Record<string, string>;
      };
    }) =>
      fetchApi(`/api/v1/notifications/channels/${id}`, {
        method: "PUT",
        body: JSON.stringify(body),
      }) as Promise<Channel>,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: CHANNELS_KEY });
      onSuccess?.();
    },
  });
}

// ── Delete channel mutation ────────────────────────────────────────

export function useDeleteChannel(onSuccess?: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: number) =>
      fetchApi(`/api/v1/notifications/channels/${id}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: CHANNELS_KEY });
      onSuccess?.();
    },
  });
}

// ── Test channel mutation ──────────────────────────────────────────

export function useTestChannel() {
  return useMutation({
    mutationFn: async (id: number) =>
      fetchApi(`/api/v1/notifications/channels/${id}/test`, {
        method: "POST",
      }) as Promise<{ ok: boolean }>,
  });
}
