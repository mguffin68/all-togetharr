import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { CloseIcon, SearchIcon } from "../components/icons";
import { DISCOVER_ROWS, useDiscoverRowPages } from "../discover/useDiscover";
import { canRequest } from "../roles";
import PhoneDiscoverRow from "./PhoneDiscoverRow";
import PhonePosterCard from "./PhonePosterCard";
import PhoneTitleSheet from "./PhoneTitleSheet";
import PhoneTmdbNotice, {
  isTmdbKeyMissing,
  tmdbFailureText,
} from "./PhoneTmdbNotice";
import {
  searchItemToSeed,
  type PhoneSheetSeed,
  type SearchMetadataItem,
} from "./phonePoster";

interface PhoneDiscoverViewProps {
  role?: string | null;
}

export default function PhoneDiscoverView({ role }: PhoneDiscoverViewProps) {
  const queryClient = useQueryClient();
  const canSearch = canRequest(role);
  const [inputValue, setInputValue] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [selectedTitle, setSelectedTitle] = useState<PhoneSheetSeed | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const lastTriggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!canSearch) return undefined;
    const trimmed = inputValue.trim();
    if (!trimmed) {
      setSubmittedQuery("");
      return undefined;
    }
    if (trimmed.length < 2) {
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setSubmittedQuery(trimmed);
    }, 350);
    return () => window.clearTimeout(timer);
  }, [inputValue, canSearch]);

  const isSearching = canSearch && submittedQuery.length > 0;

  const searchQuery = useQuery<SearchMetadataItem[]>({
    queryKey: ["discover-search", submittedQuery],
    queryFn: () =>
      fetchApi(
        `/api/v1/search/metadata?query=${encodeURIComponent(submittedQuery)}`,
      ) as Promise<SearchMetadataItem[]>,
    enabled: isSearching,
  });

  // DISCOVER_ROWS is constant, so this hook order never changes. These hooks share
  // the row query keys with PhoneDiscoverRow, so no requests are loaded twice.
  const rowQueries = DISCOVER_ROWS.map((row) => useDiscoverRowPages(row.id));

  const keyMissing =
    rowQueries.some((q) => isTmdbKeyMissing(q.error)) ||
    isTmdbKeyMissing(searchQuery.error);

  // The panel replaces whatever had focus (search box or Retry button), so move
  // focus to its heading without stealing focus from an open title sheet.
  useEffect(() => {
    if (keyMissing && document.activeElement === document.body) {
      headingRef.current?.focus();
    }
  }, [keyMissing]);

  const handleRetry = () => {
    // Focus the heading now so a failed Retry keeps focus on the notice even if
    // the panel stays mounted; the effect above handles a panel that remounts.
    headingRef.current?.focus();
    void queryClient.invalidateQueries({ queryKey: ["discover"] });
    void queryClient.invalidateQueries({ queryKey: ["discover-search"] });
  };

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!canSearch) return;
    const trimmed = inputValue.trim();
    if (!trimmed) {
      setSubmittedQuery("");
      return;
    }
    setSubmittedQuery(trimmed);
  };

  const handleClearSearch = () => {
    setInputValue("");
    setSubmittedQuery("");
    searchInputRef.current?.focus();
  };

  const handleSelectTitle = useCallback(
    (item: PhoneSheetSeed, trigger: HTMLButtonElement) => {
      lastTriggerRef.current = trigger;
      setSelectedTitle(item);
    },
    [],
  );

  const handleCloseSheet = useCallback(() => {
    setSelectedTitle(null);
  }, []);

  const searchItems = searchQuery.data ?? [];

  return (
    <div className="phone-discover">
      <h2 id="phone-discover-heading" className="sr-only">
        Discover
      </h2>

      {canSearch && !keyMissing && (
        <form
          className="phone-search-form"
          role="search"
          onSubmit={handleSearchSubmit}
        >
          <div className="phone-search-bar">
            <input
              ref={searchInputRef}
              type="search"
              enterKeyHint="search"
              className="phone-input phone-search-input"
              aria-label="Search movies and series"
              placeholder="Search movies and series"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
            />
            {(inputValue.length > 0 || submittedQuery.length > 0) && (
              <button
                type="button"
                className="phone-icon-btn phone-icon-btn--surface phone-search-clear"
                aria-label="Clear search"
                onClick={handleClearSearch}
              >
                <CloseIcon size={18} />
              </button>
            )}
            <button
              type="submit"
              className="phone-btn phone-btn--primary phone-search-submit"
              aria-label="Search"
            >
              <SearchIcon size={18} />
            </button>
          </div>
        </form>
      )}

      {keyMissing ? (
        <section className="phone-panel" aria-labelledby="phone-tmdb-key-heading">
          <div className="phone-panel-head">
            <h3
              id="phone-tmdb-key-heading"
              ref={headingRef}
              tabIndex={-1}
              style={{ outline: "none" }}
              className="phone-panel-title"
            >
              TMDB key needed
            </h3>
          </div>
          <div className="phone-panel-body">
            <PhoneTmdbNotice role={role} discover onRetry={handleRetry} />
          </div>
        </section>
      ) : isSearching ? (
        <section
          className="phone-panel phone-search-results"
          aria-labelledby="phone-search-results-heading"
        >
          <div className="phone-panel-head">
            <h3 id="phone-search-results-heading" className="phone-panel-title">
              Search results
            </h3>
          </div>

          {searchQuery.isPending ? (
            <div className="phone-poster-grid" aria-busy="true">
              <span className="sr-only">Searching…</span>
              {[0, 1, 2, 3].map((idx) => (
                <div key={idx} className="phone-poster-skeleton" aria-hidden="true">
                  <div className="phone-poster-skeleton-frame" />
                  <div className="phone-poster-skeleton-line" />
                  <div className="phone-poster-skeleton-line phone-poster-skeleton-line--short" />
                </div>
              ))}
            </div>
          ) : searchQuery.isError ? (
            <div className="phone-discover-row-state" role="alert">
              <p className="phone-error">
                {tmdbFailureText(searchQuery.error) ??
                  (searchQuery.error instanceof ApiError
                    ? searchQuery.error.message
                    : "Couldn't search titles.")}
              </p>
              <button
                type="button"
                className="phone-btn phone-btn--ghost phone-btn--inline"
                onClick={() => void searchQuery.refetch()}
              >
                Retry
              </button>
            </div>
          ) : searchItems.length === 0 ? (
            <div className="phone-discover-row-state">
              <p className="phone-hint">
                No results for &ldquo;{submittedQuery}&rdquo;.
              </p>
            </div>
          ) : (
            <div className="phone-poster-grid">
              {searchItems.map((item) => (
                <PhonePosterCard
                  key={`${item.type}-${item.tmdb_id}`}
                  item={searchItemToSeed(item)}
                  onSelect={handleSelectTitle}
                />
              ))}
            </div>
          )}
        </section>
      ) : (
        <div className="phone-discover-rows">
          {DISCOVER_ROWS.map((row) => (
            <PhoneDiscoverRow
              key={row.id}
              row={row.id}
              title={row.title}
              onSelect={handleSelectTitle}
            />
          ))}
        </div>
      )}

      <PhoneTitleSheet
        seed={selectedTitle}
        role={role}
        onClose={handleCloseSheet}
        triggerRef={lastTriggerRef}
      />
    </div>
  );
}
