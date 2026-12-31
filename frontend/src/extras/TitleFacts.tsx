import type { ReactNode } from "react";
import { countryName } from "../countryName";
import { useTitleExtras } from "./useTitleExtras";

export function formatLength(minutes: number, type: "movie" | "series"): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  let text: string;
  if (hours > 0 && rest > 0) text = `${hours} h ${rest} min`;
  else if (hours > 0) text = `${hours} h`;
  else text = `${rest} min`;
  return type === "series" ? `${text} per episode` : text;
}

export default function TitleFacts({
  type,
  tmdbId,
}: {
  type: "movie" | "series";
  tmdbId: number;
}) {
  const { data, isPending } = useTitleExtras(type, tmdbId);

  if (isPending) {
    return (
      <div className="title-facts-loading" aria-hidden="true">
        <span className="skeleton" />
        <span className="skeleton" />
      </div>
    );
  }

  if (!data) return null;

  const facts: ReactNode[] = [];

  if (data.certification) {
    facts.push(
      <li
        key="certification"
        title={`Age rating in ${countryName(data.certification.country)}`}
      >
        <span className="sr-only">Age rating: </span>
        {data.certification.rating}
      </li>,
    );
  }
  if (data.runtime_minutes != null) {
    facts.push(
      <li key="runtime">
        <span className="sr-only">Length: </span>
        {formatLength(data.runtime_minutes, type)}
      </li>,
    );
  }
  if (data.genres.length > 0) {
    facts.push(
      <li key="genres">
        <span className="sr-only">Genres: </span>
        {data.genres.join(", ")}
      </li>,
    );
  }
  if (data.score != null) {
    facts.push(
      <li key="score">
        TMDB {data.score.toFixed(1)}
        <span className="sr-only"> out of 10</span>
      </li>,
    );
  }

  if (facts.length === 0 && !data.tagline) return null;

  return (
    <>
      {facts.length > 0 && <ul className="title-facts">{facts}</ul>}
      {data.tagline && <p className="title-tagline">{data.tagline}</p>}
    </>
  );
}
