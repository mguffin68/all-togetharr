import { useEffect, useState } from "react";
import StageCell from "../home/StageCell";
import {
  phonePosterProxyUrl,
  resolveDiscoverStatus,
  type PhoneSheetSeed,
} from "./phonePoster";

interface PhonePosterCardProps {
  item: PhoneSheetSeed;
  onSelect: (item: PhoneSheetSeed, trigger: HTMLButtonElement) => void;
  className?: string;
}

export default function PhonePosterCard({
  item,
  onSelect,
  className,
}: PhonePosterCardProps) {
  const posterUrl = phonePosterProxyUrl(item.poster_path);
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [posterUrl]);

  const status = resolveDiscoverStatus(item.in_library, item.requested);
  const typeLabel = item.type === "movie" ? "MOVIE" : "SERIES";

  return (
    <button
      type="button"
      className={className ? `phone-poster-card ${className}` : "phone-poster-card"}
      onClick={(e) => onSelect(item, e.currentTarget)}
    >
      <span className="phone-poster-frame">
        {posterUrl && !imgFailed ? (
          <img
            key={posterUrl}
            src={posterUrl}
            alt=""
            loading="lazy"
            className="phone-poster-img"
            onError={() => setImgFailed(true)}
          />
        ) : (
          <span className="phone-poster-fallback" aria-hidden="true">
            <span className="phone-poster-fallback-title">{item.name}</span>
          </span>
        )}
        <span className={`phone-poster-type phone-poster-type--${item.type}`}>
          {typeLabel}
        </span>
      </span>

      <span className="phone-poster-caption">
        <span className="phone-poster-title">{item.name}</span>
        {item.year != null && (
          <span className="phone-poster-year">{item.year}</span>
        )}
        {status ? (
          <span className="phone-poster-status">
            <StageCell stage={status} />
          </span>
        ) : item.inLibraryFlag ? (
          <span className="phone-poster-inlib">In library</span>
        ) : null}
      </span>
    </button>
  );
}
