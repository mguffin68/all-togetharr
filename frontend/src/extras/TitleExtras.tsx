import { useState } from "react";
import { ApiError } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";
import ExtrasRail from "./ExtrasRail";
import { useTitleExtras } from "./useTitleExtras";
import type { ExtrasPerson, ExtrasTrailer } from "./useTitleExtras";

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "";
  if (words.length === 1) return words[0].charAt(0).toUpperCase();
  return (words[0].charAt(0) + words[words.length - 1].charAt(0)).toUpperCase();
}

function PersonCard({ person }: { person: ExtrasPerson }) {
  const src = person.photo_path
    ? `https://image.tmdb.org/t/p/w185${person.photo_path}`
    : null;
  // The failure is tied to this address: a different photo_path (another
  // title reusing this card) is tried again instead of staying failed.
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const roles = person.roles.join(", ");

  return (
    <div className="extras-card person-card" role="listitem">
      {!src || failedSrc === src ? (
        <div className="person-photo person-initials" aria-hidden="true">
          {initials(person.name)}
        </div>
      ) : (
        <img
          className="person-photo"
          src={src}
          alt=""
          loading="lazy"
          onError={() => setFailedSrc(src)}
        />
      )}
      <div className="extras-name" title={person.name}>
        {person.name}
      </div>
      <div className="extras-meta" title={roles || undefined}>
        {roles}
      </div>
    </div>
  );
}

function languageLabel(code: string | null): string | null {
  if (!code) return null;
  try {
    return new Intl.DisplayNames(["en"], { type: "language" }).of(code) ?? code;
  } catch {
    return code;
  }
}

function TrailerCard({ trailer }: { trailer: ExtrasTrailer }) {
  // Tied to this thumbnail address, as in PersonCard: a changed
  // thumbnail_url is tried again instead of staying failed.
  const [failedThumb, setFailedThumb] = useState<string | null>(null);
  const kindLabel = trailer.kind === "teaser" ? "Teaser" : "Trailer";
  const meta = [kindLabel, languageLabel(trailer.language), "YouTube"]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="extras-card trailer-card" role="listitem">
      <a
        href={`https://www.youtube.com/watch?v=${trailer.youtube_id}`}
        target="_blank"
        rel="noopener noreferrer"
      >
        <div className="trailer-thumb">
          {failedThumb !== trailer.thumbnail_url && (
            <img
              src={trailer.thumbnail_url}
              alt=""
              loading="lazy"
              onError={() => setFailedThumb(trailer.thumbnail_url)}
            />
          )}
          <span className="trailer-play" aria-hidden="true">
            ▶
          </span>
        </div>
        <div className="extras-name" title={trailer.name}>
          {trailer.name}
        </div>
        <div className="extras-meta">{meta}</div>
        <span className="sr-only">(opens YouTube in a new tab)</span>
      </a>
    </div>
  );
}

const CREDIT =
  "Cast, trailers and score from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.";

function GreyRows() {
  return (
    <div className="title-extras">
      <CollapsibleSection id="cast-crew" title="Cast & Crew" embedded defaultOpen>
        <div className="extras-rail" aria-hidden="true">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="extras-card person-card">
              <div className="person-photo skeleton" />
              <div className="extras-name">
                <span className="skeleton" />
              </div>
              <div className="extras-meta">
                <span className="skeleton" />
              </div>
            </div>
          ))}
        </div>
      </CollapsibleSection>
      <CollapsibleSection id="trailers" title="Trailers" embedded defaultOpen>
        <div className="extras-rail" aria-hidden="true">
          {Array.from({ length: 3 }, (_, i) => (
            <div key={i} className="extras-card trailer-card">
              <div className="trailer-thumb skeleton" />
              <div className="extras-name">
                <span className="skeleton" />
              </div>
              <div className="extras-meta">
                <span className="skeleton" />
              </div>
            </div>
          ))}
        </div>
      </CollapsibleSection>
      <p className="extras-credit">{CREDIT}</p>
    </div>
  );
}

export default function TitleExtras({
  type,
  tmdbId,
  showLoading = true,
}: {
  type: "movie" | "series";
  tmdbId: number;
  showLoading?: boolean;
}) {
  const { data, isPending, isError, error, refetch, errorUpdateCount } =
    useTitleExtras(type, tmdbId);

  if (isPending) {
    if (showLoading || errorUpdateCount > 0) return <GreyRows />;
    return null;
  }

  if (isError && !data) {
    if (isTmdbKeyMissing(error)) return null;
    if (error instanceof ApiError && error.status === 404) return null;
    return (
      <div className="title-extras">
        <section className="panel">
          <p className="panel-off">
            Couldn&apos;t load cast and trailers.{" "}
            <button type="button" className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        </section>
      </div>
    );
  }

  if (!data) return null;
  if (data.people.length === 0 && data.trailers.length === 0) return null;

  return (
    <div className="title-extras">
      {data.people.length > 0 && (
        <CollapsibleSection id="cast-crew" title="Cast & Crew" embedded defaultOpen>
          <ExtrasRail label="Cast & Crew" itemCount={data.people.length} focusable>
            {data.people.map((person) => (
              <PersonCard key={person.id} person={person} />
            ))}
          </ExtrasRail>
        </CollapsibleSection>
      )}
      {data.trailers.length > 0 && (
        <CollapsibleSection id="trailers" title="Trailers" embedded defaultOpen>
          <ExtrasRail label="Trailers" itemCount={data.trailers.length}>
            {data.trailers.map((trailer) => (
              <TrailerCard key={trailer.youtube_id} trailer={trailer} />
            ))}
          </ExtrasRail>
        </CollapsibleSection>
      )}
      <p className="extras-credit">{CREDIT}</p>
    </div>
  );
}
