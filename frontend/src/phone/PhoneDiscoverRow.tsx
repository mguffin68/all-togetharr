import { useEffect, useRef, type UIEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  mergeDiscoverPages,
  useDiscoverRowPages,
  type DiscoverRowId,
} from "../discover/useDiscover";
import PhonePosterCard from "./PhonePosterCard";
import { discoverItemToSeed, type PhoneSheetSeed } from "./phonePoster";
import { tmdbFailureText } from "./PhoneTmdbNotice";

interface PhoneDiscoverRowProps {
  row: DiscoverRowId;
  title: string;
  onSelect: (item: PhoneSheetSeed, trigger: HTMLButtonElement) => void;
}

export default function PhoneDiscoverRow({
  row,
  title,
  onSelect,
}: PhoneDiscoverRowProps) {
  const queryClient = useQueryClient();
  const pages = useDiscoverRowPages(row);
  const railRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  const items = mergeDiscoverPages(pages.data?.pages);
  const failureReason = tmdbFailureText(pages.error);
  const headingId = `phone-discover-row-${row}`;

  const handleScroll = (e: UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    const nearEnd = el.scrollLeft + el.clientWidth >= el.scrollWidth - 300;
    if (
      nearEnd &&
      pages.hasNextPage &&
      !pages.isFetchingNextPage &&
      !pages.isFetchNextPageError
    ) {
      void pages.fetchNextPage();
    }
  };

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || typeof IntersectionObserver === "undefined" || !pages.hasNextPage) {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (
          entry?.isIntersecting &&
          pages.hasNextPage &&
          !pages.isFetchingNextPage &&
          !pages.isFetchNextPageError
        ) {
          void pages.fetchNextPage();
        }
      },
      { root: railRef.current, rootMargin: "0px 240px 0px 0px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [
    pages.hasNextPage,
    pages.isFetchingNextPage,
    pages.isFetchNextPageError,
    pages.fetchNextPage,
  ]);

  const handleRetry = () => {
    void queryClient.invalidateQueries({ queryKey: ["discover", row] });
  };

  return (
    <section
      className="phone-panel phone-discover-row"
      aria-labelledby={headingId}
    >
      <div className="phone-panel-head">
        <h3 id={headingId} className="phone-panel-title">
          {title}
        </h3>
      </div>

      {pages.isPending ? (
        <div className="phone-poster-rail" aria-busy="true">
          <span className="sr-only">Loading {title}…</span>
          {[0, 1, 2].map((idx) => (
            <div
              key={idx}
              className="phone-poster-skeleton phone-poster-rail-card"
              aria-hidden="true"
            >
              <div className="phone-poster-skeleton-frame" />
              <div className="phone-poster-skeleton-line" />
              <div className="phone-poster-skeleton-line phone-poster-skeleton-line--short" />
            </div>
          ))}
        </div>
      ) : pages.isError && items.length === 0 ? (
        <div className="phone-discover-row-state" role="alert">
          <p className="phone-error">Couldn&apos;t load {title.toLowerCase()}.</p>
          {failureReason && <p className="phone-hint">{failureReason}</p>}
          <button
            type="button"
            className="phone-btn phone-btn--ghost phone-btn--inline"
            onClick={handleRetry}
          >
            Retry
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="phone-discover-row-state">
          <p className="phone-hint">Nothing here right now.</p>
        </div>
      ) : (
        <div
          ref={railRef}
          className="phone-poster-rail"
          onScroll={handleScroll}
        >
          {items.map((item) => (
            <PhonePosterCard
              key={`${item.type}-${item.tmdb_id}`}
              item={discoverItemToSeed(item)}
              onSelect={onSelect}
              className="phone-poster-rail-card"
            />
          ))}
          <div ref={sentinelRef} className="phone-rail-sentinel" aria-hidden="true" />
          {(pages.isFetchingNextPage || pages.isFetchNextPageError) && (
            <div className="phone-rail-end">
              {pages.isFetchingNextPage ? (
                <p className="phone-hint">Loading…</p>
              ) : (
                <>
                  <p className="phone-error">Couldn&apos;t load more.</p>
                  <button
                    type="button"
                    className="phone-btn phone-btn--ghost"
                    onClick={() => void pages.fetchNextPage()}
                  >
                    Try again
                  </button>
                </>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
