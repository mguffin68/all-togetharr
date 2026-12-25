import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  );
}

export interface ArtworkImage {
  source: string;
  url: string;
  thumb_url: string;
  proxy_thumb_url: string;
  proxy_url: string;
  lang: string | null;
  likes: number;
  width: number | null;
  height: number | null;
}

export interface ArtworkCurrent {
  poster_url: string | null;
  backdrop_url: string | null;
  poster_overridden: boolean;
  backdrop_overridden: boolean;
}

export interface ArtworkResponse {
  posters: ArtworkImage[];
  backgrounds: ArtworkImage[];
  current: ArtworkCurrent;
}

export interface ArtworkPickerDialogProps {
  titleId: string;
  kind: "poster" | "background";
  onClose: () => void;
}

/** Decode the original URL from a proxy URL ("/api/v1/images?src=...&size=..."). */
function originalUrl(proxyUrl: string | null): string | null {
  if (!proxyUrl) return null;
  try {
    const url = new URL(proxyUrl, "http://localhost");
    return url.searchParams.get("src");
  } catch {
    return null;
  }
}

/** The TMDB file path inside a proxy/image URL, or null for non-TMDB URLs. */
function tmdbPath(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    if (parsed.hostname !== "image.tmdb.org") return null;
    const match = parsed.pathname.match(/^\/t\/p\/[^/]+\/(.+)$/);
    return match ? match[1] : null;
  } catch {
    return null;
  }
}

function isCurrentItem(item: ArtworkImage, currentProxyUrl: string | null): boolean {
  if (!currentProxyUrl) return false;
  if (item.proxy_thumb_url === currentProxyUrl) return true;
  if (item.proxy_url === currentProxyUrl) return true;
  const src = originalUrl(currentProxyUrl);
  if (!src) return false;
  if (item.url === src || item.thumb_url === src) return true;
  const path = tmdbPath(src);
  if (path && (tmdbPath(item.url) === path || tmdbPath(item.thumb_url) === path)) return true;
  return false;
}

function langLabel(lang: string | null): string {
  return lang ?? "No text";
}

export default function ArtworkPickerDialog({
  titleId,
  kind,
  onClose,
}: ArtworkPickerDialogProps) {
  const qc = useQueryClient();
  const [langFilter, setLangFilter] = useState<string>("all");
  const [errorDetail, setErrorDetail] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  const query = useQuery<ArtworkResponse>({
    queryKey: ["artwork", titleId],
    queryFn: () => fetchApi(`/api/v1/titles/${titleId}/artwork`) as Promise<ArtworkResponse>,
  });

  const data = query.data;
  const items = data ? (kind === "poster" ? data.posters : data.backgrounds) : [];
  const currentProxyUrl = data
    ? kind === "poster"
      ? data.current.poster_url
      : data.current.backdrop_url
    : null;
  const overridden = data
    ? kind === "poster"
      ? data.current.poster_overridden
      : data.current.backdrop_overridden
    : false;

  const langs = Array.from(new Set(items.map((i) => i.lang))).sort((a, b) => {
    if (a === null && b === null) return 0;
    if (a === null) return 1;
    if (b === null) return -1;
    return a.localeCompare(b);
  });

  const filtered = items
    .filter((i) =>
      langFilter === "all"
        ? true
        : langFilter === "none"
          ? i.lang === null
          : i.lang === langFilter,
    )
    .sort((a, b) => b.likes - a.likes);

  // Focus management for aria-modal: remember the opener, move focus into
  // the dialog, and restore focus to the opener when the dialog unmounts.
  useLayoutEffect(() => {
    const active = document.activeElement;
    if (active instanceof HTMLElement && active !== document.body) {
      openerRef.current = active;
    }
    const dialog = dialogRef.current;
    if (dialog) {
      getFocusable(dialog)[0]?.focus();
    }
    return () => {
      openerRef.current?.focus();
    };
  }, []);

  const handleTabTrap = useCallback((e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Tab") return;
    const items = getFocusable(e.currentTarget);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement as HTMLElement | null;
    if (e.shiftKey) {
      if (active === first || !e.currentTarget.contains(active)) {
        e.preventDefault();
        last.focus();
      }
    } else if (active === last || !e.currentTarget.contains(active)) {
      e.preventDefault();
      first.focus();
    }
  }, []);

  const invalidate = useCallback(() => {
    qc.invalidateQueries({ queryKey: ["title", titleId] });
    qc.invalidateQueries({ queryKey: ["titles"] });
    qc.invalidateQueries({ queryKey: ["recently-added"] });
    qc.invalidateQueries({ queryKey: ["artwork", titleId] });
  }, [qc, titleId]);

  const saveMut = useMutation({
    mutationFn: (url: string | null) =>
      fetchApi(`/api/v1/titles/${titleId}/artwork`, {
        method: "PUT",
        body: JSON.stringify(kind === "poster" ? { poster_url: url } : { backdrop_url: url }),
      }),
    onSuccess: () => {
      invalidate();
      onClose();
    },
    onError: (err) => {
      setErrorDetail(err instanceof ApiError ? err.message : "Couldn't save the artwork.");
    },
  });

  const handleSelect = useCallback(
    (item: ArtworkImage) => {
      if (saveMut.isPending) return;
      setErrorDetail("");
      saveMut.mutate(item.url);
    },
    [saveMut],
  );

  const handleReset = useCallback(() => {
    if (saveMut.isPending) return;
    setErrorDetail("");
    saveMut.mutate(null);
  }, [saveMut]);

  const handleCancel = useCallback(() => {
    onClose();
  }, [onClose]);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") handleCancel();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [handleCancel]);

  const title = kind === "poster" ? "Change poster" : "Change background";

  return (
    <div
      className="artwork-picker-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) handleCancel();
      }}
      role="presentation"
    >
      <div
        ref={dialogRef}
        className="artwork-picker"
        role="dialog"
        aria-modal="true"
        aria-labelledby="artwork-picker-title"
        onKeyDown={handleTabTrap}
      >
        <h3 id="artwork-picker-title">{title}</h3>

        {query.isPending ? (
          <p className="artwork-picker-loading">Loading artwork…</p>
        ) : query.isError ? (
          <p className="artwork-picker-error" role="alert">
            Couldn&apos;t load artwork.{" "}
            <button className="retry-btn" onClick={() => query.refetch()}>Retry</button>
          </p>
        ) : items.length === 0 ? (
          <p className="artwork-picker-empty">
            No artwork found. Add a fanart.tv key in Settings for more choices.
          </p>
        ) : (
          <>
            <div className="artwork-picker-filters" role="group" aria-label="Language">
              <button
                type="button"
                className={`btn btn--sm${langFilter === "all" ? " btn--primary" : ""}`}
                aria-pressed={langFilter === "all"}
                onClick={() => setLangFilter("all")}
              >
                All
              </button>
              {langs.map((lang) => (
                <button
                  key={lang ?? "none"}
                  type="button"
                  className={`btn btn--sm${langFilter === (lang ?? "none") ? " btn--primary" : ""}`}
                  aria-pressed={langFilter === (lang ?? "none")}
                  onClick={() => setLangFilter(lang ?? "none")}
                >
                  {langLabel(lang)}
                </button>
              ))}
            </div>
            <div className="artwork-picker-grid" data-kind={kind}>
              {filtered.map((item) => {
                const current = isCurrentItem(item, currentProxyUrl);
                return (
                  <button
                    key={item.url}
                    type="button"
                    className={`artwork-picker-item${current ? " artwork-picker-item--current" : ""}`}
                    data-kind={kind}
                    onClick={() => handleSelect(item)}
                    disabled={saveMut.isPending}
                    aria-label={`${item.source === "fanart" ? "fanart.tv" : "TMDB"} ${kind === "poster" ? "poster" : "background"}${item.lang ? `, ${item.lang}` : ""}`}
                  >
                    <img
                      src={item.proxy_thumb_url}
                      alt=""
                      loading="lazy"
                      className="artwork-picker-img"
                    />
                    {current && (
                      <span className="artwork-picker-check" aria-hidden="true">✓</span>
                    )}
                    <span className="artwork-picker-source">
                      {item.source === "fanart" ? "fanart.tv" : "TMDB"}
                    </span>
                  </button>
                );
              })}
            </div>
          </>
        )}

        {errorDetail && (
          <p className="artwork-picker-error" role="alert">
            {errorDetail}
          </p>
        )}

        <div className="artwork-picker-actions">
          <button
            type="button"
            className="btn btn--ghost"
            onClick={handleReset}
            disabled={!overridden || saveMut.isPending}
          >
            Reset to default
          </button>
          <button
            type="button"
            className="btn"
            onClick={handleCancel}
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
