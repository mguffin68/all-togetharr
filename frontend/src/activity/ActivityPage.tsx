import { useState } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import {
  HISTORY_TYPE_WORDS,
  historyEventDetails,
  historyTypeLabel,
} from "../titles/historyEvent";

interface HistoryItem {
  id: number;
  title_id: number;
  title_name: string | null;
  type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

interface HistoryListResponse {
  items: HistoryItem[];
  total: number;
  page: number;
  page_size: number;
}

interface BlocklistItem {
  id: number;
  title_id: number;
  title_name: string;
  indexer_id: number;
  release_name: string;
  release_guid: string | null;
  reason: string;
  download_id: number | null;
  created_at: string;
}

interface BlocklistListResponse {
  items: BlocklistItem[];
  total: number;
  page: number;
  page_size: number;
}

function tabClass({ isActive }: { isActive: boolean }): string {
  return `settings-tab${isActive ? " settings-tab--active" : ""}`;
}

function Pager({
  page,
  total,
  pageSize,
  onPage,
}: {
  page: number;
  total: number;
  pageSize: number;
  onPage: (page: number) => void;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="flex items-center gap-2 mt-2">
      <button
        className="btn btn--ghost"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
      >
        Previous
      </button>
      <span className="mute">
        Page {page} of {totalPages}
      </span>
      <button
        className="btn btn--ghost"
        disabled={page >= totalPages}
        onClick={() => onPage(page + 1)}
      >
        Next
      </button>
    </div>
  );
}

function HistoryTab({ pageSize = 50 }: { pageSize?: number }) {
  const [page, setPage] = useState(1);
  const [typeFilter, setTypeFilter] = useState("");

  const query = useQuery<HistoryListResponse>({
    queryKey: ["all-history", page, pageSize, typeFilter],
    queryFn: () =>
      fetchApi(
        `/api/v1/history?page=${page}&page_size=${pageSize}${
          typeFilter ? `&type=${typeFilter}` : ""
        }`,
      ) as Promise<HistoryListResponse>,
  });

  const items = query.data?.items ?? [];

  return (
    <div className="panel-body">
      <div className="flex items-center justify-between gap-2">
        <label className="flex items-center gap-2">
          <span className="mute">Event type</span>
          <select
            aria-label="Event type"
            className="settings-field"
            value={typeFilter}
            onChange={(e) => {
              setTypeFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All</option>
            {Object.entries(HISTORY_TYPE_WORDS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof ApiError
            ? query.error.message
            : "Couldn't load activity."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <table>
          <thead>
            <tr>
              <th style={{ width: "22%" }}>Time</th>
              <th style={{ width: "24%" }}>Title</th>
              <th style={{ width: "18%" }}>Event</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={4}>
                  {query.isPending ? "Looking for activity…" : "No activity yet."}
                </td>
              </tr>
            ) : (
              items.map((item) => (
                <tr key={item.id}>
                  <td className="t">{new Date(item.created_at).toLocaleString()}</td>
                  <td className="t">
                    {item.title_name === null ? (
                      <span className="mute">Deleted title</span>
                    ) : (
                      <Link to={`/titles/${item.title_id}`}>{item.title_name}</Link>
                    )}
                  </td>
                  <td>{historyTypeLabel(item.type)}</td>
                  <td className="t">{historyEventDetails(item.type, item.payload)}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      )}
      {!query.isError && !query.isPending && (
        <Pager page={page} total={query.data?.total ?? 0} pageSize={pageSize} onPage={setPage} />
      )}
    </div>
  );
}

function BlocklistTab({
  role,
  pageSize = 50,
}: {
  role: string | null;
  pageSize?: number;
}) {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [confirmClear, setConfirmClear] = useState(false);
  const isAdmin = role === "admin";

  const query = useQuery<BlocklistListResponse>({
    queryKey: ["blocklist", page, pageSize],
    queryFn: () =>
      fetchApi(
        `/api/v1/blocklist?page=${page}&page_size=${pageSize}`,
      ) as Promise<BlocklistListResponse>,
  });

  const removeMutation = useMutation({
    mutationFn: (id: number) =>
      fetchApi(`/api/v1/blocklist/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["blocklist"] });
    },
  });

  const clearMutation = useMutation({
    mutationFn: () => fetchApi("/api/v1/blocklist", { method: "DELETE" }),
    onSuccess: () => {
      setConfirmClear(false);
      queryClient.invalidateQueries({ queryKey: ["blocklist"] });
    },
  });

  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;

  return (
    <div className="panel-body">
      {isAdmin && total > 0 && (
        <div className="flex items-center justify-end gap-2">
          {confirmClear ? (
            <span className="flex items-center gap-2">
              <span className="mute">Clear {total} entries?</span>
              <button
                className="btn btn--danger"
                disabled={clearMutation.isPending}
                onClick={() => clearMutation.mutate()}
              >
                Confirm
              </button>
              <button
                className="btn btn--ghost"
                onClick={() => setConfirmClear(false)}
              >
                Cancel
              </button>
            </span>
          ) : (
            <button className="btn btn--danger" onClick={() => setConfirmClear(true)}>
              Clear all
            </button>
          )}
        </div>
      )}
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof ApiError
            ? query.error.message
            : "Couldn't load the blocklist."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <table>
          <thead>
            <tr>
              <th style={{ width: "20%" }}>Time</th>
              <th style={{ width: "20%" }}>Title</th>
              <th style={{ width: "34%" }}>Release</th>
              <th style={{ width: "16%" }}>Reason</th>
              <th style={{ width: "10%" }}></th>
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={5}>
                  {query.isPending ? "Looking for blocklist…" : "Blocklist is empty."}
                </td>
              </tr>
            ) : (
              items.map((item) => (
                <tr key={item.id}>
                  <td className="t">{new Date(item.created_at).toLocaleString()}</td>
                  <td className="t">
                    <Link to={`/titles/${item.title_id}`}>{item.title_name}</Link>
                  </td>
                  <td className="t">{item.release_name}</td>
                  <td className="t">{item.reason}</td>
                  <td>
                    <button
                      className="btn btn--danger"
                      disabled={removeMutation.isPending}
                      onClick={() => removeMutation.mutate(item.id)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      )}
      {!query.isError && !query.isPending && (
        <Pager page={page} total={total} pageSize={pageSize} onPage={setPage} />
      )}
      {removeMutation.isError && (
        <p className="panel-error mt-1">
          {removeMutation.error instanceof ApiError
            ? removeMutation.error.message
            : "Couldn't remove the entry."}
        </p>
      )}
      {clearMutation.isError && (
        <p className="panel-error mt-1">
          {clearMutation.error instanceof ApiError
            ? clearMutation.error.message
            : "Couldn't clear the blocklist."}
        </p>
      )}
    </div>
  );
}

export default function ActivityPage({
  role,
  historyPageSize = 50,
  blocklistPageSize = 50,
}: {
  role: string | null;
  historyPageSize?: number;
  blocklistPageSize?: number;
}) {
  const location = useLocation();
  const isBlocklist = location.pathname.endsWith("/blocklist");

  return (
    <div>
      <nav className="settings-tabs" role="tablist" aria-label="Activity tabs">
        <NavLink
          to="/system/activity/history"
          role="tab"
          className={({ isActive }) => tabClass({ isActive: isActive || !isBlocklist })}
        >
          History
        </NavLink>
        <NavLink
          to="/system/activity/blocklist"
          role="tab"
          className={({ isActive }) => tabClass({ isActive: isActive || isBlocklist })}
        >
          Blocklist
        </NavLink>
      </nav>
      {isBlocklist ? (
        <BlocklistTab role={role} pageSize={blocklistPageSize} />
      ) : (
        <HistoryTab pageSize={historyPageSize} />
      )}
    </div>
  );
}
