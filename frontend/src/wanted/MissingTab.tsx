import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi } from "../api";
import { formatReleaseDate } from "../titles/availability";
import {
  WantedTitle,
  WantedEpisode,
  WantedResponse,
  WantedEpisodeResponse,
  useBulkSearch,
  BulkToolbar,
  Pager,
  SelectionState,
  toggleSelection,
  selectAll,
  getSelectedIds,
  countSelected,
  allOnPageSelected,
} from "./shared";

const PAGE_SIZE = 50;

/* ─── Movie panel ─── */

function MoviePanel({
  role,
  allCount,
  bulkSearch,
  page,
  setPage,
  selection,
  setSelection,
}: {
  role: string | null;
  allCount: number;
  bulkSearch: ReturnType<typeof useBulkSearch>;
  page: number;
  setPage: (p: number) => void;
  selection: SelectionState;
  setSelection: (s: SelectionState) => void;
}) {
  const queryClient = useQueryClient();
  const isAdminOrManager = role === "admin" || role === "manager";

  const query = useQuery<WantedResponse>({
    queryKey: ["wanted", "movies", page],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted?page=${page}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedResponse>,
  });

  const autoSearchMutation = useMutation({
    mutationFn: (id: number) =>
      fetchApi(`/api/v1/titles/${id}/auto-search`, { method: "POST" }),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["wanted"] });
      const queued = (data as { queued?: boolean })?.queued;
      if (queued) {
        bulkSearch.setResult("ok", "Queued 1 search.");
      } else {
        bulkSearch.setResult("ok", "Nothing new to search.");
      }
    },
  });

  const items = query.data?.items ?? [];
  const ids = items.map((i) => i.id);
  const pageSelected = allOnPageSelected(selection, ids);

  function handleHeaderCheck() {
    setSelection(selectAll(selection, ids));
  }

  function handleRowCheck(id: number) {
    setSelection(toggleSelection(selection, id));
  }

  function handleAutoSearch(id: number) {
    autoSearchMutation.mutate(id);
  }

  return (
    <section className="panel" aria-labelledby="wanted-movies-title">
      <h2 id="wanted-movies-title">
        Movies <small>{query.data?.total ?? 0} missing</small>
      </h2>
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof Error
            ? query.error.message
            : "Couldn't load the wanted list."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <table className="wanted-table">
          <thead>
            <tr>
              {isAdminOrManager && (
                <th className="wanted-col-select">
                  <input
                    type="checkbox"
                    checked={pageSelected}
                    onChange={handleHeaderCheck}
                    aria-label="Select all on this page"
                  />
                </th>
              )}
              <th className="wanted-col-title">Title</th>
              <th className="wanted-col-year hide-mobile">Year</th>
              <th className="wanted-col-status hide-mobile">Status</th>
              {isAdminOrManager && (
                <th className="wanted-col-action">Action</th>
              )}
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={isAdminOrManager ? 3 : 1}>
                  {query.isPending ? "Loading…" : "Nothing missing."}
                </td>
                <td className="hide-mobile" colSpan={2} />
              </tr>
            ) : (
              items.map((item) => {
                const statusText = item.available ? "Missing" : "Not yet available";
                const tagClass = "tag tag--neutral";

                return (
                  <tr key={item.id}>
                    {isAdminOrManager && (
                      <td className="wanted-col-select">
                        <input
                          type="checkbox"
                          checked={!!selection.get(item.id)}
                          onChange={() => handleRowCheck(item.id)}
                          aria-label={`Select ${item.name}`}
                        />
                      </td>
                    )}
                    <td className="t">
                      <Link to={`/titles/${item.id}`}>{item.name}</Link>
                    </td>
                    <td className="wanted-secondary hide-mobile">{item.year ?? "—"}</td>
                    <td className="wanted-secondary hide-mobile">
                      {statusText === "Missing" ? (
                        <span className={tagClass}>{statusText}</span>
                      ) : (
                        <span>
                          <span className={tagClass}>{statusText}</span>
                          {!item.available && item.available_on && (
                            <span className="mute"> until {formatReleaseDate(item.available_on)}</span>
                          )}
                        </span>
                      )}
                    </td>
                    {isAdminOrManager && (
                      <td className="t wanted-col-action">
                        <button
                          className="btn btn--ghost"
                          disabled={autoSearchMutation.isPending}
                          onClick={() => handleAutoSearch(item.id)}
                        >
                          Search
                        </button>
                      </td>
                    )}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      )}
      {!query.isError && !query.isPending && (
        <Pager page={page} total={query.data?.total ?? 0} pageSize={PAGE_SIZE} onPage={setPage} />
      )}
    </section>
  );
}

/* ─── Episode panel ─── */

function EpisodePanel({
  role,
  allCount,
  bulkSearch,
  page,
  setPage,
  selection,
  setSelection,
}: {
  role: string | null;
  allCount: number;
  bulkSearch: ReturnType<typeof useBulkSearch>;
  page: number;
  setPage: (p: number) => void;
  selection: SelectionState;
  setSelection: (s: SelectionState) => void;
}) {
  const isAdminOrManager = role === "admin" || role === "manager";

  const query = useQuery<WantedEpisodeResponse>({
    queryKey: ["wanted", "episodes", page],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted/episodes?page=${page}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedEpisodeResponse>,
  });

  const items = query.data?.items ?? [];
  const ids = items.map((i) => i.episode_id);
  const pageSelected = allOnPageSelected(selection, ids);

  function handleHeaderCheck() {
    setSelection(selectAll(selection, ids));
  }

  function handleRowCheck(episodeId: number) {
    setSelection(toggleSelection(selection, episodeId));
  }

  function handleSearchEpisode(ep: WantedEpisode) {
    bulkSearch.search({ episode_ids: [ep.episode_id] });
  }

  return (
    <section className="panel" aria-labelledby="wanted-episodes-title">
      <h2 id="wanted-episodes-title">
        Episodes <small>{query.data?.total ?? 0} missing</small>
      </h2>
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof Error
            ? query.error.message
            : "Couldn't load the wanted list."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <table className="wanted-table">
          <thead>
            <tr>
              {isAdminOrManager && (
                <th className="wanted-col-select">
                  <input
                    type="checkbox"
                    checked={pageSelected}
                    onChange={handleHeaderCheck}
                    aria-label="Select all on this page"
                  />
                </th>
              )}
              <th className="wanted-col-series hide-mobile">Series</th>
              <th className="wanted-col-episode">Episode</th>
              <th className="wanted-col-airdate hide-mobile">Air date</th>
              <th className="wanted-col-status hide-mobile">Status</th>
              {isAdminOrManager && (
                <th className="wanted-col-action">Action</th>
              )}
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={isAdminOrManager ? 3 : 1}>
                  {query.isPending ? "Loading…" : "No missing episodes."}
                </td>
                <td className="hide-mobile" colSpan={3} />
              </tr>
            ) : (
              items.map((ep) => {
                const statusText = ep.downloading ? "Downloading" : "Missing";
                const tagClass = ep.downloading ? "tag tag--warn" : "tag tag--neutral";

                return (
                  <tr key={ep.episode_id}>
                    {isAdminOrManager && (
                      <td className="wanted-col-select">
                        <input
                          type="checkbox"
                          checked={!!selection.get(ep.episode_id)}
                          onChange={() => handleRowCheck(ep.episode_id)}
                          aria-label={`Select ${ep.series_name} ${ep.label}`}
                        />
                      </td>
                    )}
                    <td className="t hide-mobile">
                      <Link to={`/titles/${ep.title_id}`}>{ep.series_name}</Link>
                    </td>
                    <td className="t wanted-col-episode">
                      <span className="title-cell">
                        <Link to={`/titles/${ep.title_id}`} className="wanted-ep-series">
                          {ep.series_name}
                        </Link>
                        <span className="episode-label">{ep.label}</span>
                        <span className="episode-name">{ep.name || "TBA"}</span>
                      </span>
                    </td>
                    <td className="wanted-secondary hide-mobile">
                      {ep.air_date ? formatReleaseDate(ep.air_date) : "TBA"}
                    </td>
                    <td className="wanted-secondary hide-mobile">
                      <span className={tagClass}>{statusText}</span>
                    </td>
                    {isAdminOrManager && (
                      <td className="t wanted-col-action">
                        <button
                          className="btn btn--ghost"
                          disabled={bulkSearch.isPending}
                          onClick={() => handleSearchEpisode(ep)}
                        >
                          Search
                        </button>
                      </td>
                    )}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      )}
      {!query.isError && !query.isPending && (
        <Pager page={page} total={query.data?.total ?? 0} pageSize={PAGE_SIZE} onPage={setPage} />
      )}
    </section>
  );
}

/* ─── Missing Tab ─── */

export function MissingTab({
  role,
}: {
  role: string | null;
}) {
  const [moviePage, setMoviePage] = useState(1);
  const [episodePage, setEpisodePage] = useState(1);
  const [movieSelection, setMovieSelection] = useState<SelectionState>(
    () => new Map(),
  );
  const [episodeSelection, setEpisodeSelection] = useState<SelectionState>(
    () => new Map(),
  );
  const isManager = role === "admin" || role === "manager";

  const bulkSearch = useBulkSearch(role);

  const movieQuery = useQuery<WantedResponse>({
    queryKey: ["wanted", "movies", moviePage],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted?page=${moviePage}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedResponse>,
  });

  const episodeQuery = useQuery<WantedEpisodeResponse>({
    queryKey: ["wanted", "episodes", episodePage],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted/episodes?page=${episodePage}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedEpisodeResponse>,
  });

  const allMissing =
    (movieQuery.data?.total ?? 0) + (episodeQuery.data?.total ?? 0);

  function handleSearchAll() {
    bulkSearch.search({ all_missing: true });
  }

  function handleSearchSelected() {
    const movieIds = getSelectedIds(movieSelection);
    const episodeIds = getSelectedIds(episodeSelection);
    bulkSearch.search({ movie_ids: movieIds, episode_ids: episodeIds }, () => {
      setMovieSelection(new Map());
      setEpisodeSelection(new Map());
    });
  }

  return (
    <div>
      <BulkToolbar
        selectedCount={countSelected(movieSelection) + countSelected(episodeSelection)}
        allCount={allMissing}
        onSearchAll={handleSearchAll}
        onSearchSelected={handleSearchSelected}
        status={bulkSearch.status}
        isPending={bulkSearch.isPending}
        isManager={isManager}
        label="missing"
      />
      <MoviePanel
        role={role}
        allCount={allMissing}
        bulkSearch={bulkSearch}
        page={moviePage}
        setPage={setMoviePage}
        selection={movieSelection}
        setSelection={setMovieSelection}
      />
      <EpisodePanel
        role={role}
        allCount={allMissing}
        bulkSearch={bulkSearch}
        page={episodePage}
        setPage={setEpisodePage}
        selection={episodeSelection}
        setSelection={setEpisodeSelection}
      />
    </div>
  );
}
