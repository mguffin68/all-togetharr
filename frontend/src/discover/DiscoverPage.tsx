import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import DiscoverRowPanel, { DiscoverPoster } from "./DiscoverRowPanel";
import { DISCOVER_ROWS, useDiscoverRowPages } from "./useDiscover";
import { fetchApi } from "../api";
import { canRequest } from "../roles";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";

interface SearchItem {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  year: number;
  overview: string;
  poster_path: string | null;
  in_library: boolean;
  title_id: number | null;
}

export default function DiscoverPage({ role }: { role: string | null }) {
  const [input, setInput] = useState("");
  const [submitted, setSubmitted] = useState("");
  const trending = useDiscoverRowPages("trending");

  const searchQuery = useQuery({
    queryKey: ["discover-search", submitted],
    queryFn: async () => {
      return fetchApi(`/api/v1/search/metadata?query=${encodeURIComponent(submitted)}`) as Promise<SearchItem[]>;
    },
    enabled: !!submitted,
  });

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = (e.currentTarget as HTMLFormElement).elements.namedItem("discover-search") as HTMLInputElement;
    const trimmed = q.value.trim();
    if (!trimmed) return;
    setSubmitted(trimmed);
  };

  const handleClear = () => {
    setInput("");
    setSubmitted("");
  };

  if (isTmdbKeyMissing(trending.error)) {
    return (
      <section className="panel">
        <TmdbKeyNeeded role={role} discover />
      </section>
    );
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-col gap-5">
      {canRequest(role) && (
        <form onSubmit={handleSearch} className="mt-0">
          <label htmlFor="discover-search" className="block text-sm font-medium">
            Search TMDB
          </label>
          <input
            id="discover-search"
            className="settings-field mt-1"
            placeholder="Search movies and series"
            value={input}
            onChange={(e) => setInput(e.target.value)}
          />
          <button type="submit" className="btn mt-2">
            Search
          </button>
          {submitted && (
            <button type="button" className="btn mt-2 ml-2" onClick={handleClear}>
              Clear
            </button>
          )}
        </form>
      )}

      {submitted && (
        <section className="panel">
          <h2>Results for &quot;{submitted}&quot;</h2>
          {searchQuery.isPending && (
            <p className="panel-off">Searching…</p>
          )}
          {searchQuery.isError && isTmdbKeyMissing(searchQuery.error) && (
            <TmdbKeyNeeded role={role} />
          )}
          {searchQuery.isError && !isTmdbKeyMissing(searchQuery.error) && (
            <p className="panel-error">
              Couldn&apos;t search TMDB.{" "}
              <button
                className="retry-btn"
                onClick={() => searchQuery.refetch()}
              >
                Retry
              </button>
            </p>
          )}
          {searchQuery.isSuccess && searchQuery.data.length === 0 && (
            <p className="panel-off">Nothing found for &quot;{submitted}&quot;.</p>
          )}
          {searchQuery.isSuccess && searchQuery.data.length > 0 && (
            <div className="posters discover-posters">
              {searchQuery.data.map((item) => (
                <DiscoverPoster
                  key={`${item.type}-${item.tmdb_id}`}
                  item={{
                    tmdb_id: item.tmdb_id,
                    type: item.type,
                    name: item.name,
                    poster_path: item.poster_path,
                    in_library: null,
                  }}
                  href={
                    item.in_library && item.title_id != null
                      ? `/titles/${item.title_id}`
                      : `/discover/${item.type}/${item.tmdb_id}`
                  }
                  inLibraryLabel={item.in_library ? "In library" : undefined}
                />
              ))}
            </div>
          )}
        </section>
      )}

      {DISCOVER_ROWS.map((r) => (
        <DiscoverRowPanel key={r.id} row={r.id} title={r.title} paged />
      ))}
    </div>
  );
}
