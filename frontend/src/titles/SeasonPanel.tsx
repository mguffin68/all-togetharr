import { useCallback, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { formatSize } from "../format";
import { seasonBadge } from "./seasonBadge";
import RemoveDownloadDialog from "../components/RemoveDownloadDialog";
import DeleteFileDialog from "../components/DeleteFileDialog";
import { useTitleDownloads } from "./downloads";
import { useMediaServerName } from "../mediaServer";

const STORAGE_KEY = "all-togetharr.seasons";

/** Read stored season states from localStorage, wrapped in try/catch. */
function readStoredStates(): Record<string, boolean> | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return parsed as Record<string, boolean>;
  } catch {
    return null;
  }
}

/** Write season states to localStorage, wrapped in try/catch. */
function writeStoredStates(states: Record<string, boolean>): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(states));
  } catch {
    // storage blocked — silently ignore
  }
}

function MonitorIcon({ monitored }: { monitored: boolean }) {
  return monitored ? (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M3 2h10v12l-5-3.5L3 14V2z" fill="currentColor" />
    </svg>
  ) : (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M3 2h10v12l-5-3.5L3 14V2z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  );
}

export interface SeasonPanelSeason {
  id: number;
  season_number: number;
  monitored: boolean;
  size_bytes: number;
  episodes: {
    id: number;
    season_number: number;
    episode_number: number;
    name: string | null;
    absolute_no: number | null;
    air_date: string | null;
    monitored: boolean;
    file_id: number | null;
    jellyfin_url?: string | null;
    watched_by?: string[];
    download_id?: number | null;
  }[];
}

export default function SeasonPanel({
  titleId,
  season,
  isSeries,
  isManagerOrAdmin,
  isAdmin,
  episodeLabels,
  activeEpisodeIds,
  onActiveSearch,
}: {
  titleId: string;
  season: SeasonPanelSeason;
  isSeries: boolean;
  isManagerOrAdmin: boolean;
  isAdmin: boolean;
  episodeLabels: Map<number, string>;
  activeEpisodeIds?: Set<number>;
  onActiveSearch: (search: { season: number; episode: number | null }) => void;
}) {
  const serverName = useMediaServerName() ?? "Jellyfin";
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [seasonPending, setSeasonPending] = useState(false);
  const [pendingEpisodeIds, setPendingEpisodeIds] = useState<Set<number>>(new Set());
  const storageKey = `${titleId}:${season.season_number}`;
  const [open, setOpen] = useState(() => readStoredStates()?.[storageKey] ?? false);
  const [removeTarget, setRemoveTarget] = useState<{
    id: number;
    releaseName: string;
    state: string;
    affectedEpisodes: string[];
  } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{
    fileId: number;
    filePath: string;
    fileSize: number;
  } | null>(null);
  // Removing a download is admin-only (DELETE /downloads/{id} on the
  // backend), so only admins get the button and the downloads lookup.
  const downloadsQuery = useTitleDownloads(titleId, isAdmin);
  const downloadsById = useMemo(
    () => new Map((downloadsQuery.data?.items ?? []).map((d) => [d.id, d])),
    [downloadsQuery.data],
  );
  // Same query key as FilesPanel, so the cache is shared. Admin-only: the
  // Delete button needs the file's path and size from this list.
  const filesQuery = useQuery<{ items: { id: number; path: string; size: number }[] }>({
    queryKey: ["title-files", titleId],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${titleId}/files`) as Promise<{
        items: { id: number; path: string; size: number }[];
      }>,
    enabled: isAdmin,
  });
  const filesById = useMemo(
    () => new Map((filesQuery.data?.items ?? []).map((f) => [f.id, f])),
    [filesQuery.data],
  );

  const toggle = useCallback(() => {
    setOpen((prev) => {
      const next = !prev;
      const stored = readStoredStates();
      writeStoredStates({ ...(stored ?? {}), [storageKey]: next });
      return next;
    });
  }, [storageKey]);

  const expand = useCallback(() => {
    setOpen(true);
    const stored = readStoredStates();
    writeStoredStates({ ...(stored ?? {}), [storageKey]: true });
  }, [storageKey]);

  const seasonMutation = useMutation({
    mutationFn: (monitored: boolean) =>
      fetchApi(`/api/v1/titles/${titleId}/seasons/${season.season_number}`, {
        method: "PATCH",
        body: JSON.stringify({ monitored }),
      }),
    onMutate: () => {
      setError(null);
      setSeasonPending(true);
    },
    onSettled: () => setSeasonPending(false),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["title", titleId] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Couldn't update the season.");
    },
  });

  const episodeMutation = useMutation({
    mutationFn: ({ episodeId, monitored }: { episodeId: number; monitored: boolean }) =>
      fetchApi(`/api/v1/titles/${titleId}/episodes/${episodeId}`, {
        method: "PATCH",
        body: JSON.stringify({ monitored }),
      }),
    onMutate: ({ episodeId }) => {
      setError(null);
      setPendingEpisodeIds((prev) => new Set(prev).add(episodeId));
    },
    onSettled: (_data, _err, { episodeId }) => {
      setPendingEpisodeIds((prev) => {
        const next = new Set(prev);
        next.delete(episodeId);
        return next;
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["title", titleId] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Couldn't update the episode.");
    },
  });

  const seasonName = season.season_number === 0 ? "Specials" : `Season ${season.season_number}`;
  const badge = seasonBadge({
    seasonMonitored: season.monitored,
    episodes: season.episodes,
    activeEpisodeIds: activeEpisodeIds ?? new Set(),
  });

  const toggleSearch = (episode: number | null) => {
    expand();
    onActiveSearch({ season: season.season_number, episode });
  };

  return (
    <section className="panel mt-6" aria-label={seasonName}>
      <div
        className="season-head"
        role="button"
        tabIndex={0}
        aria-label={`Toggle ${seasonName}`}
        aria-expanded={open}
        aria-controls={open ? `season-${season.season_number}-body` : undefined}
        onClick={toggle}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggle();
          }
        }}
      >
        <span className="season-chevron" aria-hidden="true">
          {open ? "▾" : "▸"}
        </span>
        {isSeries && isManagerOrAdmin && (
          <button
            type="button"
            className="season-monitor"
            aria-pressed={season.monitored}
            aria-label={
              season.season_number === 0
                ? season.monitored ? "Unmonitor Specials" : "Monitor Specials"
                : season.monitored ? `Unmonitor Season ${season.season_number}` : `Monitor Season ${season.season_number}`
            }
            disabled={seasonPending}
            onClick={(e) => {
              e.stopPropagation();
              seasonMutation.mutate(!season.monitored);
            }}
          >
            <MonitorIcon monitored={season.monitored} />
          </button>
        )}
        <h2 id={`season-${season.season_number}`} className="season-name">{seasonName}</h2>
        <span
          className={`season-badge season-badge--${badge.state}`}
          title={badge.tooltip}
          role="img"
          aria-label={badge.ariaLabel}
        >
          {badge.text}
        </span>
        {season.size_bytes > 0 && (
          <span className="season-size">{formatSize(season.size_bytes)}</span>
        )}
        {isSeries && isManagerOrAdmin && (
          <button
            type="button"
            className="btn btn--ghost btn--sm season-search-btn"
            aria-label={season.season_number === 0 ? "Search Specials" : `Search Season ${season.season_number}`}
            onClick={(e) => {
              e.stopPropagation();
              toggleSearch(null);
            }}
          >
            <span>
              Search{" "}
              <span className="season-h2-search-label">
                {season.season_number === 0 ? "Specials" : `Season ${season.season_number}`}
              </span>
            </span>
          </button>
        )}
      </div>
      {open && (
        <div id={`season-${season.season_number}-body`} className="table-scroll table-scroll--season">
          <table>
            <tbody>
              {[...season.episodes]
                .sort((a, b) => a.episode_number - b.episode_number)
                .map((ep) => (
                  <tr key={ep.id}>
                    {isSeries && isManagerOrAdmin && (
                      <td className="season-col-monitor">
                        <input
                          type="checkbox"
                          aria-label={`Monitor S${String(season.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`}
                          checked={ep.monitored}
                          disabled={pendingEpisodeIds.has(ep.id)}
                          onChange={() => episodeMutation.mutate({ episodeId: ep.id, monitored: !ep.monitored })}
                        />
                      </td>
                    )}
                    <td className="t">
                      {ep.watched_by && ep.watched_by.length > 0 ? (
                        <span className="title-cell">
                          <span className="episode-name">{ep.episode_number}. {ep.name ?? `Episode ${ep.episode_number}`}</span>
                          <span className="episode-watched" role="img" aria-label={`Watched by ${ep.watched_by.join(", ")}`} title={`Watched by ${ep.watched_by.join(", ")}`}>✓</span>
                        </span>
                      ) : (
                        <span>{ep.episode_number}. {ep.name ?? `Episode ${ep.episode_number}`}</span>
                      )}
                    </td>
                    <td className="mute hide-mobile season-col-date">{ep.air_date}</td>
                    <td className="season-col-status">
                      {ep.file_id != null && ep.jellyfin_url ? (
                        <a className="tag tag--ok episode-play" href={ep.jellyfin_url} target="_blank" rel="noopener noreferrer" aria-label={`Play S${String(season.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")} in ${serverName}`}><span>Play</span></a>
                      ) : ep.file_id != null ? (
                        <span className="tag tag--ok"><span>Downloaded</span></span>
                      ) : activeEpisodeIds?.has(ep.id) ? (
                        <span className="tag tag--warn"><span>Downloading</span></span>
                      ) : (
                        <span className="tag tag--neutral"><span>Missing</span></span>
                      )}
                    </td>
                    {isSeries && isManagerOrAdmin && (
                      <td className="season-col-actions">
                        <button
                          type="button"
                          className="btn btn--ghost btn--sm season-episode-search-btn"
                          aria-label={`Search S${String(season.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`}
                          onClick={() => toggleSearch(ep.episode_number)}
                        >
                          Search
                        </button>
                        {isAdmin && ep.file_id != null && ep.download_id != null && downloadsById.get(ep.download_id) && (
                          <button
                            type="button"
                            className="btn btn--danger btn--sm"
                            aria-label={`Remove S${String(season.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`}
                            onClick={() => {
                              const download = downloadsById.get(ep.download_id!)!;
                              setRemoveTarget({
                                id: download.id,
                                releaseName: download.episode_label
                                  ? `${download.release_name} (${download.episode_label})`
                                  : download.release_name,
                                state: download.state,
                                affectedEpisodes: (download.episode_ids ?? [])
                                  .map((episodeId) => episodeLabels.get(episodeId))
                                  .filter((label): label is string => label != null),
                              });
                            }}
                          >
                            Remove
                          </button>
                        )}
                        {isAdmin &&
                          ep.file_id != null &&
                          filesById.get(ep.file_id) != null && (
                            <button
                              type="button"
                              className="btn btn--danger btn--sm"
                              aria-label={`Delete file S${String(season.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`}
                              onClick={() => {
                                const file = filesById.get(ep.file_id!)!;
                                setDeleteTarget({
                                  fileId: file.id,
                                  filePath: file.path,
                                  fileSize: file.size,
                                });
                              }}
                            >
                              Delete
                            </button>
                          )}
                      </td>
                    )}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}
      {error && <p className="panel-error">{error}</p>}
      {removeTarget && (
        <RemoveDownloadDialog
          releaseName={removeTarget.releaseName}
          downloadId={removeTarget.id}
          downloadState={removeTarget.state}
          affectedEpisodes={removeTarget.affectedEpisodes}
          onClose={() => setRemoveTarget(null)}
          onInvalidated={() => {
            qc.invalidateQueries({ queryKey: ["title", titleId] });
            qc.invalidateQueries({ queryKey: ["title-files", titleId] });
            qc.invalidateQueries({ queryKey: ["title-downloads", titleId] });
          }}
        />
      )}
      {deleteTarget && (
        <DeleteFileDialog
          titleId={titleId}
          fileId={deleteTarget.fileId}
          filePath={deleteTarget.filePath}
          fileSize={deleteTarget.fileSize}
          onClose={() => setDeleteTarget(null)}
          onInvalidated={() => {
            qc.invalidateQueries({ queryKey: ["title", titleId] });
            qc.invalidateQueries({ queryKey: ["title-files", titleId] });
            qc.invalidateQueries({ queryKey: ["title-downloads", titleId] });
            qc.invalidateQueries({ queryKey: ["title-history", titleId] });
          }}
        />
      )}
    </section>
  );
}
