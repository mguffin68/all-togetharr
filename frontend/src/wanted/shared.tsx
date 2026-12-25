import { useState, useCallback, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

/* ─── Types ─── */

export interface WantedTitle {
  id: number;
  name: string;
  year: number | null;
  available: boolean;
  available_on: string | null;
  minimum_availability: string;
}

export interface WantedEpisode {
  episode_id: number;
  title_id: number;
  series_name: string;
  season_number: number;
  episode_number: number;
  label: string;
  name: string | null;
  air_date: string | null;
  downloading: boolean;
}

export interface WantedResponse {
  items: WantedTitle[];
  total: number;
  page: number;
  page_size: number;
}

export interface WantedEpisodeResponse {
  items: WantedEpisode[];
  total: number;
  page: number;
  page_size: number;
}

export interface WantedCutoffMovie {
  title_id: number;
  name: string;
  year: number | null;
  quality: string;
  format_score: number;
  cutoff: string;
  downloading: boolean;
}

export interface WantedCutoffEpisode {
  episode_id: number;
  title_id: number;
  series_name: string;
  season_number: number;
  episode_number: number;
  label: string;
  name: string | null;
  air_date: string | null;
  downloading: boolean;
  quality: string;
  format_score: number;
  cutoff: string;
}

export interface WantedCutoffResponse {
  items: WantedCutoffMovie[];
  total: number;
  page: number;
  page_size: number;
}

export interface WantedCutoffEpisodeResponse {
  items: WantedCutoffEpisode[];
  total: number;
  page: number;
  page_size: number;
}

export interface BulkSearchResult {
  queued: number;
}

export type SearchStatus = { kind: "ok"; text: string } | { kind: "error"; text: string };

/* ─── Pager ─── */

export function Pager({
  page,
  total,
  pageSize,
  onPage,
}: {
  page: number;
  total: number;
  pageSize: number;
  onPage: (page: number) => void;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="wanted-pager">
      <button
        className="btn btn--ghost"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
      >
        Previous
      </button>
      <span className="mute">
        Page {page} of {totalPages}
      </span>
      <button
        className="btn btn--ghost"
        disabled={page >= totalPages}
        onClick={() => onPage(page + 1)}
      >
        Next
      </button>
    </div>
  );
}

/* ─── Use Bulk Search ─── */

export function useBulkSearch(role: string | null) {
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const queryClient = useQueryClient();
  const isManager = role === "admin" || role === "manager";

  const onSuccessRef = useRef<(() => void) | null>(null);

  const mutation = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      fetchApi("/api/v1/wanted/search", {
        method: "POST",
        body: JSON.stringify(body),
      }).then((data) => data as BulkSearchResult),
    onSuccess: (data) => {
      const n = data.queued;
      if (n === 0) {
        setStatus({ kind: "ok", text: "Nothing new to search." });
      } else if (n === 1) {
        setStatus({ kind: "ok", text: "Queued 1 search." });
      } else {
        setStatus({ kind: "ok", text: `Queued ${n} searches.` });
      }
      queryClient.invalidateQueries({ queryKey: ["wanted"] });
      queryClient.invalidateQueries({ queryKey: ["wanted-cutoff"] });
      const cb = onSuccessRef.current;
      onSuccessRef.current = null;
      cb?.();
    },
    onError: (error) => {
      if (error instanceof ApiError) {
        setStatus({ kind: "error", text: error.message });
      } else {
        setStatus({ kind: "error", text: "Couldn't search. Try again." });
      }
    },
  });

  const search = useCallback(
    (body: Record<string, unknown>, onSuccess?: () => void) => {
      setStatus(null);
      if (onSuccess) {
        onSuccessRef.current = onSuccess;
      }
      mutation.mutate(body);
    },
    [mutation],
  );

  return {
    status,
    search,
    isPending: mutation.isPending,
    isManager,
    setResult: (kind: "ok" | "error", text: string) => setStatus({ kind, text }),
  };
}

/* ─── Bulk Toolbar ─── */

export function BulkToolbar({
  selectedCount,
  allCount,
  onSearchAll,
  onSearchSelected,
  status,
  isPending,
  isManager,
  label,
}: {
  selectedCount: number;
  allCount: number;
  onSearchAll: () => void;
  onSearchSelected: () => void;
  status: SearchStatus | null;
  isPending: boolean;
  isManager: boolean;
  label: string;
}) {
  if (!isManager) return null;

  return (
    <div className="wanted-toolbar" role="toolbar" aria-label="Bulk actions">
      <button
        className="btn"
        disabled={isPending || selectedCount === 0}
        onClick={onSearchSelected}
      >
        Search selected ({selectedCount})
      </button>
      <button
        className="btn"
        disabled={isPending || allCount === 0}
        onClick={onSearchAll}
      >
        Search all {label}
      </button>
      {status && (
        <p className={status.kind === "error" ? "panel-error" : "mute"} role="status" aria-live="polite">
          {status.text}
        </p>
      )}
    </div>
  );
}

/* ─── Selection helpers ─── */

export type SelectionState = Map<number, boolean>;

export function toggleSelection(
  state: SelectionState,
  id: number,
): SelectionState {
  const next = new Map(state);
  next.set(id, !next.get(id));
  return next;
}

export function selectAll(state: SelectionState, ids: number[]): SelectionState {
  const hasAll = ids.every((id) => state.get(id));
  const next = new Map(state);
  for (const id of ids) {
    if (hasAll) {
      next.delete(id);
    } else {
      next.set(id, true);
    }
  }
  return next;
}

export function getSelectedIds(state: SelectionState): number[] {
  return [...state.entries()]
    .filter(([, v]) => v)
    .map(([k]) => k);
}

export function countSelected(state: SelectionState): number {
  let count = 0;
  state.forEach((v) => { if (v) count++; });
  return count;
}

export function allOnPageSelected(
  state: SelectionState,
  ids: number[],
): boolean {
  return ids.length > 0 && ids.every((id) => state.get(id));
}
