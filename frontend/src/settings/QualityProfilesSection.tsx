import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import type { CustomFormat } from "./CustomFormatsSection";
import { useQualityProfiles, type QualityProfile } from "../sharedQueries";

interface CustomFormatsResponse {
  items: CustomFormat[];
}

interface ProfileBody {
  name: string;
  qualities: string[];
  cutoff: string;
  format_scores: Record<string, number>;
  min_format_score: number;
  cutoff_format_score: number;
}

interface ScoreFormState {
  scores: Record<string, string>;
  min: string;
  cutoff: string;
}

export default function QualityProfilesSection() {
  const queryClient = useQueryClient();
  const [editingId, setEditingId] = useState<number | null>(null);
  const [scoreForm, setScoreForm] = useState<ScoreFormState | null>(null);
  const [scoreError, setScoreError] = useState<string | null>(null);

  const { data, isPending, isError, refetch } = useQualityProfiles();

  const formatsQuery = useQuery<CustomFormat[]>({
    queryKey: ["custom-formats"],
    queryFn: () =>
      (fetchApi("/api/v1/custom-formats") as Promise<CustomFormatsResponse>).then(
        (res) => res.items,
      ),
  });

  const saveScores = useMutation({
    mutationFn: async ({ id, body }: { id: number; body: ProfileBody }) =>
      fetchApi(`/api/v1/quality-profiles/${id}`, {
        method: "PUT",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["quality-profiles"] });
      setEditingId(null);
      setScoreForm(null);
      setScoreError(null);
    },
  });

  function openScores(profile: QualityProfile) {
    saveScores.reset();
    setEditingId(profile.id);
    setScoreError(null);
    const scores: Record<string, string> = {};
    for (const fmt of formatsQuery.data ?? []) {
      scores[String(fmt.id)] = String(profile.format_scores?.[String(fmt.id)] ?? 0);
    }
    setScoreForm({
      scores,
      min: String(profile.min_format_score ?? 0),
      cutoff: String(profile.cutoff_format_score ?? 0),
    });
  }

  function closeScores() {
    saveScores.reset();
    setEditingId(null);
    setScoreForm(null);
    setScoreError(null);
  }

  function saveScoresSubmit(profile: QualityProfile) {
    if (!scoreForm) return;
    const scores: Record<string, number> = {};
    for (const [key, value] of Object.entries(profile.format_scores ?? {})) {
      if (value !== 0) scores[key] = value;
    }
    for (const fmt of formatsQuery.data ?? []) {
      const raw = scoreForm.scores[String(fmt.id)] ?? "0";
      const parsed = parseInt(raw, 10);
      const value = Number.isNaN(parsed) ? 0 : parsed;
      if (value === 0) {
        delete scores[String(fmt.id)];
      } else {
        scores[String(fmt.id)] = value;
      }
    }
    const min = parseInt(scoreForm.min, 10);
    const cutoff = parseInt(scoreForm.cutoff, 10);
    saveScores.mutate({
      id: profile.id,
      body: {
        name: profile.name,
        qualities: profile.qualities,
        cutoff: profile.cutoff,
        format_scores: scores,
        min_format_score: Number.isNaN(min) ? 0 : min,
        cutoff_format_score: Number.isNaN(cutoff) ? 0 : cutoff,
      },
    });
  }

  if (isPending) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Quality profiles</h2>
        <div className="panel-body">
          {Array.from({ length: 2 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))}
        </div>
      </section>
    );
  }

  if (isError) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Quality profiles</h2>
        <div className="panel-body">
          <p className="panel-error">
            Couldn&apos;t load quality profiles.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  const formats = formatsQuery.data ?? [];

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Quality profiles</h2>
      <div className="panel-body">
        <table className="settings-table">
          <thead>
            <tr>
              <th className="settings-col-name">Name</th>
              <th className="settings-col-cutoff">Cutoff</th>
              <th className="hide-mobile">Allowed qualities</th>
              <th className="hide-mobile">Formats</th>
              <th className="settings-col-actions settings-col-actions--sm">Actions</th>
            </tr>
          </thead>
          <tbody>
            {data?.map((profile) => {
              const nonZeroCount = Object.values(profile.format_scores ?? {}).filter(
                (v) => v !== 0,
              ).length;
              return (
                <Fragment key={profile.id}>
                  <tr>
                    <td className="settings-col-name">{profile.name}</td>
                    <td className="settings-col-cutoff">{profile.cutoff}</td>
                    <td className="hide-mobile">{profile.qualities.join(", ")}</td>
                    <td className="hide-mobile">{nonZeroCount}</td>
                    <td className="settings-col-actions">
                      <button className="btn btn--ghost" onClick={() => openScores(profile)}>
                        Edit scores
                      </button>
                    </td>
                  </tr>
                  {editingId === profile.id && scoreForm && (
                    <tr>
                      <td colSpan={5} className="panel-off">
                        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                          <div style={{ display: "flex", gap: "12px", flexWrap: "wrap" }}>
                            {formatsQuery.isPending ? (
                              <span className="mute">Loading formats…</span>
                            ) : formatsQuery.isError ? (
                              <span className="panel-error">
                                Couldn&apos;t load custom formats.{" "}
                                <button
                                  className="retry-btn"
                                  onClick={() => formatsQuery.refetch()}
                                >
                                  Retry
                                </button>
                              </span>
                            ) : formats.length === 0 ? (
                              <span className="mute">No custom formats yet.</span>
                            ) : (
                              formats.map((fmt) => (
                                <label
                                  key={fmt.id}
                                  htmlFor={`score-${profile.id}-${fmt.id}`}
                                  style={{ fontSize: "12px" }}
                                >
                                  {fmt.name}{" "}
                                  <input
                                    id={`score-${profile.id}-${fmt.id}`}
                                    type="number"
                                    className="settings-field"
                                    style={{ width: "64px" }}
                                    value={scoreForm.scores[String(fmt.id)] ?? "0"}
                                    onChange={(e) =>
                                      setScoreForm((s) =>
                                        s
                                          ? {
                                              ...s,
                                              scores: {
                                                ...s.scores,
                                                [String(fmt.id)]: e.target.value,
                                              },
                                            }
                                          : s,
                                      )
                                    }
                                  />
                                </label>
                              ))
                            )}
                          </div>
                          <div style={{ display: "flex", gap: "12px", flexWrap: "wrap" }}>
                            <label
                              htmlFor={`score-min-${profile.id}`}
                              style={{ fontSize: "12px" }}
                            >
                              Minimum format score{" "}
                              <input
                                id={`score-min-${profile.id}`}
                                type="number"
                                className="settings-field"
                                style={{ width: "64px" }}
                                value={scoreForm.min}
                                onChange={(e) =>
                                  setScoreForm((s) => (s ? { ...s, min: e.target.value } : s))
                                }
                              />
                            </label>
                            <label
                              htmlFor={`score-cutoff-${profile.id}`}
                              style={{ fontSize: "12px" }}
                            >
                              Upgrade until format score{" "}
                              <input
                                id={`score-cutoff-${profile.id}`}
                                type="number"
                                className="settings-field"
                                style={{ width: "64px" }}
                                value={scoreForm.cutoff}
                                onChange={(e) =>
                                  setScoreForm((s) => (s ? { ...s, cutoff: e.target.value } : s))
                                }
                              />
                            </label>
                          </div>
                          {scoreError && <p className="panel-error mt-1">{scoreError}</p>}
                          {saveScores.error && (
                            <p className="panel-error mt-1">
                              {(saveScores.error as ApiError).message}
                            </p>
                          )}
                          <div className="form-actions">
                            <button
                              className="btn btn--primary"
                              onClick={() => saveScoresSubmit(profile)}
                              disabled={saveScores.isPending}
                            >
                              Save
                            </button>
                            <button className="btn btn--ghost" onClick={closeScores}>
                              Cancel
                            </button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {data && data.length === 0 && (
              <tr>
                <td colSpan={5} className="panel-off">
                  No quality profiles yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
