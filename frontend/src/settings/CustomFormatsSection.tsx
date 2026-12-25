import { useCallback, useState, Fragment } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

/* ── types matching backend → all_togetharr/decisions/routes.py ── */

export type SpecKind =
  | "release_title"
  | "release_group"
  | "source"
  | "resolution"
  | "codec"
  | "size"
  | "indexer_flag";

export interface CustomFormatSpec {
  name: string;
  kind: SpecKind;
  negate: boolean;
  required: boolean;
  value: string | number | { min_gb: number | null; max_gb: number | null };
}

export interface CustomFormat {
  id: number;
  name: string;
  include_when_renaming: boolean;
  specifications: CustomFormatSpec[];
  created_at: string;
  updated_at: string;
}

interface CustomFormatsResponse {
  items: CustomFormat[];
}

interface FormatBody {
  name: string;
  include_when_renaming: boolean;
  specifications: CustomFormatSpec[];
}

interface ImportItem {
  id: number;
  name: string;
  created: boolean;
}

interface ImportSkipped {
  format: string;
  name: string | null;
  implementation: string | null;
}

interface ImportResponse {
  items: ImportItem[];
  skipped: ImportSkipped[];
}

/* ── spec kind options ── */

const SPEC_KINDS: { kind: SpecKind; label: string }[] = [
  { kind: "release_title", label: "Release title" },
  { kind: "release_group", label: "Release group" },
  { kind: "source", label: "Source" },
  { kind: "resolution", label: "Resolution" },
  { kind: "codec", label: "Codec" },
  { kind: "size", label: "Size" },
  { kind: "indexer_flag", label: "Indexer flag" },
];

const SOURCES = ["CAM", "TS", "DVD", "HDTV", "WEB-DL", "WEBRip", "BluRay", "Remux"];
const RESOLUTIONS = [480, 576, 720, 1080, 2160];
const INDEXER_FLAGS = ["freeleech", "halfleech", "doubleupload"];

/* ── form state ── */

interface SpecForm {
  name: string;
  kind: SpecKind;
  negate: boolean;
  required: boolean;
  value: string;
  min_gb: string;
  max_gb: string;
}

interface FormatFormState {
  name: string;
  include_when_renaming: boolean;
  specs: SpecForm[];
}

function defaultSpecForm(): SpecForm {
  return { name: "", kind: "release_title", negate: false, required: false, value: "", min_gb: "", max_gb: "" };
}

function defaultFormatState(): FormatFormState {
  return { name: "", include_when_renaming: false, specs: [defaultSpecForm()] };
}

function specToForm(spec: CustomFormatSpec): SpecForm {
  const kind: SpecKind = SPEC_KINDS.some((k) => k.kind === spec.kind) ? (spec.kind as SpecKind) : "release_title";
  const v = spec.value;
  if (kind === "size" && v !== null && typeof v === "object") {
    return {
      name: spec.name,
      kind,
      negate: spec.negate,
      required: spec.required,
      value: "",
      min_gb: v.min_gb == null ? "" : String(v.min_gb),
      max_gb: v.max_gb == null ? "" : String(v.max_gb),
    };
  }
  return {
    name: spec.name,
    kind,
    negate: spec.negate,
    required: spec.required,
    value: v == null ? "" : String(v),
    min_gb: "",
    max_gb: "",
  };
}

function valueForKind(kind: SpecKind): string {
  if (kind === "source") return SOURCES[0];
  if (kind === "resolution") return String(RESOLUTIONS[0]);
  if (kind === "indexer_flag") return INDEXER_FLAGS[0];
  return "";
}

function parseGb(raw: string): number | null {
  if (raw.trim() === "") return null;
  const n = Number(raw);
  return Number.isNaN(n) ? null : n;
}

function specFromForm(s: SpecForm): CustomFormatSpec {
  const base = { name: s.name.trim() || s.kind, kind: s.kind, negate: s.negate, required: s.required };
  if (s.kind === "size") {
    return { ...base, value: { min_gb: parseGb(s.min_gb), max_gb: parseGb(s.max_gb) } };
  }
  if (s.kind === "resolution") {
    const n = parseInt(s.value, 10);
    return { ...base, value: Number.isNaN(n) ? 0 : n };
  }
  return { ...base, value: s.value };
}

/* ── main section component ── */

export default function CustomFormatsSection() {
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<FormatFormState>(() => defaultFormatState());
  const [formError, setFormError] = useState<string | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);
  const [importText, setImportText] = useState("");
  const [importError, setImportError] = useState<string | null>(null);
  const [importResult, setImportResult] = useState<ImportResponse | null>(null);
  const [exportingId, setExportingId] = useState<number | null>(null);
  const [exported, setExported] = useState<{ id: number; text: string; copied: boolean } | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const {
    data,
    isPending,
    isError,
    refetch,
  } = useQuery<CustomFormat[]>({
    queryKey: ["custom-formats"],
    queryFn: () =>
      (fetchApi("/api/v1/custom-formats") as Promise<CustomFormatsResponse>).then((res) => res.items),
  });

  const formats = data ?? [];

  /* ── mutations ── */

  const addMutation = useMutation({
    mutationFn: async (body: FormatBody) =>
      fetchApi("/api/v1/custom-formats", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["custom-formats"] });
      queryClient.invalidateQueries({ queryKey: ["quality-profiles"] });
      setAdding(false);
      setEditForm(defaultFormatState());
      setFormError(null);
    },
  });

  const editMutation = useMutation({
    mutationFn: async ({ id, body }: { id: number; body: FormatBody }) =>
      fetchApi(`/api/v1/custom-formats/${id}`, {
        method: "PUT",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["custom-formats"] });
      queryClient.invalidateQueries({ queryKey: ["quality-profiles"] });
      setEditing(null);
      setFormError(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (formatId: number) =>
      fetchApi(`/api/v1/custom-formats/${formatId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["custom-formats"] });
      queryClient.invalidateQueries({ queryKey: ["quality-profiles"] });
      setDeleteConfirmId(null);
    },
  });

  const importMutation = useMutation({
    mutationFn: async (body: unknown) =>
      fetchApi("/api/v1/custom-formats/import", {
        method: "POST",
        body: JSON.stringify(body),
      }) as Promise<ImportResponse>,
    onSuccess: (res) => {
      setImportResult(res);
      setImportError(null);
      setImportText("");
      queryClient.invalidateQueries({ queryKey: ["custom-formats"] });
      queryClient.invalidateQueries({ queryKey: ["quality-profiles"] });
    },
  });

  /* ── form helpers ── */

  const openAdd = useCallback(() => {
    addMutation.reset();
    editMutation.reset();
    setAdding(true);
    setEditing(null);
    setEditForm(defaultFormatState());
    setFormError(null);
  }, []);

  const openEdit = useCallback((fmt: CustomFormat) => {
    addMutation.reset();
    editMutation.reset();
    setEditing(fmt.id);
    setAdding(false);
    setEditForm({
      name: fmt.name,
      include_when_renaming: fmt.include_when_renaming,
      specs: fmt.specifications.map(specToForm),
    });
    setFormError(null);
  }, []);

  const closeForm = useCallback(() => {
    addMutation.reset();
    editMutation.reset();
    setAdding(false);
    setEditing(null);
    setFormError(null);
  }, []);

  function updateSpec(index: number, patch: Partial<SpecForm>) {
    setEditForm((f) => ({
      ...f,
      specs: f.specs.map((s, i) => (i === index ? { ...s, ...patch } : s)),
    }));
  }

  function changeSpecKind(index: number, kind: SpecKind) {
    setEditForm((f) => ({
      ...f,
      specs: f.specs.map((s, i) =>
        i === index ? { ...s, kind, value: valueForKind(kind), min_gb: "", max_gb: "" } : s,
      ),
    }));
  }

  function removeSpec(index: number) {
    setEditForm((f) => ({ ...f, specs: f.specs.filter((_, i) => i !== index) }));
  }

  /* ── client validation + submit ── */

  function validateAndSubmit() {
    if (!editForm.name.trim()) {
      setFormError("Name is required.");
      return;
    }
    const body: FormatBody = {
      name: editForm.name.trim(),
      include_when_renaming: editForm.include_when_renaming,
      specifications: editForm.specs.map(specFromForm),
    };
    if (editing !== null) {
      editMutation.mutate({ id: editing, body });
    } else {
      addMutation.mutate(body);
    }
  }

  /* ── import ── */

  function handleImport() {
    const text = importText.trim();
    if (text === "") return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      setImportError("Not valid JSON.");
      setImportResult(null);
      return;
    }
    setImportError(null);
    importMutation.mutate(parsed);
  }

  /* ── export ── */

  async function handleExport(fmt: CustomFormat) {
    setExportingId(fmt.id);
    setExportError(null);
    setExported(null);
    try {
      const data = await fetchApi(`/api/v1/custom-formats/${fmt.id}/export`);
      const text = JSON.stringify(data, null, 2);
      const clipboard = navigator.clipboard;
      if (clipboard && typeof clipboard.writeText === "function") {
        await clipboard.writeText(text);
        setExported({ id: fmt.id, text, copied: true });
      } else {
        setExported({ id: fmt.id, text, copied: false });
      }
    } catch (err) {
      setExportError(err instanceof ApiError ? err.message : "Export failed.");
    } finally {
      setExportingId(null);
    }
  }

  /* ── form display ── */

  const showForm = adding || editing !== null;

  /* ── format rows ── */

  const formatRows = formats.map((fmt) => (
    <Fragment key={fmt.id}>
      <tr>
        <td className="settings-col-name">{fmt.name}</td>
        <td>{fmt.specifications.length}</td>
        <td className="settings-col-actions">
          <div style={{ display: "flex", gap: "0px", alignItems: "center" }}>
            <button className="btn btn--ghost" onClick={() => openEdit(fmt)}>
              Edit
            </button>
            {exported?.id === fmt.id ? (
              exported.copied ? (
                <span>Copied</span>
              ) : (
                <textarea
                  readOnly
                  className="settings-field"
                  rows={3}
                  style={{ width: "320px", height: "84px" }}
                  value={exported.text}
                />
              )
            ) : (
              <button
                className="btn btn--ghost"
                onClick={() => handleExport(fmt)}
                disabled={exportingId === fmt.id}
              >
                {exportingId === fmt.id ? "Exporting…" : "Export"}
              </button>
            )}
            {deleteConfirmId === fmt.id ? (
              <span>
                <span className="mute">Delete {fmt.name}?</span>{" "}
                <button
                  className="btn btn--danger"
                  onClick={() => deleteMutation.mutate(fmt.id)}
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
                onClick={() => setDeleteConfirmId(fmt.id)}
                disabled={deleteMutation.isPending}
              >
                Delete
              </button>
            )}
          </div>
        </td>
      </tr>
    </Fragment>
  ));

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Custom formats</h2>
      <div className="panel-body">
        {isPending ? (
          Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))
        ) : formats.length === 0 ? (
          <table className="settings-table">
            <tbody>
              <tr>
                <td colSpan={3} className="panel-off">
                  No custom formats yet.
                </td>
              </tr>
            </tbody>
          </table>
        ) : (
          <table className="settings-table">
            <thead>
              <tr>
                <th className="settings-col-name">Name</th>
                <th>Specs</th>
                <th className="settings-col-actions">Actions</th>
              </tr>
            </thead>
            <tbody>{formatRows}</tbody>
          </table>
        )}

        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load custom formats.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}
        {exportError && <p className="panel-error mt-1">{exportError}</p>}
        {(adding && addMutation.error) || (editing !== null && editMutation.error) ? (
          <p className="panel-error mt-1">
            {(adding ? addMutation.error : editMutation.error as ApiError | null)?.message}
          </p>
        ) : null}
        {importError && <p className="panel-error mt-1">{importError}</p>}
        {importMutation.error && (
          <p className="panel-error mt-1">{(importMutation.error as ApiError).message}</p>
        )}
        {importResult && (
          <p className="panel-off mt-1">
            Imported {importResult.items.length} format{importResult.items.length === 1 ? "" : "s"}
            {importResult.skipped.length > 0 && (
              <>
                {" "}
                Skipped:{" "}
                {importResult.skipped
                  .map((s) => `${s.format} – ${s.name ?? "?"} (${s.implementation ?? "?"})`)
                  .join("; ")}
              </>
            )}
          </p>
        )}

        {showForm ? (
          <form
            className="settings-add-form"
            style={{ display: "flex", flexDirection: "column", gap: "6px", marginBottom: "8px" }}
            onSubmit={(e) => {
              e.preventDefault();
              validateAndSubmit();
            }}
          >
            <label htmlFor="cf-name">Name</label>
            <input
              id="cf-name"
              autoFocus
              className="settings-field"
              placeholder="Format name"
              autoComplete="off"
              value={editForm.name}
              onChange={(e) => setEditForm((f) => ({ ...f, name: e.target.value }))}
            />
            <label htmlFor="cf-include">Include when renaming</label>
            <input
              id="cf-include"
              type="checkbox"
              checked={editForm.include_when_renaming}
              onChange={(e) => setEditForm((f) => ({ ...f, include_when_renaming: e.target.checked }))}
              style={{ width: "1em" }}
            />
            {editForm.specs.map((spec, i) => (
              <div
                key={i}
                style={{ display: "flex", gap: "6px", alignItems: "center", flexWrap: "wrap" }}
              >
                <input
                  aria-label={`Condition ${i + 1} name`}
                  className="settings-field"
                  placeholder="Condition name"
                  style={{ width: "130px" }}
                  value={spec.name}
                  onChange={(e) => updateSpec(i, { name: e.target.value })}
                />
                <select
                  aria-label={`Condition ${i + 1} kind`}
                  className="settings-field"
                  style={{ width: "150px" }}
                  value={spec.kind}
                  onChange={(e) => changeSpecKind(i, e.target.value as SpecKind)}
                >
                  {SPEC_KINDS.map((k) => (
                    <option key={k.kind} value={k.kind}>
                      {k.label}
                    </option>
                  ))}
                </select>
                {spec.kind === "size" ? (
                  <>
                    <input
                      aria-label={`Condition ${i + 1} min GB`}
                      type="number"
                      className="settings-field"
                      placeholder="Min GB"
                      style={{ width: "80px" }}
                      value={spec.min_gb}
                      onChange={(e) => updateSpec(i, { min_gb: e.target.value })}
                    />
                    <input
                      aria-label={`Condition ${i + 1} max GB`}
                      type="number"
                      className="settings-field"
                      placeholder="Max GB"
                      style={{ width: "80px" }}
                      value={spec.max_gb}
                      onChange={(e) => updateSpec(i, { max_gb: e.target.value })}
                    />
                  </>
                ) : spec.kind === "source" || spec.kind === "resolution" || spec.kind === "indexer_flag" ? (
                  <select
                    aria-label={`Condition ${i + 1} value`}
                    className="settings-field"
                    style={{ width: "130px" }}
                    value={spec.value}
                    onChange={(e) => updateSpec(i, { value: e.target.value })}
                  >
                    {(spec.kind === "source"
                      ? SOURCES
                      : spec.kind === "resolution"
                        ? RESOLUTIONS.map(String)
                        : INDEXER_FLAGS
                    ).map((o) => (
                      <option key={o} value={o}>
                        {o}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    aria-label={`Condition ${i + 1} value`}
                    className="settings-field"
                    placeholder={spec.kind === "codec" ? "x265" : "regex"}
                    style={{ width: "170px" }}
                    value={spec.value}
                    onChange={(e) => updateSpec(i, { value: e.target.value })}
                  />
                )}
                <label htmlFor={`cf-negate-${i}`} style={{ fontSize: "12px" }}>
                  <input
                    id={`cf-negate-${i}`}
                    type="checkbox"
                    checked={spec.negate}
                    onChange={(e) => updateSpec(i, { negate: e.target.checked })}
                    style={{ width: "1em" }}
                  />{" "}
                  Negate
                </label>
                <label htmlFor={`cf-required-${i}`} style={{ fontSize: "12px" }}>
                  <input
                    id={`cf-required-${i}`}
                    type="checkbox"
                    checked={spec.required}
                    onChange={(e) => updateSpec(i, { required: e.target.checked })}
                    style={{ width: "1em" }}
                  />{" "}
                  Required
                </label>
                <button type="button" className="btn btn--danger" onClick={() => removeSpec(i)}>
                  Remove
                </button>
              </div>
            ))}
            <div>
              <button
                type="button"
                className="btn"
                onClick={() => setEditForm((f) => ({ ...f, specs: [...f.specs, defaultSpecForm()] }))}
              >
                Add condition
              </button>
            </div>
            {formError && <p className="panel-error mt-1">{formError}</p>}
            <div className="form-actions">
              <button type="submit" className="btn btn--primary" disabled={addMutation.isPending || editMutation.isPending}>
                {editing !== null ? "Save" : "Add"}
              </button>
              <button type="button" className="btn btn--ghost" onClick={closeForm}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          !isPending && data && (
            <button className="btn settings-add-btn" onClick={openAdd}>
              Add custom format
            </button>
          )
        )}

        <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginTop: "10px" }}>
          <label htmlFor="cf-import-json">Import from TRaSH JSON</label>
          <textarea
            id="cf-import-json"
            className="settings-field"
            rows={4}
            placeholder="Paste a TRaSH custom format object, or a list of them"
            value={importText}
            onChange={(e) => {
              setImportText(e.target.value);
              setImportError(null);
              setImportResult(null);
            }}
          />
          <button
            type="button"
            className="btn btn--primary"
            onClick={handleImport}
            disabled={importText.trim() === "" || importMutation.isPending}
          >
            Import
          </button>
        </div>
      </div>
    </section>
  );
}
