import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

interface IndexerStatsItem {
  id: number;
  name: string;
  enabled: boolean;
  status: "ok" | "failing" | "backoff" | "disabled";
  disabled_until: string | null;
  consecutive_failures: number;
  last_error_kind: string | null;
  last_success_at: string | null;
  queries: number;
  query_failures: number;
  grabs: number;
  grab_failures: number;
  failure_rate: number;
  avg_response_ms: number | null;
  queries_last_24h: number;
  grabs_last_24h: number;
  query_limit_per_day: number | null;
  grab_limit_per_day: number | null;
  kind: "torznab" | "cardigann";
  definition_file: string | null;
  url: string | null;
  privacy: "public" | "semi-private" | "private" | null;
  protocol: string;
  category_count: number;
}

interface IndexerStatsResponse {
  days: number;
  items: IndexerStatsItem[];
}

interface TestResult {
  ok: boolean;
  error_kind?: string | null;
  detail?: string | null;
  login_ok?: boolean | null;
  modes?: string[] | null;
  categories?: number[] | null;
  result_count?: number | null;
  sample?: string[] | null;
}

interface FailureItem {
  id: number;
  kind: string;
  error_kind: string | null;
  error_message: string | null;
  elapsed_ms: number | null;
  created_at: string;
}

interface FailuresResponse {
  indexer_id: number;
  days: number;
  limit: number;
  items: FailureItem[];
}

const PERIOD_OPTIONS = [
  { label: "Last 24 hours", days: 1 },
  { label: "Last 7 days", days: 7 },
  { label: "Last 30 days", days: 30 },
];

function statusBadge(status: string, disabledUntil: string | null): string {
  switch (status) {
    case "ok":
      return "OK";
    case "failing":
      return "Failing";
    case "backoff":
      if (disabledUntil) {
        const date = new Date(disabledUntil);
        return `Paused until ${date.toLocaleString()}`;
      }
      return "Paused";
    case "disabled":
      return "Disabled";
    default:
      return status;
  }
}

function privacyTagClass(privacy: string): string {
  switch (privacy) {
    case "public":
      return "tag--ok";
    case "semi-private":
      return "tag--warn";
    case "private":
      return "tag--bad";
    default:
      return "tag--info";
  }
}

function statusTagVariant(status: string): string {
  switch (status) {
    case "ok":
      return "tag--ok";
    case "failing":
    case "backoff":
      return "tag--warn";
    case "disabled":
      return "tag--info";
    default:
      return "tag--info";
  }
}

function failureKindLabel(kind: string): string {
  switch (kind) {
    case "query":
      return "Query";
    case "rss":
      return "RSS";
    case "grab":
      return "Grab";
    default:
      return kind;
  }
}

export default function IndexerActivityPanel() {
  const [days, setDays] = useState(7);
  const queryClient = useQueryClient();
  const [testResults, setTestResults] = useState<Record<number, TestResult>>({});
  const [failuresFor, setFailuresFor] = useState<number | null>(null);

  const statsQuery = useQuery<IndexerStatsResponse>({
    queryKey: ["indexers-stats", days],
    queryFn: () =>
      fetchApi(`/api/v1/indexers/stats?days=${days}`) as Promise<IndexerStatsResponse>,
  });

  const failuresQuery = useQuery<FailuresResponse>({
    queryKey: ["indexer-failures", failuresFor, days],
    enabled: failuresFor !== null,
    queryFn: () => {
      if (failuresFor === null) throw new Error("No indexer selected");
      return fetchApi(
        `/api/v1/indexers/${failuresFor}/failures?days=${days}&limit=50`,
      ) as Promise<FailuresResponse>;
    },
  });

  const toggleFailures = (indexerId: number) => {
    setFailuresFor((prev) => (prev === indexerId ? null : indexerId));
  };

  const testMutation = useMutation({
    mutationFn: async (indexerId: number) =>
      fetchApi(`/api/v1/indexers/${indexerId}/test`, { method: "POST" }) as Promise<TestResult>,
    onSuccess: (data, variables) => {
      setTestResults((prev) => ({ ...prev, [variables]: data }));
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexer-failures"] });
    },
    onError: (error, variables) => {
      setTestResults((prev) => ({
        ...prev,
        [variables]: error instanceof ApiError
          ? { ok: false, detail: error.message }
          : { ok: false, error_kind: "unknown" },
      }));
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexer-failures"] });
    },
  });

  const items = statsQuery.data?.items ?? [];

  return (
    <section
      className="panel settings-panel indexer-activity-panel"
      aria-labelledby="indexer-activity-head"
    >
      <h2
        className="panel-head indexer-activity-head"
        id="indexer-activity-head"
        aria-label="Indexer activity"
      >
        <span>Indexer activity</span>
        <span className="indexer-activity-period">
          <label htmlFor="period-select">Period</label>
          <select
            id="period-select"
            className="settings-field"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {PERIOD_OPTIONS.map((opt) => (
              <option key={opt.days} value={opt.days}>
                {opt.label}
              </option>
            ))}
          </select>
        </span>
      </h2>
      <div className="panel-body">
        {statsQuery.isError ? (
          <p role="alert" className="panel-error">
            {statsQuery.error instanceof ApiError
              ? statsQuery.error.message
              : "Couldn't load indexer stats."}{" "}
            <button className="retry-btn" onClick={() => statsQuery.refetch()}>
              Retry
            </button>
          </p>
        ) : statsQuery.isPending ? (
          <table>
            <tbody>
              <tr>
                <td className="panel-off" colSpan={9}>
                  Loading...
                </td>
              </tr>
            </tbody>
          </table>
        ) : items.length === 0 ? (
          <table>
            <tbody>
              <tr>
                <td className="panel-off" colSpan={9}>
                  No indexers yet.
                </td>
              </tr>
            </tbody>
          </table>
        ) : (
          <table className="settings-table indexers-table">
            <thead>
              <tr>
                <th className="indexers-col-name">Name</th>
                <th className="indexers-col-status">Status</th>
                <th className="hide-mobile indexers-col-queries">Queries</th>
                <th className="hide-mobile indexers-col-grabs">Grabs</th>
                <th className="hide-mobile indexers-col-failure">Failure Rate</th>
                <th className="hide-mobile indexers-col-avg">Avg Response</th>
                <th className="hide-mobile indexers-col-today">Today</th>
                <th className="hide-mobile indexers-col-last-error">Last Error</th>
                <th className="settings-col-actions settings-col-actions--md"></th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const tr = testResults[item.id];
                const failuresOpen = failuresFor === item.id;
                const definitionLabel =
                  item.kind === "cardigann"
                    ? item.definition_file ?? item.name
                    : "Custom Torznab";
                const todayQueries =
                  item.query_limit_per_day != null
                    ? `${item.queries_last_24h} / ${item.query_limit_per_day} queries`
                    : `${item.queries_last_24h} queries`;
                const todayGrabs =
                  item.grab_limit_per_day != null
                    ? `${item.grabs_last_24h} / ${item.grab_limit_per_day} grabs`
                    : `${item.grabs_last_24h} grabs`;
                return (
                  <Fragment key={item.id}>
                    <tr>
                      <td className="t indexers-name-cell">
                        <span className="indexers-name">{item.name}</span>
                        <div className="help-text indexers-meta">
                          {item.privacy && (
                            <span className={`tag ${privacyTagClass(item.privacy)}`}>{item.privacy}</span>
                          )}
                          {`${definitionLabel} · ${item.protocol} · ${item.category_count} ${item.category_count === 1 ? "category" : "categories"}`}
                        </div>
                        {item.last_error_kind === "definition" && (
                          <p className="panel-error">
                            The definition {item.definition_file ?? "file"} couldn't be loaded.
                          </p>
                        )}
                      </td>
                      <td className="t indexers-status-cell">
                        <span className={`tag ${statusTagVariant(item.status)}`}>
                          <span>{statusBadge(item.status, item.disabled_until)}</span>
                        </span>
                      </td>
                      <td className="t hide-mobile">
                        {item.queries}
                        {item.query_failures > 0 && (
                          <button
                            type="button"
                            className="indexers-failed-count text-red-600 dark:text-red-400 ml-1"
                            aria-expanded={failuresOpen}
                            aria-controls={
                              failuresOpen ? `indexers-failures-${item.id}` : undefined
                            }
                            onClick={() => toggleFailures(item.id)}
                          >
                            {item.query_failures} failed
                          </button>
                        )}
                      </td>
                      <td className="t hide-mobile">
                        {item.grabs}
                        {item.grab_failures > 0 && (
                          <button
                            type="button"
                            className="indexers-failed-count text-red-600 dark:text-red-400 ml-1"
                            aria-expanded={failuresOpen}
                            aria-controls={
                              failuresOpen ? `indexers-failures-${item.id}` : undefined
                            }
                            onClick={() => toggleFailures(item.id)}
                          >
                            {item.grab_failures} failed
                          </button>
                        )}
                      </td>
                      <td
                        className="t hide-mobile"
                        title={`${(item.failure_rate * 100).toFixed(1)}%`}
                      >
                        {(item.failure_rate * 100).toFixed(1)}%
                      </td>
                      <td className="t hide-mobile">
                        {item.avg_response_ms != null ? `${item.avg_response_ms} ms` : "—"}
                      </td>
                      <td
                        className="t hide-mobile indexers-today-cell"
                        title={`${todayQueries} · ${todayGrabs}`}
                      >
                        {todayQueries}
                        {" "}
                        <span className="ml-2">{todayGrabs}</span>
                      </td>
                      <td
                        className="t hide-mobile indexers-last-error-cell"
                        title={item.last_error_kind ?? undefined}
                      >
                        {item.last_error_kind ? item.last_error_kind : "—"}
                      </td>
                      <td className="settings-col-actions settings-col-actions--md">
                        <div
                          style={{
                            display: "flex",
                            justifyContent: "flex-end",
                            gap: "6px",
                            alignItems: "center",
                          }}
                        >
                          <button
                            className="btn btn--ghost"
                            onClick={() => testMutation.mutate(item.id)}
                            disabled={testMutation.isPending}
                          >
                            {testMutation.isPending && testMutation.variables === item.id
                              ? "Testing…"
                              : "Test"}
                          </button>
                        </div>
                      </td>
                    </tr>
                    {tr && (
                      <tr className="indexers-test-row">
                        <td colSpan={9}>
                          {tr.ok ? (
                            <div role="status">
                              <span className="tag tag--ok">Test passed</span>
                              {tr.login_ok != null && (
                                <span>{tr.login_ok ? "Login: ok" : "Login: failed"}</span>
                              )}
                              {tr.modes && tr.modes.length > 0 && (
                                <span>Modes: {tr.modes.join(", ")}</span>
                              )}
                              {Array.isArray(tr.categories) && (
                                <span>Categories: {tr.categories.length}</span>
                              )}
                              {typeof tr.result_count === "number" && (
                                <span>Results: {tr.result_count}</span>
                              )}
                              {tr.sample && tr.sample.length > 0 && (
                                <ul>
                                  {tr.sample.slice(0, 3).map((title, index) => (
                                    <li key={`${index}-${title}`}>{title}</li>
                                  ))}
                                </ul>
                              )}
                            </div>
                          ) : (
                            <p className="panel-error" role="alert">
                              Test failed: {tr.detail ?? tr.error_kind ?? "unknown"}
                            </p>
                          )}
                        </td>
                      </tr>
                    )}
                    {failuresOpen && (
                      <tr className="indexers-failures-row" id={`indexers-failures-${item.id}`}>
                        <td colSpan={9}>
                          {failuresQuery.isError ? (
                            <p role="alert" className="panel-error">
                              {failuresQuery.error instanceof ApiError
                                ? failuresQuery.error.message
                                : "Couldn't load indexer failures."}{" "}
                              <button className="retry-btn" onClick={() => failuresQuery.refetch()}>
                                Retry
                              </button>
                            </p>
                          ) : failuresQuery.isPending ? (
                            <p className="panel-off">Loading failures…</p>
                          ) : failuresQuery.data?.items.length === 0 ? (
                            <p className="panel-off">No failures in the selected period.</p>
                          ) : (
                            <>
                              <table className="indexers-failures-table">
                                <thead>
                                  <tr>
                                    <th className="indexers-failures-col-time">Time</th>
                                    <th className="indexers-failures-col-type">Type</th>
                                    <th className="indexers-failures-col-error">Error</th>
                                    <th className="indexers-failures-col-response">Response</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {failuresQuery.data?.items.map((failure) => (
                                    <tr key={failure.id}>
                                      <td>{new Date(failure.created_at).toLocaleString()}</td>
                                      <td>{failureKindLabel(failure.kind)}</td>
                                      <td className="indexers-failures-error-cell">
                                        {failure.error_kind && (
                                          <span className="indexers-failures-error-kind">
                                            {failure.error_kind}
                                          </span>
                                        )}
                                        {failure.error_message != null ? (
                                          <span className="indexers-failures-error-message">
                                            {failure.error_message}
                                          </span>
                                        ) : (
                                          <span className="indexers-failures-error-message">—</span>
                                        )}
                                      </td>
                                      <td>
                                        {failure.elapsed_ms != null
                                          ? `${failure.elapsed_ms} ms`
                                          : "—"}
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                              {failuresQuery.data &&
                                failuresQuery.data.items.length === failuresQuery.data.limit && (
                                  <p className="help-text">
                                    Showing the {failuresQuery.data.limit} most recent failures.
                                  </p>
                                )}
                            </>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
