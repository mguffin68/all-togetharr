import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { ApiError, fetchApi } from "../api";
import { CloseIcon, SearchIcon } from "../components/icons";
import PhoneLibraryCard from "./PhoneLibraryCard";
import PhoneLibraryTitleSheet from "./PhoneLibraryTitleSheet";
import {
  PAGE_SIZE,
  parseLibraryPage,
  parseLibraryStatus,
  parseLibraryType,
  type LibraryStatusFilter,
  type LibraryTypeFilter,
  type PhoneLibraryListResponse,
  type PhoneLibraryTitle,
} from "./phoneLibrary";

interface PhoneLibraryViewProps {
  role?: string | null;
}

const TYPE_OPTIONS: { value: LibraryTypeFilter; label: string }[] = [
  { value: "", label: "All" },
  { value: "movie", label: "Movies" },
  { value: "series", label: "Series" },
];

const STATUS_OPTIONS: { value: LibraryStatusFilter; label: string }[] = [
  { value: "", label: "All" },
  { value: "available", label: "Available" },
  { value: "downloading", label: "Downloading" },
  { value: "missing", label: "Missing" },
  { value: "requested", label: "Requested" },
];

function safeScrollToTop() {
  try {
    window.scrollTo?.({ top: 0 });
  } catch {
    // jsdom does not implement window.scrollTo
  }
}

export default function PhoneLibraryView({ role: _role }: PhoneLibraryViewProps) {
  const [searchParams, setSearchParams] = useSearchParams();

  const urlQ = (searchParams.get("q") ?? "").trim();
  const typeFilter = parseLibraryType(searchParams.get("type"));
  const statusFilter = parseLibraryStatus(searchParams.get("status"));
  const page = parseLibraryPage(searchParams.get("page"));

  const [inputValue, setInputValue] = useState(urlQ);
  const [selectedTitle, setSelectedTitle] = useState<PhoneLibraryTitle | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const lastTriggerRef = useRef<HTMLButtonElement | null>(null);

  const urlQRef = useRef(urlQ);
  urlQRef.current = urlQ;
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const cancelDebounce = useCallback(() => {
    if (debounceTimerRef.current !== null) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
  }, []);

  // Keep input in sync when URL query changes via navigation or Reset.
  const prevUrlQRef = useRef(urlQ);
  useEffect(() => {
    if (prevUrlQRef.current !== urlQ) {
      prevUrlQRef.current = urlQ;
      setInputValue(urlQ);
    }
  }, [urlQ]);

  const updateParams = useCallback(
    (
      updates: {
        q?: string;
        type?: LibraryTypeFilter;
        status?: LibraryStatusFilter;
        page?: number;
      },
      replace = false,
    ) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (updates.q !== undefined) {
            const trimmed = updates.q.trim();
            if (trimmed) next.set("q", trimmed);
            else next.delete("q");
          }
          if (updates.type !== undefined) {
            if (updates.type) next.set("type", updates.type);
            else next.delete("type");
          }
          if (updates.status !== undefined) {
            if (updates.status) next.set("status", updates.status);
            else next.delete("status");
          }
          if (updates.page !== undefined) {
            if (updates.page > 1) next.set("page", String(updates.page));
            else next.delete("page");
          }
          return next;
        },
        { replace },
      );
    },
    [setSearchParams],
  );

  // Debounced search update (300ms). Never mutates URL on mount.
  useEffect(() => {
    cancelDebounce();
    const trimmed = inputValue.trim();
    if (trimmed === urlQRef.current) return undefined;
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      if (trimmed !== urlQRef.current) {
        updateParams({ q: trimmed, page: 1 }, true);
      }
    }, 300);
    return cancelDebounce;
  }, [inputValue, updateParams, cancelDebounce]);

  const apiParams = new URLSearchParams({
    page: String(page),
    page_size: String(PAGE_SIZE),
    sort: "name",
    order: "asc",
  });
  if (typeFilter) apiParams.set("type", typeFilter);
  if (statusFilter) apiParams.set("status", statusFilter);
  if (urlQ) apiParams.set("q", urlQ);

  const listQuery = useQuery<PhoneLibraryListResponse>({
    queryKey: ["phone-library", page, typeFilter, statusFilter, urlQ],
    queryFn: () =>
      fetchApi(`/api/v1/titles?${apiParams.toString()}`) as Promise<PhoneLibraryListResponse>,
    placeholderData: keepPreviousData,
  });

  const total = listQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Clamp out-of-range page only after fresh data for this query has loaded.
  useEffect(() => {
    if (!listQuery.data || listQuery.isPlaceholderData || listQuery.isError) return;
    if (page > totalPages) {
      updateParams({ page: totalPages }, true);
    }
  }, [listQuery.data, listQuery.isPlaceholderData, listQuery.isError, page, totalPages, updateParams]);

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    cancelDebounce();
    const trimmed = inputValue.trim();
    if (trimmed === urlQ && page === 1) return;
    updateParams({ q: trimmed, page: 1 });
  };

  const handleClearSearch = () => {
    cancelDebounce();
    setInputValue("");
    if (urlQ) {
      updateParams({ q: "", page: 1 });
    }
    searchInputRef.current?.focus();
  };

  const handleTypeChange = (nextType: LibraryTypeFilter) => {
    if (nextType === typeFilter) return;
    updateParams({ type: nextType, page: 1 });
  };

  const handleStatusChange = (nextStatus: LibraryStatusFilter) => {
    if (nextStatus === statusFilter) return;
    updateParams({ status: nextStatus, page: 1 });
  };

  const handleResetFilters = () => {
    cancelDebounce();
    setInputValue("");
    updateParams({ q: "", type: "", status: "", page: 1 });
  };

  const handlePageChange = (nextPage: number) => {
    const clamped = Math.max(1, Math.min(totalPages, nextPage));
    if (clamped === page) return;
    updateParams({ page: clamped });
    safeScrollToTop();
  };

  const handleSelectTitle = useCallback(
    (item: PhoneLibraryTitle, trigger: HTMLButtonElement) => {
      lastTriggerRef.current = trigger;
      setSelectedTitle(item);
    },
    [],
  );

  const handleCloseSheet = useCallback(() => {
    setSelectedTitle(null);
  }, []);

  const hasFilters = Boolean(urlQ || typeFilter || statusFilter);
  const items = listQuery.data?.items ?? [];

  const renderPagination = (position: "top" | "bottom") => {
    if (totalPages <= 1 || !listQuery.data) return null;
    return (
      <nav
        className={`phone-pagination phone-pagination--${position}`}
        aria-label={`Library pages (${position})`}
      >
        <button
          type="button"
          className="phone-btn phone-btn--ghost phone-pagination-btn"
          disabled={page <= 1}
          onClick={() => handlePageChange(page - 1)}
        >
          Previous
        </button>
        <span className="phone-pagination-status">
          Page {Math.min(page, totalPages)} of {totalPages}
        </span>
        <button
          type="button"
          className="phone-btn phone-btn--ghost phone-pagination-btn"
          disabled={page >= totalPages}
          onClick={() => handlePageChange(page + 1)}
        >
          Next
        </button>
      </nav>
    );
  };

  return (
    <div className="phone-library">
      <h2 id="phone-library-heading" className="sr-only">
        Library
      </h2>

      <div className="phone-library-controls">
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
              aria-label="Search library"
              placeholder="Search library"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
            />
            {(inputValue.length > 0 || urlQ.length > 0) && (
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

        <div
          className="phone-segmented phone-segmented--3"
          role="group"
          aria-label="Media type"
        >
          {TYPE_OPTIONS.map((opt) => {
            const active = typeFilter === opt.value;
            return (
              <button
                key={opt.label}
                type="button"
                className={`phone-segmented-btn${active ? " phone-segmented-btn--active" : ""}`}
                aria-pressed={active}
                onClick={() => handleTypeChange(opt.value)}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <div className="phone-filter-row">
          <div
            className="phone-filter-chips"
            role="group"
            aria-label="Status filter"
          >
            {STATUS_OPTIONS.map((opt) => {
              const active = statusFilter === opt.value;
              return (
                <button
                  key={opt.label}
                  type="button"
                  className={`phone-filter-chip${active ? " phone-filter-chip--active" : ""}`}
                  aria-pressed={active}
                  onClick={() => handleStatusChange(opt.value)}
                >
                  {opt.label}
                </button>
              );
            })}
            {hasFilters && (
              <button
                type="button"
                className="phone-filter-reset"
                onClick={handleResetFilters}
              >
                Reset
              </button>
            )}
          </div>
        </div>
      </div>

      <section
        className="phone-panel phone-library-results"
        aria-labelledby="phone-library-heading"
      >
        <div className="phone-panel-head phone-library-results-head">
          <span className="phone-panel-title">Titles</span>
          {listQuery.data && (
            <span className="phone-library-count">{total.toLocaleString()}</span>
          )}
        </div>

        {renderPagination("top")}

        {listQuery.isPending ? (
          <div className="phone-poster-grid" aria-busy="true">
            <span className="sr-only">Loading library…</span>
            {[0, 1, 2, 3, 4, 5].map((idx) => (
              <div key={idx} className="phone-poster-skeleton" aria-hidden="true">
                <div className="phone-poster-skeleton-frame" />
                <div className="phone-poster-skeleton-line" />
                <div className="phone-poster-skeleton-line phone-poster-skeleton-line--short" />
              </div>
            ))}
          </div>
        ) : listQuery.isError ? (
          <div className="phone-library-state" role="alert">
            <p className="phone-error">
              {listQuery.error instanceof ApiError
                ? listQuery.error.message
                : "Couldn't load library."}
            </p>
            <button
              type="button"
              className="phone-btn phone-btn--ghost phone-btn--inline"
              onClick={() => void listQuery.refetch()}
            >
              Retry
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="phone-library-state">
            <p className="phone-hint">
              {hasFilters
                ? "No titles match these filters."
                : "Your library is empty."}
            </p>
            {hasFilters && (
              <button
                type="button"
                className="phone-btn phone-btn--ghost phone-btn--inline"
                onClick={handleResetFilters}
              >
                Clear filters
              </button>
            )}
          </div>
        ) : (
          <div className="phone-poster-grid">
            {items.map((item) => (
              <PhoneLibraryCard
                key={item.id}
                item={item}
                onSelect={handleSelectTitle}
              />
            ))}
          </div>
        )}

        {renderPagination("bottom")}
      </section>

      <PhoneLibraryTitleSheet
        seed={selectedTitle}
        onClose={handleCloseSheet}
        triggerRef={lastTriggerRef}
      />
    </div>
  );
}
