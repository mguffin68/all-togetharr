import { useEffect, useRef, useState, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { CloseIcon, ExternalLinkIcon } from "../components/icons";
import { countryName } from "../countryName";
import { relativeTime } from "../format";
import StageCell from "../home/StageCell";
import { stageLabel } from "../home/stage";
import { EpisodeProgress, seriesStatusLabel } from "../library/SeriesCardBits";
import { useMediaServerName } from "../mediaServer";
import {
  clampDownloadProgress,
  formatActivityLabel,
  formatDownloadPercent,
  libraryPosterUrl,
  resolvePlayInJellyfin,
  type PhoneLibraryTitle,
  type PhoneLibraryTitleDetail,
} from "./phoneLibrary";

interface PhoneLibraryTitleSheetProps {
  seed: PhoneLibraryTitle | null;
  onClose: () => void;
  triggerRef: RefObject<HTMLButtonElement | null>;
}

export default function PhoneLibraryTitleSheet({
  seed,
  onClose,
  triggerRef,
}: PhoneLibraryTitleSheetProps) {
  const serverName = useMediaServerName();
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const wasOpenRef = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const isOpen = seed !== null;

  const detailQuery = useQuery<PhoneLibraryTitleDetail>({
    queryKey: ["phone-library-title", seed?.id ?? 0],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${seed?.id}`) as Promise<PhoneLibraryTitleDetail>,
    enabled: seed !== null,
    refetchInterval: (query) => {
      if (!seed) return false;
      const data = query.state.data;
      const liveStatus = data?.status ?? seed.status;
      if (liveStatus === "downloading" || data?.latest_activity?.kind === "downloading") {
        return 5000;
      }
      return false;
    },
  });

  const detail = seed && detailQuery.data?.id === seed.id ? detailQuery.data : undefined;

  const posterUrl = seed
    ? libraryPosterUrl(
        detail ? detail.poster_url : seed.poster_url,
        detail ? detail.poster_path : seed.poster_path,
      )
    : null;

  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [posterUrl]);

  useEffect(() => {
    if (!isOpen) {
      if (wasOpenRef.current) {
        wasOpenRef.current = false;
        triggerRef.current?.focus();
      }
      return undefined;
    }

    if (!wasOpenRef.current) {
      wasOpenRef.current = true;
      closeButtonRef.current?.focus();
    }

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onCloseRef.current();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [isOpen, triggerRef]);

  if (!seed) return null;

  const titleName = detail?.name ?? seed.name;
  const year = detail?.year ?? seed.year;
  const titleType = detail?.type ?? seed.type;
  const typeLabel = titleType === "movie" ? "Movie" : "Series";
  const seriesStateLabel =
    titleType === "series" ? seriesStatusLabel(detail?.series_status ?? seed.series_status) : null;
  const rawCountry = detail?.origin_country ?? seed.origin_country;
  const country = rawCountry ? countryName(rawCountry) : "";
  const metaText = [year != null ? String(year) : "", typeLabel, seriesStateLabel ?? "", country]
    .filter(Boolean)
    .join(" · ");

  const liveStatus = detail?.status ?? seed.status;
  const overview = (detail?.overview ?? seed.overview ?? "").trim();

  // TitleDetailResponse currently leaves episode_count/episode_file_count null; prefer detail and fall back to list seed.
  const episodeCount = detail?.episode_count ?? seed.episode_count;
  const episodeFileCount = detail?.episode_file_count ?? seed.episode_file_count ?? 0;
  const showSeriesProgress = titleType === "series" && episodeCount != null;

  const activity = detail?.latest_activity ?? null;
  const activityLabel = activity ? formatActivityLabel(activity.kind, activity.state) : null;
  const activityProgress = activity ? clampDownloadProgress(activity.progress) : null;
  const activityPercent = activity ? formatDownloadPercent(activity.progress) : null;
  const activityPctNum = activityProgress !== null ? Math.round(activityProgress * 100) : null;

  const playLink = resolvePlayInJellyfin(seed, detail, serverName ?? "Jellyfin");

  return (
    <div className="phone-sheet-backdrop" role="presentation" onClick={onClose}>
      <div
        className="phone-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="phone-library-sheet-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="phone-sheet-head">
          <span className="phone-sheet-type-label">{typeLabel.toUpperCase()}</span>
          <button
            ref={closeButtonRef}
            type="button"
            className="phone-icon-btn phone-icon-btn--surface"
            aria-label="Close title details"
            onClick={onClose}
          >
            <CloseIcon size={20} />
          </button>
        </div>

        <div className="phone-sheet-body">
          <div className="phone-sheet-hero">
            <div className="phone-sheet-poster-frame">
              {posterUrl && !imgFailed ? (
                <img
                  key={posterUrl}
                  src={posterUrl}
                  alt=""
                  className="phone-poster-img"
                  onError={() => setImgFailed(true)}
                />
              ) : (
                <div className="phone-poster-fallback" aria-hidden="true">
                  <span className="phone-poster-fallback-title">{titleName}</span>
                </div>
              )}
            </div>

            <div className="phone-sheet-hero-text">
              <h2 id="phone-library-sheet-title" className="phone-sheet-title">
                {titleName}
              </h2>
              {metaText && <div className="phone-sheet-meta">{metaText}</div>}
              <div className="phone-sheet-stage">
                <StageCell stage={liveStatus} />
              </div>
              {showSeriesProgress && (
                <div className="phone-library-sheet-progress">
                  <EpisodeProgress
                    status={detail?.series_status ?? seed.series_status}
                    total={episodeCount ?? 0}
                    files={episodeFileCount}
                  />
                </div>
              )}
            </div>
          </div>

          <section className="phone-activity" aria-labelledby="phone-activity-heading">
            <div className="phone-activity-head">
              <h3 id="phone-activity-heading" className="phone-activity-heading">
                Latest activity
              </h3>
            </div>
            <div className="phone-activity-body">
              {detailQuery.isError ? (
                <div className="phone-activity-error" role="alert">
                  <p className="phone-error">
                    {detailQuery.error instanceof ApiError
                      ? detailQuery.error.message
                      : "Couldn't load latest activity."}
                  </p>
                  <button
                    type="button"
                    className="phone-btn phone-btn--ghost phone-btn--inline"
                    onClick={() => void detailQuery.refetch()}
                  >
                    Retry
                  </button>
                </div>
              ) : detailQuery.isPending && !activity ? (
                <div className="phone-activity-row">
                  <span className="phone-activity-label">Loading activity…</span>
                </div>
              ) : activity && activityLabel ? (
                <>
                  <div className="phone-activity-row">
                    <span className="phone-activity-main">
                      <span className="phone-activity-label">{activityLabel}</span>
                      {activity.episode_label && (
                        <span className="phone-activity-ep">{activity.episode_label}</span>
                      )}
                    </span>
                    <span className="phone-activity-time">{relativeTime(activity.at)}</span>
                  </div>
                  {activityPercent !== null && activityPctNum !== null && (
                    <div className="phone-activity-progress">
                      <div
                        className="phone-activity-meter"
                        role="progressbar"
                        aria-label="Download progress"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={activityPctNum}
                      >
                        <div
                          className="phone-activity-meter-fill"
                          style={{ width: `${activityPctNum}%` }}
                        />
                      </div>
                      <span className="phone-activity-pct">{activityPercent}</span>
                    </div>
                  )}
                </>
              ) : (
                <div className="phone-activity-row">
                  <span className="phone-activity-label">Added</span>
                  <span className="phone-activity-time">{relativeTime(seed.added_at)}</span>
                </div>
              )}
            </div>
          </section>

          <p className={overview ? "phone-sheet-overview" : "phone-hint"}>
            {overview || "No overview available."}
          </p>
        </div>

        <div className="phone-sheet-actions">
          {playLink ? (
            <a
              href={playLink.url}
              target="_blank"
              rel="noopener noreferrer"
              className="phone-btn phone-btn--primary phone-sheet-play"
            >
              <span>{playLink.label}</span>
              <ExternalLinkIcon size={16} />
            </a>
          ) : (
            <p className="phone-sheet-note">
              {serverName === null
                ? liveStatus === "available"
                  ? "Not linked to a media server yet."
                  : `${stageLabel(liveStatus)} — available once imported.`
                : liveStatus === "available"
                  ? `Not linked to ${serverName} yet.`
                  : `${stageLabel(liveStatus)} — available in ${serverName} once imported.`}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
