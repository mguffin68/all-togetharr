import { Fragment, useEffect, useRef, useState, useCallback } from "react";
import { Link } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api";
import { formatEta, formatSize, formatSpeed } from "../format";
import {
  mergeQueueRows,
  statusWordForRow,
  downloadingSummary,
  seedingSummary,
  useQueue,
  useSeeding,
  useQueueActions,
  type CombinedQueueItem,
  type QueueAction,
  type QueueItem,
  type SeedingItem,
} from "./useQueue";
import { QueueDetailPanel } from "./QueueDetail";
import { useMediaQuery } from "./useMediaQuery";
import RemoveDownloadDialog from "../components/RemoveDownloadDialog";
import { QueueActionsMenu } from "./QueueActionsMenu";

const MOBILE_QUERY = "(max-width: 767px)";
const PAUSEABLE_STATES = ["downloading", "queued", "stalled"];

export { formatEta, formatSpeed };

/* ── SVG icons (16×16, stroke currentColor, aria-hidden) ── */

function PauseIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <rect x="3" y="2" width="3" height="12" rx="0" />
      <rect x="10" y="2" width="3" height="12" rx="0" />
    </svg>
  );
}

function ResumeIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <polygon points="4,2 14,8 4,14" />
    </svg>
  );
}

function rowLabelOf(item: QueueItem | SeedingItem): string {
  return item.episode_label
    ? `${item.title_name} ${item.episode_label}`
    : item.title_name;
}

function QueueActionsCell({
  row,
  actionsRef,
  onRemove,
}: {
  row: CombinedQueueItem;
  actionsRef: { execute: (id: number, action: QueueAction) => void; pendingIds: Set<number> };
  onRemove?: () => void;
}) {
  const item = row.item;
  const rowLabel = rowLabelOf(item);
  const isPending = actionsRef.pendingIds.has(item.id);

  // The downloading row shows Pause/Resume from its state; the seeding row is
  // driven by the paused flag, never by state: an unpaused seeding row reads
  // Pause, a paused one reads Resume. The paused flag only exists on the
  // seeding variant, so it is read through the narrowed row.item.
  const showPause =
    row.kind === "downloading"
      ? PAUSEABLE_STATES.includes(item.state)
      : !row.item.paused;
  const showResume =
    row.kind === "downloading"
      ? item.state === "paused"
      : row.item.paused;

  const handleAction = useCallback(
    (action: QueueAction) => actionsRef.execute(item.id, action),
    [actionsRef, item.id],
  );

  return (
    <div className="queue-actions-cell">
      <div className="queue-actions-controls">
        {/* Slot 1: Pause / Resume / Spacer */}
        {showPause ? (
          <button
            type="button"
            className="queue-action-btn"
            disabled={isPending}
            onClick={() => handleAction("pause")}
            aria-label={`Pause ${rowLabel}`}
            title={`Pause ${rowLabel}`}
          >
            {isPending ? (
              <span className="queue-action-pending" aria-hidden="true">…</span>
            ) : (
              <PauseIcon />
            )}
          </button>
        ) : showResume ? (
          <button
            type="button"
            className="queue-action-btn"
            disabled={isPending}
            onClick={() => handleAction("resume")}
            aria-label={`Resume ${rowLabel}`}
            title={`Resume ${rowLabel}`}
          >
            {isPending ? (
              <span className="queue-action-pending" aria-hidden="true">…</span>
            ) : (
              <ResumeIcon />
            )}
          </button>
        ) : (
          <span className="queue-action-spacer" aria-hidden="true" />
        )}

        {/* Slot 2: Overflow ⋯ */}
        <QueueActionsMenu
          rowLabel={rowLabel}
          isPending={isPending}
          isAdmin={!!onRemove}
          onAction={handleAction}
          onRemove={onRemove ?? (() => {})}
        />
      </div>
    </div>
  );
}

export default function QueuePage({
  role,
}: {
  role?: string | null;
} = {}) {
  const query = useQueue();
  const seeding = useSeeding();
  const { execute, pendingIds, errors, clearError } = useQueueActions();
  const actionsRef = { execute, pendingIds };
  const [detailId, setDetailId] = useState<number | null>(null);
  const [removeTarget, setRemoveTarget] = useState<{
    id: number;
    releaseName: string;
    state: string;
  } | null>(null);
  const queryClient = useQueryClient();

  const isMobile = useMediaQuery(MOBILE_QUERY);
  const totalCols = isMobile ? 3 : 9;

  const rows = mergeQueueRows(query.data?.items ?? [], seeding.data?.items ?? []);

  const anyLoaded = query.data !== undefined || seeding.data !== undefined;
  const anyError = query.isError || seeding.isError;
  const loading = !anyError && (query.isPending || seeding.isPending);

  // A row's error is about the state it was in, so drop it once a refetch
  // shows that the row's state actually changed, or the row has left the list.
  // Track the status word of the merged row (downloading uses its state,
  // seeding derives from error_kind > paused) and clear any id no longer listed.
  const seenStates = useRef<Map<number, string>>(new Map());
  useEffect(() => {
    const next = new Map<number, string>();
    for (const row of rows) {
      const word = statusWordForRow(row);
      next.set(row.item.id, word);
      const previous = seenStates.current.get(row.item.id);
      if (previous !== undefined && previous !== word) clearError(row.item.id);
    }
    for (const id of seenStates.current.keys()) {
      if (!next.has(id)) clearError(id);
    }
    seenStates.current = next;
  }, [rows, clearError]);

  // Close the detail panel once its download has left both the active queue
  // and the seeding list, so a seeding row's detail is not closed just because
  // the id is absent from the active list. Build the id set from both lists;
  // a missing payload (pending or errored query) must not stall the close.
  useEffect(() => {
    if (detailId === null) return;
    const ids = new Set<number>([
      ...(query.data?.items ?? []).map((row) => row.id),
      ...(seeding.data?.items ?? []).map((row) => row.id),
    ]);
    if (!ids.has(detailId)) setDetailId(null);
  }, [query.data, seeding.data, detailId]);

  const toggleDetail = useCallback((id: number) => {
    setDetailId((prev) => (prev === id ? null : id));
  }, []);

  const handleRowKeyDown = useCallback(
    (e: React.KeyboardEvent, id: number) => {
      // Ignore key events coming from the action controls or links inside
      // the row (they bubble up here but must not toggle the detail).
      if (e.target !== e.currentTarget) return;
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggleDetail(id);
      }
    },
    [toggleDetail],
  );

  const head = (
    <thead>
      <tr>
        <th className="queue-col-title">Title</th>
        <th className="queue-col-status">Status</th>
        <th className="queue-col-progress hide-mobile">Progress</th>
        <th className="queue-col-size hide-mobile">Size</th>
        <th className="queue-col-speed hide-mobile">Speed</th>
        <th className="queue-col-eta hide-mobile">ETA</th>
        <th className="queue-col-ratio hide-mobile">Ratio</th>
        <th className="queue-col-seedtime hide-mobile">Seeding time</th>
        <th className="queue-col-actions">Actions</th>
      </tr>
    </thead>
  );

  let body;
  if (loading) {
    body = (
      <tr>
        <td className="panel-off" colSpan={totalCols}>
          Loading queue…
        </td>
      </tr>
    );
  } else if (rows.length === 0) {
    body = (
      <tr>
        <td className="panel-off" colSpan={totalCols}>
          {seeding.data?.client_kind === null
            ? "No download client configured."
            : "Nothing downloading or seeding."}
        </td>
      </tr>
    );
  } else {
    body = rows.map((row) => {
      const item = row.item;
      const rowLabel = rowLabelOf(item);
      const isDetailOpen = detailId === item.id;
      const isRowPending = pendingIds.has(item.id);
      const percent = Math.round(Math.min(1, Math.max(0, item.progress)) * 100);

      return (
        <Fragment key={item.id}>
          <tr
            aria-label={rowLabel}
            aria-expanded={isDetailOpen}
            aria-controls={`queue-detail-${item.id}`}
            aria-busy={isRowPending || undefined}
            tabIndex={0}
            className={`queue-row${isDetailOpen ? " queue-row--open" : ""}`}
            onClick={(e) => {
              // Don't toggle on action controls
              const target = e.target as HTMLElement;
              if (
                target.closest("a") ||
                target.closest("button") ||
                target.closest(".queue-actions-controls")
              )
                return;
              toggleDetail(item.id);
            }}
            onKeyDown={(e) => handleRowKeyDown(e, item.id)}
          >
            <td className="t">
              {item.episode_label ? (
                <span className="title-cell">
                  <Link
                    to={`/titles/${item.title_id}`}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {item.title_name}
                  </Link>
                  <span className="episode-label">{item.episode_label}</span>
                </span>
              ) : (
                <>
                  <Link
                    to={`/titles/${item.title_id}`}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {item.title_name}
                  </Link>
                  {item.title_year ? <i>{` (${item.title_year})`}</i> : null}
                </>
              )}
            </td>
            <td className="seeding-status-cell">
              <span className="seeding-status-word">{statusWordForRow(row)}</span>
              {item.error_kind && (
                <span className="seeding-error-kind" title={item.error_kind}>
                  {item.error_kind}
                </span>
              )}
            </td>
            <td className="hide-mobile">
              {row.kind === "downloading" ? (
                <div className="flex items-center gap-2">
                  <div
                    role="progressbar"
                    aria-label={`${rowLabel} progress`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={percent}
                    className="meter flex-1"
                  >
                    <i style={{ width: `${percent}%` }} />
                  </div>
                  <span className="mute">{percent}%</span>
                </div>
              ) : (
                "—"
              )}
            </td>
            <td className="hide-mobile">{formatSize(item.size_bytes)}</td>
            <td className="hide-mobile">
              {row.kind === "downloading" ? formatSpeed(item.speed_bps) : "—"}
            </td>
            <td className="hide-mobile">
              {row.kind === "downloading" ? formatEta(item.eta_seconds) : "—"}
            </td>
            <td className="hide-mobile">
              {row.kind === "seeding" && row.item.ratio != null
                ? row.item.ratio.toFixed(2)
                : "—"}
            </td>
            <td className="hide-mobile">
              {row.kind === "seeding" ? formatEta(row.item.seeding_seconds) : "—"}
            </td>
            {row.kind === "downloading" ? (
              <td className="queue-actions">
                <QueueActionsCell
                  row={row}
                  actionsRef={actionsRef}
                  onRemove={
                    role === "admin"
                      ? () =>
                          setRemoveTarget({
                            id: item.id,
                            releaseName: item.release_name,
                            state: item.state,
                          })
                      : undefined
                  }
                />
              </td>
            ) : (
              <td className="queue-actions seeding-actions-cell">
                <button
                  type="button"
                  className="queue-action-btn"
                  disabled={isRowPending}
                  onClick={() =>
                    execute(item.id, row.item.paused ? "resume" : "pause")
                  }
                  aria-label={`${row.item.paused ? "Resume" : "Pause"} ${rowLabel}`}
                  title={`${row.item.paused ? "Resume" : "Pause"} ${rowLabel}`}
                >
                  {isRowPending ? (
                    <span className="queue-action-pending" aria-hidden="true">
                      …
                    </span>
                  ) : row.item.paused ? (
                    <ResumeIcon />
                  ) : (
                    <PauseIcon />
                  )}
                </button>
              </td>
            )}
          </tr>
          {isDetailOpen && (
            <tr
              className="queue-detail-row"
              id={`queue-detail-${item.id}`}
            >
              <td colSpan={totalCols} className="queue-detail-cell">
                <QueueDetailPanel
                  id={item.id}
                  label={rowLabel}
                  onClose={() => setDetailId(null)}
                  summary={
                    row.kind === "seeding"
                      ? seedingSummary(row.item)
                      : downloadingSummary(row.item)
                  }
                  readOnly={row.kind === "seeding"}
                />
              </td>
            </tr>
          )}
          {errors.has(item.id) && (
            <tr className="queue-row-error-row">
              <td colSpan={totalCols} className="queue-error-cell">
                <span role="alert">{errors.get(item.id)}</span>
              </td>
            </tr>
          )}
        </Fragment>
      );
    });
  }

  return (
    <section className="panel" aria-labelledby="queue-panel-title">
      <div className="queue-head">
        <h2 id="queue-panel-title">Queue</h2>
        {role === "admin" && (
          <Link to="/settings/download-client" className="queue-settings-link">
            Torrent settings
          </Link>
        )}
      </div>
      {query.isError && (
        <p className="panel-error">
          {query.error instanceof ApiError ? query.error.message : "Couldn't load the queue."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      )}
      {seeding.isError && (
        <p className="panel-error">
          {seeding.error instanceof ApiError ? seeding.error.message : "Couldn't load the seeding list."}{" "}
          <button className="retry-btn" onClick={() => seeding.refetch()}>
            Retry
          </button>
        </p>
      )}
      {anyError && !anyLoaded ? null : (
        <div className="table-scroll">
          <table className="queue-table">
            {head}
            <tbody>{body}</tbody>
          </table>
        </div>
      )}
      {removeTarget && (
        <RemoveDownloadDialog
          releaseName={removeTarget.releaseName}
          downloadId={removeTarget.id}
          downloadState={removeTarget.state}
          onClose={() => setRemoveTarget(null)}
          onInvalidated={() => {
            queryClient.invalidateQueries({ queryKey: ["queue"] });
            queryClient.invalidateQueries({ queryKey: ["seeding"] });
            queryClient.invalidateQueries({ queryKey: ["title-downloads"] });
            queryClient.invalidateQueries({ queryKey: ["title"] });
          }}
        />
      )}
    </section>
  );
}
