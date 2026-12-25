import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { ApiError, fetchApi } from "../api";
import { formatEta } from "../format";
import { STATE_WORDS, useQueue, type QueueItem } from "../queue/useQueue";
import type { DownloadClient } from "../settings/DownloadClientSection";
import DeparturesTable, { type DepartureRow } from "./DeparturesTable";
import type { Stage } from "./stage";

function toRow(item: QueueItem): DepartureRow {
  const stage: Stage = item.state === "error" ? "failed" : "downloading";
  const percent = Math.round(Math.min(1, Math.max(0, item.progress)) * 100);
  const suffix = item.state === "downloading" ? "" : ` · ${STATE_WORDS[item.state] ?? item.state}`;
  return {
    id: item.id,
    title: item.title_name,
    titleId: item.title_id,
    year: item.title_year,
    episode: item.episode_label,
    stage,
    stageLabel: item.state === "error" ? "Download failed" : undefined,
    progress: item.state === "error" ? (item.error_kind ?? "Error") : `${percent}%${suffix}`,
    progressError: item.state === "error",
    from: item.indexer_name,
    eta: formatEta(item.eta_seconds),
  };
}

export default function DeparturesPanel({ role }: { role?: string | null }) {
  const query = useQueue();
  const isAdmin = role === "admin";
  const clientQuery = useQuery<DownloadClient | null>({
    queryKey: ["download-client"],
    queryFn: async () => {
      try {
        return (await fetchApi("/api/v1/download-client")) as DownloadClient;
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
    enabled: isAdmin,
  });

  const items = query.data?.items ?? [];
  const sorted = [...items].sort((a, b) => b.grabbed_at.localeCompare(a.grabbed_at));
  const shown = sorted.slice(0, 8);
  const extra = sorted.length - shown.length;

  const caption = query.isPending
    ? "Loading…"
    : items.length === 0
      ? "Nothing moving"
      : items.length === 1
        ? "1 on the way"
        : `${items.length} on the way`;

  return (
    <section className="panel board panel-home-departures">
      <h2>
        Arrivals
        <small>{caption}</small>
      </h2>
      <p className="panel-off" style={{ fontSize: "13px" }}>
        Downloads on their way to your library.
      </p>
      {query.isError ? (
        <p className="panel-error">
          Couldn&apos;t load the queue.{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : query.isPending ? (
        <div className="panel-off">
          <span className="skeleton" style={{ display: "block", height: "14px" }} />
        </div>
      ) : items.length === 0 ? (
        isAdmin && clientQuery.data === null ? (
          <p className="panel-off">
            Add a download client to start downloading.{" "}
            <Link to="/settings/download-client" className="link">
              Settings
            </Link>
          </p>
        ) : (
          <p className="panel-off">
            Nothing on its way. Searches and downloads show up here.
          </p>
        )
      ) : (
        <>
          <DeparturesTable rows={shown.map(toRow)} />
          {extra > 0 && (
            <p className="panel-off">
              <Link to="/queue" className="link">
                View all {sorted.length} in the Queue
              </Link>
            </p>
          )}
        </>
      )}
    </section>
  );
}
