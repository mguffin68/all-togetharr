import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError, StaleSessionError } from "../api";
import { currentSession } from "../session";
import { countryName, flagEmoji } from "../countryName";
import {
  COUNTRY_OPTIONS,
  DISPLAY_LANGUAGES,
  LANGUAGE_OPTIONS,
  MAX_DISCOVER_LANGUAGES,
  displayLanguageLabel,
  languageName,
} from "./discoverOptions";

interface SettingResponse {
  key: string;
  value: string | number | boolean | string[] | null;
  secret: boolean;
  is_set: boolean;
}

interface TestResult {
  ok: boolean;
  error?: string;
}

const ERROR_WORDS: Record<string, string> = {
  unauthorized: "TMDB rejected this key",
  network: "Couldn't reach TMDB",
  not_configured: "No key to test",
};

function errorWords(kind: string): string {
  return ERROR_WORDS[kind] ?? kind;
}

type SettingValue = string | string[];

function sameSettingValue(a: SettingValue, b: SettingValue): boolean {
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, i) => item === b[i]);
  }
  return a === b;
}

/**
 * One independent setting row: its own load, save queue and error state.
 *
 * Saves are queued so quick repeated edits (two languages added or removed
 * fast) are sent in order and none is lost. A failed save falls back to the
 * last value the server confirmed.
 */
function useSettingEditor<T extends SettingValue>(
  key: string,
  parse: (value: SettingResponse["value"]) => T,
  options: { clearWithDelete?: boolean } = {},
) {
  const qc = useQueryClient();
  const query = useQuery<SettingResponse>({
    queryKey: ["settings", key],
    queryFn: () => fetchApi(`/api/v1/settings/${key}`) as Promise<SettingResponse>,
  });

  const [value, setValue] = useState<T | null>(null);
  const [pending, setPending] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const valueRef = useRef<T | null>(null);
  const savedRef = useRef<T | null>(null);
  const pendingRef = useRef(0);
  const queue = useRef<Promise<void>>(Promise.resolve());

  const apply = (next: T) => {
    valueRef.current = next;
    setValue(next);
  };

  useEffect(() => {
    if (!query.data) return;
    const next = parse(query.data.value);
    savedRef.current = next;
    // Never clobber an optimistic value while queued saves are in flight.
    if (pendingRef.current === 0) apply(next);
    // parse is local to the row; only server data should re-sync the draft.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query.data]);

  const run = (method: "PUT" | "DELETE", body?: T) => {
    const startedIn = currentSession();
    setError(null);
    pendingRef.current += 1;
    setPending(pendingRef.current);
    queue.current = queue.current.then(async () => {
      try {
        if (startedIn !== currentSession()) return;
        if (method === "DELETE") {
          await fetchApi(`/api/v1/settings/${key}`, { method: "DELETE" });
          if (startedIn !== currentSession()) return;
          savedRef.current = parse(null);
          qc.setQueryData<SettingResponse>(["settings", key], {
            key,
            value: null,
            secret: false,
            is_set: false,
          });
        } else {
          const response = (await fetchApi(`/api/v1/settings/${key}`, {
            method: "PUT",
            body: JSON.stringify({ value: body }),
          })) as SettingResponse;
          if (startedIn !== currentSession()) return;
          savedRef.current = parse(response.value);
          qc.setQueryData<SettingResponse>(["settings", key], response);
        }
        qc.invalidateQueries({ queryKey: ["discover"] });
        qc.invalidateQueries({ queryKey: ["discover-title"] });
        qc.invalidateQueries({ queryKey: ["title-extras"] });
      } catch (err) {
        if (err instanceof StaleSessionError || startedIn !== currentSession()) return;
        setError(err instanceof ApiError ? err.message : "Couldn't save this setting.");
      } finally {
        pendingRef.current -= 1;
        setPending(pendingRef.current);
        // Once everything settled, show exactly what the server holds.
        if (
          startedIn === currentSession() &&
          pendingRef.current === 0 &&
          savedRef.current !== null &&
          valueRef.current !== null &&
          !sameSettingValue(valueRef.current, savedRef.current)
        ) {
          apply(savedRef.current);
        }
      }
    });
  };

  const change = (next: T) => {
    apply(next);
    run("PUT", next);
  };

  /** Change from the latest value, so two fast edits never overwrite each other. */
  const update = (fn: (current: T) => T) => {
    const current = valueRef.current ?? parse(query.data?.value ?? null);
    const next = fn(current);
    if (sameSettingValue(next, current)) return;
    change(next);
  };

  const clear = () => {
    const empty = parse(null);
    apply(empty);
    run(options.clearWithDelete ? "DELETE" : "PUT", empty);
  };

  return {
    query,
    value: value ?? (query.data ? parse(query.data.value) : null),
    pending,
    error,
    change,
    update,
    clear,
  };
}

function RowSkeleton({ label }: { label: string }) {
  return (
    <div className="form-row">
      <span className="mute">{label}</span>
      <span className="skeleton" style={{ height: 36 }} />
    </div>
  );
}

function RowLoadError({ label, onRetry }: { label: string; onRetry: () => void }) {
  return (
    <div className="form-row">
      <span>{label}</span>
      <p className="panel-error" role="alert">
        Couldn&apos;t load {label.toLowerCase()}.{" "}
        <button type="button" className="retry-btn" onClick={onRetry}>
          Retry
        </button>
      </p>
    </div>
  );
}

function RowStatus({ error, pending }: { error: string | null; pending: number }) {
  return (
    <>
      {error && (
        <p className="panel-error" role="alert">
          {error}
        </p>
      )}
      {pending > 0 && (
        <p className="mute" role="status">
          Saving…
        </p>
      )}
    </>
  );
}

function DisplayLanguageRow() {
  const editor = useSettingEditor<string>("tmdb.language", (value) =>
    typeof value === "string" && value !== "" ? value : "en-US",
  );

  if (editor.query.isPending) return <RowSkeleton label="Display Language" />;
  if (editor.query.isError) {
    return <RowLoadError label="Display Language" onRetry={() => editor.query.refetch()} />;
  }

  const value = editor.value ?? "en-US";
  const known = DISPLAY_LANGUAGES.some((option) => option.value === value);

  return (
    <div className="form-row">
      <label htmlFor="tmdb-display-language">Display Language</label>
      <select
        id="tmdb-display-language"
        className="settings-field"
        value={value}
        onChange={(e) => editor.change(e.target.value)}
      >
        {!known && <option value={value}>{displayLanguageLabel(value)}</option>}
        {DISPLAY_LANGUAGES.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      <RowStatus error={editor.error} pending={editor.pending} />
    </div>
  );
}

function DiscoverRegionRow() {
  const editor = useSettingEditor<string>(
    "tmdb.discover_region",
    (value) => (typeof value === "string" ? value : ""),
    { clearWithDelete: true },
  );

  if (editor.query.isPending) return <RowSkeleton label="Discover Region" />;
  if (editor.query.isError) {
    return <RowLoadError label="Discover Region" onRetry={() => editor.query.refetch()} />;
  }

  const value = editor.value ?? "";
  const known = value === "" || COUNTRY_OPTIONS.some((option) => option.value === value);

  return (
    <div className="form-row">
      <label htmlFor="tmdb-discover-region">Discover Region</label>
      <select
        id="tmdb-discover-region"
        className="settings-field"
        value={value}
        onChange={(e) => {
          const next = e.target.value;
          if (next === "") editor.clear();
          else editor.change(next);
        }}
      >
        <option value="">All</option>
        {!known && (
          <option value={value}>{`${flagEmoji(value)} ${countryName(value)}`}</option>
        )}
        {COUNTRY_OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {`${flagEmoji(option.value)} ${option.label}`}
          </option>
        ))}
      </select>
      <p className="help-text">Filter content by regional availability</p>
      <RowStatus error={editor.error} pending={editor.pending} />
    </div>
  );
}

function DiscoverLanguageRow() {
  const editor = useSettingEditor<string[]>("tmdb.discover_languages", (value) =>
    Array.isArray(value) ? value.filter((code): code is string => typeof code === "string") : [],
  );
  const addSelectRef = useRef<HTMLSelectElement>(null);
  const chipListRef = useRef<HTMLUListElement>(null);
  // The language whose remove button (or "" for the add select) takes focus
  // after the next render: the chip is still there while the removal renders.
  const focusAfterRemove = useRef<string | null>(null);
  const selected = editor.value ?? [];

  useEffect(() => {
    const target = focusAfterRemove.current;
    if (target === null) return;
    focusAfterRemove.current = null;
    const nextChip =
      target === ""
        ? null
        : chipListRef.current?.querySelector<HTMLButtonElement>(
            `button[data-language="${target}"]`,
          );
    // If a failed save undid the removal, the target is still there; if the
    // list is empty (or the chip went away) the add select keeps the focus
    // instead of dropping it to the page body.
    (nextChip ?? addSelectRef.current)?.focus();
  }, [selected]);

  const removeLanguage = (code: string) => {
    const index = selected.indexOf(code);
    const remaining = selected.filter((item) => item !== code);
    focusAfterRemove.current = remaining[index] ?? remaining[index - 1] ?? "";
    editor.update((current) => current.filter((item) => item !== code));
  };

  if (editor.query.isPending) return <RowSkeleton label="Discover Language" />;
  if (editor.query.isError) {
    return <RowLoadError label="Discover Language" onRetry={() => editor.query.refetch()} />;
  }

  const atCap = selected.length >= MAX_DISCOVER_LANGUAGES;
  const available = LANGUAGE_OPTIONS.filter((option) => !selected.includes(option.value));

  return (
    <div className="form-row">
      <label htmlFor="tmdb-discover-language-add">Discover Language</label>
      {selected.length === 0 ? (
        <p className="mute">All</p>
      ) : (
        <ul className="chip-list" aria-label="Selected languages" ref={chipListRef}>
          {selected.map((code) => (
            <li className="chip" key={code}>
              <span>{languageName(code)}</span>
              <button
                type="button"
                className="chip-remove"
                data-language={code}
                aria-label={`Remove ${languageName(code)}`}
                onClick={() => removeLanguage(code)}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <select
        id="tmdb-discover-language-add"
        ref={addSelectRef}
        className="settings-field"
        value=""
        disabled={atCap}
        onChange={(e) => {
          const code = e.target.value;
          if (code === "") return;
          editor.update((current) =>
            current.includes(code) || current.length >= MAX_DISCOVER_LANGUAGES
              ? current
              : [...current, code],
          );
        }}
      >
        <option value="">{atCap ? "Language limit reached" : "Add language"}</option>
        {available.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {atCap && (
        <p className="help-text" role="status">
          At most {MAX_DISCOVER_LANGUAGES} languages. Remove one to add another.
        </p>
      )}
      <p className="help-text">Filter content by original language</p>
      <RowStatus error={editor.error} pending={editor.pending} />
    </div>
  );
}

function DiscoverSettings() {
  return (
    <form
      className="settings-stack"
      aria-label="Discover settings"
      onSubmit={(e) => e.preventDefault()}
    >
      <DisplayLanguageRow />
      <DiscoverRegionRow />
      <DiscoverLanguageRow />
    </form>
  );
}

export default function TmdbSection({ compact = false }: { compact?: boolean } = {}) {
  const qc = useQueryClient();
  const [apiKey, setApiKey] = useState("");
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [testResult, setTestResult] = useState<TestResult | null>(null);

  const {
    data,
    isPending,
    isError,
    refetch,
  } = useQuery<SettingResponse>({
    queryKey: ["settings", "tmdb.api_key"],
    queryFn: () => fetchApi("/api/v1/settings/tmdb.api_key") as Promise<SettingResponse>,
  });

  const isSet = data?.is_set ?? false;

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["settings", "tmdb.api_key"] });
    qc.invalidateQueries({ queryKey: ["health"] });
    qc.invalidateQueries({ queryKey: ["system"] });
  };

  const saveMut = useMutation({
    mutationFn: (value: string) =>
      fetchApi("/api/v1/settings/tmdb.api_key", {
        method: "PUT",
        body: JSON.stringify({ value }),
      }),
    onSuccess: () => {
      setApiKey("");
      setTestResult(null);
      setConfirmRemove(false);
      invalidate();
    },
  });

  const testMut = useMutation({
    mutationFn: (key: string | null) => {
      const options: RequestInit = { method: "POST" };
      if (key) options.body = JSON.stringify({ api_key: key });
      return fetchApi("/api/v1/settings/tmdb/test", options) as Promise<{ ok: boolean; error?: string }>;
    },
    onSuccess: (r) =>
      setTestResult(r.ok ? { ok: true } : { ok: false, error: r.error ?? "bad_response" }),
    onError: (e) => setTestResult({ ok: false, error: (e as ApiError).message }),
  });

  const removeMut = useMutation({
    mutationFn: () => fetchApi("/api/v1/settings/tmdb.api_key", { method: "DELETE" }),
    onSuccess: () => {
      setApiKey("");
      setTestResult(null);
      setConfirmRemove(false);
      invalidate();
    },
  });

  const handleTest = () => {
    setTestResult(null);
    const key = apiKey.trim();
    testMut.mutate(key === "" ? null : key);
  };

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    const value = apiKey.trim();
    if (value === "") return;
    saveMut.mutate(value);
  };

  return (
    <section className="panel settings-panel" aria-labelledby="tmdb-heading">
      <h2 className="panel-head" id="tmdb-heading">
        <span>TMDB</span>
        {data && (
          <span className={`tag ${isSet ? "tag--ok" : "tag--neutral"}`}>
            {isSet ? "Key set" : "Not set"}
          </span>
        )}
      </h2>
      <div className="panel-body">
        {isPending ? (
          Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))
        ) : isError && data === undefined ? (
          <p className="panel-error">
            Couldn&apos;t load the TMDB settings.{" "}
            <button className="retry-btn" onClick={() => refetch()}>Retry</button>
          </p>
        ) : (
          <form className="form-row" onSubmit={handleSave}>
            <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
              Needed to add movies and match your library. Get a free key at themoviedb.org under Settings &gt; API, and use the API Key (v3), not the Read Access Token.
            </p>
            <label htmlFor="tmdb-api-key">API key (v3)</label>
            <input
              id="tmdb-api-key"
              type="password"
              autoComplete="off"
              spellCheck={false}
              className="settings-field"
              placeholder={isSet ? "••••••••" : ""}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
            {saveMut.status === "error" && (
              <p className="panel-error mt-1">{(saveMut.error as ApiError).message}</p>
            )}
            {removeMut.status === "error" && (
              <p className="panel-error mt-1">{(removeMut.error as ApiError).message}</p>
            )}
            <div className="form-actions" style={{ flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn"
                onClick={handleTest}
                disabled={testMut.isPending}
              >
                Test
              </button>
              <button
                type="submit"
                className="btn btn--primary"
                disabled={apiKey.trim() === "" || saveMut.isPending}
              >
                Save
              </button>
              {isSet && !confirmRemove && (
                <button
                  type="button"
                  className="btn btn--danger"
                  onClick={() => setConfirmRemove(true)}
                  disabled={removeMut.isPending}
                >
                  Remove
                </button>
              )}
              {isSet && confirmRemove && (
                <span style={{ display: "inline-flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span style={{ color: "var(--text-muted)", fontSize: 13 }}>
                    Remove the key? Adding movies will stop working.
                  </span>
                  <button
                    type="button"
                    className="btn btn--danger"
                    onClick={() => removeMut.mutate()}
                    disabled={removeMut.isPending}
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => setConfirmRemove(false)}
                  >
                    Cancel
                  </button>
                </span>
              )}
            </div>
            {testResult && (
              testResult.ok ? (
                <p style={{ color: "var(--green)" }}>Key works.</p>
              ) : (
                <p style={{ color: "var(--red)" }}>Failed: {errorWords(testResult.error ?? "")}</p>
              )
            )}
          </form>
        )}
        {!compact && <DiscoverSettings />}
      </div>
    </section>
  );
}
