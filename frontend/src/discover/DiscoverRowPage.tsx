import { useEffect, useRef } from "react";
import { Link, useParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { DISCOVER_ROWS, mergeDiscoverPages, useDiscoverRowPages } from "./useDiscover";
import { DiscoverPoster } from "./DiscoverRowPanel";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";

export default function DiscoverRowPage({ role }: { role?: string | null }) {
  const { row } = useParams();
  const def = DISCOVER_ROWS.find((r) => r.id === row);
  const queryClient = useQueryClient();
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  const {
    data,
    error,
    isPending,
    isError,
    hasNextPage,
    fetchNextPage,
    isFetchingNextPage,
    isFetchNextPageError,
  } = useDiscoverRowPages(def?.id ?? "trending", { enabled: !!def });

  const items = mergeDiscoverPages(data?.pages);
  const count = items.length;

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || typeof IntersectionObserver === "undefined" || !hasNextPage) return;
    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[entries.length - 1];
        if (
          entry?.isIntersecting &&
          hasNextPage &&
          !isFetchingNextPage &&
          !isFetchNextPageError
        ) {
          void fetchNextPage();
        }
      },
      { rootMargin: "400px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, isFetchNextPageError, count, fetchNextPage]);

  if (!def) {
    return (
      <section className="panel">
        <p className="panel-off">
          Discover row not found. <Link to="/discover">Back to Discover</Link>
        </p>
      </section>
    );
  }

  const retry = () => {
    void queryClient.invalidateQueries({ queryKey: ["discover", def.id] });
  };

  const showFooter = Boolean(items.length) && (hasNextPage || isFetchingNextPage || isFetchNextPageError);

  return (
    <section className="panel panel-discover-page">
      <div className="discover-row-head">
        <h2>{def.title}</h2>
        <Link to="/discover" className="discover-page-back">All of Discover</Link>
      </div>
      {isPending ? (
        <div className="posters discover-grid">
          {Array.from({ length: 12 }, (_, i) => (
            <figure key={i}>
              <div className="poster skeleton" />
              <figcaption className="skeleton" />
            </figure>
          ))}
        </div>
      ) : isError && !data ? (
        isTmdbKeyMissing(error) ? (
          <TmdbKeyNeeded role={role} />
        ) : (
          <p className="panel-error">
            Couldn't load {def.title.toLowerCase()}.{" "}
            <button className="retry-btn" onClick={retry}>Retry</button>
          </p>
        )
      ) : items.length === 0 ? (
        <p className="panel-off">Nothing here right now.</p>
      ) : (
        <>
          <div className="posters discover-grid">
            {items.map((item) => (
              <DiscoverPoster
                key={`${item.type}-${item.tmdb_id}`}
                item={item}
                href={item.in_library ? `/titles/${item.in_library.title_id}` : `/discover/${item.type}/${item.tmdb_id}`}
              />
            ))}
          </div>
          {showFooter && (
            <div className="discover-grid-end">
              {isFetchingNextPage ? (
                <span className="mute">Loading…</span>
              ) : isFetchNextPageError ? (
                <>
                  <span className="panel-error">Couldn't load more.</span>{" "}
                  <button type="button" className="retry-btn" onClick={() => void fetchNextPage()}>Try again</button>
                </>
              ) : hasNextPage ? (
                <button type="button" className="btn btn--ghost" onClick={() => void fetchNextPage()}>Load more</button>
              ) : null}
            </div>
          )}
          {hasNextPage && (
            <div className="discover-grid-sentinel" ref={sentinelRef} aria-hidden="true" />
          )}
        </>
      )}
    </section>
  );
}