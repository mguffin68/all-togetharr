import { Fragment, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { formatReleaseDate } from "./availability";
import { formatSize } from "../format";
import { useCollapsibleActionsSlot } from "../components/CollapsibleSection";

interface Rejection {
  code: string;
  message: string;
}

interface Release {
  id: number;
  indexer_name: string;
  name: string;
  size_bytes: number;
  seeders: number | null;
  quality: string | null;
  accepted: boolean;
  score: number;
  format_score: number;
  matched_formats: string[];
  rejections: Rejection[];
  season_pack: boolean | null;
}

interface IndexerStatus {
  id: number;
  name: string;
  ok: boolean;
  error_kind: string | null;
}

interface ReleasesResponse {
  title_id: number;
  searched_at: string | null;
  cached: boolean;
  indexers: IndexerStatus[];
  releases: Release[];
}

interface Scope {
  season: number;
  episode?: number | null;
}

/** Cache key for a title's release searches (searchCount bumps on "Search again"). */
export function titleReleasesQueryKey(
  titleId: string,
  searchCount: number,
  season?: number | null,
  episode?: number | null,
) {
  return ["title-releases", titleId, searchCount, season, episode] as const;
}

export default function ReleasesPanel({ titleId, available, availableOn, scope, onClose, embedded = false }: { titleId: string; available: boolean; availableOn: string | null; scope?: Scope; onClose?: () => void; embedded?: boolean }) {
  const actionsSlot = useCollapsibleActionsSlot();
  const [searchCount, setSearchCount] = useState(0);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [grabbedIds, setGrabbedIds] = useState<Set<number>>(new Set());
  const [whyOpenId, setWhyOpenId] = useState<number | null>(null);
  const qc = useQueryClient();

  const seasonParam = scope ? `?season=${scope.season}` : "";
  const episodeParam = scope?.episode != null ? `&episode=${scope.episode}` : "";
  const querySuffix = `${seasonParam}${episodeParam}${seasonParam ? "&refresh=" : "?refresh="}${searchCount > 0}`;

  const searchQuery = useQuery<ReleasesResponse>({
    queryKey: titleReleasesQueryKey(titleId, searchCount, scope?.season, scope?.episode),
    queryFn: () =>
      fetchApi(`/api/v1/titles/${titleId}/releases${querySuffix}`) as Promise<
        ReleasesResponse
      >,
    placeholderData: (previous) => previous,
  });

  const grabMutation = useMutation({
    mutationFn: ({ id, override }: { id: number; override: boolean }) =>
      fetchApi(`/api/v1/releases/${id}/grab`, {
        method: "POST",
        body: JSON.stringify(override ? { override: true } : {}),
      }),
    onSuccess: (_data, variables) => {
      setConfirmId(null);
      setGrabbedIds((prev) => new Set(prev).add(variables.id));
      qc.invalidateQueries({ queryKey: ["title", titleId] });
      qc.invalidateQueries({ queryKey: ["title-downloads", titleId] });
      qc.invalidateQueries({ queryKey: ["title-history", titleId] });
    },
  });

  const data = searchQuery.data;
  const releases = data?.releases ?? [];
  const failedIndexers = (data?.indexers ?? []).filter((i) => !i.ok);
  const scopeLabel = scope
    ? scope.episode != null
      ? `S${String(scope.season).padStart(2, "0")}E${String(scope.episode).padStart(2, "0")}`
      : `Season ${scope.season}`
    : null;

  const actions = (
    <div className="releases-panel-actions flex items-center gap-2">
      {data?.cached && <small className="mute">Cached</small>}
      <button
        type="button"
        className="btn btn--sm"
        onClick={() => setSearchCount((c) => c + 1)}
        disabled={searchQuery.isFetching}
      >
        Search again
      </button>
      {onClose && (
        <button
          type="button"
          className="btn btn--sm"
          onClick={onClose}
        >
          Close
        </button>
      )}
    </div>
  );

  const content = (
    <div>
      {failedIndexers.map((indexer) => (
        <p key={indexer.id} className="panel-error">
          Indexer {indexer.name} is unavailable ({indexer.error_kind ?? "unknown"}). Results may
          be incomplete.
        </p>
      ))}
      {!scope && !available && (
        <p className="panel-off">
          Not yet available. Auto-search waits until{" "}
          {availableOn ? formatReleaseDate(availableOn) : "release"}; you
          can still search and grab manually.
        </p>
      )}
      {searchQuery.isError ? (
        <p className="panel-error">
          {searchQuery.error instanceof ApiError
            ? searchQuery.error.message
            : "Release search failed."}{" "}
          <button className="retry-btn" onClick={() => searchQuery.refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <table>
          <thead>
            <tr>
              <th className="releases-col-release">Release</th>
              <th className="releases-col-quality hide-mobile">Quality</th>
              <th className="releases-col-size hide-mobile">Size</th>
              <th className="releases-col-seeders hide-mobile">Seeders</th>
              <th className="releases-col-score hide-mobile">Score</th>
              <th className="releases-col-formats hide-mobile">Formats</th>
              <th className="releases-col-status">Status</th>
              <th className="releases-col-actions" />
            </tr>
          </thead>
          <tbody>
            {releases.length === 0 && (
              <tr>
                <td className="panel-off" colSpan={8}>
                  {searchQuery.isPending || searchQuery.isPlaceholderData
                    ? "Searching indexers..."
                    : "No releases found."}
                </td>
              </tr>
            )}
            {releases.map((release) => {
              const fullReasons = release.rejections.map((r) => r.message).join("; ");
              const isGrabbingRow =
                grabMutation.variables?.id === release.id && grabMutation.isPending;
              const rowError =
                grabMutation.variables?.id === release.id && grabMutation.isError;
              const errorMessage =
                rowError && grabMutation.error instanceof ApiError
                  ? grabMutation.error.message
                  : "Grab failed.";

              return (
                <Fragment key={release.id}>
                  <tr aria-label={release.name}>
                    <td className="t releases-col-release">
                      {release.season_pack && <span className="tag tag--neutral"><span>Pack</span></span>}
                      {release.name}
                      <i>{release.indexer_name}</i>
                    </td>
                    <td className="hide-mobile">{release.quality ?? "—"}</td>
                    <td className="hide-mobile">{formatSize(release.size_bytes)}</td>
                    <td className="hide-mobile">{release.seeders ?? "—"}</td>
                    <td className="hide-mobile">{release.score}</td>
                    <td className="t hide-mobile">
                      {release.matched_formats.length === 0
                        ? "—"
                        : (
                            <>
                              {release.format_score > 0 ? `+${release.format_score}` : release.format_score}
                              <i>{release.matched_formats.join(", ")}</i>
                            </>
                          )}
                    </td>
                    <td className="releases-col-status">
                      {release.accepted ? (
                        <span className="tag tag--ok"><span>Accepted</span></span>
                      ) : (
                        <span className="flex items-center gap-2 min-w-0">
                          <span className="tag tag--bad shrink-0"><span>Rejected</span></span>
                          <button
                            type="button"
                            className="btn btn--sm shrink-0"
                            onClick={() => setWhyOpenId(whyOpenId === release.id ? null : release.id)}
                          >
                            Why?
                          </button>
                          <span className="releases-reason truncate text-sm text-(--text-muted) min-w-0 flex-1" title={fullReasons}>
                            {fullReasons}
                          </span>
                        </span>
                      )}
                    </td>
                    <td className="releases-col-actions">
                      {grabbedIds.has(release.id) ? (
                        <span>Grabbed</span>
                      ) : release.accepted ? (
                        <button
                          type="button"
                          className="btn btn--primary"
                          disabled={isGrabbingRow}
                          onClick={() => grabMutation.mutate({ id: release.id, override: false })}
                        >
                          {isGrabbingRow ? "Grabbing…" : "Grab"}
                        </button>
                      ) : confirmId === release.id ? (
                        <span className="flex items-center gap-1.5">
                          <button
                            type="button"
                            className="btn btn--ghost"
                            disabled={isGrabbingRow}
                            onClick={() => grabMutation.mutate({ id: release.id, override: true })}
                          >
                            {isGrabbingRow ? "Grabbing…" : "Confirm"}
                          </button>
                          <button
                            type="button"
                            className="btn btn--ghost"
                            disabled={isGrabbingRow}
                            onClick={() => setConfirmId(null)}
                          >
                            Cancel
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="btn btn--ghost"
                          onClick={() => setConfirmId(release.id)}
                        >
                          Grab anyway
                        </button>
                      )}
                    </td>
                  </tr>
                  {whyOpenId === release.id && (
                    <tr>
                      <td colSpan={8} className="releases-detail">
                        <ul>
                          {release.rejections.map((rejection) => (
                            <li key={rejection.code}>{rejection.message}</li>
                          ))}
                        </ul>
                      </td>
                    </tr>
                  )}
                  {rowError && (
                    <tr>
                      <td colSpan={8} className="panel-off">
                        <span className="block py-2 panel-error">{errorMessage}</span>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );

  if (embedded) {
    return (
      <div>
        {actionsSlot ? createPortal(actions, actionsSlot) : null}
        {content}
      </div>
    );
  }

  return (
    <section className="panel mt-6" aria-labelledby="releases-panel-title">
      <div className="flex items-stretch justify-between h-9 border-b border-(--rule)">
        <h2 id="releases-panel-title" className="border-b-0! releases-panel-title">
          Releases
        </h2>
        {scopeLabel && (
          <span className="releases-panel-scope" title={scopeLabel}>
            {scopeLabel}
          </span>
        )}
        {actions}
      </div>
      {content}
    </section>
  );
}
