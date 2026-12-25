import { useState } from "react";
import { Link } from "react-router";
import { useMutation } from "@tanstack/react-query";
import { useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

type ImportStatus = "add" | "exists" | "missing_here" | "not_writable";

interface ArrImportRow {
  path: string;
  sources: string[];
  status: ImportStatus;
}

interface ArrImportError {
  app: string;
  kind: "unauthorized" | "unreachable" | "bad_response";
}

interface ArrImportResult {
  rows: ArrImportRow[];
  added: string[];
  errors: ArrImportError[];
}

interface ArrImportRequest {
  apps: { kind: "radarr" | "sonarr"; base_url: string; api_key: string }[];
  dry_run: boolean;
}

interface UnsupportedRow {
  name: string;
  reason: string;
  detail?: string;
}

interface ProwlarrImportResult {
  dry_run: boolean;
  created: { name: string; kind: string; definition_file?: string }[];
  present: string[];
  unsupported: UnsupportedRow[];
  dropped: { indexer: string; field: string; reason: string }[];
}

interface ProwlarrImportRequest {
  base_url: string;
  api_key: string;
  dry_run: boolean;
}

function capitalise(value: string): string {
  return value.length === 0 ? value : value[0].toUpperCase() + value.slice(1);
}

function errorLine(err: ArrImportError): string {
  const app = capitalise(err.app);
  switch (err.kind) {
    case "unauthorized":
      return `${app} rejected the API key.`;
    case "unreachable":
      return `Couldn't reach ${app}.`;
    case "bad_response":
      return `${app} sent an unexpected reply.`;
  }
}

function statusText(row: ArrImportRow, added: string[], dryRun: boolean): string {
  switch (row.status) {
    case "add":
      return !dryRun && added.includes(row.path) ? "Added" : "Will be added";
    case "exists":
      return "Already here";
    case "missing_here":
      return "Not found here: add it by hand with this app's path";
    case "not_writable":
      return "Not writable here";
  }
}

export default function MigrationSection() {
  return (
    <>
      <RootFoldersPanel />
      <ProwlarrPanel />
      <LibraryPanel />
    </>
  );
}

export function RootFoldersPanel() {
  const queryClient = useQueryClient();
  const [radarrUrl, setRadarrUrl] = useState("");
  const [radarrKey, setRadarrKey] = useState("");
  const [sonarrUrl, setSonarrUrl] = useState("");
  const [sonarrKey, setSonarrKey] = useState("");
  const [previewedInputs, setPreviewedInputs] = useState<string | null>(null);
  const [result, setResult] = useState<ArrImportResult | null>(null);
  const [lastDryRun, setLastDryRun] = useState(true);

  const inputsKey = JSON.stringify([radarrUrl, radarrKey, sonarrUrl, sonarrKey]);

  const apps: ArrImportRequest["apps"] = [];
  if (radarrUrl.trim() !== "" && radarrKey !== "") {
    apps.push({ kind: "radarr", base_url: radarrUrl, api_key: radarrKey });
  }
  if (sonarrUrl.trim() !== "" && sonarrKey !== "") {
    apps.push({ kind: "sonarr", base_url: sonarrUrl, api_key: sonarrKey });
  }
  const anyComplete = apps.length > 0;

  const mutation = useMutation({
    mutationFn: (req: ArrImportRequest & { inputsKey: string }) =>
      fetchApi("/api/v1/root-folders/import/arr", {
        method: "POST",
        body: JSON.stringify({ apps: req.apps, dry_run: req.dry_run }),
      }) as Promise<ArrImportResult>,
    onSuccess: (data, variables) => {
      setResult(data);
      setLastDryRun(variables.dry_run);
      setPreviewedInputs(variables.inputsKey);
      if (!variables.dry_run) {
        setRadarrKey("");
        setSonarrKey("");
        queryClient.invalidateQueries({ queryKey: ["root-folders"] });
      }
    },
  });

  const canRun = anyComplete && !mutation.isPending;
  const previewValid = previewedInputs === inputsKey && result !== null && lastDryRun;

  return (
    <section className="panel settings-panel" aria-label="Root folders from Radarr and Sonarr">
      <h2 className="panel-head">Root folders from Radarr and Sonarr</h2>
      <div className="panel-body">
        <p className="mute">
          Reads the root folders Radarr and Sonarr use. Library files are never moved.
        </p>
        <label>
          Radarr URL
          <input
            className="settings-field"
            type="text"
            placeholder="http://radarr:7878"
            autoComplete="off"
            value={radarrUrl}
            onChange={(e) => setRadarrUrl(e.target.value)}
          />
        </label>
        <label>
          Radarr API key
          <input
            className="settings-field"
            type="password"
            autoComplete="off"
            value={radarrKey}
            onChange={(e) => setRadarrKey(e.target.value)}
          />
        </label>
        <label>
          Sonarr URL
          <input
            className="settings-field"
            type="text"
            placeholder="http://sonarr:8989"
            autoComplete="off"
            value={sonarrUrl}
            onChange={(e) => setSonarrUrl(e.target.value)}
          />
        </label>
        <label>
          Sonarr API key
          <input
            className="settings-field"
            type="password"
            autoComplete="off"
            value={sonarrKey}
            onChange={(e) => setSonarrKey(e.target.value)}
          />
        </label>
        <div>
          <button
            className="btn"
            type="button"
            disabled={!canRun}
            onClick={() =>
              mutation.mutate({
                apps,
                dry_run: true,
                inputsKey,
              })
            }
          >
            Preview
          </button>
          <button
            className="btn btn--primary"
            type="button"
            disabled={!canRun || !previewValid}
            onClick={() =>
              mutation.mutate({
                apps,
                dry_run: false,
                inputsKey,
              })
            }
          >
            Import
          </button>
        </div>
        {mutation.isError && (
          <p className="panel-error">
            {mutation.error instanceof ApiError
              ? mutation.error.message
              : String(mutation.error)}
          </p>
        )}
        {result && (
          <>
            {result.errors.map((err, i) => (
              <p className="panel-error" key={i}>
                {errorLine(err)}
              </p>
            ))}
            {result.rows.length > 0 && (
              <table className="settings-table">
                <thead>
                  <tr>
                    <th>Path</th>
                    <th>From</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {result.rows.map((row, i) => (
                    <tr key={i}>
                      <td style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>{row.path}</td>
                      <td>{row.sources.map(capitalise).join(", ")}</td>
                      <td style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>{statusText(row, result.added, lastDryRun)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
    </section>
  );
}

export function ProwlarrPanel() {
  const queryClient = useQueryClient();
  const [prowlarrUrl, setProwlarrUrl] = useState("");
  const [prowlarrKey, setProwlarrKey] = useState("");
  const [previewedInputs, setPreviewedInputs] = useState<string | null>(null);
  const [result, setResult] = useState<ProwlarrImportResult | null>(null);
  const [lastDryRun, setLastDryRun] = useState(true);

  const inputsKey = JSON.stringify([prowlarrUrl, prowlarrKey]);
  const complete = prowlarrUrl.trim() !== "" && prowlarrKey !== "";

  const mutation = useMutation({
    mutationFn: (req: ProwlarrImportRequest & { inputsKey: string }) =>
      fetchApi("/api/v1/indexers/import/prowlarr", {
        method: "POST",
        body: JSON.stringify({
          base_url: req.base_url,
          api_key: req.api_key,
          dry_run: req.dry_run,
        }),
      }) as Promise<ProwlarrImportResult>,
    onSuccess: (data, variables) => {
      setResult(data);
      setLastDryRun(variables.dry_run);
      setPreviewedInputs(variables.inputsKey);
      if (!variables.dry_run) {
        setProwlarrKey("");
        queryClient.invalidateQueries({ queryKey: ["indexers"] });
      }
    },
  });

  const canRun = complete && !mutation.isPending;
  const previewValid =
    previewedInputs === inputsKey && result !== null && lastDryRun;

  return (
    <section className="panel settings-panel" aria-label="Indexers from Prowlarr">
      <h2 className="panel-head">Indexers from Prowlarr</h2>
      <div className="panel-body">
        <label>
          Prowlarr URL
          <input
            className="settings-field"
            type="text"
            placeholder="http://prowlarr:9696"
            autoComplete="off"
            value={prowlarrUrl}
            onChange={(e) => setProwlarrUrl(e.target.value)}
          />
        </label>
        <label>
          Prowlarr API key
          <input
            className="settings-field"
            type="password"
            autoComplete="off"
            value={prowlarrKey}
            onChange={(e) => setProwlarrKey(e.target.value)}
          />
        </label>
        <div>
          <button
            className="btn"
            type="button"
            disabled={!canRun}
            onClick={() =>
              mutation.mutate({
                base_url: prowlarrUrl,
                api_key: prowlarrKey,
                dry_run: true,
                inputsKey,
              })
            }
          >
            Preview
          </button>
          <button
            className="btn btn--primary"
            type="button"
            disabled={!canRun || !previewValid}
            onClick={() =>
              mutation.mutate({
                base_url: prowlarrUrl,
                api_key: prowlarrKey,
                dry_run: false,
                inputsKey,
              })
            }
          >
            Import
          </button>
        </div>
        {mutation.isError && (
          <p className="panel-error">
            {mutation.error instanceof ApiError
              ? mutation.error.message
              : String(mutation.error)}
          </p>
        )}
        {result && (
          <>
            <p className="mute">
              {lastDryRun
                ? `${result.created.length} to add, ${result.present.length} already here, ${result.unsupported.length} not supported`
                : `${result.created.length} added, ${result.present.length} already here, ${result.unsupported.length} not supported`}
            </p>
            {result.unsupported.map((row, i) => (
              <p key={i}>
                {row.name}: {row.reason}
              </p>
            ))}
          </>
        )}
      </div>
    </section>
  );
}

function LibraryPanel() {
  return (
    <section className="panel settings-panel" aria-label="Library">
      <h2 className="panel-head">Library</h2>
      <div className="panel-body">
        <p>
          Adopt the movies and series already in your root folders. Files stay where they are.
        </p>
        <p>
          <Link to="/movies/import" className="link">Import movies</Link>
        </p>
        <p>
          <Link to="/series/import" className="link">Import series</Link>
        </p>
      </div>
    </section>
  );
}