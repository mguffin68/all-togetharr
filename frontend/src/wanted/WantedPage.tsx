import { useState } from "react";
import { Link, NavLink, Navigate, Route, Routes } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { MissingTab } from "./MissingTab";
import { CutoffTab } from "./CutoffTab";
import { useRootFolders } from "../sharedQueries";

interface ManualImportFile {
  path: string;
  name: string;
  size: number;
  parsed_title: string;
  parsed_year: number | null;
  quality: string;
  suggestions: Array<{ title_id: number; name: string; year: number | null }>;
  already_imported: boolean;
}

interface ManualImportResponse {
  items: ManualImportFile[];
}

interface ManualImportResult {
  path: string;
  title_id: number;
  ok: boolean;
  error: string | null;
  dest: string | null;
}

interface ManualImportBatchResponse {
  results: ManualImportResult[];
}

interface TitleSearchResult {
  id: number;
  name: string;
  year: number | null;
}

interface TitleSearchResponse {
  items: TitleSearchResult[];
  total: number;
  page: number;
  page_size: number;
}



interface RemoteMapping {
  id: number;
  local_path: string;
}

function tabClass({ isActive }: { isActive: boolean }): string {
  return `settings-tab${isActive ? " settings-tab--active" : ""}`;
}

function TitlePicker({
  suggestions,
  alreadyImported,
  value,
  onChange,
}: {
  suggestions: Array<{ title_id: number; name: string; year: number | null }>;
  alreadyImported: boolean;
  value: number | null;
  onChange: (titleId: number | null) => void;
}) {
  const [showCustom, setShowCustom] = useState(false);
  const [customQuery, setCustomQuery] = useState("");
  const [customResults, setCustomResults] = useState<TitleSearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const firstSuggestion = suggestions[0];

  function handleCustomSearch() {
    if (!customQuery.trim()) return;
    setSearching(true);
    fetchApi(`/api/v1/titles?type=movie&q=${encodeURIComponent(customQuery.trim())}&page_size=20`)
      .then((data) => {
        const resp = data as TitleSearchResponse;
        setCustomResults(resp.items ?? []);
      })
      .catch(() => setCustomResults([]))
      .finally(() => setSearching(false));
  }

  function handleSelectChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const val = e.target.value;
    if (val === "choose-another") {
      setShowCustom(true);
      onChange(null);
    } else if (val === "") {
      onChange(null);
    } else {
      onChange(Number(val));
      setShowCustom(false);
      setCustomQuery("");
      setCustomResults([]);
    }
  }

  const options = [
    { value: "", label: "— choose —" },
    ...suggestions.map((s) => ({
      value: String(s.title_id),
      label: `${s.name}${s.year ? ` (${s.year})` : ""}`,
    })),
    { value: "choose-another", label: "Choose another…" },
    ...customResults.map((r) => ({
      value: String(r.id),
      label: `${r.name}${r.year ? ` (${r.year})` : ""}`,
    })),
  ];

  return (
    <div>
      {alreadyImported && (
        <span className="text-sm text-gray-500 dark:text-gray-400 block mb-1">Already imported</span>
      )}
      <select
        className="settings-field text-sm"
        value={value ? String(value) : ""}
        onChange={handleSelectChange}
        disabled={alreadyImported}
      >
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
      {showCustom && (
        <div className="flex gap-1 mt-1">
          <input
            type="text"
            className="settings-field text-sm flex-1"
            placeholder="Search movies…"
            value={customQuery}
            onChange={(e) => setCustomQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleCustomSearch();
              }
            }}
          />
          <button
            className="btn btn--ghost text-sm"
            disabled={searching || !customQuery.trim()}
            onClick={handleCustomSearch}
          >
            {searching ? "Searching…" : "Search"}
          </button>
        </div>
      )}
    </div>
  );
}

function ImportTab({ role }: { role: string | null }) {
  const queryClient = useQueryClient();
  const [scanPath, setScanPath] = useState("");
  const [scanResults, setScanResults] = useState<ManualImportFile[] | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const [importResults, setImportResults] = useState<ManualImportResult[] | null>(null);
  const [titleIds, setTitleIds] = useState<Record<string, number | null>>({});
  const [checked, setChecked] = useState<Record<string, boolean>>({});

  const rootFoldersQuery = useRootFolders();

  const remoteMappingsQuery = useQuery<RemoteMapping[]>({
    queryKey: ["remote-path-mappings"],
    queryFn: () =>
      (fetchApi("/api/v1/remote-path-mappings") as Promise<{ items: RemoteMapping[] }>).then(
        (res) => res.items,
      ),
  });

  const allPaths: string[] = [
    ...((rootFoldersQuery.data ?? []).map((f) => f.path)),
    ...((remoteMappingsQuery.data ?? []).map((m) => m.local_path)),
  ];

  function handleScan() {
    if (!scanPath.trim()) return;
    setScanError(null);
    setImportResults(null);
    fetchApi(`/api/v1/manual-import?path=${encodeURIComponent(scanPath.trim())}`)
      .then((data) => {
        const resp = data as ManualImportResponse;
        setScanResults(resp.items ?? []);
        const initialTitleIds: Record<string, number | null> = {};
        const initialChecked: Record<string, boolean> = {};
        for (const item of resp.items ?? []) {
          initialTitleIds[item.path] = item.suggestions[0]?.title_id ?? null;
          initialChecked[item.path] = item.suggestions.length > 0 && !item.already_imported;
        }
        setTitleIds(initialTitleIds);
        setChecked(initialChecked);
      })
      .catch((err) => {
        if (err instanceof ApiError) {
          setScanError(err.message);
        } else {
          setScanError("Couldn't scan the path.");
        }
        setScanResults(null);
      });
  }

  function handleImport() {
    if (!selectedItems.length) return;

    fetchApi("/api/v1/manual-import", {
      method: "POST",
      body: JSON.stringify({ items: selectedItems }),
    })
      .then((data) => {
        const resp = data as ManualImportBatchResponse;
        setImportResults(resp.results);
        queryClient.invalidateQueries({ queryKey: ["wanted"] });
      })
      .catch(() => {
        setScanError("Couldn't import files.");
      });
  }

  function handleTitleChange(filePath: string, titleId: number | null) {
    setTitleIds((prev) => ({ ...prev, [filePath]: titleId }));
  }

  function handleCheckChange(filePath: string, checkedVal: boolean) {
    setChecked((prev) => ({ ...prev, [filePath]: checkedVal }));
  }

  const selectedItems = scanResults
    ?.filter((item) => checked[item.path] && (titleIds[item.path] ?? null))
    .map((item) => ({ path: item.path, title_id: titleIds[item.path]! })) ?? [];

  return (
    <section className="panel" aria-labelledby="wanted-import-title">
      <h2 id="wanted-import-title">Manual import</h2>
      <div className="flex gap-2 mt-2 items-end">
        <div className="flex flex-col gap-1 flex-1">
          <label htmlFor="import-path" className="text-sm font-medium">Path</label>
          <datalist id="import-paths">
            {allPaths.map((p) => (
              <option key={p} value={p} />
            ))}
          </datalist>
          <input
            id="import-path"
            type="text"
            className="settings-field"
            list="import-paths"
            placeholder="Enter or select a path…"
            value={scanPath}
            onChange={(e) => setScanPath(e.target.value)}
          />
        </div>
        <button className="btn" onClick={handleScan}>Scan</button>
      </div>

      {scanError && (
        <p className="panel-error mt-2">{scanError}</p>
      )}

      {scanResults && scanResults.length > 0 && (
        <div className="mt-4">
          <table>
            <thead>
              <tr>
                <th style={{ width: "3%" }}></th>
                <th style={{ width: "35%" }}>File</th>
                <th style={{ width: "12%" }}>Quality</th>
                <th style={{ width: "10%" }}>Size</th>
                <th style={{ width: "30%" }}>Title</th>
              </tr>
            </thead>
            <tbody>
              {scanResults.map((item) => {
                const sizeGB = (item.size / 1_073_741_824).toFixed(1);
                return (
                  <tr key={item.path}>
                    <td className="t">
                      <input
                        type="checkbox"
                        checked={!!checked[item.path]}
                        onChange={(e) => handleCheckChange(item.path, e.target.checked)}
                      />
                    </td>
                    <td className="t" title={item.path}>
                      {item.name}
                    </td>
                    <td className="t">{item.quality}</td>
                    <td className="t">{sizeGB} GB</td>
                    <td className="t">
                      <TitlePicker
                        suggestions={item.suggestions}
                        alreadyImported={item.already_imported}
                        value={titleIds[item.path] ?? null}
                        onChange={(titleId) => handleTitleChange(item.path, titleId)}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="flex items-center gap-2 mt-2">
            <button
              className="btn"
              disabled={selectedItems.length === 0}
              onClick={handleImport}
            >
              Import {selectedItems.length} files
            </button>
          </div>
          {importResults && importResults.length > 0 && (
            <div className="mt-2">
              {importResults.map((result) => (
                <div key={result.path} className="text-sm">
                  <span className="t">{result.dest ? "Imported" : "Error"}</span>
                  {!result.ok && result.error && (
                    <span className="text-red-600 dark:text-red-400 ml-1">{result.error}</span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {scanResults && scanResults.length === 0 && !scanError && (
        <p className="mt-2">No files found.</p>
      )}
    </section>
  );
}

export default function WantedPage({
  role,
}: {
  role: string | null;
}) {
  const isAdminOrManager = role === "admin" || role === "manager";

  return (
    <div>
      <nav className="settings-tabs" role="tablist" aria-label="Wanted tabs">
        <NavLink
          to="/wanted/missing"
          role="tab"
          className={tabClass}
        >
          Missing
        </NavLink>
        <NavLink
          to="/wanted/cutoff"
          role="tab"
          className={tabClass}
        >
          Cutoff unmet
        </NavLink>
        {isAdminOrManager && (
          <NavLink
            to="/wanted/import"
            role="tab"
            className={tabClass}
          >
            Manual import
          </NavLink>
        )}
      </nav>
      <Routes>
        <Route path="missing" element={<MissingTab role={role} />} />
        <Route path="cutoff" element={<CutoffTab role={role} />} />
        {isAdminOrManager && (
          <Route path="import" element={<ImportTab role={role} />} />
        )}
        <Route path="*" element={<Navigate to="missing" replace />} />
      </Routes>
    </div>
  );
}
