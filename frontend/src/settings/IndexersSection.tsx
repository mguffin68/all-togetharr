import { useCallback, useEffect, useState, useRef, Fragment } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { fetchApi, ApiError } from "../api";
import { currentSession } from "../session";
import { useSavedForm } from "../useSavedForm";
import IndexerCatalogue from "../indexers/IndexerCatalogue";
import IndexerDefinitionForm from "../indexers/IndexerDefinitionForm";
import IndexerEditDialog from "../indexers/IndexerEditDialog";
import IndexerBulkToolbar from "./IndexerBulkToolbar";
import IndexerActivityPanel from "./IndexerActivityPanel";

/* ── types matching backend → all_togetharr/indexers/routes.py ── */

export interface Indexer {
  id: number;
  name: string;
  base_url: string | null;
  kind?: "torznab" | "cardigann";
  definition_file?: string | null;
  url?: string | null;
  privacy?: "public" | "semi-private" | "private" | null;
  has_api_key: boolean;
  categories: number[];
  priority: number;
  enabled: boolean;
  last_success_at: string | null;
  last_error_kind: string | null;
  consecutive_failures: number;
  query_limit_per_day: number | null;
  grab_limit_per_day: number | null;
  disabled_until: string | null;
}

interface UpdatePayload {
  name?: string;
  base_url?: string;
  api_key?: string;
  categories?: number[];
  priority?: number;
  enabled?: boolean;
  query_limit_per_day?: number | null;
  grab_limit_per_day?: number | null;
}

interface FlaresolverrSetting {
  key: string;
  value: string | null;
  secret: boolean;
  is_set: boolean;
}

interface EditFormState {
  name: string;
  base_url: string;
  api_key: string;
  categories: string;    // comma-separated
  priority: string;      // text while editing
  enabled: boolean;
  queryLimitPerDay: string;
  grabLimitPerDay: string;
}

type View =
  | { kind: "list" }
  | { kind: "catalogue" }
  | { kind: "add-definition"; file: string }
  | { kind: "edit-definition"; id: number };

/* ── helpers ── */

function defaultEditState(): EditFormState {
  return {
    name: "",
    base_url: "",
    api_key: "",
    categories: "2000",
    priority: "25",
    enabled: true,
    queryLimitPerDay: "",
    grabLimitPerDay: "",
  };
}

/* ── main section component ── */

export default function IndexersSection({ compact = false }: { compact?: boolean } = {}) {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<EditFormState>(() => defaultEditState());
  const [formError, setFormError] = useState<string | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);
  const [view, setView] = useState<View>({ kind: "list" });
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkPending, setBulkPending] = useState<null | "enable" | "disable" | "delete">(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [bulkError, setBulkError] = useState<string | null>(null);
  const selectAllRef = useRef<HTMLInputElement>(null);

  const {
    data,
    isPending,
    isError,
    refetch,
  } = useQuery<Indexer[]>({
    queryKey: ["indexers"],
    queryFn: () => fetchApi("/api/v1/indexers") as Promise<Indexer[]>,
  });

  /* ── bulk selection ── */

  // Drop selected ids that are no longer in the configured list.
  useEffect(() => {
    const ids = new Set((data ?? []).map((it) => it.id));
    setSelected((prev) => {
      let changed = false;
      const next = new Set<number>();
      prev.forEach((id) => {
        if (ids.has(id)) next.add(id);
        else changed = true;
      });
      return changed ? next : prev;
    });
  }, [data]);

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate =
        selected.size > 0 && selected.size < (data?.length ?? 0);
    }
  }, [selected, data?.length ?? 0]);

  // Never leave an armed delete confirmation behind an empty selection.
  useEffect(() => {
    if (selected.size === 0) setConfirmDelete(false);
  }, [selected]);

  /* ── FlareSolverr setting ── */

  const fsQuery = useQuery<FlaresolverrSetting>({
    queryKey: ["setting", "indexers.flaresolverr_url"],
    queryFn: () =>
      fetchApi("/api/v1/settings/indexers.flaresolverr_url") as Promise<FlaresolverrSetting>,
    enabled: !compact,
  });

  const fs = useSavedForm({ url: fsQuery.data?.value ?? "" });
  const fsTrimmed = fs.form.url.trim();
  const fsUrlOk = fsTrimmed.startsWith("http://") || fsTrimmed.startsWith("https://");

  // One mutation for Save and Clear (null), so that only one of them runs and only the last one reports.
  const fsSaveMutation = useMutation({
    mutationFn: ({ value }: { value: string | null; sent: { url: string } }) =>
      fetchApi(
        "/api/v1/settings/indexers.flaresolverr_url",
        value === null ? { method: "DELETE" } : { method: "PUT", body: JSON.stringify({ value }) },
      ) as Promise<FlaresolverrSetting | null>,
    onSuccess: (answer, { sent }) => {
      const key = ["setting", "indexers.flaresolverr_url"];
      // Clear has no answer: nothing is saved any more.
      queryClient.setQueryData<FlaresolverrSetting>(key, (old) => answer ?? (old && { ...old, value: null, is_set: false }));
      queryClient.invalidateQueries({ queryKey: key });
      fs.finish(sent, { url: answer?.value ?? "" });
    },
  });
  const fsSave = (value: string | null) => {
    fs.keep();
    fsSaveMutation.mutate({ value, sent: fs.form });
  };

  const fsTestMutation = useMutation({
    mutationFn: (url: string) =>
      fetchApi("/api/v1/indexers/flaresolverr/test", {
        method: "POST",
        body: JSON.stringify({ url }),
      }) as Promise<{ ok: boolean; version: string | null; detail: string | null }>,
  });

  // A result is only shown next to the address it is about.
  const fsTestStatus = fsTestMutation.variables === fsTrimmed ? fsTestMutation.status : "idle";

  /* ── mutations ── */

  const addMutation = useMutation({
    mutationFn: async (body: { name: string; base_url: string; api_key?: string; categories: number[]; priority: number; enabled: boolean }) =>
      fetchApi("/api/v1/indexers", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
      setAdding(false);
      setEditForm(defaultEditState());
      setFormError(null);
    },
  });

  const editMutation = useMutation({
    mutationFn: async ({ id, body }: { id: number; body: UpdatePayload }) =>
      fetchApi(`/api/v1/indexers/${id}`, {
        method: "PUT",
        body: JSON.stringify(stripBlanks(body)),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
      setEditing(null);
      setFormError(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (indexerId: number) =>
      fetchApi(`/api/v1/indexers/${indexerId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
      setDeleteConfirmId(null);
    },
  });

  const testMutation = useMutation({
    mutationFn: async (indexerId: number) =>
      fetchApi(`/api/v1/indexers/${indexerId}/test`, { method: "POST" }) as Promise<{
        ok: boolean;
        movie_search_params?: string[];
        kind?: string;
        login_ok?: boolean | null;
        result_count?: number | null;
        error_kind?: string | null;
        detail?: string | null;
      }>,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
    },
    onError: () => {
      queryClient.invalidateQueries({ queryKey: ["indexers"] });
      queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
    },
  });

  function testResultForIndexer(indexerId: number) {
    if (testMutation.isPending) return null;
    if (testMutation.status === "error") {
      const variables = testMutation.variables as number | undefined;
      if (variables === indexerId) {
        const msg = (testMutation.error as ApiError | null)?.message;
        return { detail: `Failed: ${msg || "unexpected error"}`, resultType: "failure" };
      }
    }
    if (testMutation.status !== "success") return null;
    if (testMutation.variables !== indexerId) return null;
    const r = testMutation.data as {
      ok: boolean;
      movie_search_params?: string[];
      kind?: string;
      login_ok?: boolean | null;
      result_count?: number | null;
      error_kind?: string | null;
      detail?: string | null;
    };
    if (r.ok) {
      if (r.kind === "cardigann") {
        return {
          detail: `OK — login ${r.login_ok === false ? "failed" : "ok"}, ${r.result_count ?? 0} results`,
          resultType: "success",
        };
      }
      const params = r.movie_search_params || [];
      return { detail: "OK — supports " + params.join(", "), resultType: "success" };
    }
    const suffix = r.detail != null ? ` — ${r.detail}` : "";
    return { detail: `Failed: ${r.error_kind || "unknown"}${suffix}`, resultType: "failure" };
  }

  /* ── bulk selection helpers ── */

  const toggleSelect = (id: number) => {
    setBulkError(null);
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAll = () => {
    setBulkError(null);
    setSelected((prev) =>
      prev.size === (data?.length ?? 0)
        ? new Set<number>()
        : new Set((data ?? []).map((i) => i.id)),
    );
  };

  const runBulk = async (action: "enable" | "disable" | "delete") => {
    const startedIn = currentSession();
    const ids = [...selected];
    setBulkPending(action);
    setBulkError(null);
    const results = await Promise.allSettled(
      ids.map((id) =>
        action === "delete"
          ? fetchApi(`/api/v1/indexers/${id}`, { method: "DELETE" })
          : fetchApi(`/api/v1/indexers/${id}`, {
              method: "PUT",
              body: JSON.stringify({ enabled: action === "enable" }),
            }),
      ),
    );
    if (startedIn !== currentSession()) return;
    setBulkPending(null);
    const succeeded: number[] = [];
    const failedNames: string[] = [];
    let firstMessage = "";
    results.forEach((r, i) => {
      const item = (data ?? []).find((it) => it.id === ids[i]);
      if (r.status === "fulfilled") {
        succeeded.push(ids[i]);
      } else {
        failedNames.push(item?.name ?? `id ${ids[i]}`);
        if (!firstMessage) {
          firstMessage = r.reason instanceof Error ? r.reason.message : "unknown";
        }
      }
    });
    queryClient.invalidateQueries({ queryKey: ["indexers"] });
    queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
    setSelected((prev) => {
      const next = new Set(prev);
      succeeded.forEach((id) => next.delete(id));
      return next;
    });
    setConfirmDelete(false);
    if (failedNames.length > 0) {
      const verb = action === "delete" ? "delete" : "update";
      setBulkError(`Couldn't ${verb} ${failedNames.join(", ")}: ${firstMessage}`);
    }
  };

  /* ── form helpers ── */

  const openAdd = useCallback(() => {
    addMutation.reset();
    setAdding(true);
    setEditing(null);
    setEditForm(defaultEditState());
    setFormError(null);
  }, []);

  const openEdit = useCallback((indexer: Indexer) => {
    editMutation.reset();
    setEditing(indexer.id);
    setAdding(false);
    setEditForm({
      name: indexer.name,
      base_url: indexer.base_url ?? "",
      api_key: "",
      categories: indexer.categories.join(","),
      priority: String(indexer.priority),
      enabled: indexer.enabled,
      queryLimitPerDay: indexer.query_limit_per_day != null ? String(indexer.query_limit_per_day) : "",
      grabLimitPerDay: indexer.grab_limit_per_day != null ? String(indexer.grab_limit_per_day) : "",
    });
    setFormError(null);
  }, []);

  const handleEdit = useCallback((indexer: Indexer) => {
    if ((indexer.kind ?? "torznab") === "cardigann") {
      setView({ kind: "edit-definition", id: indexer.id });
    } else {
      openEdit(indexer);
    }
  }, [openEdit]);

  useEffect(() => {
    const editId = searchParams.get("edit");
    if (editId && data) {
      const id = Number(editId);
      const found = data.find((i) => i.id === id);
      if (found) {
        if ((found.kind ?? "torznab") === "cardigann") {
          setView({ kind: "edit-definition", id });
        } else {
          openEdit(found);
        }
        searchParams.delete("edit");
        setSearchParams(searchParams.toString() ? `?${searchParams.toString()}` : "", { replace: true });
      }
    }
  }, [data, searchParams]);

  const closeForm = useCallback(() => {
    addMutation.reset();
    editMutation.reset();
    setAdding(false);
    setEditing(null);
    setFormError(null);
  }, []);

  /* ── client validation ── */

  function validateAndSubmit() {
    const form = editForm;
    const isEdit = editing !== null;
    const id = isEdit ? editing! : 0;

    if (!form.name.trim()) {
      setFormError("Name is required.");
      return;
    }
    if (!isEdit && !form.api_key.trim() && !hasApikeyParam(form.base_url)) {
      setFormError("API key is required.");
      return;
    }
    const parsedCats = form.categories
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s !== "");
    if (parsedCats.length === 0) {
      setFormError("Categories: expected at least one positive integer (got \"\")");
      return;
    }
    const cats = parsedCats.map(Number);
    if (!cats.every((n) => Number.isInteger(n) && n >= 1)) {
      const msg = `Categories: expected comma-separated positive integers (got "${form.categories}")`;
      setFormError(msg);
      return;
    }
    if (!form.base_url.trim().startsWith("http://") && !form.base_url.trim().startsWith("https://")) {
      setFormError("Base URL must start with http:// or https://");
      return;
    }
    const pri = parseInt(form.priority, 10);
    if (isNaN(pri) || pri < 1 || pri > 50) {
      setFormError("Priority must be a number between 1 and 50.");
      return;
    }

    const queryLimit = form.queryLimitPerDay.trim() === "" ? null : Number(form.queryLimitPerDay);
    const grabLimit = form.grabLimitPerDay.trim() === "" ? null : Number(form.grabLimitPerDay);

    if (queryLimit !== null && (isNaN(queryLimit) || queryLimit < 1)) {
      setFormError("Daily query limit must be a number >= 1.");
      return;
    }
    if (grabLimit !== null && (isNaN(grabLimit) || grabLimit < 1)) {
      setFormError("Daily grab limit must be a number >= 1.");
      return;
    }

    const body: UpdatePayload = {
      name: form.name.trim(),
      base_url: form.base_url.trim(),
      categories: cats,
      priority: pri,
      enabled: form.enabled,
    };

    if (isEdit) {
      body.query_limit_per_day = queryLimit;
      body.grab_limit_per_day = grabLimit;
    } else {
      if (queryLimit !== null) {
        body.query_limit_per_day = queryLimit;
      }
      if (grabLimit !== null) {
        body.grab_limit_per_day = grabLimit;
      }
    }

    if (form.api_key.trim() !== "") {
      body.api_key = form.api_key.trim();
    }

    isEdit ? editMutation.mutate({ id, body }) : addMutation.mutate(body as { name: string; base_url: string; api_key?: string; categories: number[]; priority: number; enabled: boolean });
  }

  /* ── render helpers ── */

  function healthLabel(indexer: Indexer): { text: string; count?: string; title?: string; error?: boolean } {
    if (indexer.consecutive_failures === 0) return { text: "OK" };
    const kind = (indexer.last_error_kind ?? "error").replace(/_/g, " ");
    const n = indexer.consecutive_failures;
    const count = n === 1 ? "1 failure" : `${n} failures`;
    return { text: kind, count, title: `${kind} — ${count} in a row`, error: true };
  }

  /* ── form display ── */

  const showForm = adding || editing !== null;

  /* ── definition views replace the list ── */

  if (view.kind === "catalogue") {
    return (
      <IndexerCatalogue
        onAdd={(file) => setView({ kind: "add-definition", file })}
        onClose={() => setView({ kind: "list" })}
      />
    );
  }

  if (view.kind === "add-definition") {
    return (
      <IndexerDefinitionForm
        file={view.file}
        onSaved={() => {
          queryClient.invalidateQueries({ queryKey: ["indexers"] });
          queryClient.invalidateQueries({ queryKey: ["indexers-stats"] });
          setView({ kind: "list" });
        }}
        onCancel={() => setView({ kind: "catalogue" })}
      />
    );
  }

  if (view.kind === "edit-definition") {
    return (
      <IndexerEditDialog
        indexerId={view.id}
        onSaved={() => setView({ kind: "list" })}
        onClose={() => setView({ kind: "list" })}
      />
    );
  }

  /* ── index rows with inline test results ── */

  const indexRows = data?.map((indexer) => {
    const hr = healthLabel(indexer);
    const lastSuccess =
      indexer.last_success_at != null
        ? new Date(indexer.last_success_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
        : "Never";
    const tr = testResultForIndexer(indexer.id);
    return (
      <Fragment key={indexer.id}>
        <tr>
          <td className="indexers-col-select">
            <input
              type="checkbox"
              aria-label={`Select ${indexer.name}`}
              checked={selected.has(indexer.id)}
              onChange={() => toggleSelect(indexer.id)}
            />
          </td>
          <td className="settings-col-path" title={indexer.kind === "cardigann" ? indexer.definition_file ?? "" : indexer.base_url ?? ""}>
            <div>{indexer.name}</div>
            {indexer.kind === "cardigann" ? (
              <div className="help-text">{indexer.url ?? indexer.definition_file}</div>
            ) : (
              <div style={{ fontSize: "12px", opacity: 0.6 }}>{indexer.base_url}</div>
            )}
          </td>
          <td className="hide-mobile" title={indexer.kind === "cardigann" ? indexer.definition_file ?? "" : "Custom Torznab"}>
            {indexer.kind === "cardigann" ? indexer.definition_file : "Custom Torznab"}
          </td>
          <td className="hide-mobile">
            {indexer.privacy != null ? (
              <span className={`tag ${indexer.privacy === "public" ? "tag--ok" : indexer.privacy === "semi-private" ? "tag--warn" : "tag--bad"}`}>
                <span>{indexer.privacy}</span>
              </span>
            ) : null}
          </td>
          <td className="settings-col-status hide-mobile">{indexer.enabled ? "Yes" : "No"}</td>
          <td className="indexers-col-last hide-mobile" title={lastSuccess}>
            {lastSuccess}
          </td>
          <td className="settings-col-health" title={hr.title}>
            {hr.error ? (
              <>
                <span className="tag tag--bad"><span>{hr.text}</span></span>
                <div className="help-text">{hr.count}</div>
              </>
            ) : (
              <span className="tag tag--ok"><span>OK</span></span>
            )}
          </td>
          <td className="settings-col-actions">
            <div style={{ display: "flex", gap: "0px" }}>
              <button
                className="btn"
                onClick={() => testMutation.mutate(indexer.id)}
                disabled={testMutation.isPending}
              >
                Test
              </button>
              <button
                className="btn btn--ghost"
                onClick={() => handleEdit(indexer)}
              >
                Edit
              </button>
              {deleteConfirmId === indexer.id ? (
                <span>
                  <button
                    className="btn btn--danger"
                    onClick={() => deleteMutation.mutate(indexer.id)}
                    disabled={deleteMutation.isPending}
                  >
                    Confirm
                  </button>{" "}
                  <button className="btn btn--ghost" onClick={() => setDeleteConfirmId(null)}>
                    Cancel
                  </button>
                </span>
              ) : (
                <button
                  className="btn btn--danger"
                  onClick={() => setDeleteConfirmId(indexer.id)}
                  disabled={deleteMutation.isPending}
                >
                  Remove
                </button>
              )}
            </div>
          </td>
        </tr>
        {tr && (
          <tr>
            <td colSpan={8} className="panel-off">
              {tr.resultType === "failure" ? (
                <span className="panel-error">{tr.detail}</span>
              ) : (
                tr.detail
              )}
            </td>
          </tr>
        )}
      </Fragment>
    );
  });

  return (
    <>
    <section className="panel settings-panel" aria-labelledby="indexers-head">
      <h2 className="panel-head" id="indexers-head">Indexers</h2>
      <div className="panel-body">
        <IndexerBulkToolbar
          selectedCount={selected.size}
          pending={bulkPending}
          confirmDelete={confirmDelete}
          error={bulkError}
          onEnable={() => runBulk("enable")}
          onDisable={() => runBulk("disable")}
          onDeleteRequest={() => setConfirmDelete(true)}
          onConfirmDelete={() => runBulk("delete")}
          onCancelDelete={() => setConfirmDelete(false)}
        />
        {isPending ? (
          Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))
        ) : data && data.length === 0 ? (
          <table className="settings-table indexers-configured-table">
            <tbody>
              <tr>
                <td colSpan={8} className="panel-off">
                  No indexers yet.
                </td>
              </tr>
            </tbody>
          </table>
         ) : (
           <table className="settings-table indexers-configured-table">
             <thead>
               <tr>
                 <th className="indexers-col-select">
                   <input
                     type="checkbox"
                     aria-label="Select all indexers"
                     ref={selectAllRef}
                     checked={(data?.length ?? 0) > 0 && (data ?? []).every((i) => selected.has(i.id))}
                     onChange={toggleSelectAll}
                   />
                 </th>
                 <th className="settings-col-path">Name</th>
                 <th className="indexers-col-definition hide-mobile">Definition</th>
                 <th className="hide-mobile indexers-col-privacy">Privacy</th>
                 <th className="settings-col-status hide-mobile">Enabled</th>
                 <th className="indexers-col-last hide-mobile">Last success</th>
                 <th className="settings-col-health">Health</th>
                 <th className="settings-col-actions">Actions</th>
               </tr>
             </thead>
             <tbody>
               {indexRows}
             </tbody>
           </table>
         )}

        {!compact && !isPending && !isError && data && data.length === 0 && (
          <p className="help-text">
            Moving from Prowlarr? <Link to="/settings/migrate" className="link">Import them</Link>
          </p>
        )}
        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load indexers.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}
        {(adding && addMutation.error) || (editing !== null && editMutation.error) ? (
          <p className="panel-error mt-1">{(adding ? addMutation.error : editMutation.error as ApiError | null)?.message}</p>
        ) : null}

        {showForm ? (
          <form
            className="settings-add-form"
            style={{ display: "flex", flexDirection: "column", gap: "6px", marginBottom: "8px" }}
            onSubmit={(e) => {
              e.preventDefault();
              validateAndSubmit();
            }}
          >
            <label htmlFor="indexer-name">Name</label>
            <input
              id="indexer-name"
              autoFocus
              className="settings-field"
              placeholder=" indexer name"
              autoComplete="off"
              value={editForm.name}
              onChange={(e) => setEditForm((f) => ({ ...f, name: e.target.value }))}
            />
            <label htmlFor="indexer-base-url">Base URL</label>
            <input
              id="indexer-base-url"
              className="settings-field"
              placeholder="http://prowlarr:9696/1/api"
              autoComplete="off"
              value={editForm.base_url}
              onChange={(e) => setEditForm((f) => ({ ...f, base_url: e.target.value }))}
            />
            <p className="help-text">
              For Prowlarr, use the indexer&apos;s Torznab feed URL:{" "}
              http://&lt;prowlarr&gt;:9696/&lt;indexer id&gt;/api.
            </p>
            <label htmlFor="indexer-api-key">API key</label>
            <input
              id="indexer-api-key"
              type="password"
              className="settings-field"
              placeholder={editing !== null ? (data?.find((i) => i.id === editing)?.has_api_key ? "Saved — leave blank to keep" : "") : "Enter API key"}
              autoComplete="off"
              value={editForm.api_key}
              onChange={(e) => setEditForm((f) => ({ ...f, api_key: e.target.value }))}
            />
            <label htmlFor="indexer-categories">Categories</label>
            <input
              id="indexer-categories"
              className="settings-field"
              placeholder="2000"
              value={editForm.categories}
              onChange={(e) => setEditForm((f) => ({ ...f, categories: e.target.value }))}
            />
            <label htmlFor="indexer-priority">Priority</label>
            <input
              id="indexer-priority"
              type="number"
              min={1}
              max={50}
              className="settings-field"
              style={{ width: "80px" }}
              placeholder="25"
              value={editForm.priority}
              onChange={(e) => setEditForm((f) => ({ ...f, priority: e.target.value }))}
            />
            <label htmlFor="indexer-query-limit">Daily query limit</label>
            <input
              id="indexer-query-limit"
              type="number"
              min={1}
              className="settings-field"
              style={{ width: "100px" }}
              placeholder="No limit"
              value={editForm.queryLimitPerDay}
              onChange={(e) => setEditForm((f) => ({ ...f, queryLimitPerDay: e.target.value }))}
            />
            <label htmlFor="indexer-grab-limit">Daily grab limit</label>
            <input
              id="indexer-grab-limit"
              type="number"
              min={1}
              className="settings-field"
              style={{ width: "100px" }}
              placeholder="No limit"
              value={editForm.grabLimitPerDay}
              onChange={(e) => setEditForm((f) => ({ ...f, grabLimitPerDay: e.target.value }))}
            />
            <label htmlFor="indexer-enabled">Enabled</label>
            <input
              id="indexer-enabled"
              type="checkbox"
              checked={editForm.enabled}
              onChange={(e) => setEditForm((f) => ({ ...f, enabled: e.target.checked }))}
              style={{ width: "1em" }}
            />
            {formError && <p className="panel-error mt-1">{formError}</p>}
            <div className="form-actions">
              <button type="submit" className="btn btn--primary" disabled={editMutation.isPending || addMutation.isPending}>
                {editing !== null ? "Save" : "Add"}
              </button>
              <button type="button" className="btn btn--ghost" onClick={closeForm}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          !isPending && data && (
            <>
              <button className="btn settings-add-btn" onClick={() => setView({ kind: "catalogue" })}>
                Add indexer
              </button>{" "}
              <button className="btn btn--ghost" onClick={openAdd}>
                Add custom Torznab
              </button>
            </>
          )
        )}
      </div>
    </section>

    {!compact && <IndexerActivityPanel />}

    {!compact && <section className="panel settings-panel" aria-labelledby="flaresolverr-head">
      <h2 className="panel-head" id="flaresolverr-head">FlareSolverr</h2>
      <div className="panel-body">
        <p className="help-text">
          Some sites sit behind a Cloudflare challenge. FlareSolverr gets past it. Run it
          next to all-togetharr and enter its address, for example http://192.168.1.10:8191.
        </p>
        {fsQuery.isPending ? (
          <span className="skeleton" />
        ) : !fsQuery.data ? (
          <p className="panel-error" role="alert">Couldn&apos;t load the FlareSolverr setting.</p>
        ) : (
          <>
            <form
              className="settings-stack"
              noValidate
              onSubmit={(e) => {
                e.preventDefault();
                fsSave(fsTrimmed);
              }}
            >
              <div className="form-row">
                <label htmlFor="flaresolverr-url">FlareSolverr URL</label>
                <input
                  id="flaresolverr-url"
                  type="url"
                  autoComplete="off"
                  placeholder="http://host:8191"
                  value={fs.form.url}
                  onChange={(e) => fs.edit({ url: e.target.value })}
                />
                {fsTrimmed !== "" && !fsUrlOk && (
                  <p className="panel-error" id="flaresolverr-url-error" role="alert">
                    Must start with http:// or https://
                  </p>
                )}
              </div>
              <div className="form-actions">
                <button
                  type="submit"
                  className="btn btn--primary"
                  disabled={fsTrimmed === "" || !fsUrlOk || fsSaveMutation.isPending}
                >
                  Save
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  disabled={fsTrimmed === "" || !fsUrlOk}
                  onClick={() => fsTestMutation.mutate(fsTrimmed)}
                >
                  Test
                </button>
                {fsQuery.data.is_set && (
                  <button type="button" className="btn btn--ghost" disabled={fsSaveMutation.isPending} onClick={() => fsSave(null)}>
                    Clear
                  </button>
                )}
              </div>
            </form>
            {fsSaveMutation.isSuccess && !fs.changed && (
              <p className="help-text" role="status">{fsSaveMutation.variables.value === null ? "Cleared." : "Saved."}</p>
            )}
            {fsSaveMutation.isError && (
              <p className="panel-error" role="alert">{fsSaveMutation.error.message}</p>
            )}
            {fsTestStatus === "pending" && (
              <p className="help-text">Testing…</p>
            )}
            {fsTestStatus === "success" && fsTestMutation.data?.ok && (
              <span className="tag tag--ok">FlareSolverr {fsTestMutation.data.version ?? "OK"}</span>
            )}
            {fsTestStatus === "success" && !fsTestMutation.data?.ok && (
              <p className="panel-error" role="alert">{fsTestMutation.data?.detail}</p>
            )}
            {fsTestStatus === "error" && (
              <p className="panel-error" role="alert">{(fsTestMutation.error as ApiError | null)?.message}</p>
            )}
          </>
        )}
      </div>
    </section>}
    </>
  );
}

/** True when the URL's query has a non-empty apikey parameter (name matched case-insensitively). */
function hasApikeyParam(url: string): boolean {
  try {
    const u = new URL(url.trim());
    for (const [name, value] of u.searchParams.entries()) {
      if (name.toLowerCase() === "apikey" && value !== "") {
        return true;
      }
    }
    return false;
  } catch {
    return false;
  }
}

/* ── helper to strip blank api_key ── */

function stripBlanks(body: UpdatePayload): UpdatePayload {
  const b = { ...body };
  if (b.api_key === "") {
    delete b.api_key;
  }
  return b;
}
