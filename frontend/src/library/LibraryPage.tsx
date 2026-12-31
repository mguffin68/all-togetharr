import { useEffect } from "react";
import { useLocation, useSearchParams, Link } from "react-router";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { fetchApi } from "../api";
import StageCell from "../home/StageCell";
import type { Stage } from "../home/stage";
import { EpisodeProgress, SeriesStatusBadge } from "./SeriesCardBits";

const VALID_TYPES = ["", "movie", "series"];
const VALID_STATUSES = ["", "requested", "approved", "searching", "downloading", "importing", "available"];
const VALID_SORTS = ["name", "year", "added_at"];
const VALID_VIEWS = ["posters", "list"];
const VALID_PAGE_SIZES = [25, 50, 100, 0];
const SORT_ORDER: Record<string, "asc" | "desc"> = {
  name: "asc",
  year: "asc",
  added_at: "desc",
};

interface TitleItem {
  id: number;
  type: string;
  tmdb_id: number | null;
  tvdb_id: number | null;
  imdb_id: string | null;
  name: string;
  year?: number | null;
  overview: string | null;
  poster_path: string | null;
  poster_url: string | null;
  status: string;
  monitored: boolean;
  tags: string[];
  added_at: string;
  series_status?: string | null;
  episode_count?: number | null;
  episode_file_count?: number | null;
}

interface TitlesResponse {
  items: TitleItem[];
  total: number;
  page: number;
  page_size: number;
}

/** A page of titles, with the filters it was asked for. */
interface TitlesPage extends TitlesResponse {
  filters: string;
}

function parsePage(raw: string | null): number {
  if (!raw) return 1;
  const n = Number(raw);
  return Number.isInteger(n) && n >= 1 ? n : 1;
}

function getStoredView(): "posters" | "list" | null {
  try {
    const v = localStorage.getItem("library.view");
    if (v === "list" || v === "posters") return v;
  } catch { /* storage unavailable */ }
  return null;
}

function parsePageSize(raw: string | null): number | null {
  if (!raw) return null;
  const n = Number(raw);
  return VALID_PAGE_SIZES.includes(n) ? n : null;
}

function getStoredPageSize(): number | null {
  try {
    const v = localStorage.getItem("library.page_size");
    if (!v) return null;
    const n = Number(v);
    return VALID_PAGE_SIZES.includes(n) ? n : null;
  } catch { /* storage unavailable */ }
  return null;
}

export default function LibraryPage({ role }: { role?: string | null }) {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();

  const rawType = searchParams.get("type");
  const rawStatus = searchParams.get("status");
  const rawQ = searchParams.get("q");
  const rawPage = searchParams.get("page");
  const rawSort = searchParams.get("sort");
  const rawView = searchParams.get("view");
  const rawPageSize = searchParams.get("page_size");

  const type = VALID_TYPES.includes(rawType ?? "") ? (rawType ?? "") : "";
  const status = VALID_STATUSES.includes(rawStatus ?? "") ? (rawStatus ?? "") : "";
  const q = rawQ ?? "";
  const page = parsePage(rawPage);
  const sort = VALID_SORTS.includes(rawSort ?? "") ? (rawSort ?? "name") : "name";

  let view: "posters" | "list";
  if (rawView === "list" || rawView === "posters") {
    view = rawView;
  } else {
    const stored = getStoredView();
    view = stored ?? "posters";
  }

  // URL beats localStorage; invalid values fall back to the stored one, else 50.
  const pageSize = parsePageSize(rawPageSize) ?? getStoredPageSize() ?? 50;

  // Page, sort and page size do not change how many titles there are.
  const filters = JSON.stringify([type, status, q]);

  const query = useQuery<TitlesPage>({
    queryKey: ["titles", { type, status, q, page, sort, pageSize }],
    queryFn: async () => {
      const qs = new URLSearchParams();
      qs.set("page", String(page));
      qs.set("page_size", String(pageSize));
      qs.set("sort", sort);
      qs.set("order", SORT_ORDER[sort]);
      if (type) qs.set("type", type);
      if (status) qs.set("status", status);
      if (q) qs.set("q", q);
      const list = (await fetchApi("/api/v1/titles?" + qs.toString())) as TitlesResponse;
      return { ...list, filters };
    },
    placeholderData: keepPreviousData,
  });

  // True while the screen still shows the browser's address, i.e. no earlier
  // action is waiting to be drawn. Then the rendered count and page belong to
  // this address; otherwise they describe a list that is about to be replaced.
  function screenIsCurrent() {
    return window.location.pathname === location.pathname && window.location.search === location.search;
  }

  // The router draws an action a moment later, so a quick second action starts
  // from the address the browser has by then, not from the one on screen.
  function pushParams(change: (next: URLSearchParams) => void) {
    if (window.location.pathname !== location.pathname) return; // already leaving
    const current = new URLSearchParams(window.location.search);
    const next = new URLSearchParams(current);
    change(next);
    // The stored page size can change later, so the entry being left keeps the
    // size it was shown with. Otherwise Back would show other titles there.
    if (parsePageSize(current.get("page_size")) === null) {
      current.set("page_size", String(pageSize));
      setSearchParams(current, { replace: true });
    }
    setSearchParams(next);
  }

  function updateParam(key: string, value: string | null) {
    pushParams((next) => {
      if (value) {
        next.set(key, value);
      } else {
        next.delete(key);
      }
      next.delete("page");
    });
  }

  function setView(nextView: "posters" | "list") {
    try {
      localStorage.setItem("library.view", nextView);
    } catch { /* storage unavailable */ }
    pushParams((next) => {
      if (nextView === "posters") {
        next.delete("view");
      } else {
        next.set("view", "list");
      }
    });
  }

  function handleTypeChange(e: React.ChangeEvent<HTMLSelectElement>) {
    updateParam("type", e.target.value || null);
  }

  function handleStatusChange(e: React.ChangeEvent<HTMLSelectElement>) {
    updateParam("status", e.target.value || null);
  }

  function handleSortChange(e: React.ChangeEvent<HTMLSelectElement>) {
    updateParam("sort", e.target.value === "name" ? null : e.target.value);
  }

  function handleSearchSubmit(e: React.FormEvent) {
    e.preventDefault();
    const form = e.currentTarget;
    const input = form.querySelector<HTMLInputElement>('input[name="q"]');
    updateParam("q", input?.value?.trim() ?? null);
  }

  function handlePageChange(delta: number) {
    // Compared before pushParams changes the address. If an earlier action is
    // not on screen yet, the count is not this page's, so treat it as unknown.
    const screenCurrent = screenIsCurrent();
    pushParams((next) => {
      const target = Math.max(1, parsePage(next.get("page")) + delta);
      next.set("page", String(countIsKnown && screenCurrent ? Math.min(target, totalPages) : target));
    });
  }

  function handlePageSizeChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const value = e.target.value;
    try {
      localStorage.setItem("library.page_size", value);
    } catch { /* storage unavailable */ }
    pushParams((next) => {
      next.set("page_size", value);
      next.delete("page");
    });
  }

  function clearFilters() {
    pushParams((next) => {
      next.delete("type");
      next.delete("status");
      next.delete("q");
      next.delete("page");
    });
  }

  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;
  // All (page_size=0) is a single page in the UI, regardless of the echoed response.
  const totalPages = pageSize === 0 ? 1 : Math.max(1, Math.ceil(total / pageSize));
  // False while a list with other filters is still on screen: its count is not this one's.
  const countIsKnown = query.data?.filters === filters;
  const hasFilters = Boolean(type || status || q);
  const isAdmin = role === "admin";
  const isManagerOrAdmin = role === "manager" || role === "admin";
  // Read by libraryReturn, so the title's page can come back to this view.
  const titleState = { librarySearch: searchParams.toString() };

  // If the page in the URL is past the end once data arrives, land on the last
  // valid page instead of showing an empty panel. The previous list, shown while
  // this one loads, says nothing about where this one ends.
  useEffect(() => {
    if (!query.data || query.isPlaceholderData) return;
    // An action is on its way to the screen; its own list decides.
    if (!screenIsCurrent()) return;
    if (page > totalPages) {
      const next = new URLSearchParams(searchParams);
      next.set("page", String(totalPages));
      setSearchParams(next, { replace: true });
    }
  }, [query.data, query.isPlaceholderData, page, totalPages, location.pathname, location.search, searchParams, setSearchParams]);

  function metaLine(item: TitleItem) {
    const parts: string[] = [];
    if (item.year != null) parts.push(String(item.year));
    parts.push(item.type === "movie" ? "Movie" : "Series");
    return parts.join(" \u00B7 ");
  }

  function renderPagination() {
    if (totalPages <= 1) return null;
    return (
      <div
        role="group"
        aria-label="Pagination"
        className="flex flex-wrap items-center justify-end gap-2"
        style={{ padding: "10px 14px" }}
      >
        {totalPages > 1 && (
          <>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => handlePageChange(-1)}
              disabled={page <= 1}
            >
              Previous
            </button>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => handlePageChange(1)}
              disabled={countIsKnown && page >= totalPages}
            >
              Next
            </button>
            <span className="mute" style={{ fontSize: "13px" }}>
              Page {page}{countIsKnown ? ` of ${totalPages}` : ""}
            </span>
          </>
        )}
      </div>
    );
  }

  function renderPageSizeControl() {
    return (
      <label className="flex items-center gap-2 library-page-size" style={{ fontSize: "13px" }}>
        <span className="mute library-page-size-label">Titles per page</span>
        <select
          aria-label="Titles per page"
          value={String(pageSize)}
          onChange={handlePageSizeChange}
          className="settings-field library-page-size-select"
        >
          <option value="25">25</option>
          <option value="50">50</option>
          <option value="100">100</option>
          <option value="0">All</option>
        </select>
      </label>
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-end gap-2 mb-5">
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium">Type</span>
          <select
            name="type"
            value={type}
            onChange={handleTypeChange}
            className="settings-field"
            style={{ width: 150 }}
          >
            <option value="">All types</option>
            <option value="movie">Movies</option>
            <option value="series">Series</option>
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium">Status</span>
          <select
            name="status"
            value={status}
            onChange={handleStatusChange}
            className="settings-field"
            style={{ width: 160 }}
          >
            <option value="">All statuses</option>
            <option value="requested">Requested</option>
            <option value="approved">Approved</option>
            <option value="searching">Searching</option>
            <option value="downloading">Downloading</option>
            <option value="importing">Importing</option>
            <option value="available">Available</option>
          </select>
        </label>
        <form onSubmit={handleSearchSubmit} className="flex flex-col gap-1">
          <label htmlFor="search" className="text-sm font-medium">Search</label>
          <input
            id="search"
            name="q"
            type="search"
            defaultValue={q}
            key={q}
            placeholder="Search titles..."
            className="settings-field"
            style={{ width: 240 }}
          />
        </form>
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium">Sort</span>
          <select
            name="sort"
            value={sort}
            onChange={handleSortChange}
            className="settings-field"
            style={{ width: 170 }}
          >
            <option value="name">Name</option>
            <option value="year">Year</option>
            <option value="added_at">Recently added</option>
          </select>
        </label>
        <div role="group" aria-label="View" className="flex view-toggle">
          <button
            type="button"
            className={`btn${view === "posters" ? " btn--primary" : ""}`}
            aria-pressed={view === "posters"}
            onClick={() => setView("posters")}
          >
            Posters
          </button>
          <button
            type="button"
            className={`btn${view === "list" ? " btn--primary" : ""}`}
            aria-pressed={view === "list"}
            onClick={() => setView("list")}
          >
            List
          </button>
        </div>
        {isManagerOrAdmin && (
          <div className="flex flex-wrap gap-2 ml-auto">
            <Link to="/movies/add" className="btn btn--primary">Add movie</Link>
            <Link to="/series/add" className="btn">Add series</Link>
            {isAdmin && (
              <>
                <Link to="/movies/import" className="btn">Import movies</Link>
                <Link to="/series/import" className="btn">Import series</Link>
              </>
            )}
          </div>
        )}
        {role === "requester" && (
          <div className="flex flex-wrap gap-2 ml-auto">
            <Link to="/movies/add" className="btn btn--primary">Request movie</Link>
            <Link to="/series/add" className="btn">Request series</Link>
          </div>
        )}
      </div>

      <section className="panel" aria-labelledby="library-title">
        <h2 id="library-title" aria-label="Library">
          Library
          {query.data ? <small>{total === 1 ? "1 title" : `${total} titles`}</small> : null}
          {query.data && total > 0 ? renderPageSizeControl() : null}
        </h2>
        {query.data && total > 0 ? renderPagination() : null}
        {/* No items but a total: this page is past the end and the last page is on its
            way — unless the reload failed, then the error with Retry shows below. */}
        {query.isPending || (total > 0 && items.length === 0 && !query.isError) ? (
          view === "posters" ? (
            <div className="posters library-posters">
              {Array.from({ length: 12 }).map((_, i) => (
                <figure key={i}>
                  <div className="poster skeleton" />
                  <figcaption className="skeleton" />
                </figure>
              ))}
            </div>
          ) : (
            <table>
              <tbody>
                <tr>
                  <td className="panel-off" colSpan={4}>Loading...</td>
                </tr>
              </tbody>
            </table>
          )
        ) : query.isError ? (
          <p role="alert" className="panel-error">
            Couldn&apos;t load the library.{" "}
            <button className="retry-btn" onClick={() => query.refetch()}>
              Retry
            </button>
          </p>
        ) : items.length === 0 ? (
          hasFilters ? (
            <div className="panel-off">
              <p>No titles match these filters.</p>
              <button className="btn btn--sm" onClick={clearFilters}>
                Clear filters
              </button>
            </div>
          ) : (
            <div className="panel-off">
              <p>
                Your library is empty.{" "}
                {isManagerOrAdmin && (
                  <Link to="/movies/add" className="link">Add a movie</Link>
                )}
                {isAdmin && (
                  <>
                    , or <Link to="/movies/import" className="link">import the folders you already have</Link>
                  </>
                )}
                .
              </p>
            </div>
          )
        ) : view === "posters" ? (
          <div className="posters library-posters">
            {items.map((item) => (
              <figure key={item.id}>
                <Link to={`/titles/${item.id}`} state={titleState} aria-label={item.name}>
                  {item.poster_url ? (
                    <img
                      src={item.poster_url}
                      alt=""
                      className="poster"
                      loading="lazy"
                    />
                  ) : (
                    <div className="poster poster-nope">
                      <span>{item.name}</span>
                    </div>
                  )}
                  {item.type === "series" ? <SeriesStatusBadge status={item.series_status} /> : null}
                </Link>
                {item.type === "series" && item.episode_count != null ? (
                  <EpisodeProgress
                    status={item.series_status}
                    total={item.episode_count}
                    files={item.episode_file_count ?? 0}
                  />
                ) : null}
                <figcaption>{item.name}</figcaption>
                <p className="library-poster-meta mute">{metaLine(item)}</p>
                {item.status !== "available" && (
                  <StageCell stage={item.status as Stage} />
                )}
              </figure>
            ))}
          </div>
        ) : (
          <>
            <table>
              <thead>
                <tr>
                  <th>Title</th>
                  <th style={{ width: "150px" }}>Status</th>
                  <th className="hide-mobile" style={{ width: "110px" }}>Type</th>
                  <th className="hide-mobile" style={{ width: "110px" }}>Added</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td className="t">
                      <Link to={`/titles/${item.id}`} state={titleState}>{item.name}</Link>
                      {item.year ? <i>{item.year}</i> : null}
                    </td>
                    <td>
                      <StageCell stage={item.status as Stage} />
                    </td>
                    <td className="mute hide-mobile">{item.type === "movie" ? "Movie" : "Series"}</td>
                    <td className="mute hide-mobile">{new Date(item.added_at).toLocaleDateString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
        {query.data && total > 0 ? renderPagination() : null}
      </section>
    </div>
  );
}
