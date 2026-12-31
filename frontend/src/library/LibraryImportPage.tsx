import { Fragment, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError, StaleSessionError } from "../api";
import { currentSession } from "../session";
import { formatSize } from "../format";
import { type Monitor, MONITOR_OPTIONS } from "../add/monitor";
import { useRootFolders, useQualityProfiles } from "../sharedQueries";

interface ScanItem {
  folder: string;
  name: string;
  parsed_title: string;
  parsed_year: number | null;
  tmdb_id: number | null;
  tvdb_id: number | null;
  imdb_id: string | null;
  video_count: number;
  size: number;
  video_path: string | null;
  quality: string | null;
  status: string;
}

interface ScanResponse {
  items: ScanItem[];
  loose_files: number;
}

interface MatchCandidate {
  tmdb_id: number;
  name: string;
  year: number | null;
  poster_path: string | null;
}

interface MatchResponseItem {
  folder: string;
  candidates: MatchCandidate[];
  confident: boolean;
  error: string | null;
}

interface MatchResponse {
  items: MatchResponseItem[];
}

interface AdoptResponseItem {
  folder: string;
  ok: boolean;
  title_id: number | null;
  error: string | null;
  matched: number;
  unmatched: string[];
  duplicates: string[];
}

interface AdoptResponse {
  items: AdoptResponseItem[];
  imported: number;
  failed: number;
}

interface SearchResult {
  tmdb_id: number;
  name: string;
  year: number | null;
  poster_path: string | null;
}



interface Row {
  folder: string;
  name: string;
  quality: string | null;
  video_count: number;
  size: number;
  parsed_title: string;
  parsed_year: number | null;
  tmdb_id: number | null;
  candidates: MatchCandidate[];
  confident: boolean;
  error: string | null;
  selected: MatchCandidate | null;
  checked: boolean;
  matchDone: boolean;
}

function posterUrl(path: string): string {
  return `https://image.tmdb.org/t/p/w92${path}`;
}

function matchText(r: Row): string {
  if (!r.selected) return "";
  return `${r.selected.name}${r.selected.year ? ` (${r.selected.year})` : ""}`;
}

export default function LibraryImportPage({ role, titleType = "movie" }: { role?: string | null; titleType?: "movie" | "series" }) {
  const qc = useQueryClient();
  const isAdmin = role === "admin";
  const isSeries = titleType === "series";

  const [folderId, setFolderId] = useState("");
  const [scanError, setScanError] = useState<string | null>(null);
  const [scanning, setScanning] = useState(false);
  const [scanSummary, setScanSummary] = useState<{ total: number; inLibrary: number; loose: number } | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [matchProgress, setMatchProgress] = useState<{ done: number; total: number } | null>(null);
  const [filterAttention, setFilterAttention] = useState(false);
  const [pickerFor, setPickerFor] = useState<string | null>(null);
  const [pickerQuery, setPickerQuery] = useState("");
  const [submittedSearch, setSubmittedSearch] = useState("");
  const [monitor, setMonitor] = useState<Monitor>("none");
  const [monitored, setMonitored] = useState(false);
  const [qualityProfileId, setQualityProfileId] = useState<number | null>(null);
  const [importing, setImporting] = useState(false);
  const [importProgress, setImportProgress] = useState<{ done: number; total: number } | null>(null);
  const [importSummary, setImportSummary] = useState<{ imported: number } | null>(null);
  const [failedList, setFailedList] = useState<{ folder: string; error: string }[]>([]);
  const [resultItems, setResultItems] = useState<{ matched: number; title: string; unmatched: string[]; duplicates: string[] }[]>([]);
  const [matchError, setMatchError] = useState<string | null>(null);

  const foldersQuery = useRootFolders({ enabled: isAdmin });
  const profilesQuery = useQualityProfiles({ enabled: isAdmin });

  const searchQuery = useQuery<SearchResult[]>({
    queryKey: ["library-import-search", submittedSearch],
    queryFn: async () => {
      const qs = new URLSearchParams();
      qs.set("query", submittedSearch);
      qs.set("type", titleType);
      return fetchApi(`/api/v1/search/metadata?${qs.toString()}`) as Promise<SearchResult[]>;
    },
    enabled: !!submittedSearch,
  });

  const defaultProfileId =
    profilesQuery.data?.find((p) => p.is_default)?.id ??
    profilesQuery.data?.[0]?.id ??
    null;
  const selectedProfileId = qualityProfileId ?? defaultProfileId;

  async function runMatch(items: ScanItem[]) {
    const startedIn = currentSession();
    const total = items.length;
    let done = 0;
    setMatchProgress({ done: 0, total });
    for (let i = 0; i < items.length; i += 25) {
      if (startedIn !== currentSession()) return;
      const chunk = items.slice(i, i + 25);
      try {
        const data = (await fetchApi("/api/v1/library-import/match", {
          method: "POST",
          body: JSON.stringify({
            type: titleType,
            items: chunk.map((it) => ({
              folder: it.folder,
              title: it.parsed_title,
              year: it.parsed_year,
              tmdb_id: it.tmdb_id,
            })),
          }),
        })) as MatchResponse;
        if (startedIn !== currentSession()) return;
        const byFolder = new Map((data.items ?? []).map((m) => [m.folder, m]));
        const chunkFolders = new Set(chunk.map((c) => c.folder));
        setRows((prev) =>
          prev.map((r) => {
            if (!chunkFolders.has(r.folder)) return r;
            const m = byFolder.get(r.folder);
            if (!m) return { ...r, matchDone: true, error: "No match" };
            return {
              ...r,
              candidates: m.candidates ?? [],
              confident: m.confident,
              error: m.error ?? null,
              selected: m.candidates?.[0] ?? null,
              checked: m.confident && (m.candidates?.length ?? 0) > 0,
              matchDone: true,
            };
          }),
        );
      } catch (err) {
        if (err instanceof StaleSessionError || startedIn !== currentSession()) return;
        const message = err instanceof ApiError ? err.message : "Match failed";
        setMatchError(message);
        setRows((prev) =>
          prev.map((r) =>
            chunk.some((c) => c.folder === r.folder)
              ? { ...r, matchDone: true, error: message }
              : r,
          ),
        );
      }
      done += chunk.length;
      setMatchProgress({ done, total });
    }
  }

  async function handleScan() {
    if (!folderId) return;
    setScanError(null);
    setScanning(true);
    setScanSummary(null);
    setRows([]);
    setMatchProgress(null);
    setImportSummary(null);
    setFailedList([]);
    setResultItems([]);
    setImportProgress(null);
    setMatchError(null);
    setPickerFor(null);
    setPickerQuery("");
    setSubmittedSearch("");
    const startedIn = currentSession();
    try {
      const data = (await fetchApi(
        `/api/v1/library-import/scan?root_folder_id=${encodeURIComponent(folderId)}&type=${titleType}`,
      )) as ScanResponse;
      if (startedIn !== currentSession()) return;
      const items = data.items ?? [];
      const newItems = items.filter((i) => i.status === "new");
      setScanSummary({
        total: items.length,
        inLibrary: items.length - newItems.length,
        loose: data.loose_files ?? 0,
      });
      setRows(
        newItems.map((i) => ({
          folder: i.folder,
          name: i.name,
          quality: i.quality,
          video_count: i.video_count,
          size: i.size,
          parsed_title: i.parsed_title,
          parsed_year: i.parsed_year,
          tmdb_id: i.tmdb_id,
          candidates: [],
          confident: false,
          error: null,
          selected: null,
          checked: false,
          matchDone: false,
        })),
      );
      await runMatch(newItems);
    } catch (err) {
      if (err instanceof StaleSessionError || startedIn !== currentSession()) return;
      setScanError(err instanceof ApiError ? err.message : "Couldn't scan the folder.");
    } finally {
      setScanning(false);
    }
  }

  function chooseCandidate(folder: string, c: MatchCandidate) {
    setRows((prev) =>
      prev.map((r) => (r.folder === folder ? { ...r, selected: c, checked: true } : r)),
    );
    setPickerFor(null);
    setPickerQuery("");
    setSubmittedSearch("");
  }

  function toggleRow(folder: string, checked: boolean) {
    setRows((prev) => prev.map((r) => (r.folder === folder ? { ...r, checked } : r)));
  }

  function toggleAll(checked: boolean) {
    setRows((prev) =>
      prev.map((r) => (r.candidates.length > 0 ? { ...r, checked } : r)),
    );
  }

  async function handleImport() {
    const selected = rows.filter((r) => r.checked && r.selected);
    if (selected.length === 0 || importing) return;
    setImporting(true);
    setImportSummary(null);
    setFailedList([]);
    setResultItems([]);
    setImportProgress({ done: 0, total: selected.length });
    let done = 0;
    let imported = 0;
    const startedIn = currentSession();
    const failed: { folder: string; error: string }[] = [];
    const results: { matched: number; title: string; unmatched: string[]; duplicates: string[] }[] = [];
    for (let i = 0; i < selected.length; i += 100) {
      if (startedIn !== currentSession()) return;
      const chunk = selected.slice(i, i + 100);
      try {
        const data = (await fetchApi("/api/v1/library-import", {
          method: "POST",
          body: JSON.stringify({
            ...(isSeries ? { type: titleType } : {}),
            items: chunk.map((r) => ({ folder: r.folder, tmdb_id: r.selected!.tmdb_id })),
            ...(isSeries ? { monitor } : { monitored }),
            quality_profile_id: selectedProfileId,
          }),
        })) as AdoptResponse;
        if (startedIn !== currentSession()) return;
        const okFolders = new Set<string>();
        for (const item of data.items ?? []) {
          if (item.ok) {
            okFolders.add(item.folder);
            imported++;
            const row = rows.find((r) => r.folder === item.folder);
            results.push({
              matched: item.matched,
              title: row?.name ?? item.folder,
              unmatched: item.unmatched ?? [],
              duplicates: item.duplicates ?? [],
            });
          } else {
            failed.push({ folder: item.folder, error: item.error ?? "Import failed" });
          }
        }
        setRows((prev) =>
          prev
            .filter((r) => !okFolders.has(r.folder))
            .map((r) => {
              const f = failed.find((x) => x.folder === r.folder);
              return f ? { ...r, error: f.error } : { ...r, error: null };
            }),
        );
      } catch (err) {
        if (err instanceof StaleSessionError || startedIn !== currentSession()) return;
        const message = err instanceof ApiError ? err.message : "Import failed";
        for (const r of chunk) {
          failed.push({ folder: r.folder, error: message });
        }
        setRows((prev) =>
          prev.map((r) =>
            chunk.some((c) => c.folder === r.folder)
              ? { ...r, error: message }
              : r,
          ),
        );
      }
      done += chunk.length;
      setImportProgress({ done, total: selected.length });
    }
    setImportSummary({ imported });
    setFailedList(failed);
    setResultItems(results);
    setImporting(false);
    setImportProgress(null);
    qc.invalidateQueries({ queryKey: ["titles"] });
  }

  if (!isAdmin) {
    return <p>Only admins can import a library.</p>;
  }

  const folders = foldersQuery.data ?? [];
  const profiles = profilesQuery.data ?? [];
  const rowsWithCandidates = rows.filter((r) => r.candidates.length > 0);
  const allChecked = rowsWithCandidates.length > 0 && rowsWithCandidates.every((r) => r.checked);
  const checkedCount = rows.filter((r) => r.checked && r.selected).length;
  const visibleRows = filterAttention ? rows.filter((r) => !r.checked) : rows;

  return (
    <div>
      <h2 className="text-xl font-semibold mt-4">{isSeries ? "Import series" : "Import existing library"}</h2>

      <div className="flex gap-2 mt-4 items-end">
        <label className="flex flex-col gap-1 flex-1">
          <span className="text-sm font-medium">Root folder</span>
          <select
            aria-label="Root folder"
            className="settings-field"
            value={folderId}
            onChange={(e) => setFolderId(e.target.value)}
            disabled={scanning}
          >
            <option value="">Select a root folder…</option>
            {folders.map((f) => (
              <option key={f.id} value={String(f.id)}>
                {f.path}
              </option>
            ))}
          </select>
        </label>
        <button className="btn btn--primary" onClick={handleScan} disabled={!folderId || scanning}>
          {scanning ? "Scanning…" : "Scan"}
        </button>
      </div>

      {scanError && (
        <p role="alert" className="panel-error mt-2">
          {scanError}
        </p>
      )}

      {scanSummary && (
        <p className="mt-2 text-sm">
          {scanSummary.total} folders found, {scanSummary.inLibrary} already in the library
          {scanSummary.loose > 0 ? `, ${scanSummary.loose} loose files skipped` : ""}
        </p>
      )}

      {matchProgress && matchProgress.done < matchProgress.total && (
        <p className="mt-2 text-sm">
          Matching {matchProgress.done} of {matchProgress.total}...
        </p>
      )}

      {matchError && (
        <p role="alert" className="panel-error mt-2">
          Matching failed: {matchError}
        </p>
      )}

      {rows.length > 0 && (
        <>
          <div className="flex items-center justify-between mt-4">
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={filterAttention}
                onChange={(e) => setFilterAttention(e.target.checked)}
              />
              Show only rows needing attention
            </label>
          </div>
          <table className="panel library-import-table mt-2">
            <thead>
              <tr>
                <th className="import-col-check">
                  <input
                    type="checkbox"
                    aria-label="Select all rows with a candidate"
                    checked={allChecked}
                    onChange={(e) => toggleAll(e.target.checked)}
                  />
                </th>
                <th className="import-col-folder">Folder</th>
                <th className="import-col-quality hide-mobile">{isSeries ? "Files" : "Quality"}</th>
                <th className="import-col-size hide-mobile">Size</th>
                <th className="import-col-match">Match</th>
                <th className="import-col-actions"></th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((r) => (
                <Fragment key={r.folder}>
                  <tr>
                    <td className="t">
                      <input
                        type="checkbox"
                        aria-label={`Select ${r.name}`}
                        checked={r.checked}
                        onChange={(e) => toggleRow(r.folder, e.target.checked)}
                      />
                    </td>
                    <td className="t" title={r.folder}>
                      {r.name}
                    </td>
                    <td className="t hide-mobile">{isSeries ? r.video_count : r.quality}</td>
                    <td className="t hide-mobile">{formatSize(r.size)}</td>
                    <td className={`t${r.error ? " text-danger" : ""}`} title={r.selected ? matchText(r) : r.error ?? undefined}>
                      {r.selected ? matchText(r) : r.error ? r.error : !r.matchDone ? <span className="mute">Matching…</span> : "No match"}
                    </td>
                    <td className="t import-col-actions">
                      <button
                        type="button"
                        className="btn btn--sm"
                        onClick={() => {
                          setPickerFor(pickerFor === r.folder ? null : r.folder);
                          setPickerQuery("");
                          setSubmittedSearch("");
                        }}
                      >
                        Change
                      </button>
                    </td>
                  </tr>
                  {pickerFor === r.folder && (
                    <tr>
                      <td colSpan={6} className="t" style={{ whiteSpace: "normal" }}>
                        <div className="py-2 space-y-2">
                          {r.candidates.filter(
                            (c) => !r.selected || c.tmdb_id !== r.selected.tmdb_id,
                          ).length > 0 && (
                            <div>
                              <p className="text-sm font-medium">Other candidates</p>
                              <ul className="flex flex-wrap gap-2 mt-1">
                                {r.candidates
                                  .filter(
                                    (c) => !r.selected || c.tmdb_id !== r.selected.tmdb_id,
                                  )
                                  .map((c) => (
                                    <li key={c.tmdb_id}>
                                      <button
                                        type="button"
                                        className="btn btn--ghost"
                                        onClick={() => chooseCandidate(r.folder, c)}
                                      >
                                        {c.poster_path ? (
                                          <img
                                            src={posterUrl(c.poster_path)}
                                            alt=""
                                            className="w-8 h-11 object-cover inline-block mr-1"
                                          />
                                        ) : null}
                                        {c.name}
                                        {c.year ? ` (${c.year})` : ""}
                                      </button>
                                    </li>
                                  ))}
                              </ul>
                            </div>
                          )}
                          <form
                            onSubmit={(e) => {
                              e.preventDefault();
                              const q = pickerQuery.trim();
                              if (q) setSubmittedSearch(q);
                            }}
                            className="flex gap-2 items-end"
                          >
                            <input
                              type="text"
                              aria-label={`Search ${titleType === "series" ? "series" : `${titleType}s`}`}
                              placeholder={`Search ${titleType === "series" ? "series" : `${titleType}s`}…`}
                              className="settings-field"
                              value={pickerQuery}
                              onChange={(e) => setPickerQuery(e.target.value)}
                            />
                            <button type="submit" className="btn">
                              Search
                            </button>
                          </form>
                          {searchQuery.data && searchQuery.data.length > 0 && (
                            <ul className="space-y-1">
                              {searchQuery.data.map((s) => (
                                <li key={s.tmdb_id}>
                                  <button
                                    type="button"
                                    className="btn btn--ghost"
                                    onClick={() =>
                                      chooseCandidate(r.folder, {
                                        tmdb_id: s.tmdb_id,
                                        name: s.name,
                                        year: s.year,
                                        poster_path: s.poster_path,
                                      })
                                    }
                                  >
                                    {s.poster_path ? (
                                      <img
                                        src={posterUrl(s.poster_path)}
                                        alt=""
                                        className="w-8 h-11 object-cover inline-block mr-1"
                                      />
                                    ) : null}
                                    {s.name}
                                    {s.year ? ` (${s.year})` : ""}
                                  </button>
                                </li>
                              ))}
                            </ul>
                          )}
                          {searchQuery.isSuccess &&
                            searchQuery.data &&
                            searchQuery.data.length === 0 && (
                              <p className="text-sm text-gray-500 dark:text-gray-400">
                                No results.
                              </p>
                            )}
                          <button
                            type="button"
                            className="btn btn--ghost"
                            onClick={() => {
                              setPickerFor(null);
                              setPickerQuery("");
                              setSubmittedSearch("");
                            }}
                          >
                            Close
                          </button>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>

          {visibleRows.length === 0 && (
            <p className="mt-2 text-sm">All rows are checked.</p>
          )}
        </>
      )}

      {scanSummary && (
        <div className="mt-4 space-y-2">
          {isSeries ? (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-sm font-medium">Monitor</span>
                <select
                  aria-label="Monitor"
                  className="settings-field"
                  value={monitor}
                  onChange={(e) => setMonitor(e.target.value as Monitor)}
                >
                  {MONITOR_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                None means the app never searches for these series.
              </p>
            </>
          ) : (
            <>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={monitored}
                  onChange={(e) => setMonitored(e.target.checked)}
                />
                <span>Monitor imported movies for upgrades</span>
              </label>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                When off, the app never searches for these movies.
              </p>
            </>
          )}
          <label className="flex flex-col gap-1">
            <span className="text-sm font-medium">Quality profile</span>
            <select
              aria-label="Quality profile"
              className="settings-field"
              value={selectedProfileId ?? ""}
              onChange={(e) => setQualityProfileId(Number(e.target.value))}
            >
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-center gap-3">
            <button className="btn btn--primary" disabled={checkedCount === 0 || importing} onClick={handleImport}>
              Import {checkedCount} {isSeries ? "series" : "movies"}
            </button>
            {importProgress && (
              <span className="text-sm">
                Importing {importProgress.done} of {importProgress.total}...
              </span>
            )}
          </div>
          <p className="text-sm text-gray-500 dark:text-gray-400">
            Files stay where they are. Nothing is moved, renamed or downloaded.
          </p>
          {importSummary && (
            <>
              {isSeries ? (
                <div>
                  <p>Imported {importSummary.imported} series.</p>
                  {resultItems.length > 0 && (
                    <ul className="import-results">
                      {resultItems.map((r, i) => (
                        <li key={i}>
                          {r.title}: {r.matched} files linked{r.unmatched.length > 0 ? (
                            <span className="mute">, {r.unmatched.length} not matched</span>
                          ) : null}{r.duplicates.length > 0 ? (
                            <span className="mute">, {r.duplicates.length} duplicates</span>
                          ) : null}
                          {(r.unmatched.length > 0 || r.duplicates.length > 0) && (
                            <details>
                              <summary>Show files</summary>
                              <ul>
                                {r.unmatched.map((f) => (
                                  <li key={f}>Not matched: {f}</li>
                                ))}
                                {r.duplicates.map((f) => (
                                  <li key={f}>Duplicate: {f}</li>
                                ))}
                              </ul>
                            </details>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : (
                <p>Imported {importSummary.imported} movies.</p>
              )}
              {failedList.length > 0 && (
                <ul className="text-sm">
                  {failedList.map((f) => (
                    <li key={f.folder} className="text-red-600 dark:text-red-400">
                      {f.folder}: {f.error}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      )}

      {rows.length === 0 && scanSummary && !scanning && !importSummary && (
        <p className="mt-2">No new folders to import.</p>
      )}
    </div>
  );
}
