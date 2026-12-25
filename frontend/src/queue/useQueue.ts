import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi } from "../api";
import { formatEta, formatSize, formatSpeed } from "../format";

export interface QueueItem {
  id: number;
  title_id: number;
  title_name: string;
  title_year: number | null;
  episode_label?: string | null;
  release_name: string;
  indexer_name: string;
  quality: string | null;
  size_bytes: number;
  state: string;
  progress: number;
  speed_bps: number | null;
  eta_seconds: number | null;
  error_kind: string | null;
  grabbed_at: string;
}

export interface QueueResponse {
  items: QueueItem[];
}

export interface SeedingRuleLimit {
  reached: boolean;
  remaining: number | null;
}

export interface SeedingRule {
  ratio: SeedingRuleLimit | null;
  seeding_time: SeedingRuleLimit | null;
  inactive_time: SeedingRuleLimit | null;
  reached: boolean;
  action: string;
  ratio_limit: number | null;
  time_limit_minutes: number | null;
  inactive_time_limit_minutes: number | null;
}

export interface SeedingItem {
  id: number;
  title_id: number;
  title_name: string;
  title_year: number | null;
  episode_label?: string | null;
  release_name: string;
  indexer_name: string;
  quality: string | null;
  size_bytes: number;
  state: string;
  progress: number;
  error_kind: string | null;
  grabbed_at: string;
  speed_bps: number | null;
  eta_seconds: number | null;
  ratio: number | null;
  seeding_seconds: number | null;
  inactive_seconds: number | null;
  uploaded_bytes: number | null;
  upload_bps: number | null;
  num_peers: number | null;
  paused: boolean;
  client_kind: string | null;
  rule: SeedingRule | null;
}

export interface SeedingResponse {
  items: SeedingItem[];
  client_kind: string | null;
}

/** A row of the combined Queue table. The kind is decided by which list the row
 * came from, never by its `state` value. */
export type CombinedQueueItem =
  | { kind: "downloading"; item: QueueItem }
  | { kind: "seeding"; item: SeedingItem };

/** One label/value pair of the detail box General tab. */
export interface QueueSummaryEntry {
  label: string;
  value: string;
}

export const STATE_WORDS: Record<string, string> = {
  queued: "Queued",
  downloading: "Downloading",
  paused: "Paused",
  stalled: "Stalled",
  error: "Error",
};

export type QueueAction =
  | "pause"
  | "resume"
  | "force_start"
  | "recheck"
  | "reannounce"
  | "queue_top"
  | "queue_up"
  | "queue_down"
  | "queue_bottom";

const ACTION_WORDS: Record<string, string> = {
  pause: "Stop torrent",
  remove: "Remove torrent",
  remove_with_files: "Remove torrent and its files",
};

export function actionWord(action: string): string {
  return ACTION_WORDS[action] ?? action;
}

/** Downloads first, then seeding; each group keeps its input order (the backend
 * order is `grabbed_at asc, id asc` on both endpoints). An id present in both
 * payloads renders once, as the seeding copy; the active copy is dropped. */
export function mergeQueueRows(
  active: QueueItem[],
  seeding: SeedingItem[],
): CombinedQueueItem[] {
  const seedingIds = new Set(seeding.map((item) => item.id));
  return [
    ...active
      .filter((item) => !seedingIds.has(item.id))
      .map((item): CombinedQueueItem => ({ kind: "downloading", item })),
    ...seeding.map((item): CombinedQueueItem => ({ kind: "seeding", item })),
  ];
}

/** The Status column word: downloading uses STATE_WORDS with a raw fallback;
 * seeding derives from error_kind > paused > Seeding, never from `state`. */
export function statusWordForRow(row: CombinedQueueItem): string {
  if (row.kind === "downloading") {
    return STATE_WORDS[row.item.state] ?? row.item.state;
  }
  return row.item.error_kind ? "Error" : row.item.paused ? "Paused" : "Seeding";
}

/** General-tab entries of a downloading row: the moved fields only. */
export function downloadingSummary(item: QueueItem): QueueSummaryEntry[] {
  return [
    { label: "Release", value: item.release_name },
    { label: "Quality", value: item.quality ?? "—" },
  ];
}

/** General-tab entries of a seeding row: the seven moved fields, formatted
 * exactly as the old seeding row showed them. */
export function seedingSummary(item: SeedingItem): QueueSummaryEntry[] {
  return [
    { label: "Release", value: item.release_name },
    { label: "Quality", value: item.quality ?? "—" },
    { label: "Inactive time", value: formatEta(item.inactive_seconds) },
    { label: "Upload speed", value: formatSpeed(item.upload_bps) },
    {
      label: "Uploaded",
      value:
        item.uploaded_bytes !== null ? formatSize(item.uploaded_bytes) : "—",
    },
    {
      label: "Peers",
      value: item.num_peers !== null ? String(item.num_peers) : "—",
    },
    { label: "Rule", value: ruleText(item) },
  ];
}

/** The rule lines of the old seeding rule cell, joined with newlines; a single
 * "—" when the rule is null or has no limits. */
function ruleText(item: SeedingItem): string {
  const rule = item.rule;
  if (
    rule === null ||
    (rule.ratio === null &&
      rule.seeding_time === null &&
      rule.inactive_time === null)
  ) {
    return "—";
  }
  const lines: string[] = [];
  if (rule.ratio !== null) {
    lines.push(
      `Ratio: ${item.ratio !== null ? item.ratio.toFixed(2) : "—"} / ${
        rule.ratio_limit !== null ? rule.ratio_limit.toFixed(2) : "—"
      }`,
    );
  }
  if (rule.seeding_time !== null) {
    lines.push(
      `Seeding time: ${formatEta(item.seeding_seconds)} / ${formatEta(
        rule.time_limit_minutes !== null ? rule.time_limit_minutes * 60 : null,
      )}`,
    );
  }
  if (rule.inactive_time !== null) {
    lines.push(
      `Inactive time: ${formatEta(item.inactive_seconds)} / ${formatEta(
        rule.inactive_time_limit_minutes !== null
          ? rule.inactive_time_limit_minutes * 60
          : null,
      )}`,
    );
  }
  if (rule.reached) {
    lines.push("Rule reached");
  }
  lines.push(`Then: ${actionWord(rule.action)}`);
  return lines.join("\n");
}

export function useQueue() {
  return useQuery<QueueResponse>({
    queryKey: ["queue"],
    queryFn: () => fetchApi("/api/v1/downloads") as Promise<QueueResponse>,
    refetchInterval: 5000,
  });
}

export function useSeeding() {
  return useQuery<SeedingResponse>({
    queryKey: ["seeding"],
    queryFn: () =>
      fetchApi("/api/v1/downloads?state=seeding") as Promise<SeedingResponse>,
    refetchInterval: 5000,
  });
}

export function useQueueActions() {
  const queryClient = useQueryClient();
  const [pendingIds, setPendingIds] = useState<Set<number>>(new Set());
  const [errors, setErrors] = useState<Map<number, string>>(new Map());

  const { mutateAsync } = useMutation({
    mutationFn: ({ id, action }: { id: number; action: QueueAction }) =>
      fetchApi(`/api/v1/downloads/${id}/actions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["queue"] });
      queryClient.invalidateQueries({ queryKey: ["seeding"] });
    },
  });

  const clearError = useCallback((id: number) => {
    setErrors((prev) => {
      if (!prev.has(id)) return prev;
      const next = new Map(prev);
      next.delete(id);
      return next;
    });
  }, []);

  const execute = useCallback(
    async (id: number, action: QueueAction) => {
      setPendingIds((prev) => new Set(prev).add(id));
      clearError(id);
      try {
        await mutateAsync({ id, action });
      } catch (err: unknown) {
        // fetchApi already reports the backend `detail` as ApiError.message.
        setErrors((prev) =>
          new Map(prev).set(id, err instanceof Error ? err.message : "Action failed."),
        );
      } finally {
        setPendingIds((prev) => {
          const next = new Set(prev);
          next.delete(id);
          return next;
        });
      }
    },
    [mutateAsync, clearError],
  );

  return { execute, pendingIds, errors, clearError };
}
