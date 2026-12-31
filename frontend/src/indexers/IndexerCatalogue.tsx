import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import CustomDefinitionDialog from "./CustomDefinitionDialog";

interface IndexerDefinition {
  file: string;
  id: string;
  name: string;
  description: string;
  type: "public" | "semi-private" | "private" | null;
  language: string | null;
  protocol: string | null;
  custom: boolean;
  families?: ("Movies" | "TV")[];
  needs_login?: boolean;
  captcha?: boolean;
}

interface IndexerDefinitionsResponse {
  items: IndexerDefinition[];
  total: number;
  page: number;
  page_size: number;
  updated_at?: string | null;
}

interface RefreshResponse {
  ok: boolean;
  skipped: boolean;
  updated: number;
  unchanged: number;
  refused: number;
  error: string | null;
}

const PAGE_SIZE = 50;

const TYPE_OPTIONS = [
  { label: "All", value: "" },
  { label: "Public", value: "public" },
  { label: "Semi-private", value: "semi-private" },
  { label: "Private", value: "private" },
];

function typeTagClass(type: "public" | "semi-private" | "private"): string {
  if (type === "public") return "tag tag--ok";
  if (type === "semi-private") return "tag tag--warn";
  return "tag tag--bad";
}

export default function IndexerCatalogue({
  onAdd,
  onClose,
}: {
  onAdd: (file: string) => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState("");
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [languageInput, setLanguageInput] = useState("");
  const [language, setLanguage] = useState("");
  const [page, setPage] = useState(1);
  const [refreshResult, setRefreshResult] = useState<RefreshResponse | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [showCustom, setShowCustom] = useState(false);

  /* Debounce the search input before it changes the query. On mount the
     trimmed input already equals q, so the effect never resets the page. */
  useEffect(() => {
    const next = searchInput.trim();
    if (next === q) return;
    const t = setTimeout(() => {
      setQ(next);
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [searchInput, q]);

  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (type) params.set("type", type);
  if (language) params.set("language", language);
  params.set("page", String(page));
  params.set("page_size", String(PAGE_SIZE));

  const {
    data,
    isPending,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["indexer-definitions", q, type, language, page],
    queryFn: () =>
      fetchApi(`/api/v1/indexer-definitions?${params.toString()}`) as Promise<IndexerDefinitionsResponse>,
  });

  /* Clamp the page when the catalogue shrinks below it. */
  useEffect(() => {
    if (!data) return;
    const pages = Math.ceil(data.total / PAGE_SIZE);
    if (page <= Math.max(1, pages)) return;
    // Every other cached page was read before the catalogue shrank: drop them,
    // so the last page is loaded again instead of showing the old total first.
    queryClient.removeQueries({ queryKey: ["indexer-definitions"], type: "inactive" });
    setPage(Math.max(1, pages));
  }, [data, page, queryClient]);

  const refreshMutation = useMutation({
    mutationFn: () =>
      fetchApi("/api/v1/indexer-definitions/refresh", { method: "POST" }) as Promise<RefreshResponse>,
    onMutate: () => {
      setRefreshResult(null);
      setRefreshError(null);
    },
    onSuccess: (result) => {
      setRefreshResult(result);
      queryClient.invalidateQueries({ queryKey: ["indexer-definitions"] });
    },
    onError: (err) => {
      setRefreshError(err instanceof ApiError ? err.message : "Refresh failed.");
    },
  });

  const total = data?.total ?? 0;
  const items = data?.items ?? [];
  const totalPages = Math.ceil(total / PAGE_SIZE);
  const displayPage = Math.min(page, Math.max(1, totalPages));
  const start = total === 0 ? 0 : (displayPage - 1) * PAGE_SIZE + 1;
  const end = Math.min(displayPage * PAGE_SIZE, total);
  const hasFilter = q !== "" || type !== "" || language !== "";

  // Past the last page: the effect above is moving to it, so keep loading.
  const loading = isPending || (data !== undefined && page > Math.max(1, totalPages));

  const errorMessage =
    error instanceof ApiError
      ? error.message
      : error instanceof Error
        ? error.message
        : "Failed to load definitions.";

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">
        Add indexer
        <button type="button" className="btn btn--ghost" onClick={onClose}>
          Close
        </button>
      </h2>
      <div className="panel-body">
        <form className="settings-stack" role="search" onSubmit={(e) => e.preventDefault()}>
          <div className="form-row">
            <label htmlFor="indexer-catalogue-search">Search</label>
            <input
              id="indexer-catalogue-search"
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search"
            />
          </div>
          <div className="form-row">
            <label htmlFor="indexer-catalogue-privacy">Privacy</label>
            <select
              id="indexer-catalogue-privacy"
              value={type}
              onChange={(e) => {
                setType(e.target.value);
                setPage(1);
              }}
            >
              {TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
          <div className="form-row">
            <label htmlFor="indexer-catalogue-language">Language</label>
            <input
              id="indexer-catalogue-language"
              type="text"
              value={languageInput}
              onChange={(e) => {
                const v = e.target.value;
                setLanguageInput(v);
                setLanguage(v.trim());
                setPage(1);
              }}
              placeholder="Language"
            />
          </div>
        </form>

        <div>
          <button
            type="button"
            className="btn btn--ghost"
            disabled={refreshMutation.isPending}
            onClick={() => refreshMutation.mutate()}
          >
            {refreshMutation.isPending ? "Refreshing…" : "Refresh definitions"}
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => setShowCustom(true)}>
            Custom definitions
          </button>
          {!isPending && data && (
            <span className="help-text">
              {data?.updated_at
                ? `Last updated ${new Date(data.updated_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}`
                : "Definitions have never been downloaded."}
            </span>
          )}
          {refreshError && (
            <div className="panel-error" role="alert">
              {refreshError}
            </div>
          )}
          {refreshResult && !refreshResult.ok && (
            <div className="panel-error" role="alert">
              {refreshResult.error ?? "Refresh failed."}
            </div>
          )}
          {refreshResult && refreshResult.ok && refreshResult.skipped && (
            <p className="help-text">The catalogue is already being refreshed.</p>
          )}
          {refreshResult && refreshResult.ok && !refreshResult.skipped && (
            <p className="help-text">
              Updated {refreshResult.updated}, unchanged {refreshResult.unchanged}, refused{" "}
              {refreshResult.refused}.
            </p>
          )}
        </div>

        {loading &&
          Array.from({ length: 5 }, (_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
            </div>
          ))}

        {isError && (
          <div>
            <div className="panel-error" role="alert">
              {errorMessage}
            </div>
            <button type="button" className="btn btn--ghost" onClick={() => refetch()}>
              Retry
            </button>
          </div>
        )}

        {!loading && !isError && total === 0 && !hasFilter && (
          <div>
            <p className="panel-off">The definition catalogue has not been downloaded yet.</p>
            <p className="help-text">
              Use Refresh definitions, or check System &gt; Health.
            </p>
          </div>
        )}

        {!loading && !isError && total === 0 && hasFilter && (
          <p className="panel-off">No definitions match these filters.</p>
        )}

        {!loading && !isError && total > 0 && (
          <div>
            <table className="settings-table">
              <thead>
                <tr>
                  <th className="settings-col-name">Name</th>
                  <th className="indexer-catalogue-col-privacy">Privacy</th>
                  <th className="settings-col-status">Tags</th>
                  <th className="settings-col-status">Language</th>
                  <th className="settings-col-actions--sm">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.file}>
                    <td className="indexer-catalogue-name" title={item.description}>
                      <strong>{item.name}</strong>
                      <span className="help-text">{item.description}</span>
                      {(() => {
                        const families = item.families ?? [];
                        const needsLogin = item.needs_login === true;
                        const captcha = item.captcha === true;
                        if (families.length === 0 && !needsLogin && !captcha) return null;
                        return (
                          <span className="indexer-catalogue-meta">
                            {families.map((family) => (
                              <span key={family} className="tag tag--neutral">
                                {family}
                              </span>
                            ))}
                            {needsLogin && !captcha && (
                              <span className="tag tag--info">Needs login</span>
                            )}
                            {captcha && <span className="tag tag--warn">Captcha</span>}
                          </span>
                        );
                      })()}
                    </td>
                    <td>
                      {item.type && <span className={typeTagClass(item.type)}>{item.type}</span>}
                    </td>
                    <td>{item.custom && <span className="tag tag--info">custom</span>}</td>
                    <td>{item.language}</td>
                    <td className="settings-col-actions--sm">
                      <button
                        type="button"
                        className="btn btn--ghost"
                        aria-label={`Add ${item.name}`}
                        onClick={() => onAdd(item.file)}
                      >
                        Add
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div>
              <span className="help-text">
                Showing {start}–{end} of {total}
              </span>
              <button
                type="button"
                className="btn btn--ghost"
                disabled={displayPage <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <button
                type="button"
                className="btn btn--ghost"
                disabled={displayPage >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>
      {showCustom && <CustomDefinitionDialog onClose={() => setShowCustom(false)} />}
    </section>
  );
}
