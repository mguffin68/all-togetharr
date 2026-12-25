import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

/* ── types matching backend → all_togetharr/decisions/routes.py ── */

interface ReleaseProfile {
  id: number;
  name: string;
  must_contain: string[];
  must_not_contain: string[];
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

interface ReleaseProfileListResponse {
  items: ReleaseProfile[];
}

interface ReleaseProfileBody {
  name: string;
  must_contain: string[];
  must_not_contain: string[];
  enabled: boolean;
}

interface ProfileFormState {
  name: string;
  must_contain: string;
  must_not_contain: string;
  enabled: boolean;
}

function defaultProfileState(): ProfileFormState {
  return { name: "", must_contain: "", must_not_contain: "", enabled: true };
}

function profileToForm(p: ReleaseProfile): ProfileFormState {
  return {
    name: p.name,
    must_contain: p.must_contain.join("\n"),
    must_not_contain: p.must_not_contain.join("\n"),
    enabled: p.enabled,
  };
}

function termsFromText(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "");
}

export default function ReleaseProfilesSection() {
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [form, setForm] = useState<ProfileFormState>(() => defaultProfileState());
  const [formError, setFormError] = useState<string | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);

  const { data, isPending, isError, refetch } = useQuery<ReleaseProfile[]>({
    queryKey: ["release-profiles"],
    queryFn: () =>
      (
        fetchApi("/api/v1/release-profiles") as Promise<ReleaseProfileListResponse>
      ).then((res) => res.items),
  });

  const profiles = data ?? [];

  const addMutation = useMutation({
    mutationFn: async (body: ReleaseProfileBody) =>
      fetchApi("/api/v1/release-profiles", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["release-profiles"] });
      setAdding(false);
      setForm(defaultProfileState());
      setFormError(null);
    },
  });

  const editMutation = useMutation({
    mutationFn: async ({ id, body }: { id: number; body: ReleaseProfileBody }) =>
      fetchApi(`/api/v1/release-profiles/${id}`, {
        method: "PUT",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["release-profiles"] });
      setEditing(null);
      setFormError(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (id: number) =>
      fetchApi(`/api/v1/release-profiles/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["release-profiles"] });
      setDeleteConfirmId(null);
    },
  });

  function openAdd() {
    addMutation.reset();
    editMutation.reset();
    setAdding(true);
    setEditing(null);
    setForm(defaultProfileState());
    setFormError(null);
  }

  function openEdit(p: ReleaseProfile) {
    addMutation.reset();
    editMutation.reset();
    setEditing(p.id);
    setAdding(false);
    setForm(profileToForm(p));
    setFormError(null);
  }

  function closeForm() {
    addMutation.reset();
    editMutation.reset();
    setAdding(false);
    setEditing(null);
    setFormError(null);
  }

  function submit() {
    if (!form.name.trim()) {
      setFormError("Name is required.");
      return;
    }
    const body: ReleaseProfileBody = {
      name: form.name.trim(),
      must_contain: termsFromText(form.must_contain),
      must_not_contain: termsFromText(form.must_not_contain),
      enabled: form.enabled,
    };
    if (editing !== null) {
      editMutation.mutate({ id: editing, body });
    } else {
      addMutation.mutate(body);
    }
  }

  const showForm = adding || editing !== null;

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Release profiles</h2>
      <div className="panel-body">
        {isPending ? (
          Array.from({ length: 2 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))
        ) : profiles.length === 0 ? (
          <table className="settings-table">
            <tbody>
              <tr>
                <td colSpan={5} className="panel-off">
                  No release profiles yet.
                </td>
              </tr>
            </tbody>
          </table>
        ) : (
          <table className="settings-table">
            <thead>
              <tr>
                <th className="settings-col-name">Name</th>
                <th>Required</th>
                <th>Forbidden</th>
                <th>Enabled</th>
                <th className="settings-col-actions settings-col-actions--md">Actions</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((p) => (
                <Fragment key={p.id}>
                  <tr>
                    <td className="settings-col-name">{p.name}</td>
                    <td>{p.must_contain.length}</td>
                    <td>{p.must_not_contain.length}</td>
                    <td>{p.enabled ? "Yes" : "No"}</td>
                    <td className="settings-col-actions">
                      <div
                        style={{
                          display: "flex",
                          gap: "0px",
                          alignItems: "center",
                        }}
                      >
                        <button className="btn btn--ghost" onClick={() => openEdit(p)}>
                          Edit
                        </button>
                        {deleteConfirmId === p.id ? (
                          <span>
                            <span className="mute">Delete {p.name}?</span>{" "}
                            <button
                              className="btn btn--danger"
                              onClick={() => deleteMutation.mutate(p.id)}
                              disabled={deleteMutation.isPending}
                            >
                              Confirm
                            </button>{" "}
                            <button
                              className="btn btn--ghost"
                              onClick={() => setDeleteConfirmId(null)}
                            >
                              Cancel
                            </button>
                          </span>
                        ) : (
                          <button
                            className="btn btn--danger"
                            onClick={() => setDeleteConfirmId(p.id)}
                            disabled={deleteMutation.isPending}
                          >
                            Delete
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                </Fragment>
              ))}
            </tbody>
          </table>
        )}

        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load release profiles.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}
        {deleteMutation.error && (
          <p className="panel-error mt-1">
            {(deleteMutation.error as ApiError).message}
          </p>
        )}
        {(adding && addMutation.error) || (editing !== null && editMutation.error) ? (
          <p className="panel-error mt-1">
            {(adding ? addMutation.error : (editMutation.error as ApiError | null))?.message}
          </p>
        ) : null}

        {showForm ? (
          <form
            className="settings-add-form"
            style={{ display: "flex", flexDirection: "column", gap: "6px", marginBottom: "8px" }}
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
          >
            <label htmlFor="rp-name">Name</label>
            <input
              id="rp-name"
              autoFocus
              className="settings-field"
              placeholder="Profile name"
              autoComplete="off"
              value={form.name}
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            />
            <label htmlFor="rp-must">Must contain</label>
            <textarea
              id="rp-must"
              className="settings-field"
              rows={3}
              placeholder={"4K"}
              value={form.must_contain}
              onChange={(e) => setForm((f) => ({ ...f, must_contain: e.target.value }))}
            />
            <label htmlFor="rp-must-not">Must not contain</label>
            <textarea
              id="rp-must-not"
              className="settings-field"
              rows={3}
              placeholder={"CAM\n/\\bTS\\b/"}
              value={form.must_not_contain}
              onChange={(e) =>
                setForm((f) => ({ ...f, must_not_contain: e.target.value }))
              }
            />
            <p className="mute">One term per line. Wrap in /slashes/ for a regex.</p>
            <label htmlFor="rp-enabled" style={{ fontSize: "12px" }}>
              <input
                id="rp-enabled"
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => setForm((f) => ({ ...f, enabled: e.target.checked }))}
                style={{ width: "1em" }}
              />{" "}
              Enabled
            </label>
            {formError && <p className="panel-error mt-1">{formError}</p>}
            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={addMutation.isPending || editMutation.isPending}
              >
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
              Add release profile
            </button>
          )
        )}
      </div>
    </section>
  );
}
