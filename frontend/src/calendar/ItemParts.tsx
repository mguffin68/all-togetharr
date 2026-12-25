import { Link } from "react-router";
import type { CalendarItem } from "./types";
import { useMediaServerName } from "../mediaServer";

export const statusWordMap: Record<string, string> = {
  downloaded: "Downloaded",
  downloading: "Downloading",
  missing: "Missing",
  unaired: "Upcoming",
  unmonitored: "Unmonitored",
};

export function StatusTag({ item }: { item: CalendarItem }) {
  const serverName = useMediaServerName() ?? "Jellyfin";
  if (item.jellyfin_url) {
    return (
      <a
        className="tag tag--ok"
        href={item.jellyfin_url}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={`Play ${item.title_name} in ${serverName}`}
      >
        Play
      </a>
    );
  }
  const clsMap: Record<string, string> = {
    downloaded: "tag--ok",
    downloading: "tag--warn",
    missing: "tag--bad",
    unaired: "tag--neutral",
    unmonitored: "tag--neutral",
  };
  const word = statusWordMap[item.status] ?? item.status;
  const cls = clsMap[item.status] ?? "tag--neutral";
  return <span className={`tag ${cls}`}>{word}</span>;
}

export function ItemTitle({ item }: { item: CalendarItem }) {
  return (
    <span className="title-cell">
      <Link to={`/titles/${item.title_id}`}>{item.title_name}</Link>
      {item.type === "episode" ? (
        <>
          <span className="episode-label">{item.label ?? ""}</span>
          <span className="episode-name">{item.episode_name ?? "TBA"}</span>
        </>
      ) : (
        <span className="episode-name">
          {item.kind === "cinemas"
            ? "In cinemas"
            : item.kind === "digital"
              ? "Digital release"
              : item.kind === "physical"
                ? "Physical release"
                : ""}
        </span>
      )}
    </span>
  );
}

export function itemText(item: CalendarItem): string {
  return item.type === "episode"
    ? `${item.title_name} ${item.label ?? ""}`
    : item.title_name;
}
