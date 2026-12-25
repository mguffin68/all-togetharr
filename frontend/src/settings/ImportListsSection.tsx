import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { useQualityProfiles, useRootFolders } from "../sharedQueries";
import { MONITOR_OPTIONS } from "../add/monitor";
import { relativeTime } from "../format";
import { resolveActiveServer, useSavedMediaServers } from "../mediaServer";

type ListKind = "tmdb_list" | "jellyfin_favorites";

type ImportList = {
  id: number;
  name: string;
  kind: ListKind;
  enabled: boolean;
  source: string;
  quality_profile_id: number | null;
  movie_root_folder_id: number | null;
  series_root_folder_id: number | null;
  monitor: string;
  minimum_availability: string;
  search_on_add: boolean;
  sync_interval_hours: number;
  last_synced_at: string | null;
  last_error: string | null;
  last_added: number;
  created_at: string;
};

type JellyfinUser = { id: string; name: string };

const ERROR_TEXT: Record<string, string> = {
  not_configured: "TMDB key not set",
  unauthorized: "TMDB key rejected",
  not_found: "List not found",
  rate_limited: "TMDB rate limit, retrying later",
  network: "TMDB unreachable",
  bad_response: "Unexpected reply from TMDB",
  invalid_source: "Invalid list ID",
  invalid_settings: "Profile or folder no longer exists",
  no_root_folder: "Choose a root folder for this list",
  jellyfin_not_configured: "Jellyfin is not set up",
  jellyfin_unauthorized: "Jellyfin key rejected",
  jellyfin_unreachable: "Jellyfin unreachable",
  jellyfin_bad_response: "Unexpected reply from Jellyfin",
  jellyfin_not_active: "Paused until Jellyfin is the active server",
  internal: "Sync failed",
};

const AVAILABILITY_OPTIONS = [
  { value: "announced", label: "Announced" },
  { value: "in_cinemas", label: "In cinemas" },
  { value: "released", label: "Released" },
];

function errorText(kind: string | null): string {
  if (kind === null) return "Sync failed";
  return ERROR_TEXT[kind] ?? "Sync failed";
}

function sourceLabel(list: ImportList): string {
  if (list.kind === "jellyfin_favorites") return "Jellyfin favourites";
  const match = list.source.match(/(\d+)\s*$/);
  return match ? `TMDB list ${match[1]}` : `TMDB list ${list.source}`;
}

function useImportLists() {
  return useQuery({
    queryKey: ["import-lists"],
    queryFn: () =>
      (
        fetchApi("/api/v1/import-lists") as Promise<{ items: ImportList[] }>
      ).then((res) => res.items),
  });
}

export default function ImportListsSection() {
  const qc = useQueryClient();
  const listsQuery = useImportLists();
  const setupQuery = useQuery({
    queryKey: ["auth-setup"],
    queryFn: () => fetchApi("/api/v1/auth/setup"),
    staleTime: Infinity,
  });
  const serversQuery = useSavedMediaServers();
  const activeServer = resolveActiveServer(setupQuery.data, serversQuery.data);
  const siloActive = activeServer?.kind === "silo";
  const setupData = setupQuery.data as { media_server?: unknown } | undefined;
  const serversLoading =
    setupQuery.isLoading ||
    (setupData !== undefined &&
      "media_server" in setupData &&
      setupData.media_server === null &&
      serversQuery.isLoading);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<ImportList | null>(null);
  const [confirmId, setConfirmId] = useState<number | null>(null);

  const remove = useMutation({
    mutationFn: (id: number) =>
      fetchApi(`/api/v1/import-lists/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirmId(null);
      qc.invalidateQueries({ queryKey: ["import-lists"] });
    },
  });

  const sync = useMutation({
    mutationFn: (id: number) =>
      fetchApi(`/api/v1/import-lists/${id}/sync`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["import-lists"] }),
  });

  const lists = listsQuery.data ?? [];

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Import lists</h2>
      <div className="panel-body">
        <p className="mute">
          Lists add new titles automatically. A title removed from a list stays
          in your library.
        </p>
        {listsQuery.isError ? (
          <p className="panel-error" role="alert">
            {listsQuery.error instanceof ApiError
              ? listsQuery.error.message
              : "Could not load import lists"}
          </p>
        ) : null}
        {lists.length === 0 && !listsQuery.isLoading ? (
          <p className="panel-off">No lists yet.</p>
        ) : (
          <table className="settings-table">
            <thead>
              <tr>
                <th className="settings-col-name">Name</th>
                <th className="hide-mobile">Source</th>
                <th className="hide-mobile">Last sync</th>
                <th>Result</th>
                <th className="hide-mobile">Enabled</th>
                <th className="settings-col-actions">Actions</th>
              </tr>
            </thead>
            <tbody>
              {lists.map((list) => (
                <tr key={list.id}>
                  <td className="settings-col-name">{list.name}</td>
                  <td className="hide-mobile">{sourceLabel(list)}</td>
                  <td className="hide-mobile">
                    {list.last_synced_at
                      ? relativeTime(list.last_synced_at)
                      : "Never"}
                  </td>
                  {/* One line; the full error is in the title (Gitea #112). */}
                  <td
                    className={
                      list.last_error
                        ? list.last_error === "jellyfin_not_active"
                          ? "mute"
                          : "text-danger"
                        : undefined
                    }
                    title={
                      list.last_error
                        ? errorText(list.last_error)
                        : undefined
                    }
                  >
                    {list.last_error
                      ? list.last_error === "jellyfin_not_active"
                        ? (
                          <>
                            <span aria-hidden="true">Paused</span>
                            <span className="sr-only">
                              Paused until Jellyfin is the active server
                            </span>
                          </>
                        )
                        : errorText(list.last_error)
                      : `Added ${list.last_added}`}
                  </td>
                  <td className="hide-mobile">{list.enabled ? "Yes" : "No"}</td>
                  <td className="settings-col-actions">
                    {confirmId === list.id ? (
                      <>
                        <button
                          type="button"
                          className="btn btn--danger"
                          onClick={() => remove.mutate(list.id)}
                        >
                          Confirm
                        </button>{" "}
                        <button
                          type="button"
                          className="btn btn--ghost"
                          onClick={() => setConfirmId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="btn"
                          onClick={() => {
                            setEditing(list);
                            setFormOpen(true);
                          }}
                        >
                          Edit
                        </button>{" "}
                        <button
                          type="button"
                          className="btn"
                          disabled={
                            sync.isPending && sync.variables === list.id
                          }
                          onClick={() => sync.mutate(list.id)}
                        >
                          Sync now
                        </button>{" "}
                        <button
                          type="button"
                          className="btn btn--danger"
                          onClick={() => setConfirmId(list.id)}
                        >
                          Delete
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {sync.isError ? (
          <p className="panel-error" role="alert">
            {sync.error instanceof ApiError
              ? sync.error.message
              : "Sync failed"}
          </p>
        ) : null}
        {!formOpen ? (
          <button
            type="button"
            className="btn btn--primary mt-2"
            onClick={() => {
              setEditing(null);
              setFormOpen(true);
            }}
          >
            Add list
          </button>
        ) : null}
        {formOpen ? (
          <ImportListForm
            editing={editing}
            siloActive={siloActive}
            serversLoading={serversLoading}
            onClose={() => {
              setFormOpen(false);
              setEditing(null);
            }}
          />
        ) : null}
      </div>
    </section>
  );
}

type FormState = {
  kind: ListKind;
  name: string;
  source: string;
  quality_profile_id: string;
  movie_root_folder_id: string;
  series_root_folder_id: string;
  monitor: string;
  minimum_availability: string;
  sync_interval_hours: string;
  search_on_add: boolean;
  enabled: boolean;
};

function formFromList(list: ImportList): FormState {
  return {
    kind: list.kind,
    name: list.name,
    source: list.source,
    quality_profile_id:
      list.quality_profile_id === null ? "" : String(list.quality_profile_id),
    movie_root_folder_id:
      list.movie_root_folder_id === null
        ? ""
        : String(list.movie_root_folder_id),
    series_root_folder_id:
      list.series_root_folder_id === null
        ? ""
        : String(list.series_root_folder_id),
    monitor: list.monitor,
    minimum_availability: list.minimum_availability,
    sync_interval_hours: String(list.sync_interval_hours),
    search_on_add: list.search_on_add,
    enabled: list.enabled,
  };
}

const EMPTY_FORM: FormState = {
  kind: "tmdb_list",
  name: "",
  source: "",
  quality_profile_id: "",
  movie_root_folder_id: "",
  series_root_folder_id: "",
  monitor: "all",
  minimum_availability: "released",
  sync_interval_hours: "12",
  search_on_add: false,
  enabled: true,
};

function ImportListForm({
  editing,
  siloActive,
  serversLoading,
  onClose,
}: {
  editing: ImportList | null;
  siloActive: boolean;
  serversLoading: boolean;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const profiles = useQualityProfiles();
  const folders = useRootFolders();
  const [form, setForm] = useState<FormState>(
    editing ? formFromList(editing) : EMPTY_FORM,
  );

  const users = useQuery({
    queryKey: ["jellyfin-users"],
    queryFn: () =>
      (
        fetchApi("/api/v1/import-lists/jellyfin-users") as Promise<{
          items: JellyfinUser[];
        }>
      ).then((res) => res.items),
    enabled: form.kind === "jellyfin_favorites" && !siloActive && !serversLoading,
    retry: false,
  });

  // The Jellyfin user select falls back to its first option when nothing is
  // selected, so keep form.source in sync with it: the shown value must be
  // the one that gets POSTed, never a stale source from the other kind.
  useEffect(() => {
    if (siloActive || editing) return;
    if (form.kind !== "jellyfin_favorites" || form.source !== "") return;
    const first = users.data?.[0];
    if (!first) return;
    setForm((prev) =>
      prev.kind === "jellyfin_favorites" && prev.source === ""
        ? { ...prev, source: first.id }
        : prev,
    );
  }, [editing, siloActive, form.kind, form.source, users.data]);

  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        name: form.name,
        kind: form.kind,
        source: form.source,
        enabled: form.enabled,
        quality_profile_id:
          form.quality_profile_id === ""
            ? null
            : Number(form.quality_profile_id),
        movie_root_folder_id:
          form.movie_root_folder_id === ""
            ? null
            : Number(form.movie_root_folder_id),
        series_root_folder_id:
          form.series_root_folder_id === ""
            ? null
            : Number(form.series_root_folder_id),
        monitor: form.monitor,
        minimum_availability: form.minimum_availability,
        search_on_add: form.search_on_add,
        sync_interval_hours: Number(form.sync_interval_hours),
      };
      if (editing) {
        delete body.kind;
        return fetchApi(`/api/v1/import-lists/${editing.id}`, {
          method: "PUT",
          body: JSON.stringify(body),
        });
      }
      return fetchApi("/api/v1/import-lists", {
        method: "POST",
        body: JSON.stringify(body),
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["import-lists"] });
      onClose();
    },
  });

  const conflict = users.error instanceof ApiError && users.error.status === 409;
  const refusedNotActive =
    users.error instanceof ApiError &&
    users.error.status === 409 &&
    /not the active/i.test(users.error.message);
  const jellyfinBlocked = siloActive || conflict;
  const blockedMessage =
    siloActive || refusedNotActive
      ? "Jellyfin favourites work only while Jellyfin is the active server."
      : "Set up Jellyfin in Settings → Media Server first.";

  return (
    <form
      className="settings-add-form settings-stack"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <h3>{editing ? "Edit list" : "Add list"}</h3>
      <div className="form-row">
        <label htmlFor="import-list-type">Type</label>
        {editing ? (
          <span id="import-list-type">
            {form.kind === "tmdb_list" ? "TMDB list" : "Jellyfin favourites"}
          </span>
        ) : (
          <select
            id="import-list-type"
            className="settings-field"
            value={form.kind}
            onChange={(event) => {
              const kind = event.target.value as ListKind;
              // The source field means different things per kind (TMDB URL vs
              // Jellyfin user id); a stale value must never be POSTed under
              // the new kind.
              setForm((prev) =>
                prev.kind === kind ? prev : { ...prev, kind, source: "" },
              );
            }}
          >
            <option value="tmdb_list">TMDB list</option>
            <option value="jellyfin_favorites">Jellyfin favourites</option>
          </select>
        )}
      </div>
      <div className="form-row">
        <label htmlFor="import-list-name">Name</label>
        <input
          id="import-list-name"
          className="settings-field"
          type="text"
          value={form.name}
          onChange={(event) => setForm({ ...form, name: event.target.value })}
        />
      </div>
      {form.kind === "tmdb_list" ? (
        <div className="form-row">
          <label htmlFor="import-list-source">TMDB list ID or URL</label>
          <input
            id="import-list-source"
            className="settings-field"
            type="text"
            placeholder="https://www.themoviedb.org/list/8227"
            value={form.source}
            onChange={(event) =>
              setForm({ ...form, source: event.target.value })
            }
          />
        </div>
      ) : jellyfinBlocked ? (
        <p className="panel-error" role="alert">
          {blockedMessage}
        </p>
      ) : (
        <div className="form-row">
          <label htmlFor="import-list-user">Jellyfin user</label>
          <select
            id="import-list-user"
            className="settings-field"
            value={form.source}
            onChange={(event) =>
              setForm({ ...form, source: event.target.value })
            }
          >
            {(users.data ?? []).map((user) => (
              <option key={user.id} value={user.id}>
                {user.name}
              </option>
            ))}
          </select>
        </div>
      )}
      <div className="form-row">
        <label htmlFor="import-list-profile">Quality profile</label>
        <select
          id="import-list-profile"
          className="settings-field"
          value={form.quality_profile_id}
          onChange={(event) =>
            setForm({ ...form, quality_profile_id: event.target.value })
          }
        >
          <option value="">Default</option>
          {(profiles.data ?? []).map((profile) => (
            <option key={profile.id} value={String(profile.id)}>
              {profile.name}
            </option>
          ))}
        </select>
      </div>
      <div className="form-row">
        <label htmlFor="import-list-movie-folder">Movie root folder</label>
        <select
          id="import-list-movie-folder"
          className="settings-field"
          value={form.movie_root_folder_id}
          onChange={(event) =>
            setForm({ ...form, movie_root_folder_id: event.target.value })
          }
        >
          <option value="">Default</option>
          {(folders.data ?? []).map((folder) => (
            <option key={folder.id} value={String(folder.id)}>
              {folder.path}
            </option>
          ))}
        </select>
      </div>
      <div className="form-row">
        <label htmlFor="import-list-series-folder">Series root folder</label>
        <select
          id="import-list-series-folder"
          className="settings-field"
          value={form.series_root_folder_id}
          onChange={(event) =>
            setForm({ ...form, series_root_folder_id: event.target.value })
          }
        >
          <option value="">Default</option>
          {(folders.data ?? []).map((folder) => (
            <option key={folder.id} value={String(folder.id)}>
              {folder.path}
            </option>
          ))}
        </select>
      </div>
      <div className="form-row">
        <label htmlFor="import-list-monitor">Monitor (series)</label>
        <select
          id="import-list-monitor"
          className="settings-field"
          value={form.monitor}
          onChange={(event) =>
            setForm({ ...form, monitor: event.target.value })
          }
        >
          {MONITOR_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      <div className="form-row">
        <label htmlFor="import-list-availability">
          Minimum availability (movies)
        </label>
        <select
          id="import-list-availability"
          className="settings-field"
          value={form.minimum_availability}
          onChange={(event) =>
            setForm({ ...form, minimum_availability: event.target.value })
          }
        >
          {AVAILABILITY_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      <div className="form-row">
        <label htmlFor="import-list-interval">Sync every (hours)</label>
        <input
          id="import-list-interval"
          className="settings-field"
          type="number"
          min={1}
          max={168}
          value={form.sync_interval_hours}
          onChange={(event) =>
            setForm({ ...form, sync_interval_hours: event.target.value })
          }
        />
      </div>
      <label className="form-row--check">
        <input
          type="checkbox"
          checked={form.search_on_add}
          onChange={(event) =>
            setForm({ ...form, search_on_add: event.target.checked })
          }
        />{" "}
        Search on add
      </label>
      <label className="form-row--check">
        <input
          type="checkbox"
          checked={form.enabled}
          onChange={(event) =>
            setForm({ ...form, enabled: event.target.checked })
          }
        />{" "}
        Enabled
      </label>
      {save.isError ? (
        <p className="panel-error" role="alert">
          {save.error instanceof ApiError ? save.error.message : "Save failed"}
        </p>
      ) : null}
      <div className="form-actions">
        <button
          type="submit"
          className="btn btn--primary"
          disabled={save.isPending}
        >
          Save
        </button>
        <button type="button" className="btn btn--ghost" onClick={onClose}>
          Cancel
        </button>
      </div>
    </form>
  );
}
