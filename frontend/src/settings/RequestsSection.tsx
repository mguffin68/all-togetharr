import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { type Monitor, MONITOR_OPTIONS } from "../add/monitor";
import { useRootFolders, useQualityProfiles } from "../sharedQueries";
import { useSavedForm } from "../useSavedForm";

interface RequestSettings {
  movie_quality_profile_id: number | null;
  movie_root_folder_id: number | null;
  series_quality_profile_id: number | null;
  series_root_folder_id: number | null;
  series_monitor: Monitor | null;
}

interface Draft {
  movie_quality_profile_id: number | null;
  movie_root_folder_id: number | null;
  series_quality_profile_id: number | null;
  series_root_folder_id: number | null;
  series_monitor: Monitor;
}

function savedValues(s: RequestSettings | undefined): Draft {
  return {
    movie_quality_profile_id: s?.movie_quality_profile_id ?? null,
    movie_root_folder_id: s?.movie_root_folder_id ?? null,
    series_quality_profile_id: s?.series_quality_profile_id ?? null,
    series_root_folder_id: s?.series_root_folder_id ?? null,
    series_monitor: s?.series_monitor ?? "all",
  };
}

/** A chosen profile or folder that is gone. Without it the list would show "Not set", but Save would send the number. */
function goneOption(id: number | null, items: { id: number }[]) {
  return id !== null && !items.some((item) => item.id === id) && <option value={id}>No longer available</option>;
}

export default function RequestsSection() {
  const qc = useQueryClient();

  const settingsQuery = useQuery<RequestSettings>({
    queryKey: ["request-settings"],
    queryFn: () => (fetchApi("/api/v1/requests/settings") as Promise<RequestSettings>),
  });

  const profilesQuery = useQualityProfiles();
  const foldersQuery = useRootFolders();

  const { form, changed, edit, keep, finish } = useSavedForm(savedValues(settingsQuery.data));

  const saveMutation = useMutation({
    mutationFn: async (body: Draft) =>
      fetchApi("/api/v1/requests/settings", {
        method: "PUT",
        body: JSON.stringify({
          movie_quality_profile_id: body.movie_quality_profile_id,
          movie_root_folder_id: body.movie_root_folder_id,
          series_quality_profile_id: body.series_quality_profile_id,
          series_root_folder_id: body.series_root_folder_id,
          series_monitor: body.series_monitor,
        }),
      }) as Promise<RequestSettings>,
    onSuccess: (answer, sent) => {
      qc.setQueryData(["request-settings"], answer);
      qc.invalidateQueries({ queryKey: ["request-settings"] });
      finish(sent, savedValues(answer));
    },
  });

  const settings = settingsQuery.data;
  const profiles = profilesQuery.data ?? [];
  const folders = foldersQuery.data ?? [];

  // Warnings use **saved** settings, not draft
  const movieReady =
    settings?.movie_quality_profile_id != null && settings?.movie_root_folder_id != null;
  const seriesReady =
    settings?.series_quality_profile_id != null && settings?.series_root_folder_id != null;

  const saveError = (saveMutation.error as ApiError | null)?.message ?? null;

  // Only when there is nothing to show: a failed reload must not take the form away.
  if (settingsQuery.isError && !settingsQuery.data) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Requests</h2>
        <div className="panel-body">
          <p className="panel-error mt-2">
            Couldn&apos;t load request settings.{" "}
            <button className="retry-btn" onClick={() => settingsQuery.refetch()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  if (profilesQuery.isError && !profilesQuery.data) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Requests</h2>
        <div className="panel-body">
          <p className="panel-error mt-2">
            Couldn&apos;t load quality profiles.{" "}
            <button className="retry-btn" onClick={() => profilesQuery.refetch()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  if (foldersQuery.isError && !foldersQuery.data) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Requests</h2>
        <div className="panel-body">
          <p className="panel-error mt-2">
            Couldn&apos;t load root folders.{" "}
            <button className="retry-btn" onClick={() => foldersQuery.refetch()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  // Pending state
  if (settingsQuery.isPending || profilesQuery.isPending || foldersQuery.isPending) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Requests</h2>
        <div className="panel-body">
          <p className="mute">Requests are approved automatically and added with these settings.</p>
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))}
        </div>
      </section>
    );
  }

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Requests</h2>
      <div className="panel-body">
        <p className="mute">Requests are approved automatically and added with these settings.</p>

        <div className="requests-group">
          <h3 className="requests-group-head">Movies</h3>
          <div className="form-row">
            <label htmlFor="movie-quality-profile">
              Movie quality profile
            </label>
            <select
              id="movie-quality-profile"
              className="settings-field"
              value={form.movie_quality_profile_id ?? ""}
              onChange={(e) => edit({ movie_quality_profile_id: e.target.value ? Number(e.target.value) : null })}
              disabled={saveMutation.isPending}
            >
              <option value="">Not set</option>
              {goneOption(form.movie_quality_profile_id, profiles)}
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="form-row">
            <label htmlFor="movie-root-folder">
              Movie root folder
            </label>
            <select
              id="movie-root-folder"
              className="settings-field"
              value={form.movie_root_folder_id ?? ""}
              onChange={(e) => edit({ movie_root_folder_id: e.target.value ? Number(e.target.value) : null })}
              disabled={saveMutation.isPending}
            >
              <option value="">Not set</option>
              {goneOption(form.movie_root_folder_id, folders)}
              {folders.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.path}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="requests-group">
          <h3 className="requests-group-head">Series</h3>
          <div className="form-row">
            <label htmlFor="series-quality-profile">
              Series quality profile
            </label>
            <select
              id="series-quality-profile"
              className="settings-field"
              value={form.series_quality_profile_id ?? ""}
              onChange={(e) => edit({ series_quality_profile_id: e.target.value ? Number(e.target.value) : null })}
              disabled={saveMutation.isPending}
            >
              <option value="">Not set</option>
              {goneOption(form.series_quality_profile_id, profiles)}
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="form-row">
            <label htmlFor="series-root-folder">
              Series root folder
            </label>
            <select
              id="series-root-folder"
              className="settings-field"
              value={form.series_root_folder_id ?? ""}
              onChange={(e) => edit({ series_root_folder_id: e.target.value ? Number(e.target.value) : null })}
              disabled={saveMutation.isPending}
            >
              <option value="">Not set</option>
              {goneOption(form.series_root_folder_id, folders)}
              {folders.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.path}
                </option>
              ))}
            </select>
          </div>
          <div className="form-row">
            <label htmlFor="series-monitor">
              Series monitor
            </label>
            <select
              id="series-monitor"
              className="settings-field"
              value={form.series_monitor}
              onChange={(e) => edit({ series_monitor: e.target.value as Monitor })}
              disabled={saveMutation.isPending}
            >
              {MONITOR_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Warnings use saved settings, not draft */}
        {!movieReady && (
          <p className="panel-off mt-2">Requesters can&apos;t request movies until both movie settings are set.</p>
        )}
        {!seriesReady && (
          <p className="panel-off mt-2">Requesters can&apos;t request series until both series settings are set.</p>
        )}

        {saveError && <p className="panel-error mt-2">{saveError}</p>}

        <button
          className="btn btn--primary mt-2"
          onClick={() => {
            keep();
            saveMutation.mutate(form);
          }}
          disabled={saveMutation.isPending}
        >
          Save
        </button>

        <p className="mute mt-2" role="status" aria-live="polite">{saveMutation.isSuccess && !changed ? "Saved." : ""}</p>
      </div>
    </section>
  );
}
