import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import type { UIEvent } from "react";
import {
  mergeDiscoverPages,
  useDiscoverRow,
  useDiscoverRowPages,
  type DiscoverRowId,
} from "./useDiscover";
import StageCell from "../home/StageCell";
import type { Stage } from "../home/stage";
import { RailNav, useRailScroll } from "../components/RailNav";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";

export function DiscoverPoster({
  item,
  href,
  inLibraryLabel,
}: {
  item: {
    tmdb_id: number;
    type: "movie" | "series";
    name: string;
    poster_path: string | null;
    in_library: { title_id: number; stage: Stage } | null;
    requested?: boolean;
  };
  href: string;
  inLibraryLabel?: string;
}) {
  return (
    <figure>
      <Link to={href} className="discover-poster-link" aria-label={item.name}>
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
        <span
          className={`poster-type poster-type--${item.type}`}
          aria-hidden="true"
        >
          {item.type === "movie" ? "Movie" : "Series"}
        </span>
      </Link>
      <figcaption>
        {item.name}
        {item.in_library ? (
          <StageCell stage={item.in_library.stage} />
        ) : item.requested ? (
          <p className="library-poster-meta mute">Requested</p>
        ) : inLibraryLabel ? (
          <p className="library-poster-meta mute">{inLibraryLabel}</p>
        ) : null}
      </figcaption>
    </figure>
  );
}

export default function DiscoverRowPanel({
  row,
  title,
  paged = false,
}: {
  row: DiscoverRowId;
  title: string;
  paged?: boolean;
}) {
  const single = useDiscoverRow(row, { enabled: !paged });
  const pages = useDiscoverRowPages(row, { enabled: paged });
  const isPending = paged ? pages.isPending : single.isPending;
  const isError = paged ? pages.isError && !pages.data : single.isError;
  const queryError = paged ? pages.error : single.error;
  const items = paged
    ? mergeDiscoverPages(pages.data?.pages)
    : (single.data?.items ?? []);
  const queryClient = useQueryClient();
  const rail = useRailScroll({ enabled: paged, itemCount: items.length });

  function onRailScroll(e: UIEvent<HTMLDivElement>) {
    const el = e.currentTarget;
    rail.updateEdges();
    const nearEnd = el.scrollLeft + el.clientWidth >= el.scrollWidth - 300;
    if (
      nearEnd &&
      pages.hasNextPage &&
      !pages.isFetchingNextPage &&
      !pages.isFetchNextPageError
    ) {
      void pages.fetchNextPage();
    }
  }

  function onForward() {
    if (rail.atEnd && pages.hasNextPage && !pages.isFetchingNextPage) {
      void pages.fetchNextPage();
    } else {
      rail.slide(1);
    }
  }

  const forwardDisabled = rail.atEnd && !pages.hasNextPage;

  if (isPending) {
    return (
      <section className="panel panel-discover-row">
        <h2>{title}</h2>
        <div className="posters discover-posters">
          {Array.from({ length: 8 }).map((_, i) => (
            <figure key={i}>
              <div className="poster skeleton" />
              <figcaption className="skeleton" />
            </figure>
          ))}
        </div>
      </section>
    );
  }

  if (isError) {
    if (isTmdbKeyMissing(queryError)) {
      return (
        <section className="panel panel-discover-row">
          <h2>{title}</h2>
          <TmdbKeyNeeded discover />
        </section>
      );
    }
    return (
      <section className="panel panel-discover-row">
        <h2>{title}</h2>
        <p className="panel-error">
          Couldn&apos;t load {title.toLowerCase()}.{" "}
          <button
            className="retry-btn"
            onClick={() =>
              queryClient.invalidateQueries({ queryKey: ["discover", row] })
            }
          >
            Retry
          </button>
        </p>
      </section>
    );
  }

  if (items.length === 0) {
    return (
      <section className="panel panel-discover-row">
        <h2>{title}</h2>
        <p className="panel-off">Nothing here right now.</p>
      </section>
    );
  }

  return (
    <section className="panel panel-discover-row">
      {paged ? (
        <div className="discover-row-head">
          <h2>
            <Link to={`/discover/${row}`} className="discover-row-link">
              <span>{title}</span>
              <span className="discover-row-link-icon" aria-hidden="true">➜</span>
            </Link>
          </h2>
          <RailNav
            label={title}
            backDisabled={rail.atStart}
            forwardDisabled={forwardDisabled}
            onBack={() => rail.slide(-1)}
            onForward={onForward}
          />
        </div>
      ) : (
        <h2>{title}</h2>
      )}
      <div
        className={`posters discover-posters${paged ? " discover-rail" : ""}`}
        ref={rail.railRef}
        onScroll={paged ? onRailScroll : undefined}
      >
        {items.map((item) => {
          const to = item.in_library
            ? `/titles/${item.in_library.title_id}`
            : `/discover/${item.type}/${item.tmdb_id}`;
          return (
            <DiscoverPoster key={`${item.type}-${item.tmdb_id}`} item={item} href={to} />
          );
        })}
        {paged && (pages.isFetchingNextPage || pages.isFetchNextPageError) ? (
          <div className="discover-rail-end">
            {pages.isFetchingNextPage ? (
              <span className="mute">Loading…</span>
            ) : (
              <>
                <span className="panel-error">Couldn&apos;t load more.</span>
                <button
                  type="button"
                  className="retry-btn"
                  onClick={() => void pages.fetchNextPage()}
                >
                  Try again
                </button>
              </>
            )}
          </div>
        ) : null}
      </div>
    </section>
  );
}