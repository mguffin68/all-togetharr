import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { useParams, Link, useLocation } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import ReleasesPanel from "./ReleasesPanel";
import FilesPanel from "./FilesPanel";
import HistoryPanel from "./HistoryPanel";
import CollapsibleSection from "../components/CollapsibleSection";
import SeasonPanel from "./SeasonPanel";
import { AVAILABILITY_LABELS, AVAILABILITY_OPTIONS, formatReleaseDate, type MinimumAvailability } from "./availability";
import { usePageTitle } from "../shell/PageTitle";
import StageCell from "../home/StageCell";
import type { Stage } from "../home/stage";
import { isManager } from "../roles";
import DeleteTitleDialog from "../components/DeleteTitleDialog";
import { useHasDeleteWarning } from "../components/DeleteWarning";
import { libraryReturn } from "../library/libraryReturn";
import PlayerDialog from "./PlayerDialog";
import ArtworkPickerDialog from "../components/ArtworkPickerDialog";
import { ImagePlusIcon, TrashIcon, WallpaperIcon } from "../components/icons";
import { formatSize, relativeTime } from "../format";
import { historyTypeLabel } from "./historyEvent";
import { useTitleDownloads, isActiveDownload } from "./downloads";
import { countryName } from "../countryName";
import { useMediaServerName } from "../mediaServer";
import TitleFacts from "../extras/TitleFacts";
import TitleExtras from "../extras/TitleExtras";

interface Episode {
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
}

interface Season {
  id: number;
  season_number: number;
  monitored: boolean;
  size_bytes: number;
  episodes: Episode[];
}

export interface TitleDetail {
  id: number;
  type: "movie" | "series";
  tmdb_id: number;
  tvdb_id: number | null;
  imdb_id: string | null;
  name: string;
  year: number | null;
  overview: string | null;
  poster_path: string | null;
  poster_url: string | null;
  backdrop_url: string | null;
  status: string;
  monitored: boolean;
  tags: string[];
  added_at: string;
  seasons: Season[];
  in_cinemas_at: string | null;
  digital_release_at: string | null;
  physical_release_at: string | null;
  minimum_availability: MinimumAvailability;
  available: boolean;
  available_on: string | null;
  jellyfin_url: string | null;
  jellyfin_item_id: string | null;
  watched_by: string[];
  series_type: "standard" | "daily" | null;
  origin_country: string | null;
}

const VALID_ID = /^[1-9]\d*$/;

/** Build the File summary string for the collapsed header. */
function fileSummary(
  files: { items: { quality: string | null; resolution: string | null; size: number }[] } | undefined,
  isPending: boolean,
): string {
  if (isPending || !files) return "";
  if (files.items.length === 0) return "missing";
  const movieFile = files.items.find((f) => f.resolution != null || f.quality != null);
  if (!movieFile) return "missing";
  const quality = movieFile.resolution ?? movieFile.quality;
  const size = formatSize(movieFile.size);
  return `${quality} · ${size}`;
}

/**
 * The most recent title-wide releases result in the TanStack cache, shown
 * as a summary. Reads the cache only — it never triggers a /releases
 * request — but subscribes to it, so the header updates when a search
 * resolves while the section is open and after "Search again" (the
 * latest dataUpdatedAt across the title's unscoped searches wins).
 */
function useReleasesSummary(titleId: string): string {
  const queryClient = useQueryClient();
  const subscribe = useCallback(
    (onChange: () => void) => queryClient.getQueryCache().subscribe(() => onChange()),
    [queryClient],
  );
  const getSnapshot = useCallback(() => {
    let latest: { releases?: { accepted?: boolean }[] } | undefined;
    let latestUpdatedAt = -1;
    let latestSearchCount = -1;
    for (const query of queryClient.getQueryCache().getAll()) {
      const key = query.queryKey;
      if (key[0] !== "title-releases" || String(key[1]) !== titleId) continue;
      // Scoped (season/episode) searches don't feed the title summary.
      if (key[3] != null || key[4] != null) continue;
      const data = query.state.data as
        | { releases?: { accepted?: boolean }[] }
        | undefined;
      const searchCount = Number(key[2]) || 0;
      if (
        data?.releases &&
        (query.state.dataUpdatedAt > latestUpdatedAt ||
          (query.state.dataUpdatedAt === latestUpdatedAt &&
            searchCount > latestSearchCount))
      ) {
        latestUpdatedAt = query.state.dataUpdatedAt;
        latestSearchCount = searchCount;
        latest = data;
      }
    }
    if (!latest?.releases) return "not searched";
    const total = latest.releases.length;
    const accepted = latest.releases.filter((r) => r.accepted).length;
    return `${total} found · ${accepted} accepted`;
  }, [queryClient, titleId]);
  return useSyncExternalStore(subscribe, getSnapshot);
}

/** Build the History summary string for the collapsed header. */
function historySummary(
  history: { items: { type: string; payload: Record<string, unknown>; created_at: string }[] } | undefined,
  isPending: boolean,
): string {
  if (isPending || !history) return "";
  if (history.items.length === 0) return "no events";
  const first = history.items[0];
  const label = historyTypeLabel(first.type);
  const time = relativeTime(first.created_at);
  return `${label} · ${time}`;
}

/**
 * Section data computed at the TitlePage level so that collapsible
 * sections can show summaries even when collapsed (children don't mount).
 * Downloads and History are manager-only (same gating as the panels);
 * files are cheap and local and run for everyone.
 */
function useSectionData(
  id: string,
  validId: boolean,
  isManagerRole: boolean,
) {
  const downloadsQuery = useTitleDownloads(id, validId && isManagerRole);
  const filesQuery = useQuery<{ items: { quality: string | null; resolution: string | null; size: number }[] }>({
    queryKey: ["title-files", id],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${id}/files`) as Promise<{
        items: { quality: string | null; resolution: string | null; size: number }[];
      }>,
    enabled: validId,
  });
  const historyQuery = useQuery<{ items: { type: string; payload: Record<string, unknown>; created_at: string }[] }>({
    queryKey: ["title-history", id],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${id}/history`) as Promise<{
        items: { type: string; payload: Record<string, unknown>; created_at: string }[];
      }>,
    enabled: validId && isManagerRole,
  });

  const fileSum = useMemo(() => fileSummary(filesQuery.data, filesQuery.isPending), [filesQuery.data, filesQuery.isPending]);
  // Subscribe to the query cache so the summary updates when a releases
  // search resolves, without ever triggering a fetch itself.
  const releasesSum = useReleasesSummary(id);
  const historySum = useMemo(() => historySummary(historyQuery.data, historyQuery.isPending), [historyQuery.data, historyQuery.isPending]);

  return { downloadsQuery, fileSum, releasesSum, historySum };
}

export default function TitlePage({ role }: { role?: string | null }) {
  const { id } = useParams() as { id: string };
  const deleted = useHasDeleteWarning(id);
  // Nothing on this page asks for a title whose delete warning is still open.
  const validId = VALID_ID.test(id) && !deleted;
  const backToLibrary = libraryReturn(useLocation().state);
  const [activeSearch, setActiveSearch] = useState<{ season: number; episode: number | null } | null>(null);
  const [activeEpisodeIds, setActiveEpisodeIds] = useState<Set<number>>(new Set());
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [artworkPicker, setArtworkPicker] = useState<"poster" | "background" | null>(null);
  const [playerOpen, setPlayerOpen] = useState(false);

  const { data, isPending, error } = useQuery({
    queryKey: ["title", id],
    queryFn: () => fetchApi(`/api/v1/titles/${id}`) as Promise<TitleDetail>,
    enabled: validId,
  });
  usePageTitle(data?.name);

  // Episode id -> "SxxEyy" label, so a pack download's Remove dialog can
  // name every episode it covers (the API's episode_label for a pack is
  // only "Season N").
  const episodeLabels = useMemo(() => {
    const labels = new Map<number, string>();
    for (const season of data?.seasons ?? []) {
      for (const ep of season.episodes) {
        labels.set(
          ep.id,
          `S${String(season.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`,
        );
      }
    }
    return labels;
  }, [data]);

  // Section data (hooks must be unconditional)
  const isManagerOrAdmin = isManager(role);
  const sectionData = useSectionData(id, validId, isManagerOrAdmin);

  // Feed active episode IDs for the season rows from the same query the
  // panel uses, so it works while the Downloads section is collapsed.
  useEffect(() => {
    const items = sectionData.downloadsQuery?.data?.items ?? [];
    setActiveEpisodeIds(
      new Set(
        items.filter(isActiveDownload).flatMap((d) => d.episode_ids ?? []),
      ),
    );
  }, [sectionData.downloadsQuery?.data]);

  const serverName = useMediaServerName() ?? "Jellyfin";

  // Early returns — after all hooks
  if (!validId) {
    return (
      <>
        <p>Title not found.</p>
        <Link to={backToLibrary} className="text-sm underline">Back to library</Link>
      </>
    );
  }

  if (isPending) {
    return <p>Loading...</p>;
  }

  if (error) {
    const apiError = error as ApiError;
    if (apiError.status === 404) {
      return (
        <>
          <p>Title not found.</p>
          <Link to={backToLibrary} className="text-sm underline">Back to library</Link>
        </>
      );
    }
    return (
      <>
        <p role="alert">Couldn't load this title.</p>
        <Link to={backToLibrary} className="text-sm underline">Back to library</Link>
      </>
    );
  }

  const title = data!;

  // Movies with a media-server item id get an in-app Play button; the
  // media-server link stays as the fallback (and is the only option for series).
  const canPlayInApp = title.type === "movie" && title.jellyfin_item_id != null;

  const sortedSeasons = [...title.seasons].sort((a, b) => {
    if (a.season_number === 0 && b.season_number !== 0) return 1;
    if (a.season_number !== 0 && b.season_number === 0) return -1;
    return b.season_number - a.season_number;
  });

  return (
    <div style={{ position: "relative" }}>
      {title.backdrop_url && (
        <div className="title-backdrop" aria-hidden="true">
          <img
            src={title.backdrop_url}
            alt=""
            className="title-backdrop-img"
          />
          <div className="title-backdrop-overlay" />
        </div>
      )}
      <div className="title-header">
        {title.poster_url ? (
          <img
            src={title.poster_url}
            alt={`Poster for ${title.name}`}
            loading="lazy"
            className="title-poster"
          />
        ) : (
          <div className="title-poster-fallback">{title.name.charAt(0).toUpperCase()}</div>
        )}
        <div className="title-text">
          <h2 className="title-name">{title.name}</h2>
          <p className="title-meta">
            {[
              title.year != null ? String(title.year) : null,
              title.type === "movie" ? "Movie" : "Series",
              title.type === "series" && title.series_type === "daily" ? "Daily" : null,
              title.origin_country ? countryName(title.origin_country) : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <TitleFacts type={title.type} tmdbId={title.tmdb_id} />
          <div className="title-status">
            <StageCell stage={title.status as Stage} />
            {title.type === "movie" && !title.available && (
              <span className="tag tag--warn">Not yet available</span>
            )}
          </div>
          {canPlayInApp && (
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => setPlayerOpen(true)}
            >
              Play
            </button>
          )}
          {title.jellyfin_url && (
            <a
              href={title.jellyfin_url}
              target="_blank"
              rel="noopener noreferrer"
              className={canPlayInApp ? "btn" : "btn btn--primary"}
            >
              Play in {serverName}
            </a>
          )}
          {title.watched_by.length > 0 && (
            <p className="title-watched-by">
              Watched by {title.watched_by.join(", ")}
            </p>
          )}
        </div>
        {/* Management actions, absolutely positioned in the header's upper
            right. Last in DOM order so the title heading is announced first. */}
        {isManagerOrAdmin && (
          <div className="title-header-actions">
            <div className="title-header-icon-actions">
              <button
                type="button"
                className="queue-action-btn"
                onClick={() => setArtworkPicker("poster")}
                title="Change poster"
                aria-label="Change poster"
              >
                <ImagePlusIcon />
              </button>
              <button
                type="button"
                className="queue-action-btn"
                onClick={() => setArtworkPicker("background")}
                title="Change background"
                aria-label="Change background"
              >
                <WallpaperIcon />
              </button>
            </div>
            {role === "admin" && (
              <button
                type="button"
                className="btn btn--ghost"
                onClick={() => setShowDeleteDialog(true)}
              >
                <TrashIcon />
                Delete {title.type === "movie" ? "movie" : "series"}
              </button>
            )}
          </div>
        )}
      </div>
      {showDeleteDialog && (
        <DeleteTitleDialog
          titleId={title.id}
          titleName={title.name}
          titleType={title.type}
          onClose={() => setShowDeleteDialog(false)}
        />
      )}
      {artworkPicker && (
        <ArtworkPickerDialog
          titleId={id}
          kind={artworkPicker}
          onClose={() => setArtworkPicker(null)}
        />
      )}
      <div className="title-body">
        {(title.type === "movie" && !title.available && title.available_on) ||
        title.overview ||
        title.tags.length > 0 ? (
          <div className="title-overview-panel">
            {title.type === "movie" && !title.available && title.available_on && (
              <p className="title-available-from">
                Available from {formatReleaseDate(title.available_on)}
              </p>
            )}
            {title.overview && <p className="title-overview">{title.overview}</p>}
            {title.tags.length > 0 && (
              <div className="title-tags">
                {title.tags.map((tag) => (
                  <span key={tag} className="tag tag--neutral"><span>{tag}</span></span>
                ))}
              </div>
            )}
          </div>
        ) : null}
      <TitleExtras type={title.type} tmdbId={title.tmdb_id} />
      {/* Movie sections */}
      {title.type === "movie" && (
        <CollapsibleSection id="details" title="Details" defaultOpen={true}>
          <dl className="details-list">
            <dt>In cinemas</dt>
            <dd>{title.in_cinemas_at ? formatReleaseDate(title.in_cinemas_at) : "Unknown"}</dd>
            <dt>Digital</dt>
            <dd>{title.digital_release_at ? formatReleaseDate(title.digital_release_at) : "Unknown"}</dd>
            <dt>Physical</dt>
            <dd>{title.physical_release_at ? formatReleaseDate(title.physical_release_at) : "Unknown"}</dd>
            <dt id="minimum-availability-label">Minimum availability</dt>
            <dd>
              {isManagerOrAdmin ? (
                <AvailabilityEditor title={title} />
              ) : (
                <span>{AVAILABILITY_LABELS[title.minimum_availability]}</span>
              )}
            </dd>
          </dl>
        </CollapsibleSection>
      )}
      {title.type === "movie" && (
        <CollapsibleSection
          id="file"
          title="File"
          summary={sectionData.fileSum}
          defaultOpen={false}
        >
          <FilesPanel titleId={id} role={role} embedded />
        </CollapsibleSection>
      )}
      {title.type === "movie" && isManagerOrAdmin && (
        <CollapsibleSection
          id="releases"
          title="Releases"
          summary={sectionData.releasesSum}
          defaultOpen={false}
        >
          <ReleasesPanel titleId={id} available={title.available} availableOn={title.available_on} embedded />
        </CollapsibleSection>
      )}
      {title.type === "movie" && isManagerOrAdmin && (
        <CollapsibleSection
          id="history"
          title="History"
          summary={sectionData.historySum}
          defaultOpen={false}
        >
          <HistoryPanel titleId={id} embedded />
        </CollapsibleSection>
      )}
      {/* Series sections */}
      {sortedSeasons.map((season) => (
        <div key={season.id}>
          <SeasonPanel
            titleId={id}
            season={season}
            isSeries={title.type === "series"}
            isManagerOrAdmin={isManagerOrAdmin}
            isAdmin={role === "admin"}
            episodeLabels={episodeLabels}
            activeEpisodeIds={activeEpisodeIds}
            onActiveSearch={(search) => setActiveSearch(search)}
          />
          {activeSearch?.season === season.season_number && (
            <ReleasesPanel titleId={id} available={title.available} availableOn={title.available_on} scope={{ season: season.season_number, episode: activeSearch.episode }} onClose={() => setActiveSearch(null)} />
          )}
        </div>
      ))}
      {title.type === "series" && isManagerOrAdmin && (
        <CollapsibleSection
          id="series-history"
          title="History"
          summary={sectionData.historySum}
          defaultOpen={false}
        >
          <HistoryPanel titleId={id} embedded />
        </CollapsibleSection>
      )}
      </div>
      {playerOpen && title.jellyfin_item_id && (
        <PlayerDialog
          itemId={title.jellyfin_item_id}
          title={title.name}
          onClose={() => setPlayerOpen(false)}
          serverName={serverName}
        />
      )}
    </div>
  );
}

function AvailabilityEditor({ title }: { title: TitleDetail }) {
  const qc = useQueryClient();
  const { id } = useParams() as { id: string };
  const [value, setValue] = useState<MinimumAvailability>(title.minimum_availability);
  const [saved, setSaved] = useState(false);

  const saveMutation = useMutation({
    mutationFn: () =>
      fetchApi(`/api/v1/titles/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ minimum_availability: value }),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["title", id] });
      setSaved(true);
    },
  });

  return (
    <div className="details-editor">
      <select
        id="minimum-availability"
        aria-labelledby="minimum-availability-label"
        className="settings-field"
        value={value}
        onChange={(e) => {
          setValue(e.target.value as MinimumAvailability);
          setSaved(false);
        }}
      >
        {AVAILABILITY_OPTIONS.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="btn btn--sm"
        disabled={saveMutation.isPending}
        onClick={() => saveMutation.mutate()}
      >
        Save
      </button>
      {saved && <span className="details-saved">Saved</span>}
      {saveMutation.error && (
        <span className="details-error">
          {saveMutation.error instanceof ApiError ? saveMutation.error.message : "Couldn't save."}
        </span>
      )}
    </div>
  );
}
