import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError, StaleSessionError } from "../api";
import { currentSession } from "../session";

interface SettingResponse {
  key: string;
  value: string | number | boolean | null;
  secret: boolean;
  is_set: boolean;
}

interface FanartTestResult {
  ok: boolean;
  error_kind?: string;
  detail?: string;
}

export default function FanartSection() {
  const qc = useQueryClient();
  const [apiKey, setApiKey] = useState("");
  const [clientKey, setClientKey] = useState("");
  const [enabledOverride, setEnabledOverride] = useState<boolean | null>(null);
  const [testResult, setTestResult] = useState<FanartTestResult | null>(null);

  const enabledQuery = useQuery<SettingResponse>({
    queryKey: ["settings", "fanart.enabled"],
    queryFn: () => fetchApi("/api/v1/settings/fanart.enabled") as Promise<SettingResponse>,
  });
  const apiKeyQuery = useQuery<SettingResponse>({
    queryKey: ["settings", "fanart.api_key"],
    queryFn: () => fetchApi("/api/v1/settings/fanart.api_key") as Promise<SettingResponse>,
  });
  const clientKeyQuery = useQuery<SettingResponse>({
    queryKey: ["settings", "fanart.client_key"],
    queryFn: () => fetchApi("/api/v1/settings/fanart.client_key") as Promise<SettingResponse>,
  });

  const isEnabled = enabledOverride ?? (enabledQuery.data?.value === true);
  const apiKeySet = apiKeyQuery.data?.is_set ?? false;
  const clientKeySet = clientKeyQuery.data?.is_set ?? false;

  const isPending = enabledQuery.isPending || apiKeyQuery.isPending || clientKeyQuery.isPending;
  const isError = enabledQuery.isError || apiKeyQuery.isError || clientKeyQuery.isError;
  const refetch = () => {
    enabledQuery.refetch();
    apiKeyQuery.refetch();
    clientKeyQuery.refetch();
  };

  const enabledChanged =
    enabledOverride !== null && enabledOverride !== (enabledQuery.data?.value === true);
  const dirty = enabledChanged || apiKey.trim() !== "" || clientKey.trim() !== "";

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["settings", "fanart.enabled"] });
    qc.invalidateQueries({ queryKey: ["settings", "fanart.api_key"] });
    qc.invalidateQueries({ queryKey: ["settings", "fanart.client_key"] });
    qc.invalidateQueries({ queryKey: ["health"] });
    qc.invalidateQueries({ queryKey: ["system"] });
  };

  const saveMut = useMutation({
    mutationFn: async () => {
      const startedIn = currentSession();
      const stillCurrent = () => {
        if (startedIn !== currentSession()) throw new StaleSessionError();
      };
      stillCurrent();
      if (enabledChanged) {
        await fetchApi("/api/v1/settings/fanart.enabled", {
          method: "PUT",
          body: JSON.stringify({ value: enabledOverride }),
        });
      }
      if (apiKey.trim() !== "") {
        stillCurrent();
        await fetchApi("/api/v1/settings/fanart.api_key", {
          method: "PUT",
          body: JSON.stringify({ value: apiKey.trim() }),
        });
      }
      if (clientKey.trim() !== "") {
        stillCurrent();
        await fetchApi("/api/v1/settings/fanart.client_key", {
          method: "PUT",
          body: JSON.stringify({ value: clientKey.trim() }),
        });
      }
    },
    onSuccess: () => {
      setApiKey("");
      setClientKey("");
      setEnabledOverride(null);
      setTestResult(null);
      invalidate();
    },
  });

  const testMut = useMutation({
    mutationFn: () => {
      const body: Record<string, string> = {};
      if (apiKey.trim() !== "") body.api_key = apiKey.trim();
      if (clientKey.trim() !== "") body.client_key = clientKey.trim();
      const options: RequestInit = { method: "POST" };
      if (Object.keys(body).length > 0) options.body = JSON.stringify(body);
      return fetchApi("/api/v1/settings/fanart/test", options) as Promise<FanartTestResult>;
    },
    onSuccess: (r) => setTestResult(r),
    onError: (e) =>
      setTestResult({ ok: false, detail: (e as ApiError).message }),
  });

  const handleTest = () => {
    setTestResult(null);
    testMut.mutate();
  };

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || saveMut.isPending) return;
    saveMut.mutate();
  };

  return (
    <section className="panel settings-panel" aria-labelledby="fanart-heading">
      <h2 className="panel-head" id="fanart-heading">
        <span>fanart.tv</span>
        {enabledQuery.data && (
          <span className={`tag ${isEnabled ? "tag--ok" : "tag--neutral"}`}>
            {isEnabled ? "Enabled" : "Disabled"}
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
        ) : isError ? (
          <p className="panel-error">
            Couldn&apos;t load the fanart.tv settings.{" "}
            <button className="retry-btn" onClick={refetch}>Retry</button>
          </p>
        ) : (
          <form className="form-row" onSubmit={handleSave}>
            <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
              Adds backgrounds and more poster choices. Without a key, TMDB artwork is used.
            </p>
            <div className="form-row form-row--check">
              <input
                id="fanart-enabled"
                type="checkbox"
                checked={isEnabled}
                onChange={(e) => setEnabledOverride(e.target.checked)}
                disabled={saveMut.isPending}
              />
              <label htmlFor="fanart-enabled">Enabled</label>
            </div>
            <label htmlFor="fanart-api-key">API key</label>
            <input
              id="fanart-api-key"
              type="password"
              autoComplete="off"
              spellCheck={false}
              className="settings-field"
              placeholder={apiKeySet ? "Saved — leave blank to keep" : ""}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
            <label htmlFor="fanart-client-key">Client key (optional)</label>
            <input
              id="fanart-client-key"
              type="password"
              autoComplete="off"
              spellCheck={false}
              className="settings-field"
              placeholder={clientKeySet ? "Saved — leave blank to keep" : ""}
              value={clientKey}
              onChange={(e) => setClientKey(e.target.value)}
            />
            {saveMut.status === "error" && (
              <p className="panel-error mt-1">{(saveMut.error as ApiError).message}</p>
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
                disabled={!dirty || saveMut.isPending}
              >
                Save
              </button>
            </div>
            {testResult && (
              testResult.ok ? (
                <p className="fanart-test-result" style={{ color: "var(--green)" }}>fanart.tv works.</p>
              ) : (
                <p role="alert" className="fanart-test-result" style={{ color: "var(--red)" }}>
                  Failed: {testResult.detail ?? "Couldn't test fanart.tv"}
                </p>
              )
            )}
          </form>
        )}
      </div>
    </section>
  );
}
