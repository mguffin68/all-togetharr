import { useSearchParams, Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { canRequest } from "../roles";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";

interface TitleItem {
  id: number;
  type: string;
  name: string;
  year?: number | null;
  poster_path: string | null;
  status: string;
}

interface TitlesResponse {
  items: TitleItem[];
  total: number;
  page: number;
  page_size: number;
}

interface TmdbItem {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year?: number | null;
  poster_path: string | null;
  in_library: boolean;
  title_id: number | null;
}

export default function SearchPage({ role }: { role?: string | null }) {
  const [searchParams] = useSearchParams();
  const q = searchParams.get("q") ?? "";

  const titlesQuery = useQuery<TitlesResponse>({
    queryKey: ["search-library", q],
    queryFn: async () => {
      return fetchApi(
        `/api/v1/titles?q=${encodeURIComponent(q)}&page_size=20`,
      ) as Promise<TitlesResponse>;
    },
    enabled: !!q,
  });

  const tmdbQuery = useQuery({
    queryKey: ["search-tmdb", q],
    queryFn: async () => {
      return fetchApi(
        `/api/v1/search/metadata?query=${encodeURIComponent(q)}`,
      ) as Promise<TmdbItem[]>;
    },
    enabled: !!q && canRequest(role),
  });

  const metaLine = (item: TitleItem) => {
    const parts: string[] = [];
    if (item.year != null) parts.push(String(item.year));
    parts.push(item.type === "movie" ? "Movie" : "Series");
    return parts.join(" \u00B7 ");
  };

  return (
    <div className="search-page">
      <h2>
        Search{" "}
        {q && (
          <span>
            &quot;
            <span className="mute">{q}</span>
            &quot;
          </span>
        )}
      </h2>

      {!q && (
        <p className="panel-off">Type in the search box and press Enter.</p>
      )}

      {q && (
        <>
          {/* Library section */}
          <section className="panel" aria-labelledby="library-heading">
            <h2 id="library-heading">
              In your library
              {titlesQuery.data ? (
                <small>
                  {titlesQuery.data.total === 1
                    ? "1 title"
                    : `${titlesQuery.data.total} titles`}
                </small>
              ) : null}
            </h2>
            {titlesQuery.isPending && (
              <p className="panel-off">Searching your library…</p>
            )}
            {titlesQuery.isError && (
              <p className="panel-error">
                Couldn&apos;t search your library.{" "}
                <button
                  className="retry-btn"
                  onClick={() => titlesQuery.refetch()}
                >
                  Retry
                </button>
              </p>
            )}
            {titlesQuery.isSuccess && titlesQuery.data.items.length === 0 && (
              <p className="panel-off">
                Nothing in your library matches.
              </p>
            )}
            {titlesQuery.isSuccess && titlesQuery.data.items.length > 0 && (
              <table>
                <thead>
                  <tr>
                    <th>Title</th>
                    <th className="hide-mobile">Type</th>
                  </tr>
                </thead>
                <tbody>
                  {titlesQuery.data.items.map((item) => (
                    <tr key={item.id}>
                      <td className="t">
                        <Link to={`/titles/${item.id}`}>{item.name}</Link>
                        {item.year ? <i>{item.year}</i> : null}
                      </td>
                      <td className="mute hide-mobile">
                        {metaLine(item)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          {/* TMDB section */}
          {canRequest(role) &&
            !(tmdbQuery.error instanceof ApiError && tmdbQuery.error.status === 403) && (
            <section className="panel" aria-labelledby="tmdb-heading">
              <h2 id="tmdb-heading">From TMDB</h2>
              {tmdbQuery.isPending && (
                <p className="panel-off">Searching TMDB…</p>
              )}
              {tmdbQuery.isError &&
                (isTmdbKeyMissing(tmdbQuery.error) ? (
                  <TmdbKeyNeeded role={role} />
                ) : (
                  <p className="panel-error">
                    {(tmdbQuery.error as ApiError)?.message ??
                      "Couldn&apos;t search TMDB."}{" "}
                    <button
                      className="retry-btn"
                      onClick={() => tmdbQuery.refetch()}
                    >
                      Retry
                    </button>
                  </p>
                ))}
              {tmdbQuery.isSuccess &&
                tmdbQuery.data.length === 0 && (
                  <p className="panel-off">Nothing found on TMDB.</p>
                )}
              {tmdbQuery.isSuccess &&
                tmdbQuery.data.length > 0 && (
                  <div className="posters discover-posters">
                    {tmdbQuery.data.map((item) => (
                      <figure key={`${item.type}-${item.tmdb_id}`}>
                        <Link
                          to={
                            item.in_library && item.title_id != null
                              ? `/titles/${item.title_id}`
                              : `/discover/${item.type}/${item.tmdb_id}`
                          }
                        >
                          {item.poster_path ? (
                            <img
                              src={`https://image.tmdb.org/t/p/w185${item.poster_path}`}
                              alt=""
                              className="poster"
                              loading="lazy"
                            />
                          ) : (
                            <div className="poster poster-nope">
                              <span>{item.name}</span>
                            </div>
                          )}
                        </Link>
                        <figcaption>{item.name}</figcaption>
                        <p className="library-poster-meta mute">
                          {item.year && `${item.year} `}
                          {item.type === "movie" ? "Movie" : "Series"}
                          {item.in_library && (
                            <span> · <span className="tag tag--neutral">In library</span></span>
                          )}
                        </p>
                      </figure>
                    ))}
                  </div>
                )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
