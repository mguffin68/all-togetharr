import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { useSavedForm } from "../useSavedForm";

/* ── types matching backend → all_togetharr/decisions/routes.py ── */

interface DelayProfile {
  delay_minutes: number;
  bypass_if_highest_quality: boolean;
  updated_at: string;
}

/** What the form shows. The delay is text, so that it can be empty while typing. */
function savedValues(data: DelayProfile | undefined) {
  return { delay: String(data?.delay_minutes ?? ""), bypass: data?.bypass_if_highest_quality ?? false };
}

export default function DelayProfileSection() {
  const queryClient = useQueryClient();

  const { data, isPending, isError, refetch } = useQuery<DelayProfile>({
    queryKey: ["delay-profile"],
    queryFn: () => fetchApi("/api/v1/delay-profile") as Promise<DelayProfile>,
  });

  const { form, changed, edit, keep, finish } = useSavedForm(savedValues(data));

  const saveMutation = useMutation({
    mutationFn: async (sent: typeof form) =>
      fetchApi("/api/v1/delay-profile", {
        method: "PUT",
        body: JSON.stringify({
          delay_minutes: Number(sent.delay),
          bypass_if_highest_quality: sent.bypass,
        }),
      }) as Promise<DelayProfile>,
    onSuccess: (answer, sent) => {
      queryClient.setQueryData(["delay-profile"], answer);
      queryClient.invalidateQueries({ queryKey: ["delay-profile"] });
      finish(sent, savedValues(answer));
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
        ) : data && (
          <form
            className="settings-add-form"
            style={{ display: "flex", flexDirection: "column", gap: "8px", maxWidth: "320px" }}
            onSubmit={(e) => {
              e.preventDefault();
              keep();
              saveMutation.mutate(form);
            }}
          >
            <label htmlFor="dp-delay">Delay (minutes)</label>
            <input
              id="dp-delay"
              type="number"
              min={0}
              max={10080}
              required
              className="settings-field"
              value={form.delay}
              onChange={(e) => edit({ delay: e.target.value })}
            />
            <label htmlFor="dp-bypass" style={{ fontSize: "12px" }}>
              <input
                id="dp-bypass"
                type="checkbox"
                checked={form.bypass}
                onChange={(e) => edit({ bypass: e.target.checked })}
                style={{ width: "1em" }}
              />{" "}
              Skip delay when the highest quality is available
            </label>
            {saveMutation.error && (
              <p className="panel-error mt-1">
                {(saveMutation.error as ApiError).message}
              </p>
            )}
            {saveMutation.isSuccess && !changed && <p className="panel-off">Saved.</p>}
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
