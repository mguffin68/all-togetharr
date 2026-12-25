import { useState } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "../api";
import {
  WantedCutoffMovie,
  WantedCutoffEpisode,
  WantedCutoffResponse,
  WantedCutoffEpisodeResponse,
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

/* ─── Cutoff Movie Panel ─── */

function CutoffMoviePanel({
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

  const query = useQuery<WantedCutoffResponse>({
    queryKey: ["wanted-cutoff", "movie", page],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted/cutoff?type=movie&page=${page}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedCutoffResponse>,
  });

  const items = query.data?.items ?? [];
  const ids = items.map((i) => i.title_id);
  const pageSelected = allOnPageSelected(selection, ids);

  function handleHeaderCheck() {
    setSelection(selectAll(selection, ids));
  }

  function handleRowCheck(titleId: number) {
    setSelection(toggleSelection(selection, titleId));
  }

  function handleSearchMovie(movie: WantedCutoffMovie) {
    bulkSearch.search({ movie_ids: [movie.title_id], upgrade: true });
  }

  return (
    <section className="panel" aria-labelledby="wanted-cutoff-movies-title">
      <h2 id="wanted-cutoff-movies-title">
        Movies <small>{query.data?.total ?? 0} below cutoff</small>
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
              <th className="wanted-col-quality">Quality</th>
              <th className="wanted-col-cutoff hide-mobile">Cutoff</th>
              <th className="wanted-col-status hide-mobile">Status</th>
              {isAdminOrManager && (
                <th className="wanted-col-action">Action</th>
              )}
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={isAdminOrManager ? 4 : 2}>
                  {query.isPending ? "Loading…" : "No movies below cutoff."}
                </td>
                <td className="hide-mobile" colSpan={2} />
              </tr>
            ) : (
              items.map((movie) => {
                const statusText = movie.downloading ? "Downloading" : "Missing";
                const tagClass = movie.downloading ? "tag tag--warn" : "tag tag--neutral";

                return (
                  <tr key={movie.title_id}>
                    {isAdminOrManager && (
                      <td className="wanted-col-select">
                        <input
                          type="checkbox"
                          checked={!!selection.get(movie.title_id)}
                          onChange={() => handleRowCheck(movie.title_id)}
                          aria-label={`Select ${movie.name}`}
                        />
                      </td>
                    )}
                    <td className="t">
                      <Link to={`/titles/${movie.title_id}`}>{movie.name}</Link>
                      <span className="mute"> ({movie.year ?? "—"})</span>
                    </td>
                    <td className="wanted-secondary">{movie.quality}</td>
                    <td className="wanted-secondary hide-mobile">{movie.cutoff}</td>
                    <td className="wanted-secondary hide-mobile">
                      <span className={tagClass}>{statusText}</span>
                    </td>
                    {isAdminOrManager && (
                      <td className="t wanted-col-action">
                        <button
                          className="btn btn--ghost"
                          disabled={bulkSearch.isPending}
                          onClick={() => handleSearchMovie(movie)}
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

/* ─── Cutoff Episode Panel ─── */

function CutoffEpisodePanel({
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

  const query = useQuery<WantedCutoffEpisodeResponse>({
    queryKey: ["wanted-cutoff", "episode", page],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted/cutoff?type=episode&page=${page}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedCutoffEpisodeResponse>,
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

  function handleSearchEpisode(ep: WantedCutoffEpisode) {
    bulkSearch.search({ episode_ids: [ep.episode_id], upgrade: true });
  }

  return (
    <section className="panel" aria-labelledby="wanted-cutoff-episodes-title">
      <h2 id="wanted-cutoff-episodes-title">
        Episodes <small>{query.data?.total ?? 0} below cutoff</small>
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
              <th className="wanted-col-quality">Quality</th>
              <th className="wanted-col-cutoff hide-mobile">Cutoff</th>
              {isAdminOrManager && (
                <th className="wanted-col-action">Action</th>
              )}
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={isAdminOrManager ? 4 : 2}>
                  {query.isPending ? "Loading…" : "No episodes below cutoff."}
                </td>
                <td className="hide-mobile" colSpan={2} />
              </tr>
            ) : (
              items.map((ep) => {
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
                    <td className="wanted-secondary">{ep.quality}</td>
                    <td className="wanted-secondary hide-mobile">{ep.cutoff}</td>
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

/* ─── Cutoff Tab ─── */

export function CutoffTab({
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

  const movieQuery = useQuery<WantedCutoffResponse>({
    queryKey: ["wanted-cutoff", "movie", moviePage],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted/cutoff?type=movie&page=${moviePage}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedCutoffResponse>,
  });

  const episodeQuery = useQuery<WantedCutoffEpisodeResponse>({
    queryKey: ["wanted-cutoff", "episode", episodePage],
    queryFn: () =>
      fetchApi(
        `/api/v1/wanted/cutoff?type=episode&page=${episodePage}&page_size=${PAGE_SIZE}`,
      ) as Promise<WantedCutoffEpisodeResponse>,
  });

  const bulkSearch = useBulkSearch(role);

  const allCutoff =
    (movieQuery.data?.total ?? 0) + (episodeQuery.data?.total ?? 0);

  function handleSearchAll() {
    bulkSearch.search({ all_cutoff_unmet: true });
  }

  function handleSearchSelected() {
    const movieIds = getSelectedIds(movieSelection);
    const episodeIds = getSelectedIds(episodeSelection);
    bulkSearch.search({ movie_ids: movieIds, episode_ids: episodeIds, upgrade: true }, () => {
      setMovieSelection(new Map());
      setEpisodeSelection(new Map());
    });
  }

  return (
    <div>
      <BulkToolbar
        selectedCount={countSelected(movieSelection) + countSelected(episodeSelection)}
        allCount={allCutoff}
        onSearchAll={handleSearchAll}
        onSearchSelected={handleSearchSelected}
        status={bulkSearch.status}
        isPending={bulkSearch.isPending}
        isManager={isManager}
        label="cutoff unmet"
      />
      <CutoffMoviePanel
        role={role}
        allCount={allCutoff}
        bulkSearch={bulkSearch}
        page={moviePage}
        setPage={setMoviePage}
        selection={movieSelection}
        setSelection={setMovieSelection}
      />
      <CutoffEpisodePanel
        role={role}
        allCount={allCutoff}
        bulkSearch={bulkSearch}
        page={episodePage}
        setPage={setEpisodePage}
        selection={episodeSelection}
        setSelection={setEpisodeSelection}
      />
    </div>
  );
}
