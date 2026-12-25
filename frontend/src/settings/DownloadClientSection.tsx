import { useCallback, useState, useEffect, Fragment } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import SeedingSection from "./SeedingSection";
import EngineSettingsSection from "./EngineSettingsSection";

export interface DownloadClient {
  id: number;
  kind: "qbittorrent" | "embedded";
  base_url: string;
  username: string;
  has_password: boolean;
  category: string;
  enabled: boolean;
}

export interface RemotePathMapping {
  id: number;
  remote_path: string;
  local_path: string;
}

export const ENGINE_BASE_URL = "http://engine:8081";

function defaultForm(kind: string = "embedded") {
  return { kind, base_url: kind === "embedded" ? ENGINE_BASE_URL : "", username: "", password: "", category: "all-togetharr", enabled: true };
}

interface TestResult {
  ok: boolean;
  version?: string | null;
  error_kind?: string | null;
  detail?: string | null;
}

interface EngineTokenStatus {
  available: boolean;
}

interface SaveClientBody {
  kind: string;
  base_url: string;
  username: string;
  category: string;
  enabled: boolean;
  password?: string;
  use_container_token?: boolean;
}

/** Turns the API's error_kind into a readable sentence; never shows the raw code. */
export function failureSentence(kind: string | null | undefined, clientKind?: string | null): string {
  const embedded = clientKind === "embedded";
  switch (kind) {
    case "unauthorized":
      return embedded ? "The built-in engine rejected the login." : "qBittorrent rejected the login.";
    case "unreachable":
      return "Couldn't reach the download client.";
    case "rejected":
      return embedded ? "The built-in engine rejected the request." : "The download client rejected the request.";
    case "bad_response":
      return embedded ? "The built-in engine returned an unexpected response." : "The download client returned an unexpected response.";
    default:
      return "The test failed.";
  }
}

/* ── main ── */

export default function DownloadClientSection({ compact = false }: { compact?: boolean } = {}) {
  const qc = useQueryClient();
  const [confirmMappingId, setConfirmMappingId] = useState<number | null>(null);
  const [confirmClient, setConfirmClient] = useState(false);
  const [form, setForm] = useState(() => defaultForm());
  const [mappingForm, setMappingForm] = useState<{ remote: string; local: string }>({ remote: "", local: "" });
  const [clientError, setClientError] = useState<string | null>(null);
  const [mappingError, setMappingError] = useState<string | null>(null);
  const [testing, setTesting] = useState<{ ok: boolean; version?: string | null; message?: string } | null>(null);
  const [manualTokenEntry, setManualTokenEntry] = useState(false);
  const [useContainerToken, setUseContainerToken] = useState(false);
  const [typeTouched, setTypeTouched] = useState(false);

  // Mappings are a form-level subsection (like Username): they follow the
  // unsaved Type select, unlike Engine settings/Seeding which follow the saved client.
  const showMappings = form.kind === "qbittorrent";

  const {
    data: client, isPending: l1, isError: e1, refetch: r1,
  } = useQuery<DownloadClient | null>({
    queryKey: ["download-client"],
    queryFn: async () => {
      try { return (await fetchApi("/api/v1/download-client")) as DownloadClient; }
      catch (err) { if (err instanceof ApiError && err.status === 404) return null; throw err; }
    },
  });

  const { data: mappings, isPending: l2, isError: e2, refetch: r2 } = useQuery<RemotePathMapping[]>({
    queryKey: ["remote-path-mappings"],
    queryFn: () => fetchApi("/api/v1/remote-path-mappings") as Promise<RemotePathMapping[]>,
    enabled: showMappings,
  });

  // Only ask about the container's token once the form is shown and its type
  // is the built-in engine, so a saved qBittorrent client never sends the request.
  const engineTokenQuery = useQuery<EngineTokenStatus>({
    queryKey: ["download-client", "engine-token"],
    queryFn: () => fetchApi("/api/v1/download-client/engine-token") as Promise<EngineTokenStatus>,
    enabled:
      !l1 && !e1 && form.kind === "embedded" &&
      (client == null || client.kind === "embedded" || typeTouched),
  });

  const tokenOffered =
    form.kind === "embedded" &&
    form.base_url === ENGINE_BASE_URL &&
    engineTokenQuery.data?.available === true;
  const savedEmbedded = client?.kind === "embedded";
  const usingContainerToken =
    tokenOffered && (savedEmbedded ? useContainerToken : !manualTokenEntry);
  const showFoundToken = tokenOffered && !savedEmbedded && !manualTokenEntry;
  const showContainerChosen = tokenOffered && savedEmbedded && useContainerToken;
  const showTokenField = !showFoundToken && !showContainerChosen;
  const hasSavedSecret =
    client != null && client.kind === form.kind && client.has_password;

  const saveMut = useMutation({
    mutationFn: (b: SaveClientBody) =>
      fetchApi("/api/v1/download-client", { method: "PUT", body: JSON.stringify(b) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["download-client"] });
      setForm((f) => ({ ...f, password: "" }));
      setManualTokenEntry(false);
      setUseContainerToken(false);
      setClientError(null);
      setTesting(null);
    },
  });

  const testMut = useMutation({
    mutationFn: () => fetchApi("/api/v1/download-client/test", { method: "POST" }) as Promise<TestResult>,
  });

  const removeMut = useMutation({
    mutationFn: () => fetchApi("/api/v1/download-client", { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["download-client"] });
      setTesting(null);
    },
  });

  const addMap = useMutation({
    mutationFn: (b: { remote_path: string; local_path: string }) =>
      fetchApi("/api/v1/remote-path-mappings", { method: "POST", body: JSON.stringify(b) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["remote-path-mappings"] });
      setMappingForm({ remote: "", local: "" });
      setMappingError(null);
    },
  });

  const delMap = useMutation({
    mutationFn: (id: number) => fetchApi(`/api/v1/remote-path-mappings/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["remote-path-mappings"] }),
  });

  useEffect(() => {
    if (client) {
      setForm({ ...defaultForm(client.kind), base_url: client.base_url, username: client.username, category: client.category, enabled: client.enabled });
    }
  }, [client]);

  const saveClient = (e: React.FormEvent) => {
    e.preventDefault();
    const f = form;
    setClientError(null);
    if (!f.base_url.startsWith("http://") && !f.base_url.startsWith("https://")) {
      setClientError("Base URL must start with http:// or https://"); return;
    }
    if (f.kind === "qbittorrent" && !f.username.trim()) { setClientError("Username is required."); return; }
    const typeChanged = client != null && f.kind !== client.kind;
    const embeddedUrlChanged =
      client?.kind === "embedded" && f.kind === "embedded" && f.base_url !== client.base_url;
    const needsSecret = client === null || typeChanged || embeddedUrlChanged;
    if (needsSecret && !usingContainerToken && !f.password) {
      setClientError(f.kind === "embedded" ? "Engine token is required." : "Password is required.");
      return;
    }
    const body: SaveClientBody = {
      kind: f.kind, base_url: f.base_url, username: f.kind === "embedded" ? "" : f.username, category: f.category, enabled: f.enabled,
    };
    if (usingContainerToken) body.use_container_token = true;
    else if (f.password) body.password = f.password;
    saveMut.mutate(body);
  };

  const handleTest = () => {
    setTesting(null);
    setClientError(null);
    testMut.mutate(undefined, {
      onSuccess: (r) => {
        if (r.ok) {
          setTesting({ ok: true, version: r.version });
          return;
        }
        const sentence = failureSentence(r.error_kind, client?.kind);
        const detail = typeof r.detail === "string" && r.detail.trim() !== "" ? r.detail : null;
        setTesting({ ok: false, message: detail ? `${sentence} — ${detail}` : sentence });
      },
      onError: (e) => setTesting({ ok: false, message: (e as ApiError).message }),
    });
  };

  const submitMapping = (e: React.FormEvent) => {
    e.preventDefault();
    const f = mappingForm;
    setMappingError(null);
    if (!f.remote.trim() || !f.local.trim()) { setMappingError("Both fields are required."); return; }
    addMap.mutate({ remote_path: f.remote, local_path: f.local });
  };

  /* ── render ── */

  return (
    <>
      <section className="panel settings-panel" aria-labelledby="dc-heading">
        <h2 className="panel-head" id="dc-heading">Download client</h2>
        <div className="panel-body">
          {l1 ? (
            Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="settings-row"><span className="skeleton" /><span className="skeleton" /><span className="skeleton" /></div>
            ))
          ) : e1 && client === undefined ? (
            <p className="panel-error">Couldn&apos;t load the download client.{" "}<button className="retry-btn" onClick={() => r1()}>Retry</button></p>
          ) : (
            <>
              {client === null && <p className="panel-off">No download client yet.</p>}
              <form onSubmit={saveClient} className="form-row">
                <label htmlFor="dc-type">Type</label>
                <select id="dc-type" className="settings-field" value={form.kind} onChange={(e) => {
                  setTypeTouched(true);
                  setManualTokenEntry(false);
                  setUseContainerToken(false);
                  setForm((f) => ({ ...f, kind: e.target.value, username: e.target.value === "embedded" ? "" : f.username, base_url: e.target.value === "embedded" ? ENGINE_BASE_URL : client?.kind === "qbittorrent" ? client.base_url : "" }));
                }}>
                  <option value="embedded">Built-in engine</option>
                  <option value="qbittorrent">qBittorrent</option>
                </select>
                <label htmlFor="dc-base-url">Base URL</label>
                <input id="dc-base-url" className="settings-field" placeholder={form.kind === "embedded" ? ENGINE_BASE_URL : "http://localhost:8080"} value={form.base_url} readOnly={form.kind === "embedded"} onChange={(e) => setForm((f) => ({ ...f, base_url: e.target.value }))} />
                {form.kind === "qbittorrent" && (
                  <>
                    <label htmlFor="dc-username">Username</label>
                    <input id="dc-username" className="settings-field" placeholder="admin" value={form.username} onChange={(e) => setForm((f) => ({ ...f, username: e.target.value }))} />
                  </>
                )}
                {form.kind === "embedded" && (
                  <p className="help-text">The engine container's address on your Docker network.</p>
                )}
                {showFoundToken ? (
                  <div className="form-field">
                    <span className="form-label">Engine token</span>
                    <p className="help-text">Found. The app already has it, so there is nothing to copy.</p>
                    <button type="button" className="btn btn--ghost" onClick={() => setManualTokenEntry(true)}>Enter it by hand</button>
                  </div>
                ) : showContainerChosen ? (
                  <div className="form-field">
                    <span className="form-label">Engine token</span>
                    <p className="help-text">The container&apos;s token will be saved with Save.</p>
                    <button type="button" className="btn btn--ghost" onClick={() => setUseContainerToken(false)}>Undo</button>
                  </div>
                ) : (
                  <>
                    <label htmlFor="dc-password">{form.kind === "embedded" ? "Engine token" : "Password"}</label>
                    <input id="dc-password" type="password" className="settings-field" placeholder={hasSavedSecret ? "Saved — leave blank to keep" : form.kind === "embedded" ? "Enter engine token" : "Enter password"} value={form.password} onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))} />
                    {form.kind === "embedded" && tokenOffered && (
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={() => {
                          if (savedEmbedded) setUseContainerToken(true);
                          else setManualTokenEntry(false);
                        }}
                      >
                        Use the container&apos;s token
                      </button>
                    )}
                    {form.kind === "embedded" && (
                      <p className="help-text">The <code>ENGINE_TOKEN</code> set on the engine container.</p>
                    )}
                  </>
                )}
                <label htmlFor="dc-category">Category</label>
                <input id="dc-category" className="settings-field" placeholder="all-togetharr" value={form.category} onChange={(e) => setForm((f) => ({ ...f, category: e.target.value }))} />
                <div className="form-row form-row--check">
                  <input id="dc-enabled" type="checkbox" checked={form.enabled} onChange={(e) => setForm((f) => ({ ...f, enabled: e.target.checked }))} />
                  <label htmlFor="dc-enabled">Enabled</label>
                </div>
                {clientError && <p className="panel-error mt-1">{clientError}</p>}
                {saveMut.status === "error" && (
                  <p className="panel-error mt-1">{(saveMut.error as ApiError).message}</p>
                )}
                <div className="form-actions" style={{ flexWrap: "wrap" }}>
                  <button type="submit" className="btn btn--primary" disabled={saveMut.isPending}>Save</button>
                  {client && (
                    <>
                      <button type="button" className="btn" onClick={handleTest} disabled={testMut.isPending}>Test</button>
                      {confirmClient ? (
                        <span>
                          <button type="button" className="btn btn--danger" onClick={() => removeMut.mutate()} disabled={removeMut.isPending}>Confirm</button>{" "}
                          <button type="button" className="btn btn--ghost" onClick={() => setConfirmClient(false)}>Cancel</button>
                        </span>
                      ) : (
                        <button type="button" className="btn btn--danger" onClick={() => setConfirmClient(true)} disabled={removeMut.isPending}>Remove</button>
                      )}
                    </>
                  )}
                </div>
              </form>
              {testing && (
                testing.ok
                  ? <p className="panel-off">Connected — {client?.kind === "qbittorrent" ? "qBittorrent " : ""}{testing.version}</p>
                  : <p className="panel-error">Failed: {testing.message}</p>
              )}
            </>
          )}
        </div>
      </section>

      {!compact && client?.kind === "embedded" && <EngineSettingsSection />}

      {!compact && client && <SeedingSection />}

      {showMappings && (
        <section className="panel settings-panel" aria-labelledby="rpm-heading">
          <h2 className="panel-head" id="rpm-heading">Remote path mappings</h2>
          <div className="panel-body">
            {l2 ? (
              Array.from({ length: 2 }).map((_, i) => (
                <div key={i} className="settings-row"><span className="skeleton" /><span className="skeleton" /></div>
              ))
            ) : e2 ? (
              <p className="panel-error">Couldn&apos;t load path mappings.{" "}<button className="retry-btn" onClick={() => r2()}>Retry</button></p>
            ) : mappings && mappings.length === 0 ? (
              <div className="panel-off">No path mappings yet.</div>
            ) : mappings ? (
              <table className="settings-table">
                <thead><tr><th>Remote path</th><th>Local path</th><th className="settings-col-actions settings-col-actions--sm">Actions</th></tr></thead>
                <tbody>
                  {mappings.map((m) => (
                    <Fragment key={m.id}>
                      <tr>
                        <td>{m.remote_path}</td><td>{m.local_path}</td>
                        <td className="settings-col-actions">
                          {confirmMappingId === m.id ? (
                            <span>
                              <button type="button" className="btn btn--danger" onClick={() => delMap.mutate(m.id)} disabled={delMap.isPending}>Confirm</button>{" "}
                              <button type="button" className="btn btn--ghost" onClick={() => setConfirmMappingId(null)}>Cancel</button>
                            </span>
                          ) : (
                            <button type="button" className="btn btn--danger" onClick={() => setConfirmMappingId(m.id)} disabled={delMap.isPending}>Remove</button>
                          )}
                        </td>
                      </tr>
                    </Fragment>
                  ))}
                </tbody>
              </table>
            ) : null}
            {mappingError && <p className="panel-error mt-1">{mappingError}</p>}
            {addMap.status === "error" && (
              <p className="panel-error mt-1">{(addMap.error as ApiError).message}</p>
            )}

            <form onSubmit={submitMapping} className="form-row">
              <label htmlFor="rpm-remote">Remote path</label>
              <input id="rpm-remote" className="settings-field" placeholder="/downloads" value={mappingForm.remote} onChange={(e) => setMappingForm((f) => ({ ...f, remote: e.target.value }))} />
              <label htmlFor="rpm-local">Local path</label>
              <input id="rpm-local" className="settings-field" placeholder="/data/downloads" value={mappingForm.local} onChange={(e) => setMappingForm((f) => ({ ...f, local: e.target.value }))} />
              <div className="form-actions">
                <button type="submit" className="btn btn--primary" disabled={addMap.isPending}>Add mapping</button>
              </div>
            </form>
          </div>
        </section>
      )}
    </>
  );
}
