export function seriesStatusLabel(status: string | null | undefined): string | null {
  if (status === "continuing") return "Continuing";
  if (status === "ended") return "Ended";
  if (status === "upcoming") return "Upcoming";
  return null;
}

export type ProgressTone = "empty" | "missing" | "complete-ended" | "complete-continuing";

export function progressTone(status: string | null | undefined, total: number, files: number): ProgressTone {
  if (total <= 0) return "empty";
  if (files >= total) return status === "ended" ? "complete-ended" : "complete-continuing";
  return "missing";
}

export function SeriesStatusBadge({ status }: { status: string | null | undefined }) {
  const label = seriesStatusLabel(status);
  if (label === null) return null;
  return (
    <span className={`series-status series-status--${status}`}>
      <span className="series-status-dot" aria-hidden="true" />
      {label}
    </span>
  );
}

export function EpisodeProgress({
  status,
  total,
  files,
}: {
  status: string | null | undefined;
  total: number;
  files: number;
}) {
  const pct = total <= 0 ? 0 : Math.min(100, Math.round((files / total) * 100));
  const tone = progressTone(status, total, files);
  return (
    <div
      className={`episode-progress episode-progress--${tone}`}
      role="progressbar"
      aria-label="Episodes downloaded"
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={Math.min(files, total)}
    >
      <div className="episode-progress-fill" style={{ width: `${pct}%` }} />
      <span className="episode-progress-text">
        {files} / {total}
      </span>
    </div>
  );
}