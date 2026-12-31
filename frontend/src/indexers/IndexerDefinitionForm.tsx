import { Fragment, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import CaptchaDialog, { type CaptchaChallenge } from "./CaptchaDialog";

interface DefinitionSetting {
  name: string;
  type: string | null;
  label: string | null;
  default: boolean | number | string | null;
  options: Record<string, string> | null;
}

interface CapCategory {
  id: string;
  cat: string | null;
  desc: string | null;
  newznab: number | null;
}

interface IndexerDefinition {
  file: string;
  id: string | number;
  name: string;
  description: string;
  type: string;
  language: string;
  links: string[];
  custom: boolean;
  settings: DefinitionSetting[];
  caps: { categories: CapCategory[]; modes: string[] };
}

interface FlareStatus {
  key: string;
  value: string;
  secret: string | null;
  is_set: boolean;
}

interface SavedSetting {
  name: string;
  secret: boolean;
  has_value: boolean;
  value: string | null;
}

interface SavedIndexer {
  id: number;
  name: string;
  kind: string;
  definition_file: string;
  url: string;
  categories: number[];
  priority: number;
  enabled: boolean;
  query_limit_per_day: number | null;
  grab_limit_per_day: number | null;
  settings: SavedSetting[];
}

interface TestResult {
  ok: boolean;
  login_ok: boolean | null;
  modes: string[] | null;
  categories: number[] | null;
  result_count: number | null;
  sample: string[] | null;
  error_kind: string | null;
  detail: string | null;
  captcha: CaptchaChallenge | null;
}

const INFO_TYPES = new Set([
  "info",
  "info_cookie",
  "info_useragent",
  "info_category_8000",
  "info_flaresolverr",
]);

function settingDefault(s: DefinitionSetting): string {
  if (s.type === "checkbox") {
    return typeof s.default === "boolean" ? String(s.default) : "false";
  }
  if (s.default === null || s.default === undefined) return "";
  if (s.type === "select" && s.options) {
    const key = String(s.default);
    return Object.prototype.hasOwnProperty.call(s.options, key)
      ? key
      : Object.keys(s.options)[0] ?? "";
  }
  return String(s.default);
}

function sanitizeInfo(raw: unknown): string {
  let s = typeof raw === "string" ? raw : "";
  // Drop script/style blocks with their contents before parsing, so the
  // text inside them can never reach the rendered output.
  s = s.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, "");
  const withBreaks = s.replace(/<br\s*\/?>/gi, "\n");
  const doc = new DOMParser().parseFromString(withBreaks, "text/html");
  return doc.body.textContent ?? "";
}

function validLimit(value: string): boolean {
  const v = value.trim();
  return /^\d+$/.test(v) && Number(v) >= 1;
}

function secretEntry(
  indexer: SavedIndexer | undefined,
  name: string,
): SavedSetting | undefined {
  return indexer?.settings.find((x) => x.name === name);
}

function isSecretSetting(
  s: DefinitionSetting,
  indexer: SavedIndexer | undefined,
): boolean {
  return s.type === "password" || secretEntry(indexer, s.name)?.secret === true;
}

export default function IndexerDefinitionForm({
  file,
  onSaved,
  onCancel,
  indexer,
}: {
  file: string;
  onSaved: (indexer: unknown) => void;
  onCancel: () => void;
  indexer?: SavedIndexer;
}) {
  const defQuery = useQuery({
    queryKey: ["indexer-definition", file],
    queryFn: () =>
      fetchApi(`/api/v1/indexer-definitions/${encodeURIComponent(file)}`) as Promise<IndexerDefinition>,
  });
  const hasFlare =
    !!defQuery.data?.settings.some((s) => s.type === "info_flaresolverr");
  const flareQuery = useQuery({
    queryKey: ["indexer-definition", file, "flaresolverr"],
    queryFn: () =>
      fetchApi("/api/v1/settings/indexers.flaresolverr_url") as Promise<FlareStatus>,
    enabled: hasFlare,
  });

  const [initializedFile, setInitializedFile] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [settingValues, setSettingValues] = useState<Record<string, string>>({});
  const [priority, setPriority] = useState("25");
  const [enabled, setEnabled] = useState(true);
  const [queryLimit, setQueryLimit] = useState("");
  const [grabLimit, setGrabLimit] = useState("");
  const [categories, setCategories] = useState<Record<number, boolean>>({});
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});
  const [generalError, setGeneralError] = useState<string | null>(null);
  const [replacingSecrets, setReplacingSecrets] = useState<Record<string, boolean>>({});
  const [captcha, setCaptcha] = useState<CaptchaChallenge | null>(null);
  const [answerResult, setAnswerResult] = useState<TestResult | null>(null);

  const categoryOptions = useMemo(() => {
    if (!defQuery.data) return [] as { newznab: number; cat: string }[];
    const seen = new Set<number>();
    const out: { newznab: number; cat: string }[] = [];
    for (const c of defQuery.data.caps.categories) {
      if (c.newznab === null || c.newznab === undefined) continue;
      if (seen.has(c.newznab)) continue;
      seen.add(c.newznab);
      out.push({ newznab: c.newznab, cat: c.cat ?? String(c.id) });
    }
    out.sort((a, b) => a.newznab - b.newznab);
    return out;
  }, [defQuery.data]);

  if (defQuery.data && initializedFile !== file) {
    setInitializedFile(file);
    if (indexer) {
      setName(indexer.name);
      setUrl(indexer.url);
      setPriority(String(indexer.priority));
      setEnabled(indexer.enabled);
      setQueryLimit(
        indexer.query_limit_per_day === null ? "" : String(indexer.query_limit_per_day),
      );
      setGrabLimit(
        indexer.grab_limit_per_day === null ? "" : String(indexer.grab_limit_per_day),
      );
      const sv: Record<string, string> = {};
      for (const s of defQuery.data.settings) {
        if (INFO_TYPES.has(s.type ?? "")) continue;
        if (isSecretSetting(s, indexer)) {
          sv[s.name] = "";
          continue;
        }
        const entry = secretEntry(indexer, s.name);
        sv[s.name] = entry ? (entry.value ?? "") : settingDefault(s);
      }
      setSettingValues(sv);
      const cats: Record<number, boolean> = {};
      for (const c of categoryOptions)
        cats[c.newznab] = indexer.categories.includes(c.newznab);
      setCategories(cats);
    } else {
      setName(defQuery.data.name);
      setUrl(defQuery.data.links.length > 0 ? defQuery.data.links[0] : "");
      const sv: Record<string, string> = {};
      for (const s of defQuery.data.settings) {
        if (INFO_TYPES.has(s.type ?? "")) continue;
        sv[s.name] = settingDefault(s);
      }
      setSettingValues(sv);
      const cats: Record<number, boolean> = {};
      for (const c of categoryOptions) cats[c.newznab] = true;
      setCategories(cats);
    }
  }

  // Client-side validity errors (shown live).
  const clientErrors: Record<string, string> = {};
  const trimmedName = name.trim();
  if (!trimmedName) clientErrors["idx-name"] = "Name is required.";
  else if (trimmedName.length > 200)
    clientErrors["idx-name"] = "Name must be 200 characters or fewer.";
  const priorityNum = Number(priority);
  if (!Number.isInteger(priorityNum) || priorityNum < 1 || priorityNum > 50)
    clientErrors["idx-priority"] = "Priority must be 1 to 50.";
  if (queryLimit.trim() !== "" && !validLimit(queryLimit))
    clientErrors["idx-query-limit"] = "Must be a whole number of 1 or more.";
  if (grabLimit.trim() !== "" && !validLimit(grabLimit))
    clientErrors["idx-grab-limit"] = "Must be a whole number of 1 or more.";
  const checkedCats = categoryOptions
    .filter((c) => categories[c.newznab])
    .map((c) => c.newznab);
  if (defQuery.data && checkedCats.length === 0)
    clientErrors["idx-categories"] = "Pick at least one category.";
  const isValid = Object.keys(clientErrors).length === 0;

  const clearError = (id: string) => {
    setServerErrors((prev) => {
      if (!(id in prev)) return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    });
    setGeneralError(null);
  };

  const buildSettings = (): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const s of defQuery.data?.settings ?? []) {
      if (INFO_TYPES.has(s.type ?? "")) continue;
      // In edit mode a secret is only sent when its Replace input is open;
      // a secret that is not being replaced must not appear as a key at all,
      // so the server merge leaves its stored value alone.
      if (indexer && isSecretSetting(s, indexer) && !replacingSecrets[s.name])
        continue;
      out[s.name] = settingValues[s.name] ?? "";
    }
    return out;
  };

  const saveMutation = useMutation({
    mutationFn: () =>
      indexer
        ? fetchApi(`/api/v1/indexers/${indexer.id}`, {
            method: "PUT",
            body: JSON.stringify({
              name: trimmedName,
              url,
              settings: buildSettings(),
              categories: checkedCats,
              priority: priorityNum,
              enabled,
              query_limit_per_day:
                queryLimit.trim() === "" ? null : Number(queryLimit.trim()),
              grab_limit_per_day:
                grabLimit.trim() === "" ? null : Number(grabLimit.trim()),
            }),
          })
        : fetchApi("/api/v1/indexers", {
            method: "POST",
            body: JSON.stringify({
              name: trimmedName,
              kind: "cardigann",
              definition_file: file,
              url,
              settings: buildSettings(),
              categories: checkedCats,
              priority: priorityNum,
              enabled,
              query_limit_per_day:
                queryLimit.trim() === "" ? null : Number(queryLimit.trim()),
              grab_limit_per_day:
                grabLimit.trim() === "" ? null : Number(grabLimit.trim()),
            }),
          }),
    onSuccess: (data: unknown) => onSaved(data),
    onError: (err: unknown) => {
      setServerErrors({});
      setGeneralError(null);
      if (err instanceof ApiError) {
        if (err.status === 409 && err.message === "Indexer name already exists") {
          setServerErrors({ "idx-name": err.message });
          return;
        }
        const m = /^([a-z_]+(?:\.[a-z0-9_]+)?): (.+)$/i.exec(err.message);
        if (m) {
          const field = m[1];
          const msg = m[2];
          let id: string | null = null;
          if (field === "name") id = "idx-name";
          else if (field === "url") id = "idx-url";
          else if (field === "categories") id = "idx-categories";
          else if (field.startsWith("settings."))
            id = `idx-setting-${field.slice("settings.".length)}`;
          // Only route the error to a field that is actually rendered;
          // otherwise show it as a general error so Save never looks like a
          // silent no-op.
          const renderedIds = new Set<string>(["idx-name", "idx-categories"]);
          if (defQuery.data) {
            if (defQuery.data.links.length > 1) renderedIds.add("idx-url");
            for (const s of defQuery.data.settings) {
              if (!INFO_TYPES.has(s.type ?? ""))
                renderedIds.add(`idx-setting-${s.name}`);
            }
          }
          if (id && renderedIds.has(id)) {
            setServerErrors({ [id]: msg });
            return;
          }
        }
        setGeneralError(err.message);
      } else {
        setGeneralError(err instanceof Error ? err.message : String(err));
      }
    },
  });

  const testMutation = useMutation({
    mutationFn: () =>
      (indexer
        ? fetchApi(`/api/v1/indexers/${indexer.id}/test`, {
            method: "POST",
            body: "{}",
          })
        : fetchApi("/api/v1/indexers/test", {
            method: "POST",
            body: JSON.stringify({
              kind: "cardigann",
              definition_file: file,
              url,
              settings: buildSettings(),
            }),
          })) as Promise<TestResult>,
    onSuccess: (data: TestResult) => {
      if (data.error_kind === "captcha_required" && data.captcha) {
        setCaptcha(data.captcha);
      }
    },
  });

  // The captcha answer goes out over a plain fetch, never through the
  // mutation's variables, so the code can't land in react-query state.
  async function submitCaptcha(token: string, code: string) {
    const answer = { captcha_token: token, captcha_code: code };
    const res = (await (indexer
      ? fetchApi(`/api/v1/indexers/${indexer.id}/test`, {
          method: "POST",
          body: JSON.stringify(answer),
        })
      : fetchApi("/api/v1/indexers/test", {
          method: "POST",
          body: JSON.stringify({
            kind: "cardigann",
            definition_file: file,
            url,
            settings: buildSettings(),
            ...answer,
          }),
        }))) as TestResult;
    setAnswerResult(res);
    if (res.error_kind === "captcha_required" && res.captcha) {
      setCaptcha(res.captcha);
      throw new Error("That didn't work. Try the new image.");
    }
    setCaptcha(null);
  }

  const fieldError = (id: string): string | undefined =>
    serverErrors[id] ?? clientErrors[id];

  const errorEl = (id: string, msg: string | undefined) =>
    msg ? (
      <p className="panel-error" id={`${id}-error`} role="alert">
        {msg}
      </p>
    ) : null;

  const ariaFor = (id: string) =>
    fieldError(id)
      ? { "aria-invalid": true as const, "aria-describedby": `${id}-error` }
      : {};

  if (defQuery.status === "pending") return <span className="skeleton" />;
  if (!defQuery.data)
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">
          {indexer ? `Edit ${indexer.name}` : "Add indexer"}
        </h2>
        <div className="panel-body">
          <p className="panel-error" role="alert">
            {(defQuery.error as Error)?.message ?? "Failed to load definition."}
          </p>
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => defQuery.refetch()}
          >
            Retry
          </button>
          <button type="button" className="btn btn--ghost" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </section>
    );
  const definition = defQuery.data;
  const result = answerResult ?? testMutation.data;

  const renderSetting = (s: DefinitionSetting) => {
    if (INFO_TYPES.has(s.type ?? "")) {
      const text = sanitizeInfo(s.default);
      const lines = text.split("\n");
      return (
        <div className="form-row" key={s.name}>
          <p className="help-text" id={`idx-setting-${s.name}`}>
            {s.label ? (
              <Fragment>
                <strong>{s.label}</strong>
                <br />
                {"\n"}
              </Fragment>
            ) : null}
            {lines.map((line, i) => (
              <Fragment key={i}>
                {i > 0 ? <br /> : null}
                {line}
              </Fragment>
            ))}
          </p>
          {s.type === "info_flaresolverr" && flareQuery.data ? (
            <p className="help-text">
              {flareQuery.data.is_set
                ? "FlareSolverr is configured."
                : "FlareSolverr is not configured. Set it in Settings > Indexers."}
            </p>
          ) : null}
        </div>
      );
    }
    const id = `idx-setting-${s.name}`;
    const value = settingValues[s.name] ?? "";
    const err = fieldError(id);
    const common = {
      id,
      "aria-describedby": err ? `${id}-error` : undefined,
      "aria-invalid": err ? true : undefined,
    };
    const onChange = (v: string) => {
      clearError(id);
      setSettingValues((prev) => ({ ...prev, [s.name]: v }));
    };
    const label = s.label ?? s.name;
    if (indexer && isSecretSetting(s, indexer)) {
      const entry = secretEntry(indexer, s.name);
      const replacing = !!replacingSecrets[s.name];
      return (
        <div className="form-row" key={s.name}>
          <label htmlFor={id}>{label}</label>
          <p className="help-text" id={`${id}-state`}>
            {entry?.has_value ? "Set" : "Not set"}
          </p>
          {replacing ? (
            <Fragment>
              <input
                id={id}
                type="password"
                autoComplete="off"
                value={settingValues[s.name] ?? ""}
                onChange={(e) => {
                  clearError(id);
                  setSettingValues((prev) => ({ ...prev, [s.name]: e.target.value }));
                }}
              />
              <button
                type="button"
                className="btn btn--ghost"
                onClick={() => {
                  setReplacingSecrets((prev) => ({ ...prev, [s.name]: false }));
                  setSettingValues((prev) => ({ ...prev, [s.name]: "" }));
                }}
              >
                Keep current
              </button>
            </Fragment>
          ) : (
            <button
              type="button"
              className="btn btn--ghost"
              aria-label={`Replace ${label}`}
              onClick={() =>
                setReplacingSecrets((prev) => ({ ...prev, [s.name]: true }))
              }
            >
              Replace
            </button>
          )}
          {errorEl(id, err)}
        </div>
      );
    }
    if (s.type === "checkbox") {
      return (
        <div className="form-row form-row--check" key={s.name}>
          <input
            type="checkbox"
            id={id}
            checked={value === "true"}
            onChange={(e) => onChange(e.target.checked ? "true" : "false")}
            {...(err ? { "aria-describedby": `${id}-error` } : {})}
          />
          <label htmlFor={id}>{label}</label>
          {errorEl(id, err)}
        </div>
      );
    }
    if (s.type === "select") {
      return (
        <div className="form-row" key={s.name}>
          <label htmlFor={id}>{label}</label>
          <select
            {...common}
            value={value}
            onChange={(e) => onChange(e.target.value)}
          >
            {Object.entries(s.options ?? {}).map(([key, optLabel]) => (
              <option key={key} value={key}>
                {optLabel}
              </option>
            ))}
          </select>
          {errorEl(id, err)}
        </div>
      );
    }
    return (
      <div className="form-row" key={s.name}>
        <label htmlFor={id}>{label}</label>
        <input
          {...common}
          type={s.type === "password" ? "password" : "text"}
          autoComplete={s.type === "password" ? "off" : undefined}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
        {errorEl(id, err)}
      </div>
    );
  };

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">
        {indexer ? `Edit ${indexer.name}` : `Add ${definition.name}`}
      </h2>
      <div className="panel-body">
        <form
          className="form settings-stack"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (isValid) saveMutation.mutate();
          }}
        >
          <div className="form-row">
            <label htmlFor="idx-name">Name</label>
            <input
              id="idx-name"
              type="text"
              value={name}
              onChange={(e) => {
                clearError("idx-name");
                setName(e.target.value);
              }}
              {...ariaFor("idx-name")}
            />
            {errorEl("idx-name", fieldError("idx-name"))}
          </div>

          {definition.links.length > 1 ? (
            <div className="form-row">
              <label htmlFor="idx-url">Site URL</label>
              <select
                id="idx-url"
                value={url}
                onChange={(e) => {
                  clearError("idx-url");
                  setUrl(e.target.value);
                }}
                {...ariaFor("idx-url")}
              >
                {definition.links.map((link) => (
                  <option key={link} value={link}>
                    {link}
                  </option>
                ))}
              </select>
              {errorEl("idx-url", fieldError("idx-url"))}
            </div>
          ) : null}

          {definition.settings.map(renderSetting)}

          <div className="form-row">
            <label htmlFor="idx-priority">Priority</label>
            <input
              id="idx-priority"
              type="number"
              value={priority}
              onChange={(e) => {
                clearError("idx-priority");
                setPriority(e.target.value);
              }}
              {...ariaFor("idx-priority")}
            />
            {errorEl("idx-priority", fieldError("idx-priority"))}
          </div>

          <div className="form-row form-row--check">
            <input
              type="checkbox"
              id="idx-enabled"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            <label htmlFor="idx-enabled">Enabled</label>
          </div>

          <div className="form-row">
            <label htmlFor="idx-query-limit">Daily query limit</label>
            <input
              id="idx-query-limit"
              type="number"
              value={queryLimit}
              onChange={(e) => {
                clearError("idx-query-limit");
                setQueryLimit(e.target.value);
              }}
              {...ariaFor("idx-query-limit")}
            />
            {errorEl("idx-query-limit", fieldError("idx-query-limit"))}
          </div>

          <div className="form-row">
            <label htmlFor="idx-grab-limit">Daily grab limit</label>
            <input
              id="idx-grab-limit"
              type="number"
              value={grabLimit}
              onChange={(e) => {
                clearError("idx-grab-limit");
                setGrabLimit(e.target.value);
              }}
              {...ariaFor("idx-grab-limit")}
            />
            {errorEl("idx-grab-limit", fieldError("idx-grab-limit"))}
          </div>

          <fieldset id="idx-categories">
            <legend>Categories</legend>
            {categoryOptions.map((c) => {
              const id = `idx-cat-${c.newznab}`;
              const err = fieldError("idx-categories");
              return (
                <div className="form-row form-row--check" key={c.newznab}>
                  <input
                    type="checkbox"
                    id={id}
                    checked={!!categories[c.newznab]}
                    onChange={(e) => {
                      clearError("idx-categories");
                      setCategories((prev) => ({
                        ...prev,
                        [c.newznab]: e.target.checked,
                      }));
                    }}
                    {...(err ? { "aria-describedby": "idx-categories-error" } : {})}
                  />
                  <label htmlFor={id}>
                    {c.cat} ({c.newznab})
                  </label>
                </div>
              );
            })}
            {errorEl("idx-categories", fieldError("idx-categories"))}
          </fieldset>

          {generalError ? (
            <p className="panel-error" role="alert">
              {generalError}
            </p>
          ) : null}

          <div className="form-actions">
            <button
              type="button"
              className="btn btn--ghost"
              disabled={testMutation.isPending}
              aria-describedby={indexer ? "idx-test-hint" : undefined}
              onClick={() => {
                setAnswerResult(null);
                testMutation.mutate();
              }}
            >
              {testMutation.isPending ? "Testing…" : "Test"}
            </button>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={!isValid || saveMutation.isPending || !definition}
            >
              Save
            </button>
            <button type="button" className="btn btn--ghost" onClick={onCancel}>
              Cancel
            </button>
          </div>

          {indexer ? (
            <p className="help-text" id="idx-test-hint">
              Tests the saved settings.
            </p>
          ) : null}

          {result ? (
            result.ok ? (
              <div className="indexer-test-result" role="status">
                <span className="tag tag--ok">
                  <span>Test passed</span>
                </span>
                <div>
                  {result.login_ok === null
                    ? "Login: not needed"
                    : result.login_ok
                      ? "Login: ok"
                      : "Login: failed"}
                </div>
                {result.modes ? (
                  <div>Modes: {result.modes.join(", ")}</div>
                ) : null}
                {result.categories ? (
                  <div>Categories: {result.categories.length}</div>
                ) : null}
                {result.sample && result.sample.length > 0 ? (
                  <div>Sample results</div>
                ) : null}
                {result.sample && result.sample.length > 0 ? (
                  <ul>
                    {result.sample.slice(0, 3).map((s, i) => (
                      <li key={i}>{s}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : (
              <p className="panel-error" role="alert">
                {result.detail ??
                  result.error_kind ??
                  "Test failed."}
              </p>
            )
          ) : null}
          {testMutation.error ? (
            <p className="panel-error" role="alert">
              {testMutation.error instanceof Error
                ? testMutation.error.message
                : String(testMutation.error)}
            </p>
          ) : null}
        </form>
        {captcha ? (
          // No key here: a new token must NOT remount the dialog, because
          // the remount would wipe the "That didn't work" error the dialog
          // shows after a wrong answer. The dialog clears its own input on
          // submit, so the fresh code for the new image still starts clean.
          <CaptchaDialog
            captcha={captcha}
            onSubmit={submitCaptcha}
            onCancel={() => setCaptcha(null)}
          />
        ) : null}
      </div>
    </section>
  );
}