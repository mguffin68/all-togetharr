import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

interface SeedingRules {
  ratio_limit: number | null;
  time_limit_minutes: number | null;
  inactive_time_limit_minutes: number | null;
  match: "any" | "all";
  action: "pause" | "remove" | "remove_with_files";
}

type Field = "ratio" | "hours" | "inactiveHours";

const RATIO_ERROR = "Ratio must be greater than 0 and at most 100.";
const TIME_ERROR = "Time must be between 1 minute and 1 year.";
const INVALID_SAVE_ERROR = "One or more values are not valid.";

/** Minutes -> hours, keeping fractions (90 -> 1.5) so a reload never changes the saved value. */
function minutesToHours(minutes: number | null): string | number {
  if (minutes == null) return "";
  return Math.round((minutes / 60) * 100) / 100;
}

interface Draft {
  ratioEnabled: boolean;
  ratio: string;
  timeEnabled: boolean;
  hours: string | number;
  inactiveEnabled: boolean;
  inactiveHours: string | number;
  match: "any" | "all";
  action: "pause" | "remove" | "remove_with_files";
}

const EMPTY_RULES: SeedingRules = {
  ratio_limit: null,
  time_limit_minutes: null,
  inactive_time_limit_minutes: null,
  match: "any",
  action: "pause",
};

function toDraft(rules: SeedingRules): Draft {
  return {
    ratioEnabled: rules.ratio_limit != null,
    ratio: rules.ratio_limit != null ? String(rules.ratio_limit) : "",
    timeEnabled: rules.time_limit_minutes != null,
    hours: minutesToHours(rules.time_limit_minutes),
    inactiveEnabled: rules.inactive_time_limit_minutes != null,
    inactiveHours: minutesToHours(rules.inactive_time_limit_minutes),
    match: rules.match,
    action: rules.action,
  };
}

export default function SeedingSection() {
  const qc = useQueryClient();
  const [statusMsg, setStatusMsg] = useState("");
  const [draft, setDraft] = useState<Draft>(() => toDraft(EMPTY_RULES));
  const [syncedRules, setSyncedRules] = useState<SeedingRules | null>(null);
  const [pristine, setPristine] = useState(true);
  const [fieldError, setFieldError] = useState<{ field: Field; message: string } | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const {
    data: rules, isPending: loading, isError: failed, refetch: retry,
  } = useQuery<SeedingRules>({
    queryKey: ["seeding-rules"],
    queryFn: () => (fetchApi("/api/v1/seeding-rules") as Promise<SeedingRules>),
  });

  const saveMutation = useMutation({
    mutationFn: async (body: {
      ratio_limit: number | null;
      time_limit_minutes: number | null;
      inactive_time_limit_minutes: number | null;
      match: "any" | "all";
      action: "pause" | "remove" | "remove_with_files";
    }) =>
      fetchApi("/api/v1/seeding-rules", {
        method: "PUT",
        body: JSON.stringify(body),
      }) as Promise<SeedingRules>,
    onSuccess: (saved) => {
      setPristine(true);
      setStatusMsg("Saved.");
      setFieldError(null);
      setSaveError(null);
      if (saved && typeof saved === "object") {
        setSyncedRules(saved);
        setDraft(toDraft(saved));
        qc.setQueryData(["seeding-rules"], saved);
      } else {
        qc.invalidateQueries({ queryKey: ["seeding-rules"] });
      }
    },
    onError: (err) => {
      // A FastAPI 422 carries a detail list; api.ts has no wording for it (login text).
      setSaveError(err instanceof ApiError && err.status === 422 ? INVALID_SAVE_ERROR : (err as Error).message);
    },
  });

  // Adopt fetched values during render (React's "adjust state when a prop changes"
  // pattern) rather than in an effect: an effect lets one commit paint the placeholder
  // values, so a field edited in that window is either shown stale or overwritten.
  // Only a pristine draft is replaced, so a refetch never discards unsaved typing.
  if (rules && rules !== syncedRules && pristine) {
    setSyncedRules(rules);
    setDraft(toDraft(rules));
  }

  /** Any edit clears the stale "Saved." note, the stale save error and the field error. */
  const handleEdit = () => {
    setPristine(false);
    setStatusMsg("");
    setSaveError(null);
    setFieldError(null);
  };

  const validate = (): { field: Field; message: string } | null => {
    if (draft.ratioEnabled) {
      const n = Number(draft.ratio);
      if (!Number.isFinite(n) || n <= 0 || n > 100) {
        return { field: "ratio", message: RATIO_ERROR };
      }
    }
    if (draft.timeEnabled) {
      const n = Number(draft.hours);
      if (!Number.isFinite(n) || n <= 0 || n > 8760) {
        return { field: "hours", message: TIME_ERROR };
      }
      // Hours that round to zero minutes would be sent as "no limit".
      const minutes = Math.round(n * 60);
      if (minutes < 1 || minutes > 525600) {
        return { field: "hours", message: TIME_ERROR };
      }
    }
    if (draft.inactiveEnabled) {
      const n = Number(draft.inactiveHours);
      if (!Number.isFinite(n) || n <= 0 || n > 8760) {
        return { field: "inactiveHours", message: TIME_ERROR };
      }
      const minutes = Math.round(n * 60);
      if (minutes < 1 || minutes > 525600) {
        return { field: "inactiveHours", message: TIME_ERROR };
      }
    }
    return null;
  };

  const handleSave = () => {
    setFieldError(null);
    setSaveError(null);
    const validationError = validate();
    if (validationError) {
      setFieldError(validationError);
      return;
    }

    const ratio = draft.ratioEnabled ? Number(draft.ratio) : null;
    const hours = draft.timeEnabled ? Number(draft.hours) : null;
    const timeLimit = hours != null ? Math.round(hours * 60) : null;
    const inactiveHours = draft.inactiveEnabled ? Number(draft.inactiveHours) : null;
    const inactiveLimit = inactiveHours != null ? Math.round(inactiveHours * 60) : null;

    saveMutation.mutate({
      ratio_limit: ratio,
      time_limit_minutes: timeLimit,
      inactive_time_limit_minutes: inactiveLimit,
      match: draft.match,
      action: draft.action,
    });
  };

  /** Save is a submit button, so Enter in any field reaches the same handler. */
  const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    handleSave();
  };

  const activeLimits = [draft.ratioEnabled, draft.timeEnabled, draft.inactiveEnabled].filter(Boolean).length;

  const ratioError = fieldError?.field === "ratio" ? fieldError.message : null;
  const hoursError = fieldError?.field === "hours" ? fieldError.message : null;
  const inactiveHoursError = fieldError?.field === "inactiveHours" ? fieldError.message : null;

  if (failed) {
    return (
      <section className="panel settings-panel" aria-labelledby="seeding-heading">
        <h2 className="panel-head" id="seeding-heading">Seeding rules</h2>
        <div className="panel-body">
          <p className="panel-error mt-2">
            Couldn&apos;t load seeding rules.{" "}
            <button className="retry-btn" onClick={() => retry()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  const renderLimit = (
    checkboxId: string,
    checkboxLabel: string,
    enabled: boolean,
    onToggle: (checked: boolean) => void,
    inputId: string,
    inputLabel: string,
    placeholder: string,
    value: string | number,
    error: string | null,
    errorId: string,
    helpText: string,
    onChange: (value: string) => void,
    disabled: boolean,
    step: string,
    max: string,
  ) => (
    <div className="form-row" key={checkboxId}>
      <div className="form-row--check">
        <input
          id={checkboxId}
          type="checkbox"
          checked={enabled}
          onChange={(e) => {
            handleEdit();
            onToggle(e.target.checked);
          }}
          disabled={saveMutation.isPending}
        />
        <label htmlFor={checkboxId}>{checkboxLabel}</label>
      </div>
      <input
        id={inputId}
        type="number"
        step={step}
        max={max}
        className="settings-field"
        placeholder={placeholder}
        value={value}
        aria-label={inputLabel}
        aria-invalid={error != null}
        aria-describedby={error ? errorId : undefined}
        onChange={(e) => {
          handleEdit();
          onChange(e.target.value);
        }}
        disabled={disabled || saveMutation.isPending}
      />
      {error ? (
        <p className="panel-error" id={errorId} role="alert">{error}</p>
      ) : (
        <p className="help-text">{helpText}</p>
      )}
    </div>
  );

  return (
    <section
      className="panel settings-panel"
      aria-labelledby="seeding-heading"
      aria-busy={loading}
    >
      <h2 className="panel-head" id="seeding-heading">Seeding rules</h2>
      <div className="panel-body">
        {loading ? (
          <p className="mute" role="status">Loading seeding rules…</p>
        ) : (
          <form className="settings-stack" onSubmit={handleSubmit} noValidate>
            {renderLimit(
              "seeding-ratio-enabled",
              "When ratio reaches",
              draft.ratioEnabled,
              (checked) => setDraft((d) => ({ ...d, ratioEnabled: checked })),
              "seeding-ratio",
              "Ratio",
              "No limit",
              draft.ratio,
              ratioError,
              "seeding-ratio-error",
              "Leave the checkbox off for no ratio limit.",
              (value) => setDraft((d) => ({ ...d, ratio: value })),
              !draft.ratioEnabled,
              "any",
              "100",
            )}
            {renderLimit(
              "seeding-time-enabled",
              "When total seeding time reaches (hours)",
              draft.timeEnabled,
              (checked) => setDraft((d) => ({ ...d, timeEnabled: checked })),
              "seeding-hours",
              "Total seeding time (hours)",
              "No limit",
              draft.hours,
              hoursError,
              "seeding-hours-error",
              "Leave the checkbox off for no time limit.",
              (value) => setDraft((d) => ({ ...d, hours: value })),
              !draft.timeEnabled,
              "any",
              "8760",
            )}
            {renderLimit(
              "seeding-inactive-enabled",
              "When inactive seeding time reaches (hours)",
              draft.inactiveEnabled,
              (checked) => setDraft((d) => ({ ...d, inactiveEnabled: checked })),
              "seeding-inactive-hours",
              "Inactive seeding time (hours)",
              "No limit",
              draft.inactiveHours,
              inactiveHoursError,
              "seeding-inactive-hours-error",
              "Leave the checkbox off for no inactive time limit.",
              (value) => setDraft((d) => ({ ...d, inactiveHours: value })),
              !draft.inactiveEnabled,
              "any",
              "8760",
            )}

            <div className="form-row">
              <label htmlFor="seeding-match">Match</label>
              <select
                id="seeding-match"
                className="settings-field"
                value={draft.match}
                disabled={activeLimits < 2 || saveMutation.isPending}
                onChange={(e) => {
                  handleEdit();
                  setDraft((d) => ({ ...d, match: e.target.value as "any" | "all" }));
                }}
              >
                <option value="any">Any of the above</option>
                <option value="all">All of the above</option>
              </select>
              <p className="help-text">Act when any or all of the limits above are reached.</p>
            </div>

            <div className="form-row">
              <label htmlFor="seeding-action">Then</label>
              <select
                id="seeding-action"
                className="settings-field"
                value={draft.action}
                onChange={(e) => {
                  handleEdit();
                  setDraft((d) => ({ ...d, action: e.target.value as Draft["action"] }));
                }}
                disabled={saveMutation.isPending}
              >
                <option value="pause">Stop torrent</option>
                <option value="remove">Remove torrent</option>
                <option value="remove_with_files">Remove torrent and its files</option>
              </select>
              <p className="help-text">
                Only downloads that finished importing are affected. Your library files are never deleted.
              </p>
            </div>

            {saveError && (
              <p className="panel-error" role="alert">{saveError}</p>
            )}

            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saveMutation.isPending}
              >
                Save
              </button>
            </div>

            <p className="mute" role="status" aria-live="polite">{statusMsg}</p>
          </form>
        )}
      </div>
    </section>
  );
}
