import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

export interface PathMapping {
  app_path: string;
  jellyfin_path: string;
}

export interface MediaServer {
  id: number;
  kind: string;
  base_url: string;
  has_api_key: boolean;
  enabled: boolean;
  path_mappings: PathMapping[];
  public_url: string | null;
  is_active: boolean;
  native_url: string | null;
}

export type ServerKind = "jellyfin" | "silo";

interface SyncResult {
  ok: boolean;
  matched: number;
  unmatched: number;
  users: number;
  error?: string;
}

interface TestResult {
  ok: boolean;
  version?: string | null;
  error_kind?: string | null;
}

interface AffectedAccount {
  id: number;
  name: string;
}

interface ActivationState {
  loading: boolean;
  accounts: AffectedAccount[];
  adminCanSignIn: boolean;
  error: string | null;
  pending: boolean;
}

interface ServerFormState {
  base_url: string;
  native_url: string;
  api_key: string;
  enabled: boolean;
  public_url: string;
  mappings: PathMapping[];
  formError: string | null;
  testing: TestResult | null;
  syncResult: SyncResult | null;
  confirmRemove: boolean;
  activation: ActivationState | null;
}

interface ActivateFailureBody {
  detail?: unknown;
  error_kind?: unknown;
  code?: unknown;
  accounts?: unknown;
}

interface SaveBody {
  base_url: string;
  native_url?: string;
  api_key?: string;
  enabled: boolean;
  public_url: string | null;
  path_mappings: PathMapping[];
}

const SILO_TEST_MESSAGES: Record<string, string> = {
  unauthorized: "The key was rejected.",
  not_silo: "This isn't a Silo server.",
  key_scope: "This key can't be used. It needs no scopes and must belong to an admin account.",
  unreachable: "Couldn't reach the server.",
};

function siloTestMessage(errorKind: string | null | undefined): string {
  return SILO_TEST_MESSAGES[errorKind ?? ""] ?? "The server sent an unexpected reply.";
}

function kindName(kind: string): string {
  return kind === "silo" ? "Silo" : "Jellyfin";
}

function emptyForm(): ServerFormState {
  return {
    base_url: "",
    native_url: "",
    api_key: "",
    enabled: true,
    public_url: "",
    mappings: [],
    formError: null,
    testing: null,
    syncResult: null,
    confirmRemove: false,
    activation: null,
  };
}

function formFromServer(server: MediaServer | undefined): ServerFormState {
  if (!server) return emptyForm();
  return {
    ...emptyForm(),
    base_url: server.base_url,
    native_url: server.native_url ?? "",
    enabled: server.enabled,
    public_url: server.public_url ?? "",
    mappings: (server.path_mappings ?? []).map((m) => ({
      app_path: m.app_path,
      jellyfin_path: m.jellyfin_path,
    })),
  };
}

function originOf(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  const scheme = url.protocol.slice(0, -1);
  const port = url.port || (scheme === "https" ? "443" : "80");
  return `${scheme}://${url.hostname.toLowerCase()}:${port}`;
}

function hasOriginChanged(savedBaseUrl: string, typedBaseUrl: string): boolean {
  const saved = originOf(savedBaseUrl);
  const typed = originOf(typedBaseUrl);
  if (saved === null || typed === null) return false;
  return saved !== typed;
}

function activationErrorMessage(
  kind: ServerKind,
  status: number,
  body: { detail?: unknown; error_kind?: unknown; code?: unknown } | null,
): string {
  const name = kindName(kind);
  const detail = typeof body?.detail === "string" ? body.detail : "";
  if (status === 502) {
    const errorKind =
      typeof body?.error_kind === "string"
        ? body.error_kind
        : detail;
    if (kind === "silo") return siloTestMessage(errorKind);
    return errorKind ? `Failed: ${errorKind}` : "The server sent an unexpected reply.";
  }
  if (status === 409) {
    switch (body?.code) {
      case "server_disabled":
        return `${name} is disabled, so it can't be made active.`;
      case "server_changed":
        return "The server changed while it was being tested. Check its settings and try again.";
      case "no_admin_left":
        return "Switching would leave no admin able to sign in.";
      case "locked_out_accounts_changed":
        return "The accounts that can't sign in afterwards changed. Check the list and confirm again.";
      default:
        return detail || "Couldn't make this server active.";
    }
  }
  return detail || "Couldn't make this server active.";
}

function validateMappings(mappings: PathMapping[]): { ok: true; value: PathMapping[] } | { ok: false; error: string } {
  const value: PathMapping[] = [];
  for (const m of mappings) {
    const appPath = m.app_path.trim();
    const otherPath = m.jellyfin_path.trim();
    if (appPath === "" && otherPath === "") continue;
    if (appPath === "" || otherPath === "") {
      return { ok: false, error: "Each path mapping needs both paths." };
    }
    if (!appPath.startsWith("/") || !otherPath.startsWith("/")) {
      return { ok: false, error: "Paths must start with /" };
    }
    value.push({ app_path: appPath, jellyfin_path: otherPath });
  }
  return { ok: true, value };
}

function normalizedMappings(mappings: PathMapping[]): PathMapping[] {
  return mappings
    .map((m) => ({
      app_path: m.app_path.trim(),
      jellyfin_path: m.jellyfin_path.trim(),
    }))
    .filter((m) => m.app_path !== "" || m.jellyfin_path !== "");
}

function isFormDirty(
  form: ServerFormState,
  server: MediaServer,
  kind: ServerKind,
): boolean {
  if (form.api_key !== "") return true;
  if (form.base_url.trim() !== server.base_url.trim()) return true;
  if (kind === "silo" && form.native_url.trim() !== (server.native_url ?? "").trim()) {
    return true;
  }
  if (form.enabled !== server.enabled) return true;
  if (form.public_url.trim() !== (server.public_url ?? "").trim()) return true;
  return (
    JSON.stringify(normalizedMappings(form.mappings)) !==
    JSON.stringify(normalizedMappings(server.path_mappings ?? []))
  );
}

const INVALIDATE_KEYS = [
  "media-server",
  "auth-setup",
  "auth-me",
  "watching",
  "sessions",
  "titles",
  "title",
  "calendar",
  "health",
  "health-checks",
  "system",
  "users",
  "jellyfin-users",
  "import-lists",
  "phone-library",
  "phone-library-title",
  "recently-added",
] as const;

/* ── main ── */

export default function MediaServerSection() {
  const qc = useQueryClient();
  const [selected, setSelected] = useState<ServerKind>("jellyfin");
  const [initialized, setInitialized] = useState(false);
  const [forms, setForms] = useState<Record<ServerKind, ServerFormState>>({
    jellyfin: emptyForm(),
    silo: emptyForm(),
  });

  const {
    data: servers,
    isPending,
    isError,
    refetch,
  } = useQuery<MediaServer[]>({
    queryKey: ["media-server", "servers"],
    queryFn: () => fetchApi("/api/v1/media-server/servers") as Promise<MediaServer[]>,
  });

  useEffect(() => {
    if (!servers || initialized) return;
    const active = servers.find((s) => s.is_active);
    setSelected(active?.kind === "silo" ? "silo" : "jellyfin");
    setForms({
      jellyfin: formFromServer(servers.find((s) => s.kind === "jellyfin")),
      silo: formFromServer(servers.find((s) => s.kind === "silo")),
    });
    setInitialized(true);
  }, [servers, initialized]);

  const updateForm = (kind: ServerKind, fn: (f: ServerFormState) => ServerFormState) => {
    setForms((all) => ({ ...all, [kind]: fn(all[kind]) }));
  };

  const invalidateAfterSwitch = () => {
    for (const key of INVALIDATE_KEYS) {
      qc.invalidateQueries({ queryKey: [key] });
    }
  };

  const saveMut = useMutation({
    mutationFn: (vars: { kind: ServerKind; body: SaveBody }) =>
      fetchApi(`/api/v1/media-server?kind=${vars.kind}`, {
        method: "PUT",
        body: JSON.stringify(vars.body),
      }) as Promise<MediaServer | null>,
    onSuccess: (data, vars) => {
      const saved =
        data &&
        typeof data === "object" &&
        typeof (data as MediaServer).base_url === "string" &&
        typeof (data as MediaServer).kind === "string"
          ? (data as MediaServer)
          : null;
      setForms((all) => {
        const current = all[vars.kind];
        const next = saved
          ? formFromServer(saved)
          : {
              ...current,
              api_key: "",
              formError: null,
              confirmRemove: false,
              testing: null,
              syncResult: null,
              activation: null,
            };
        return { ...all, [vars.kind]: next };
      });
      if (saved) {
        qc.setQueryData<MediaServer[]>(["media-server", "servers"], (old) =>
          old
            ? old.map((server) => (server.kind === saved.kind ? saved : server))
            : old,
        );
      }
      invalidateAfterSwitch();
    },
    onError: (err, vars) => {
      updateForm(vars.kind, (f) => ({
        ...f,
        formError: (err as ApiError).message || "Couldn't save the settings.",
      }));
    },
  });

  const testMut = useMutation({
    mutationFn: (kind: ServerKind) =>
      fetchApi(`/api/v1/media-server/test?kind=${kind}`, { method: "POST" }) as Promise<TestResult>,
  });

  const syncMut = useMutation({
    mutationFn: () =>
      fetchApi("/api/v1/media-server/sync", { method: "POST" }) as Promise<{
        skipped: boolean;
        matched: number;
        unmatched: number;
        users: number;
      }>,
  });

  const removeMut = useMutation({
    mutationFn: (kind: ServerKind) =>
      fetchApi(`/api/v1/media-server?kind=${kind}`, { method: "DELETE" }),
    onSuccess: (_data, kind) => {
      updateForm(kind, () => emptyForm());
      invalidateAfterSwitch();
    },
    onError: (err, kind) => {
      updateForm(kind, (f) => ({
        ...f,
        formError: (err as ApiError).message || "Couldn't remove the server.",
        confirmRemove: false,
      }));
    },
  });

  const handleSave = (kind: ServerKind) => (e: React.FormEvent) => {
    e.preventDefault();
    const f = forms[kind];
    updateForm(kind, (cur) => ({ ...cur, formError: null }));
    const baseUrl = f.base_url.trim();
    const nativeUrl = f.native_url.trim();
    const publicUrl = f.public_url.trim();

    if (kind === "jellyfin") {
      if (!baseUrl.startsWith("http://") && !baseUrl.startsWith("https://")) {
        updateForm(kind, (cur) => ({ ...cur, formError: "Base URL must start with http:// or https://" }));
        return;
      }
      if (publicUrl !== "" && !publicUrl.startsWith("http://") && !publicUrl.startsWith("https://")) {
        updateForm(kind, (cur) => ({
          ...cur,
          formError: "Public URL must start with http:// or https://",
        }));
        return;
      }
      const isCreate = !servers?.some((s) => s.kind === "jellyfin");
      if (isCreate && !f.api_key) {
        updateForm(kind, (cur) => ({ ...cur, formError: "API key is required." }));
        return;
      }
      const mappings = validateMappings(f.mappings);
      if (!mappings.ok) {
        updateForm(kind, (cur) => ({ ...cur, formError: mappings.error }));
        return;
      }
      const body: SaveBody = {
        base_url: baseUrl,
        enabled: f.enabled,
        public_url: publicUrl === "" ? null : publicUrl,
        path_mappings: mappings.value,
      };
      if (f.api_key) body.api_key = f.api_key;
      saveMut.mutate({ kind, body });
      return;
    }

    if (!baseUrl.startsWith("http://") && !baseUrl.startsWith("https://")) {
      updateForm(kind, (cur) => ({ ...cur, formError: "Jellyfin-compatible address must start with http:// or https://" }));
      return;
    }
    if (!nativeUrl.startsWith("http://") && !nativeUrl.startsWith("https://")) {
      updateForm(kind, (cur) => ({ ...cur, formError: "Silo address must start with http:// or https://" }));
      return;
    }
    if (publicUrl !== "" && !publicUrl.startsWith("http://") && !publicUrl.startsWith("https://")) {
      updateForm(kind, (cur) => ({
        ...cur,
        formError: "Public URL must start with http:// or https://",
      }));
      return;
    }
    const savedSilo = servers?.find((s) => s.kind === "silo");
    const hostChanged = savedSilo ? hasOriginChanged(savedSilo.base_url, baseUrl) : false;
    const nativeHostChanged = savedSilo
      ? savedSilo.native_url === null || hasOriginChanged(savedSilo.native_url, nativeUrl)
      : false;
    if ((!savedSilo || hostChanged || nativeHostChanged) && !f.api_key) {
      updateForm(kind, (cur) => ({ ...cur, formError: "API key is required." }));
      return;
    }
    const mappings = validateMappings(f.mappings);
    if (!mappings.ok) {
      updateForm(kind, (cur) => ({ ...cur, formError: mappings.error }));
      return;
    }
    const body: SaveBody = {
      base_url: baseUrl,
      native_url: nativeUrl,
      enabled: f.enabled,
      public_url: publicUrl === "" ? null : publicUrl,
      path_mappings: mappings.value,
    };
    if (f.api_key) body.api_key = f.api_key;
    saveMut.mutate({ kind, body });
  };

  const handleTest = (kind: ServerKind) => {
    updateForm(kind, (cur) => ({ ...cur, testing: null, formError: null }));
    testMut.mutate(kind, {
      onSuccess: (r) => {
        updateForm(kind, (cur) => ({
          ...cur,
          testing: r.ok
            ? { ok: true, version: r.version }
            : { ok: false, error_kind: r.error_kind },
        }));
      },
      onError: (e) => {
        const message = (e as ApiError).message;
        updateForm(kind, (cur) => ({
          ...cur,
          testing: {
            ok: false,
            error_kind:
              kind === "silo" && e instanceof ApiError && e.status === 0
                ? "unreachable"
                : message,
          },
        }));
      },
    });
  };

  const handleSync = (kind: ServerKind) => {
    updateForm(kind, (cur) => ({ ...cur, syncResult: null }));
    syncMut.mutate(undefined, {
      onSuccess: (r) => {
        updateForm(kind, (cur) => ({
          ...cur,
          syncResult: { ok: true, matched: r.matched, unmatched: r.unmatched, users: r.users },
        }));
        qc.invalidateQueries({ queryKey: ["titles"] });
        qc.invalidateQueries({ queryKey: ["title"] });
      },
      onError: (e) => {
        updateForm(kind, (cur) => ({
          ...cur,
          syncResult: {
            ok: false,
            matched: 0,
            unmatched: 0,
            users: 0,
            error: (e as ApiError).message,
          },
        }));
      },
    });
  };

  const handleMakeActive = async (kind: ServerKind) => {
    updateForm(kind, (cur) => ({
      ...cur,
      formError: null,
      activation: {
        loading: true,
        accounts: [],
        adminCanSignIn: true,
        error: null,
        pending: false,
      },
    }));
    try {
      const res = (await fetchApi(`/api/v1/media-server/${kind}/affected-accounts`)) as {
        accounts?: AffectedAccount[];
        admin_can_sign_in?: boolean;
      } | null;
      const accounts = Array.isArray(res?.accounts) ? res!.accounts : [];
      updateForm(kind, (cur) =>
        cur.activation?.loading === true
          ? {
              ...cur,
              activation: {
                loading: false,
                accounts,
                adminCanSignIn: res?.admin_can_sign_in !== false,
                error: null,
                pending: false,
              },
            }
          : cur,
      );
    } catch (e) {
      const message =
        e instanceof ApiError && e.message
          ? e.message
          : "Couldn't check which accounts can sign in.";
      updateForm(kind, (cur) =>
        cur.activation?.loading === true
          ? { ...cur, activation: null, formError: message }
          : cur,
      );
    }
  };

  const confirmActivation = async (kind: ServerKind) => {
    const activation = forms[kind].activation;
    if (!activation || activation.loading || activation.pending) return;
    const ids = activation.accounts.map((a) => a.id);
    updateForm(kind, (cur) =>
      cur.activation
        ? { ...cur, activation: { ...cur.activation, pending: true, error: null } }
        : cur,
    );
    try {
      const res = await fetch(`/api/v1/media-server/${kind}/activate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmed_account_ids: ids }),
      });
      if (res.ok) {
        updateForm(kind, (cur) => ({ ...cur, activation: null, formError: null }));
        invalidateAfterSwitch();
        return;
      }
      let body: ActivateFailureBody | null = null;
      try {
        body = (await res.json()) as ActivateFailureBody;
      } catch {
        body = null;
      }
      const message = activationErrorMessage(kind, res.status, body);
      if (res.status === 409 && body?.code === "no_admin_left") {
        updateForm(kind, (cur) =>
          cur.activation
            ? {
                ...cur,
                activation: {
                  ...cur.activation,
                  error: message,
                  pending: false,
                  adminCanSignIn: false,
                },
              }
            : cur,
        );
        return;
      }
      if (res.status === 409 && body?.code === "locked_out_accounts_changed") {
        const accounts = Array.isArray(body.accounts)
          ? (body.accounts as AffectedAccount[])
          : [];
        updateForm(kind, (cur) =>
          cur.activation
            ? {
                ...cur,
                activation: {
                  ...cur.activation,
                  accounts,
                  error: message,
                  pending: false,
                },
              }
            : cur,
        );
        return;
      }
      updateForm(kind, (cur) =>
        cur.activation
          ? {
              ...cur,
              activation: { ...cur.activation, error: message, pending: false },
            }
          : cur,
      );
    } catch {
      updateForm(kind, (cur) =>
        cur.activation
          ? {
              ...cur,
              activation: {
                ...cur.activation,
                error: "Couldn't reach the server.",
                pending: false,
              },
            }
          : cur,
      );
    }
  };

  const activeServer = servers?.find((s) => s.is_active) ?? null;

  const renderForm = (kind: ServerKind) => {
    const server = servers?.find((s) => s.kind === kind);
    const form = forms[kind];
    const name = kindName(kind);
    const isSilo = kind === "silo";
    const hostChanged =
      isSilo && server ? hasOriginChanged(server.base_url, form.base_url) : false;
    const nativeHostChanged =
      isSilo && server
        ? server.native_url === null ||
          hasOriginChanged(server.native_url, form.native_url)
        : false;
    const dirty = server ? isFormDirty(form, server, kind) : false;
    const idPrefix = isSilo ? "silo" : "jf";
    const boxedRowStyle = { width: "100%", maxWidth: 480 } as const;

    const setField = <K extends keyof ServerFormState>(key: K, value: ServerFormState[K]) => {
      updateForm(kind, (f) => ({
        ...f,
        [key]: value,
        ...(key === "activation" || key === "confirmRemove" ? {} : { activation: null }),
      }));
    };

    const setMapping = (index: number, patch: Partial<PathMapping>) => {
      updateForm(kind, (f) => ({
        ...f,
        mappings: f.mappings.map((m, i) => (i === index ? { ...m, ...patch } : m)),
        activation: null,
      }));
    };

    const addMapping = () => {
      updateForm(kind, (f) => ({
        ...f,
        mappings: [...f.mappings, { app_path: "", jellyfin_path: "" }],
        activation: null,
      }));
    };

    const removeMapping = (index: number) => {
      updateForm(kind, (f) => ({
        ...f,
        mappings: f.mappings.filter((_, i) => i !== index),
        activation: null,
      }));
    };

    const removeMessages: string[] = [];
    if (server) {
      if (server.is_active) {
        removeMessages.push("No server will be active until the other one is made active.");
      }
      if (isSilo) {
        removeMessages.push("Everyone's saved Silo sign-in is cleared.");
      }
    }

    return (
      <>
        {server === undefined && <p className="panel-off">No {name} server yet.</p>}
        <form onSubmit={handleSave(kind)} className="form-row">
        {isSilo ? (
          <>
            <label htmlFor={`${idPrefix}-native-url`}>Silo address</label>
            <input
              id={`${idPrefix}-native-url`}
              className="settings-field"
              placeholder="http://192.168.1.10:8090"
              value={form.native_url}
              onChange={(e) => setField("native_url", e.target.value)}
            />
            <p className="help-text">Used for Play links and Now Playing.</p>
            <label htmlFor={`${idPrefix}-base-url`}>Jellyfin-compatible address</label>
            <input
              id={`${idPrefix}-base-url`}
              className="settings-field"
              placeholder="http://192.168.1.10:8098"
              value={form.base_url}
              onChange={(e) => setField("base_url", e.target.value)}
            />
            <p className="help-text">Used for everything else.</p>
            <label htmlFor={`${idPrefix}-api-key`}>API key</label>
            <input
              id={`${idPrefix}-api-key`}
              type="password"
              className="settings-field"
              placeholder={
                hostChanged || nativeHostChanged
                  ? "Enter API key"
                  : server?.has_api_key
                    ? "Saved — leave blank to keep"
                    : "Enter API key"
              }
              value={form.api_key}
              onChange={(e) => setField("api_key", e.target.value)}
            />
            <p className="help-text">Use a key with no scopes, made by a Silo admin account.</p>
            {hostChanged ? (
              <p className="panel-error" style={boxedRowStyle}>
                Changing the Jellyfin-compatible address clears everyone&apos;s saved Silo
                sign-in. Enter the API key again to save.
              </p>
            ) : nativeHostChanged ? (
              <p className="panel-error" style={boxedRowStyle}>
                Enter the API key again to save a different Silo address.
              </p>
            ) : null}
          </>
        ) : (
          <>
            <label htmlFor={`${idPrefix}-base-url`}>Base URL</label>
            <input
              id={`${idPrefix}-base-url`}
              className="settings-field"
              placeholder="http://localhost:8096"
              value={form.base_url}
              onChange={(e) => setField("base_url", e.target.value)}
            />
            <label htmlFor={`${idPrefix}-api-key`}>API key</label>
            <input
              id={`${idPrefix}-api-key`}
              type="password"
              className="settings-field"
              placeholder={server?.has_api_key ? "Saved — leave blank to keep" : "Enter API key"}
              value={form.api_key}
              onChange={(e) => setField("api_key", e.target.value)}
            />
          </>
        )}

        <div className="form-row form-row--check">
          <input
            id={`${idPrefix}-enabled`}
            type="checkbox"
            checked={form.enabled}
            onChange={(e) => setField("enabled", e.target.checked)}
          />
          <label htmlFor={`${idPrefix}-enabled`}>Enabled</label>
        </div>

        <label htmlFor={`${idPrefix}-public-url`}>Public URL</label>
        <input
          id={`${idPrefix}-public-url`}
          className="settings-field"
          placeholder={isSilo ? "Same as Silo address" : "Same as server URL"}
          value={form.public_url}
          onChange={(e) => setField("public_url", e.target.value)}
        />
        <p className="help-text">
          The address browsers use for Play links. Leave blank to use{" "}
          {isSilo ? "the Silo address" : "the server URL"}.
        </p>

        <div style={boxedRowStyle}>
          <span className="text-sm font-medium">Path mappings</span>
          <p className="help-text">
            Only needed when {name} sees the library at a different path.
            {isSilo ? " Used to tell Silo which folder changed." : ""}
          </p>
          {form.mappings.length > 0 && (
            <div className="mappings-head">
              <span>This app&apos;s path</span>
              <span>{name}&apos;s path</span>
              <span></span>
            </div>
          )}
          {form.mappings.map((m, i) => (
            <div key={i} className="mapping-row">
              <input
                aria-label={`Mapping ${i + 1} app path`}
                className="settings-field"
                placeholder="/app/path"
                value={m.app_path}
                onChange={(e) => setMapping(i, { app_path: e.target.value })}
              />
              <input
                aria-label={`Mapping ${i + 1} ${name} path`}
                className="settings-field"
                placeholder={isSilo ? "/silo/path" : "/jellyfin/path"}
                value={m.jellyfin_path}
                onChange={(e) => setMapping(i, { jellyfin_path: e.target.value })}
              />
              <button type="button" className="btn btn--danger" onClick={() => removeMapping(i)}>
                Remove
              </button>
            </div>
          ))}
          <button type="button" className="btn" onClick={addMapping}>
            Add mapping
          </button>
        </div>

        {form.formError && <p className="panel-error mt-1">{form.formError}</p>}

        {form.confirmRemove && (
          <p style={{ ...boxedRowStyle, margin: 0 }} role="note">
            {removeMessages.join(" ")}
          </p>
        )}

        <div className="form-actions" style={{ flexWrap: "wrap" }}>
          <button type="submit" className="btn btn--primary" disabled={saveMut.isPending}>
            Save
          </button>
          {server && (
            <>
              <button
                type="button"
                className="btn"
                onClick={() => handleTest(kind)}
                disabled={testMut.isPending || dirty}
              >
                Test
              </button>
              {server.is_active && (
                <button
                  type="button"
                  className="btn"
                  onClick={() => handleSync(kind)}
                  disabled={syncMut.isPending}
                >
                  {syncMut.isPending ? "Syncing..." : "Sync now"}
                </button>
              )}
              {server.enabled && !server.is_active && !form.activation && (
                <button
                  type="button"
                  className="btn"
                  onClick={() => void handleMakeActive(kind)}
                  disabled={dirty}
                >
                  Make active
                </button>
              )}
              {dirty && <span className="mute">Save your changes first.</span>}
              {form.confirmRemove ? (
                <span>
                  <button
                    type="button"
                    className="btn btn--danger"
                    onClick={() => removeMut.mutate(kind)}
                    disabled={removeMut.isPending}
                  >
                    Confirm
                  </button>{" "}
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => setField("confirmRemove", false)}
                  >
                    Cancel
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  className="btn btn--danger"
                  onClick={() => setField("confirmRemove", true)}
                  disabled={removeMut.isPending}
                >
                  Remove
                </button>
              )}
            </>
          )}
        </div>

        {form.activation && (
          <div className="requests-group" style={{ maxWidth: 480, marginTop: 0 }}>
            {form.activation.loading ? (
              <p className="panel-off">Checking accounts…</p>
            ) : (
              <>
                <p>Play links and watched marks come from {name} after its first sync.</p>
                <p>Only {name} accounts and local passwords can sign in.</p>
                {form.activation.accounts.length > 0 ? (
                  <p>
                    These accounts can&apos;t sign in afterwards:{" "}
                    {form.activation.accounts.map((a) => a.name).join(", ")}.
                  </p>
                ) : (
                  <p>Everyone can still sign in.</p>
                )}
                {!form.activation.adminCanSignIn && (
                  <p className="panel-error">
                    No admin would be able to sign in afterwards, so {name} can&apos;t be made
                    active.
                  </p>
                )}
                {form.activation.error && (
                  <p className="panel-error" role="alert">
                    {form.activation.error}
                  </p>
                )}
                <div className="form-actions" style={{ flexWrap: "wrap" }}>
                  {form.activation.adminCanSignIn && (
                    <button
                      type="button"
                      className="btn btn--primary"
                      onClick={() => void confirmActivation(kind)}
                      disabled={form.activation.pending || dirty}
                    >
                      {form.activation.pending ? "Switching..." : "Confirm"}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => setField("activation", null)}
                    disabled={form.activation.pending}
                  >
                    Cancel
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {form.testing &&
          (kind === "jellyfin" ? (
            form.testing.ok ? (
              <p className="panel-off">Connected — Jellyfin {form.testing.version}</p>
            ) : (
              <p className="panel-error">Failed: {form.testing.error_kind}</p>
            )
          ) : form.testing.ok ? (
            <p className="panel-off">Connected — Silo {form.testing.version}</p>
          ) : (
            <p className="panel-error">{siloTestMessage(form.testing.error_kind)}</p>
          ))}

        {form.syncResult &&
          (form.syncResult.ok ? (
            <p className="panel-off">
              Matched {form.syncResult.matched} of{" "}
              {form.syncResult.matched + form.syncResult.unmatched} files,{" "}
              {kind === "silo"
                ? `${form.syncResult.users} linked people.`
                : `${form.syncResult.users} users.`}
            </p>
          ) : (
            <p className="panel-error">{form.syncResult.error}</p>
          ))}
        </form>
      </>
    );
  };

  return (
    <section className="panel settings-panel" aria-labelledby="ms-heading">
      <h2 className="panel-head" id="ms-heading">
        Media Server
      </h2>
      <div className="panel-body">
        {isPending ? (
          Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))
        ) : isError && servers === undefined ? (
          <p className="panel-error">
            Couldn&apos;t load the media server settings.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        ) : (
          <>
            <p className="panel-off">
              {activeServer
                ? `Active: ${kindName(activeServer.kind)}${activeServer.enabled ? "" : " (disabled)"}`
                : (servers?.length ?? 0) > 0
                  ? "No server is active."
                  : "No server is set up."}
            </p>
            <div className="form-row" style={{ maxWidth: 480, marginTop: 12, marginBottom: 16 }}>
              <label htmlFor="ms-kind">Server</label>
              <select
                id="ms-kind"
                className="settings-field"
                value={selected}
                onChange={(e) => setSelected(e.target.value as ServerKind)}
              >
                <option value="jellyfin">Jellyfin</option>
                <option value="silo">Silo</option>
              </select>
            </div>
            {renderForm(selected)}
          </>
        )}
      </div>
    </section>
  );
}
