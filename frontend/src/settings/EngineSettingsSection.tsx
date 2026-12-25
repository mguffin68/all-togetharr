import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

interface EngineSettings {
  download_limit_kib: number;
  upload_limit_kib: number;
  max_active_downloads: number;
  max_active_seeds: number;
  max_active_torrents: number;
  listen_port: number;
  dht: boolean;
  lsd: boolean;
  encryption: "prefer" | "require" | "disable";
  pex: boolean;
  max_active_checking: number;
  queueing_enabled: boolean;
  dont_count_slow_torrents: boolean;
  slow_download_kib: number;
  slow_upload_kib: number;
  inactivity_timer_seconds: number;
  /** Top-level extra key from the GET response; never sent back in the PUT body. */
  restart_required?: boolean;
}

/** The PUT body: every engine field, never restart_required. */
type EngineSettingsBody = Omit<EngineSettings, "restart_required">;

type NumericField =
  | "download_limit_kib"
  | "upload_limit_kib"
  | "max_active_downloads"
  | "max_active_seeds"
  | "max_active_torrents"
  | "listen_port"
  | "max_active_checking"
  | "slow_download_kib"
  | "slow_upload_kib"
  | "inactivity_timer_seconds";

/* ── constants ── */

const DOWNLOAD_LIMIT_ERROR = "Download limit must be between 0 and 1,000,000 KiB/s.";
const UPLOAD_LIMIT_ERROR = "Upload limit must be between 0 and 1,000,000 KiB/s.";
const MAX_ACTIVE_DOWNLOADS_ERROR = "Max active downloads must be between 1 and 100.";
const MAX_ACTIVE_UPLOADS_ERROR = "Max active uploads must be between 0 and 1,000.";
const MAX_ACTIVE_TORRENTS_ERROR = "Max active torrents must be between 1 and 5,000.";
const MAX_ACTIVE_CHECKING_ERROR = "Max active checking torrents must be between 1 and 100.";
const SLOW_DOWNLOAD_ERROR = "Download rate threshold must be between 0 and 100,000 KiB/s.";
const SLOW_UPLOAD_ERROR = "Upload rate threshold must be between 0 and 100,000 KiB/s.";
const INACTIVITY_TIMER_ERROR = "Torrent inactivity timer must be between 1 and 3,600 seconds.";
const LISTEN_PORT_ERROR = "Listen port must be between 1024 and 65535.";
const INVALID_SAVE_ERROR = "One or more values are not valid.";
const LIMITS_HELP = "0 means no limit.";
const PORT_HELP = "Also publish this port for the engine container in your compose file.";
const PEX_HINT = "Applies after the engine restarts";
const RESTART_NOTICE = "Peer Exchange changes apply after the engine restarts.";

interface FieldSpec {
  field: NumericField;
  id: string;
  label: string;
  min: number;
  max: number;
  error: string;
  help?: string;
}

/** The contract's ranges, and the place each field lives in the form. */
const QUEUEING_FIELDS: FieldSpec[] = [
  {
    field: "max_active_checking", id: "engine-max-checking", label: "Max active checking torrents",
    min: 1, max: 100, error: MAX_ACTIVE_CHECKING_ERROR,
  },
  {
    field: "max_active_downloads", id: "engine-max-downloads", label: "Max active downloads",
    min: 1, max: 100, error: MAX_ACTIVE_DOWNLOADS_ERROR,
  },
  {
    field: "max_active_seeds", id: "engine-max-seeds", label: "Max active uploads",
    min: 0, max: 1000, error: MAX_ACTIVE_UPLOADS_ERROR,
  },
  {
    field: "max_active_torrents", id: "engine-max-torrents", label: "Max active torrents",
    min: 1, max: 5000, error: MAX_ACTIVE_TORRENTS_ERROR,
  },
];

const SLOW_FIELDS: FieldSpec[] = [
  {
    field: "slow_download_kib", id: "engine-slow-download", label: "Download rate threshold (KiB/s)",
    min: 0, max: 100000, error: SLOW_DOWNLOAD_ERROR,
  },
  {
    field: "slow_upload_kib", id: "engine-slow-upload", label: "Upload rate threshold (KiB/s)",
    min: 0, max: 100000, error: SLOW_UPLOAD_ERROR,
  },
  {
    field: "inactivity_timer_seconds", id: "engine-inactivity-timer", label: "Torrent inactivity timer (seconds)",
    min: 1, max: 3600, error: INACTIVITY_TIMER_ERROR,
  },
];

const SPEED_FIELDS: FieldSpec[] = [
  {
    field: "download_limit_kib", id: "engine-download-limit", label: "Download limit (KiB/s)",
    min: 0, max: 1000000, error: DOWNLOAD_LIMIT_ERROR, help: LIMITS_HELP,
  },
  {
    field: "upload_limit_kib", id: "engine-upload-limit", label: "Upload limit (KiB/s)",
    min: 0, max: 1000000, error: UPLOAD_LIMIT_ERROR, help: LIMITS_HELP,
  },
  {
    field: "listen_port", id: "engine-listen-port", label: "Listen port",
    min: 1024, max: 65535, error: LISTEN_PORT_ERROR, help: PORT_HELP,
  },
];

const ALL_FIELDS: FieldSpec[] = [...QUEUEING_FIELDS, ...SLOW_FIELDS, ...SPEED_FIELDS];

/** Placeholder shown for the one render before the loaded values arrive. */
const PLACEHOLDER: EngineSettings = {
  download_limit_kib: 0,
  upload_limit_kib: 0,
  max_active_downloads: 3,
  max_active_seeds: 5,
  max_active_torrents: 500,
  listen_port: 6881,
  dht: true,
  lsd: true,
  encryption: "prefer",
  pex: true,
  max_active_checking: 1,
  queueing_enabled: true,
  dont_count_slow_torrents: false,
  slow_download_kib: 2,
  slow_upload_kib: 2,
  inactivity_timer_seconds: 60,
};

/**
 * The draft keeps the raw text of every numeric field, like SeedingSection does, so
 * a field can be emptied while typing instead of snapping back to 0.
 */
interface Draft {
  download_limit_kib: string;
  upload_limit_kib: string;
  max_active_downloads: string;
  max_active_seeds: string;
  max_active_torrents: string;
  listen_port: string;
  dht: boolean;
  lsd: boolean;
  encryption: "prefer" | "require" | "disable";
  pex: boolean;
  max_active_checking: string;
  queueing_enabled: boolean;
  dont_count_slow_torrents: boolean;
  slow_download_kib: string;
  slow_upload_kib: string;
  inactivity_timer_seconds: string;
}

function toDraft(settings: EngineSettings): Draft {
  return {
    download_limit_kib: String(settings.download_limit_kib),
    upload_limit_kib: String(settings.upload_limit_kib),
    max_active_downloads: String(settings.max_active_downloads),
    max_active_seeds: String(settings.max_active_seeds),
    max_active_torrents: String(settings.max_active_torrents),
    listen_port: String(settings.listen_port),
    dht: settings.dht,
    lsd: settings.lsd,
    encryption: settings.encryption,
    pex: settings.pex,
    max_active_checking: String(settings.max_active_checking),
    queueing_enabled: settings.queueing_enabled,
    dont_count_slow_torrents: settings.dont_count_slow_torrents,
    slow_download_kib: String(settings.slow_download_kib),
    slow_upload_kib: String(settings.slow_upload_kib),
    inactivity_timer_seconds: String(settings.inactivity_timer_seconds),
  };
}

/** Only whole numbers are accepted, so "", "1.5" and "abc" all get the field's range message. */
function parseInteger(raw: string, min: number, max: number): number | null {
  const text = raw.trim();
  if (!/^-?\d+$/.test(text)) return null;
  const n = Number(text);
  if (!Number.isSafeInteger(n) || n < min || n > max) return null;
  return n;
}

/** Queueing fields are greyed out when queueing is off; slow fields only show when ticked. */
function isFieldVisible(f: FieldSpec, draft: Draft): boolean {
  if (QUEUEING_FIELDS.some((q) => q.field === f.field)) {
    return draft.queueing_enabled;
  }
  if (SLOW_FIELDS.some((s) => s.field === f.field)) {
    return draft.dont_count_slow_torrents;
  }
  return true;
}

function firstFieldError(draft: Draft): { field: NumericField; message: string } | null {
  for (const f of ALL_FIELDS) {
    if (!isFieldVisible(f, draft)) continue;
    if (parseInteger(draft[f.field], f.min, f.max) == null) {
      return { field: f.field, message: f.error };
    }
  }
  return null;
}

function isEngineSettings(value: unknown): value is EngineSettings {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return ALL_FIELDS.every((f) => typeof v[f.field] === "number") &&
    typeof v.dht === "boolean" && typeof v.lsd === "boolean" &&
    typeof v.pex === "boolean" && typeof v.queueing_enabled === "boolean" &&
    typeof v.dont_count_slow_torrents === "boolean" && typeof v.encryption === "string";
}

/* ── main ── */

export default function EngineSettingsSection() {
  const qc = useQueryClient();
  const [statusMsg, setStatusMsg] = useState("");
  const [draft, setDraft] = useState<Draft>(() => toDraft(PLACEHOLDER));
  const [syncedSettings, setSyncedSettings] = useState<EngineSettings | null>(null);
  const [pristine, setPristine] = useState(true);
  const [fieldError, setFieldError] = useState<{ field: NumericField; message: string } | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const {
    data: settings, isPending: loading, isError: failed, refetch: retry,
  } = useQuery<EngineSettings>({
    queryKey: ["engine-settings"],
    queryFn: () => (fetchApi("/api/v1/download-client/engine-settings") as Promise<EngineSettings>),
  });

  const saveMutation = useMutation({
    mutationFn: async (body: EngineSettingsBody) =>
      fetchApi("/api/v1/download-client/engine-settings", {
        method: "PUT",
        body: JSON.stringify(body),
      }) as Promise<EngineSettings>,
    onSuccess: (saved) => {
      setPristine(true);
      setStatusMsg("Saved.");
      setFieldError(null);
      setSaveError(null);
      if (isEngineSettings(saved)) {
        // Show exactly what the engine stored: it may clamp or normalise a value.
        setSyncedSettings(saved);
        setDraft(toDraft(saved));
        qc.setQueryData(["engine-settings"], saved);
      } else {
        qc.invalidateQueries({ queryKey: ["engine-settings"] });
      }
    },
    onError: (err) => {
      // A FastAPI 422 carries a detail list; api.ts has no wording for it (login text).
      setSaveError(err instanceof ApiError && err.status === 422 ? INVALID_SAVE_ERROR : (err as Error).message);
    },
  });

  // Adopt fetched values during render (React's "adjust state when a prop changes"
  // pattern) rather than in an effect: an effect lets one commit paint the placeholder
  // values, so a field edited in that window is either shown stale or overwritten.
  // Only a pristine draft is replaced, so a refetch never discards unsaved typing.
  if (settings && settings !== syncedSettings && pristine) {
    setSyncedSettings(settings);
    setDraft(toDraft(settings));
  }

  /** Any edit clears the stale "Saved." note, the stale save error and the field error. */
  const handleEdit = () => {
    setPristine(false);
    setStatusMsg("");
    setSaveError(null);
    setFieldError(null);
  };

  const handleSave = () => {
    setFieldError(null);
    setSaveError(null);
    const validationError = firstFieldError(draft);
    if (validationError) {
      setFieldError(validationError);
      return;
    }

    const body: EngineSettingsBody = {
      download_limit_kib: Number(draft.download_limit_kib.trim()),
      upload_limit_kib: Number(draft.upload_limit_kib.trim()),
      max_active_downloads: Number(draft.max_active_downloads.trim()),
      max_active_seeds: Number(draft.max_active_seeds.trim()),
      max_active_torrents: Number(draft.max_active_torrents.trim()),
      listen_port: Number(draft.listen_port.trim()),
      dht: draft.dht,
      lsd: draft.lsd,
      encryption: draft.encryption,
      pex: draft.pex,
      max_active_checking: Number(draft.max_active_checking.trim()),
      queueing_enabled: draft.queueing_enabled,
      dont_count_slow_torrents: draft.dont_count_slow_torrents,
      slow_download_kib: Number(draft.slow_download_kib.trim()),
      slow_upload_kib: Number(draft.slow_upload_kib.trim()),
      inactivity_timer_seconds: Number(draft.inactivity_timer_seconds.trim()),
    };
    saveMutation.mutate(body);
  };

  /** Save is a submit button, so Enter in any field reaches the same handler. */
  const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    handleSave();
  };

  if (failed && !settings) {
    return (
      <section className="panel settings-panel" aria-labelledby="engine-heading">
        <h2 className="panel-head" id="engine-heading">Engine torrent settings</h2>
        <div className="panel-body">
          <p className="panel-error mt-2">
            Couldn&apos;t load engine settings.{" "}
            <button className="retry-btn" onClick={() => retry()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  const queueingOff = !draft.queueing_enabled;
  const slowTicked = draft.dont_count_slow_torrents;

  const renderField = (f: FieldSpec, disabled: boolean) => {
    const errorId = `${f.id}-error`;
    const helpId = `${f.id}-help`;
    const error = fieldError?.field === f.field ? fieldError.message : null;
    const describedBy = [error ? errorId : null, f.help ? helpId : null]
      .filter((id): id is string => id != null)
      .join(" ");
    return (
      <div className="form-row" key={f.field}>
        <label htmlFor={f.id}>{f.label}</label>
        <input
          id={f.id}
          type="number"
          step="1"
          min={f.min}
          max={f.max}
          className="settings-field"
          value={draft[f.field]}
          aria-invalid={error != null}
          aria-describedby={describedBy === "" ? undefined : describedBy}
          onChange={(e) => {
            handleEdit();
            const value = e.target.value;
            setDraft((d) => ({ ...d, [f.field]: value }));
          }}
          disabled={disabled || saveMutation.isPending}
        />
        {error && (
          <p className="panel-error" id={errorId} role="alert">{error}</p>
        )}
        {f.help && <p className="help-text" id={helpId}>{f.help}</p>}
      </div>
    );
  };

  const renderCheckbox = (
    id: string,
    checked: boolean,
    label: string,
    onChange: (checked: boolean) => void,
    disabled = false,
  ) => (
    <div className="form-row form-row--check" key={id}>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(e) => {
          handleEdit();
          onChange(e.target.checked);
        }}
        disabled={disabled || saveMutation.isPending}
      />
      <label htmlFor={id}>{label}</label>
    </div>
  );

  return (
    <section
      className="panel settings-panel"
      aria-labelledby="engine-heading"
      aria-busy={loading || !settings}
    >
      <h2 className="panel-head" id="engine-heading">Engine torrent settings</h2>
      <div className="panel-body">
        {settings?.restart_required && (
          <p className="engine-notice" role="status">{RESTART_NOTICE}</p>
        )}
        {!settings ? (
          <p className="mute" role="status">Loading engine settings…</p>
        ) : (
          <form className="settings-stack" onSubmit={handleSubmit} noValidate>
            <h3 className="engine-subhead">Privacy</h3>
            {renderCheckbox("engine-dht", draft.dht, "DHT", (checked) =>
              setDraft((d) => ({ ...d, dht: checked })))}
            {renderCheckbox("engine-pex", draft.pex, "Peer Exchange (PeX)", (checked) =>
              setDraft((d) => ({ ...d, pex: checked })))}
            <p className="help-text">{PEX_HINT}</p>
            {renderCheckbox("engine-lsd", draft.lsd, "Local Peer Discovery", (checked) =>
              setDraft((d) => ({ ...d, lsd: checked })))}
            <div className="form-row">
              <label htmlFor="engine-encryption">Encryption</label>
              <select
                id="engine-encryption"
                className="settings-field"
                value={draft.encryption}
                onChange={(e) => {
                  handleEdit();
                  const encryption = e.target.value as Draft["encryption"];
                  setDraft((d) => ({ ...d, encryption }));
                }}
                disabled={saveMutation.isPending}
              >
                <option value="prefer">Allow encryption</option>
                <option value="require">Require encryption</option>
                <option value="disable">Disable encryption</option>
              </select>
            </div>

            <h3 className="engine-subhead">Queueing</h3>
            {renderCheckbox("engine-queueing", draft.queueing_enabled, "Torrent queueing", (checked) =>
              setDraft((d) => ({ ...d, queueing_enabled: checked })))}
            {QUEUEING_FIELDS.map((f) => renderField(f, queueingOff))}
            {renderCheckbox("engine-dont-count-slow", draft.dont_count_slow_torrents, "Do not count slow torrents in these limits", (checked) =>
              setDraft((d) => ({ ...d, dont_count_slow_torrents: checked })), queueingOff)}
            {slowTicked && SLOW_FIELDS.map((f) => renderField(f, false))}

            <h3 className="engine-subhead">Speed &amp; connection</h3>
            {SPEED_FIELDS.map((f) => renderField(f, false))}

            {saveError && (
              <p className="panel-error" role="alert">{saveError}</p>
            )}

            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saveMutation.isPending}
              >
                Save
              </button>
            </div>

            <p className="mute" role="status" aria-live="polite">{statusMsg}</p>
          </form>
        )}
      </div>
    </section>
  );
}
