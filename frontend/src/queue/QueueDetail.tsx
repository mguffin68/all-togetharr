import { useState, useRef, useEffect, useCallback } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { formatSize, formatSpeed } from "../format";
import { type QueueSummaryEntry } from "./useQueue";
import { CountryFlag } from "./CountryFlag";

function XIcon() {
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
      <line x1="3" y1="3" x2="13" y2="13" />
      <line x1="13" y1="3" x2="3" y2="13" />
    </svg>
  );
}

export interface QueueDetailFile {
  index: number;
  path: string;
  size: number;
  progress: number;
  priority: number;
}

export interface QueueDetailTracker {
  url: string;
  tier: number;
  status: string;
  message: string;
}

export interface QueueDetailPeer {
  ip: string;
  country?: string | null;
  client: string;
  progress: number;
  down_bps: number;
  up_bps: number;
}

export interface QueueDetailResponse {
  files: QueueDetailFile[];
  trackers: QueueDetailTracker[];
  peers: QueueDetailPeer[];
}

const PRIORITY_LABELS: Record<number, string> = {
  0: "Skip",
  1: "Low",
  4: "Normal",
  7: "High",
};

function priorityLabel(value: number): string {
  if (value in PRIORITY_LABELS) return PRIORITY_LABELS[value];
  return `Custom (${value})`;
}

function priorityOptions(): number[] {
  return [0, 1, 4, 7];
}

export function useQueueDetail(id: number) {
  return useQuery<QueueDetailResponse>({
    queryKey: ["download-detail", id],
    queryFn: () =>
      fetchApi(`/api/v1/downloads/${id}/detail`) as Promise<QueueDetailResponse>,
    refetchInterval: 5000,
  });
}

function FileRow({
  file,
  pending,
  error,
  onChange,
  readOnly = false,
}: {
  file: QueueDetailFile;
  pending: boolean;
  error: string | null;
  onChange: (idx: number, priority: number) => void;
  readOnly?: boolean;
}) {
  const percent = Math.round(Math.min(1, Math.max(0, file.progress)) * 100);
  const rowLabel = file.path;

  return (
    <tr key={file.index}>
      <td className="t queue-file-path" title={file.path}>
        <span className="queue-file-path-text">{file.path}</span>
        {error && (
          <p className="queue-row-error" role="alert">
            {error}
          </p>
        )}
      </td>
      <td className="hide-mobile">{formatSize(file.size)}</td>
      <td className="hide-mobile">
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
      </td>
      {!readOnly && (
        <td>
          <select
            className="settings-field"
            value={file.priority}
            onChange={(e) => onChange(file.index, Number(e.target.value))}
            disabled={pending}
            aria-label={`Priority for ${rowLabel}`}
          >
            {priorityOptions().map((p) => (
              <option key={p} value={p}>
                {priorityLabel(p)}
              </option>
            ))}
            {!priorityOptions().includes(file.priority) && (
              <option key={file.priority} value={file.priority}>
                {priorityLabel(file.priority)}
              </option>
            )}
          </select>
        </td>
      )}
    </tr>
  );
}

function TrackerRow({ tracker }: { tracker: QueueDetailTracker }) {
  return (
    <tr key={tracker.url}>
      <td className="t" title={tracker.url}>{tracker.url}</td>
      <td>
        {tracker.status === "working" && "Working"}
        {tracker.status === "error" && "Error"}
        {tracker.status === "updating" && "Updating"}
      </td>
      <td className="hide-mobile">{tracker.message}</td>
    </tr>
  );
}

function PeerRow({ peer }: { peer: QueueDetailPeer }) {
  return (
    <tr key={peer.ip}>
      <td className="t" title={peer.ip}>
        <CountryFlag code={peer.country} />
        {peer.ip}
      </td>
      <td className="hide-mobile">{peer.client}</td>
      <td>{Math.round(Math.min(1, Math.max(0, peer.progress)) * 100)}%</td>
      <td>{formatSpeed(peer.down_bps)}</td>
      <td className="hide-mobile">{formatSpeed(peer.up_bps)}</td>
    </tr>
  );
}

const TABS = [
  { key: "general", label: "General" },
  { key: "trackers", label: "Trackers" },
  { key: "peers", label: "Peers" },
  { key: "files", label: "Files" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

export function QueueDetailPanel({
  id,
  label,
  onClose,
  readOnly = false,
  summary = [],
}: {
  id: number;
  label: string;
  onClose: () => void;
  readOnly?: boolean;
  summary?: readonly QueueSummaryEntry[];
}) {
  const query = useQueueDetail(id);
  const queryClient = useQueryClient();
  const [pendingIdx, setPendingIdx] = useState<Set<number>>(new Set());
  const [errors, setErrors] = useState<Map<number, string>>(new Map());
  const panelRef = useRef<HTMLDivElement>(null);
  const [activeTab, setActiveTab] = useState<TabKey>("general");

  const files = query.data?.files ?? [];

  const updatePriority = useMutation({
    mutationFn: ({ idx, priority }: { idx: number; priority: number }) =>
      fetchApi(`/api/v1/downloads/${id}/files/${idx}`, {
        method: "PUT",
        body: JSON.stringify({ priority }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["download-detail", id] });
    },
    onMutate: ({ idx }) => {
      setPendingIdx((prev) => new Set(prev).add(idx));
    },
    onError: (error, { idx }) => {
      setErrors((prev) =>
        new Map(prev).set(
          idx,
          error instanceof ApiError ? error.message : "Couldn't change the priority.",
        ),
      );
    },
    onSettled: (_data, _error, { idx }) => {
      setPendingIdx((prev) => {
        const next = new Set(prev);
        next.delete(idx);
        return next;
      });
    },
  });

  const handleChangePriority = (idx: number, priority: number) => {
    setErrors((prev) => {
      if (!prev.has(idx)) return prev;
      const next = new Map(prev);
      next.delete(idx);
      return next;
    });
    updatePriority.mutate({ idx, priority });
  };

  const handleRetry = () => {
    query.refetch();
  };

  // Esc while focus is inside the detail closes it and returns focus to the row
  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;

    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // Check if focus is inside the panel
        if (panel.contains(document.activeElement)) {
          e.preventDefault();
          onClose();
          // Return focus to the row that owns this detail panel.
          const row = document.querySelector<HTMLElement>(
            `tr[aria-controls="queue-detail-${id}"].queue-row`,
          );
          row?.focus();
        }
      }
    };

    panel.addEventListener("keydown", handleKey);
    return () => panel.removeEventListener("keydown", handleKey);
  }, [onClose, id]);

  const handleErrorClose = useCallback(() => {
    onClose();
  }, [onClose]);

  // Automatic activation: arrow keys and Home/End move the selection and the
  // focus together, wrapping at the ends. Any other key falls through.
  const handleTabKeyDown = (
    e: React.KeyboardEvent<HTMLButtonElement>,
    currentKey: TabKey,
  ) => {
    let next: TabKey;
    const idx = TABS.findIndex((t) => t.key === currentKey);
    switch (e.key) {
      case "ArrowRight":
        next = TABS[(idx + 1) % TABS.length].key;
        break;
      case "ArrowLeft":
        next = TABS[(idx - 1 + TABS.length) % TABS.length].key;
        break;
      case "Home":
        next = TABS[0].key;
        break;
      case "End":
        next = TABS[TABS.length - 1].key;
        break;
      default:
        return;
    }
    e.preventDefault();
    setActiveTab(next);
    document.getElementById(`queue-detail-${id}-tab-${next}`)?.focus();
  };

  function renderGeneral() {
    return (
      // A description list, not spans: the detail sits in a `.panel td`, whose
      // generic `td span { display: inline-flex }` rule would put each label
      // beside its value and stop long values from wrapping.
      <dl className="queue-detail-general">
        {summary.map((entry) => (
          <div key={entry.label} className="queue-detail-entry" data-label={entry.label}>
            <dt className="queue-detail-entry-label">{entry.label}</dt>
            {entry.label === "Release" ? (
              <dd className="queue-detail-entry-value" title={entry.value}>
                {entry.value}
              </dd>
            ) : (
              <dd className="queue-detail-entry-value">
                {entry.value
                  .split("\n")
                  .map((line, i) => (
                    <div key={i} className="queue-detail-entry-line">
                      {line}
                    </div>
                  ))}
              </dd>
            )}
          </div>
        ))}
      </dl>
    );
  }

  function renderErrorBlock() {
    return (
      <p className="panel-error">
        {query.error instanceof ApiError
          ? query.error.message
          : "Couldn't load details."}{" "}
        <button type="button" className="retry-btn" onClick={handleRetry}>
          Retry
        </button>
      </p>
    );
  }

  function renderTrackers() {
    return (
      <table>
        <thead>
          <tr>
            <th>URL</th>
            <th>Status</th>
            <th className="hide-mobile">Message</th>
          </tr>
        </thead>
        <tbody>
          {(query.data?.trackers ?? []).map((tracker) => (
            <TrackerRow key={tracker.url} tracker={tracker} />
          ))}
        </tbody>
      </table>
    );
  }

  function renderPeers() {
    const peers = query.data?.peers ?? [];
    if (peers.length === 0) {
      return <p className="panel-off">No peers connected.</p>;
    }
    return (
      <table>
        <thead>
          <tr>
            <th className="queue-peers-col-address">Address</th>
            <th className="queue-peers-col-client hide-mobile">Client</th>
            <th className="queue-peers-col-progress">Progress</th>
            <th className="queue-peers-col-down">Down</th>
            <th className="queue-peers-col-up hide-mobile">Up</th>
          </tr>
        </thead>
        <tbody>
          {peers.map((peer) => (
            <PeerRow key={peer.ip} peer={peer} />
          ))}
        </tbody>
      </table>
    );
  }

  function renderFiles() {
    if (files.length === 0) {
      return (
        <p className="panel-off">No files yet. Waiting for the torrent's metadata.</p>
      );
    }
    return (
      <table>
        <thead>
          <tr>
            <th>Path</th>
            <th className="hide-mobile">Size</th>
            <th className="hide-mobile">Progress</th>
            {!readOnly && <th>Priority</th>}
          </tr>
        </thead>
        <tbody>
          {files.map((file) => (
            <FileRow
              key={file.index}
              file={file}
              pending={pendingIdx.has(file.index)}
              error={errors.get(file.index) ?? null}
              onChange={handleChangePriority}
              readOnly={readOnly}
            />
          ))}
        </tbody>
      </table>
    );
  }

  function renderActivePanel() {
    if (activeTab === "general") {
      return (
        <div
          role="tabpanel"
          id={`queue-detail-${id}-panel-general`}
          aria-labelledby={`queue-detail-${id}-tab-general`}
        >
          {renderGeneral()}
          {query.isError && renderErrorBlock()}
        </div>
      );
    }

    const panelId = `queue-detail-${id}-panel-${activeTab}`;
    const tabId = `queue-detail-${id}-tab-${activeTab}`;

    let content: React.ReactNode;
    if (query.isError) {
      content = renderErrorBlock();
    } else if (query.isPending) {
      content = <p className="panel-off">Loading details…</p>;
    } else if (activeTab === "trackers") {
      content = renderTrackers();
    } else if (activeTab === "peers") {
      content = renderPeers();
    } else {
      content = renderFiles();
    }

    return (
      <div role="tabpanel" id={panelId} aria-labelledby={tabId}>
        {content}
      </div>
    );
  }

  return (
    <div ref={panelRef} className="panel queue-detail">
      <div className="queue-detail-head">
        <h2>{label}</h2>
        <button
          type="button"
          className="queue-detail-close-btn"
          aria-label="Close details"
          onClick={handleErrorClose}
        >
          <XIcon />
        </button>
      </div>
      <div
        role="tablist"
        aria-label="Download details"
        className="queue-detail-tabs"
      >
        {TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            id={`queue-detail-${id}-tab-${tab.key}`}
            aria-controls={`queue-detail-${id}-panel-${tab.key}`}
            aria-selected={activeTab === tab.key}
            tabIndex={activeTab === tab.key ? 0 : -1}
            className={`queue-detail-tab${activeTab === tab.key ? " queue-detail-tab--active" : ""}`}
            onClick={() => setActiveTab(tab.key)}
            onKeyDown={(e) => handleTabKeyDown(e, tab.key)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <div className="panel-body">
        {renderActivePanel()}
      </div>
    </div>
  );
}
