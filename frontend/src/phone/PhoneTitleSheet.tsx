import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { CloseIcon, StarIcon } from "../components/icons";
import { countryName } from "../countryName";
import { useTitlePreview } from "../discover/useDiscover";
import StageCell from "../home/StageCell";
import { stageLabel, type Stage } from "../home/stage";
import { canRequest } from "../roles";
import { usePageUser } from "../session";
import {
  formatVoteAverage,
  phonePosterProxyUrl,
  resolveDiscoverStatus,
  type PhoneSheetSeed,
} from "./phonePoster";
import PhoneTmdbNotice, {
  isTmdbKeyMissing,
  tmdbFailureText,
  tmdbKeyText,
  PhoneTmdbKeyLink,
} from "./PhoneTmdbNotice";

interface RequestApiResponse {
  request?: {
    status?: string;
    stage?: Stage;
  } | null;
  already_available?: boolean;
}

interface RequestPayload {
  tmdb_id: number;
  type: "movie" | "series";
  seasons?: number[];
}

interface PhoneTitleSheetProps {
  seed: PhoneSheetSeed | null;
  role: string | null | undefined;
  onClose: () => void;
  triggerRef: RefObject<HTMLButtonElement | null>;
}

const EMPTY_SEASONS = new Set<number>();

export default function PhoneTitleSheet({
  seed,
  role,
  onClose,
  triggerRef,
}: PhoneTitleSheetProps) {
  const queryClient = useQueryClient();
  const pageUser = usePageUser();
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const wasOpenRef = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const isOpen = seed !== null;
  const seedKey = seed ? `${seed.type}:${seed.tmdb_id}` : "";
  const activeSeedKeyRef = useRef(seedKey);
  activeSeedKeyRef.current = seedKey;

  const previewQuery = useTitlePreview(seed ? seed.type : "", seed ? seed.tmdb_id : 0);
  const preview = seed ? previewQuery.data : undefined;

  const posterUrl = seed
    ? phonePosterProxyUrl(preview ? preview.poster_path : seed.poster_path)
    : null;

  const [imgFailed, setImgFailed] = useState(false);
  const [requestResult, setRequestResult] = useState<{ stage: Stage; message: string } | null>(null);
  const [requestError, setRequestError] = useState<{
    error: unknown;
    missingKey: boolean;
  } | null>(null);
  const [uncheckedState, setUncheckedState] = useState<{
    key: string | null;
    set: Set<number>;
  }>({ key: null, set: EMPTY_SEASONS });

  const regularSeasons = useMemo(
    () => (preview?.seasons ?? []).filter((s) => s.season_number > 0),
    [preview?.seasons],
  );

  useEffect(() => {
    setImgFailed(false);
  }, [posterUrl]);

  useEffect(() => {
    setRequestResult(null);
    setRequestError(null);
  }, [seedKey]);

  // A missing-key request error is stale once the preview has loaded again
  // (e.g. after the admin adds a key in another tab). Other errors stay put.
  useEffect(() => {
    setRequestError((prev) => (prev?.missingKey ? null : prev));
  }, [previewQuery.dataUpdatedAt]);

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

  const requestMutation = useMutation({
    mutationFn: ({ pageUser, ...payload }: RequestPayload & { pageUser: number | null }) =>
      fetchApi("/api/v1/requests", {
        method: "POST",
        body: JSON.stringify(payload),
      }, pageUser) as Promise<RequestApiResponse>,
    onMutate: () => {
      setRequestError(null);
    },
    onSuccess: (data, variables) => {
      const isAlreadyAvailable =
        Boolean(data.already_available) || data.request?.status === "available";
      const nextStage: Stage = isAlreadyAvailable
        ? "available"
        : (data.request?.stage ?? "requested");
      const message = isAlreadyAvailable
        ? "Already available to watch."
        : "Requested. You'll get it when it's ready.";
      if (`${variables.type}:${variables.tmdb_id}` === activeSeedKeyRef.current) {
        setRequestResult({ stage: nextStage, message });
      }
      void queryClient.invalidateQueries({ queryKey: ["discover"] });
      void queryClient.invalidateQueries({
        queryKey: ["discover-title", variables.type, variables.tmdb_id],
      });
      void queryClient.invalidateQueries({ queryKey: ["discover-search"] });
      void queryClient.invalidateQueries({ queryKey: ["requests"] });
    },
    onError: (err, variables) => {
      if (`${variables.type}:${variables.tmdb_id}` === activeSeedKeyRef.current) {
        setRequestError({ error: err, missingKey: isTmdbKeyMissing(err) });
      }
    },
  });

  if (!seed) return null;

  // Only a first load that fails is an error here: after that the last answer stays.
  const firstLoadFailed = previewQuery.isError && !preview;
  const previewKeyMissing = firstLoadFailed && isTmdbKeyMissing(previewQuery.error);
  const requestErrorText = requestError
    ? requestError.missingKey
      ? tmdbKeyText(role)
      : (tmdbFailureText(requestError.error) ??
        (requestError.error instanceof ApiError ? requestError.error.message : "Request failed."))
    : null;

  const isSubmittingCurrent = Boolean(
    seed &&
      requestMutation.isPending &&
      requestMutation.variables?.type === seed.type &&
      requestMutation.variables?.tmdb_id === seed.tmdb_id,
  );

  const titleName = preview?.name ?? seed.name;
  const year = preview?.year ?? seed.year;
  const typeLabel = seed.type === "movie" ? "Movie" : "Series";
  const country = preview?.origin_country ? countryName(preview.origin_country) : "";
  const metaText = [year != null ? String(year) : "", typeLabel, country]
    .filter(Boolean)
    .join(" · ");
  const ratingText = formatVoteAverage(preview?.vote_average);
  const overview = (preview?.overview ?? seed.overview ?? "").trim();

  const liveInLibrary = preview ? preview.in_library : seed.in_library;
  const liveRequested = preview ? preview.requested : seed.requested;
  const displayedStage =
    requestResult?.stage ?? resolveDiscoverStatus(liveInLibrary, liveRequested);

  const userCanRequest = canRequest(role);
  const isSeries = seed.type === "series";
  const hasRegularSeasons = isSeries && regularSeasons.length > 0;
  const effectiveUnchecked =
    uncheckedState.key === seedKey ? uncheckedState.set : EMPTY_SEASONS;
  const allSeasonsChecked =
    hasRegularSeasons &&
    regularSeasons.every((s) => !effectiveUnchecked.has(s.season_number));
  const zeroSeasonsChecked =
    hasRegularSeasons &&
    regularSeasons.every((s) => effectiveUnchecked.has(s.season_number));

  const isRequestable =
    Boolean(preview) &&
    !requestResult &&
    !liveInLibrary &&
    !liveRequested &&
    userCanRequest;

  const toggleSeason = (seasonNumber: number) => {
    setUncheckedState((prev) => {
      const base = prev.key === seedKey ? prev.set : EMPTY_SEASONS;
      const next = new Set(base);
      if (next.has(seasonNumber)) {
        next.delete(seasonNumber);
      } else {
        next.add(seasonNumber);
      }
      return { key: seedKey, set: next };
    });
  };

  const handleToggleAllSeasons = () => {
    if (allSeasonsChecked) {
      setUncheckedState({
        key: seedKey,
        set: new Set(regularSeasons.map((s) => s.season_number)),
      });
    } else {
      setUncheckedState({ key: seedKey, set: EMPTY_SEASONS });
    }
  };

  const handleRequestSubmit = () => {
    if (zeroSeasonsChecked || isSubmittingCurrent) return;
    const payload: RequestPayload =
      isSeries && hasRegularSeasons && !allSeasonsChecked
        ? {
            tmdb_id: seed.tmdb_id,
            type: "series",
            seasons: regularSeasons
              .filter((s) => !effectiveUnchecked.has(s.season_number))
              .map((s) => s.season_number)
              .sort((a, b) => a - b),
          }
        : {
            tmdb_id: seed.tmdb_id,
            type: seed.type,
          };
    requestMutation.mutate({ ...payload, pageUser });
  };

  return (
    <div
      className="phone-sheet-backdrop"
      role="presentation"
      onClick={onClose}
    >
      <div
        className="phone-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="phone-sheet-title"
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
              <h2 id="phone-sheet-title" className="phone-sheet-title">
                {titleName}
              </h2>
              <div className="phone-sheet-meta">
                <span>{metaText}</span>
                {ratingText && (
                  <span className="phone-sheet-rating">
                    <span aria-hidden="true">·</span>
                    <StarIcon size={14} />
                    <span>{ratingText}</span>
                  </span>
                )}
              </div>
              {displayedStage && (
                <div className="phone-sheet-stage">
                  <StageCell stage={displayedStage} />
                </div>
              )}
            </div>
          </div>

          <p className={overview ? "phone-sheet-overview" : "phone-hint"}>
            {overview || "No overview available."}
          </p>

          {firstLoadFailed &&
            (previewKeyMissing ? (
              <PhoneTmdbNotice
                role={role}
                onRetry={() => void previewQuery.refetch()}
              />
            ) : (
              <div className="phone-sheet-alert" role="alert">
                <p className="phone-error">
                  {tmdbFailureText(previewQuery.error) ??
                    (previewQuery.error instanceof ApiError
                      ? previewQuery.error.message
                      : "Couldn't load title details.")}
                </p>
                <button
                  type="button"
                  className="phone-btn phone-btn--ghost phone-btn--inline"
                  onClick={() => void previewQuery.refetch()}
                >
                  Retry
                </button>
              </div>
            ))}

          {isRequestable && hasRegularSeasons && (
            <div
              className="phone-seasons"
              role="group"
              aria-labelledby="phone-seasons-heading"
            >
              <div className="phone-seasons-head">
                <span id="phone-seasons-heading" className="phone-seasons-legend">
                  Seasons
                </span>
                {regularSeasons.length > 1 && (
                  <button
                    type="button"
                    className="phone-seasons-toggle"
                    disabled={isSubmittingCurrent}
                    onClick={handleToggleAllSeasons}
                  >
                    {allSeasonsChecked ? "Clear all" : "Select all"}
                  </button>
                )}
              </div>
              <div className="phone-seasons-list">
                {regularSeasons.map((season) => {
                  const checked = !effectiveUnchecked.has(season.season_number);
                  const displayName =
                    season.name && season.name.trim()
                      ? season.name
                      : `Season ${season.season_number}`;
                  return (
                    <label
                      key={season.season_number}
                      className="phone-season-row"
                    >
                      <input
                        type="checkbox"
                        className="phone-season-check"
                        checked={checked}
                        disabled={isSubmittingCurrent}
                        onChange={() => toggleSeason(season.season_number)}
                      />
                      <span className="phone-season-name">{displayName}</span>
                      <span className="phone-season-count">
                        {season.episode_count} ep
                      </span>
                    </label>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {!previewKeyMissing && (
          <div className="phone-sheet-actions">
            {requestErrorText && (
              <p className="phone-error phone-sheet-action-msg" role="alert">
                {requestErrorText}
              </p>
            )}

            {requestError?.missingKey && role === "admin" && <PhoneTmdbKeyLink />}

            {previewQuery.isPending ? (
              <button
                type="button"
                className="phone-btn phone-btn--ghost"
                disabled
              >
                Checking status…
              </button>
            ) : firstLoadFailed ? (
              <p className="phone-hint phone-sheet-action-msg">
                Retry loading details to check request status.
              </p>
            ) : requestResult ? (
              <p className="phone-sheet-confirm" role="status">
                {requestResult.message}
              </p>
            ) : liveInLibrary ? (
              <p className="phone-sheet-note">
                {liveInLibrary.stage === "available"
                  ? "Already available to watch."
                  : `In your library — ${stageLabel(liveInLibrary.stage)}.`}
              </p>
            ) : liveRequested ? (
              <p className="phone-sheet-note">Already requested.</p>
            ) : !userCanRequest ? (
              <p className="phone-hint phone-sheet-action-msg">
                Your account can browse Discover but cannot submit requests.
              </p>
            ) : (
              <>
                {zeroSeasonsChecked && (
                  <p className="phone-hint phone-sheet-action-msg">
                    Select at least one season.
                  </p>
                )}
                <button
                  type="button"
                  className="phone-btn phone-btn--primary"
                  disabled={zeroSeasonsChecked || isSubmittingCurrent}
                  onClick={handleRequestSubmit}
                >
                  {isSubmittingCurrent ? "Requesting…" : "Request"}
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
