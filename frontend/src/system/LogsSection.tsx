import { Fragment, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi } from "../api";

/* ── types matching backend log endpoint ────────────────────────── */

const LOG_COMPONENTS = [
  "catalog",
  "decisions",
  "downloads",
  "http",
  "importer",
  "indexers",
  "media_server",
  "notifications",
  "other",
  "requests",
  "server",
] as const;

type LogComponent = (typeof LOG_COMPONENTS)[number];

const LOG_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"] as const;
type LogLevel = (typeof LOG_LEVELS)[number];

interface LogEntry {
  time: string;
  level: LogLevel | "CRITICAL";
  logger: string;
  component: LogComponent;
  message: string;
  exception: string | null;
}

interface LogsResponse {
  components: LogComponent[];
  entries: LogEntry[];
}

interface LogFilters {
  component: LogComponent | "";
  level: LogLevel;
}

/* ── human-readable labels ──────────────────────────────────────── */

const COMPONENT_LABELS: Record<LogComponent, string> = {
  catalog: "Catalog",
  decisions: "Decisions",
  downloads: "Downloads",
  http: "HTTP requests",
  importer: "Importer",
  indexers: "Indexers",
  media_server: "Media server",
  notifications: "Notifications",
  other: "Other",
  requests: "Requests",
  server: "Server",
};

const LEVEL_LABELS: Record<LogLevel, string> = {
  DEBUG: "Debug",
  INFO: "Info",
  WARNING: "Warning",
  ERROR: "Error",
};

/* ── helpers ────────────────────────────────────────────────────── */

function buildQuery(filters: LogFilters): string {
  const params = new URLSearchParams();
  if (filters.component) {
    params.set("component", filters.component);
  }
  params.set("level", filters.level);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

function formatTime(iso: string): { display: string; title: string } {
  const d = new Date(iso);
  return {
    display: d.toLocaleTimeString(undefined, {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }),
    title: d.toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "medium",
    }),
  };
}

function levelClass(level: LogEntry["level"]): string {
  const base = "logs-level";
  if (level === "ERROR" || level === "CRITICAL") {
    return `${base} logs-level--error`;
  }
  if (level === "WARNING") {
    return `${base} logs-level--warning`;
  }
  return base;
}

/* ── component ──────────────────────────────────────────────────── */

export default function LogsSection() {
  const queryClient = useQueryClient();
  const [filters, setFilters] = useState<LogFilters>({
    component: "",
    level: "WARNING",
  });
  const [expanded, setExpanded] = useState<Set<number>>(new Set());

  const { data, isPending, isError, refetch } = useQuery<LogsResponse>({
    queryKey: ["logs", filters],
    queryFn: async () =>
      fetchApi(`/api/v1/logs${buildQuery(filters)}`) as Promise<LogsResponse>,
  });

  function toggleRow(index: number) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(index)) {
        next.delete(index);
      } else {
        next.add(index);
      }
      return next;
    });
  }

  function handleRefresh() {
    queryClient.invalidateQueries({ queryKey: ["logs"] });
  }

  return (
    <div className="panel-body">
      <div className="logs-toolbar">
        <label htmlFor="logs-component">Component</label>
        <select
          id="logs-component"
          className="settings-field"
          value={filters.component}
          onChange={(e) =>
            setFilters((f) => ({
              ...f,
              component: e.target.value as LogComponent | "",
            }))
          }
        >
          <option value="">All</option>
          {LOG_COMPONENTS.map((c) => (
            <option key={c} value={c}>
              {COMPONENT_LABELS[c]}
            </option>
          ))}
        </select>

        <label htmlFor="logs-level">Level</label>
        <select
          id="logs-level"
          className="settings-field"
          value={filters.level}
          onChange={(e) =>
            setFilters((f) => ({
              ...f,
              level: e.target.value as LogLevel,
            }))
          }
        >
          {LOG_LEVELS.map((l) => (
            <option key={l} value={l}>
              {LEVEL_LABELS[l]}
            </option>
          ))}
        </select>

        <button type="button" className="btn" onClick={handleRefresh}>
          Refresh
        </button>
      </div>

      {isPending ? (
        Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="settings-row">
            <span className="skeleton" />
            <span className="skeleton" />
            <span className="skeleton" />
            <span className="skeleton" />
          </div>
        ))
      ) : isError ? (
        <p className="panel-error mt-2">
          Couldn&apos;t load logs.{" "}
          <button className="retry-btn" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <div className="logs-table-scroll">
          <table className="settings-table logs-table">
            <colgroup>
              <col className="logs-col-time" />
              <col className="logs-col-level" />
              <col className="logs-col-component" />
              <col className="logs-col-message" />
            </colgroup>
            <thead>
              <tr>
                <th>Time</th>
                <th>Level</th>
                <th>Component</th>
                <th>Message</th>
              </tr>
            </thead>
            <tbody>
              {data && data.entries.length > 0 ? (
                data.entries.map((entry, index) => {
                  const isExpanded = expanded.has(index);
                  const time = formatTime(entry.time);
                  return (
                    <Fragment key={`${index}-${entry.time}`}>
                      <tr
                        className="logs-row"
                        onClick={() => toggleRow(index)}
                        aria-expanded={isExpanded}
                      >
                        <td className="logs-col-time" title={time.title}>
                          {time.display}
                        </td>
                        <td className={levelClass(entry.level)}>
                          {entry.level}
                        </td>
                        <td className="logs-col-component">
                          {COMPONENT_LABELS[entry.component]}
                        </td>
                        <td className="logs-col-message">
                          <span className="logs-message-text">
                            {entry.message}
                          </span>
                          <button
                            type="button"
                            className="logs-details-btn"
                            aria-expanded={isExpanded}
                            aria-label={
                              isExpanded ? "Hide details" : "Show details"
                            }
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleRow(index);
                            }}
                          >
                            {isExpanded ? "Hide" : "Details"}
                          </button>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr className="logs-row--detail">
                          <td colSpan={4} className="logs-detail-cell">
                            <div className="logs-detail-message">
                              {entry.message}
                            </div>
                            {entry.exception && entry.exception.trim() !== "" && (
                              <pre className="logs-exception">
                                {entry.exception}
                              </pre>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={4} className="panel-off">
                    No log entries for this filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
