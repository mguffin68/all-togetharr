import { useEffect, useState } from "react";
import StageCell from "../home/StageCell";
import { EpisodeProgress } from "../library/SeriesCardBits";
import { libraryPosterUrl, type PhoneLibraryTitle } from "./phoneLibrary";

interface PhoneLibraryCardProps {
  item: PhoneLibraryTitle;
  onSelect: (item: PhoneLibraryTitle, trigger: HTMLButtonElement) => void;
}

export default function PhoneLibraryCard({ item, onSelect }: PhoneLibraryCardProps) {
  const posterUrl = libraryPosterUrl(item.poster_url, item.poster_path);
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [posterUrl]);

  const showSeriesProgress = item.type === "series" && item.episode_count != null;
  const typeLabel = item.type === "movie" ? "Movie" : "Series";

  return (
    <article className="phone-library-card">
      <div className="phone-poster-frame">
        {posterUrl && !imgFailed ? (
          <img
            key={posterUrl}
            src={posterUrl}
            alt=""
            className="phone-poster-img"
            loading="lazy"
            onError={() => setImgFailed(true)}
          />
        ) : (
          <div className="phone-poster-fallback" aria-hidden="true">
            <span className="phone-poster-fallback-title">{item.name}</span>
          </div>
        )}
        <span
          className={`phone-poster-type phone-poster-type--${item.type}`}
          aria-hidden="true"
        >
          {typeLabel}
        </span>
      </div>

      {showSeriesProgress && (
        <EpisodeProgress
          status={item.series_status}
          total={item.episode_count ?? 0}
          files={item.episode_file_count ?? 0}
        />
      )}

      <div className="phone-library-card-caption">
        <button
          type="button"
          className="phone-library-card-btn"
          onClick={(e) => onSelect(item, e.currentTarget)}
        >
          <span className="phone-poster-title">{item.name}</span>
          {item.year != null && <span className="phone-poster-year">{item.year}</span>}
          <span className="phone-poster-status">
            <StageCell stage={item.status} />
          </span>
        </button>
      </div>
    </article>
  );
}
