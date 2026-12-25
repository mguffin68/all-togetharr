import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

/* ── types matching backend → all_togetharr/decisions/routes.py ── */

interface DelayProfile {
  delay_minutes: number;
  bypass_if_highest_quality: boolean;
  updated_at: string;
}

export default function DelayProfileSection() {
  const queryClient = useQueryClient();
  const [delayMinutes, setDelayMinutes] = useState("");
  const [bypass, setBypass] = useState(false);
  const [saved, setSaved] = useState(false);

  const { data, isPending, isError, refetch } = useQuery<DelayProfile>({
    queryKey: ["delay-profile"],
    queryFn: () => fetchApi("/api/v1/delay-profile") as Promise<DelayProfile>,
  });

  useEffect(() => {
    if (data) {
      setDelayMinutes(String(data.delay_minutes));
      setBypass(data.bypass_if_highest_quality);
    }
  }, [data]);

  const saveMutation = useMutation({
    mutationFn: async () =>
      fetchApi("/api/v1/delay-profile", {
        method: "PUT",
        body: JSON.stringify({
          delay_minutes: Number(delayMinutes),
          bypass_if_highest_quality: bypass,
        }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["delay-profile"] });
      setSaved(true);
    },
  });

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Delay profile</h2>
      <div className="panel-body">
        {isPending ? (
          <div className="settings-row">
            <span className="skeleton" />
            <span className="skeleton" />
          </div>
        ) : (
          <form
            className="settings-add-form"
            style={{ display: "flex", flexDirection: "column", gap: "8px", maxWidth: "320px" }}
            onSubmit={(e) => {
              e.preventDefault();
              saveMutation.mutate();
            }}
          >
            <label htmlFor="dp-delay">Delay (minutes)</label>
            <input
              id="dp-delay"
              type="number"
              min={0}
              max={10080}
              className="settings-field"
              value={delayMinutes}
              onChange={(e) => {
                setDelayMinutes(e.target.value);
                setSaved(false);
              }}
            />
            <label htmlFor="dp-bypass" style={{ fontSize: "12px" }}>
              <input
                id="dp-bypass"
                type="checkbox"
                checked={bypass}
                onChange={(e) => {
                  setBypass(e.target.checked);
                  setSaved(false);
                }}
                style={{ width: "1em" }}
              />{" "}
              Skip delay when the highest quality is available
            </label>
            {saveMutation.error && (
              <p className="panel-error mt-1">
                {(saveMutation.error as ApiError).message}
              </p>
            )}
            {saved && <p className="panel-off">Saved.</p>}
            <div className="form-actions">
              <button type="submit" className="btn btn--primary" disabled={saveMutation.isPending}>
                Save
              </button>
            </div>
          </form>
        )}
        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load the delay profile.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}
      </div>
    </section>
  );
}
