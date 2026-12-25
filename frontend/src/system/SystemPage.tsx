import { useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi } from "../api";
import { useHealth } from "../health";
import { useHealthChecks, type HealthChecksResponse } from "./useHealthChecks";
import HealthCheckRow from "./HealthCheckRow";
import LogsSection from "./LogsSection";
import ActivityPage from "../activity/ActivityPage";
import CollapsibleSection from "../components/CollapsibleSection";
import { SessionsTable } from "../sessions/NowPlaying";
import { PUBLIC_REPO_URL } from "../publicRepo";
import tmdbLogo from "../assets/tmdb.svg";

export default function SystemPage({ role }: { role: string | null }) {
  const healthChecks = useHealthChecks();
  const health = useHealth();
  const isAdmin = role === "admin";
  const queryClient = useQueryClient();
  const refreshMutation = useMutation({
    mutationFn: () =>
      fetchApi("/api/v1/health/checks?refresh=true") as Promise<HealthChecksResponse>,
    onSuccess: (data) => {
      queryClient.setQueryData(["health-checks"], data);
    },
  });

  const items = healthChecks.data?.items ?? [];
  const checks = healthChecks.data?.checks ?? [];

  return (
    <div className="system-grid">
      <CollapsibleSection id="system-health" title="Health" defaultOpen={true} embedded>
        <div className="panel-body">
          {healthChecks.isPending ? (
            <p className="panel-off">Loading...</p>
          ) : healthChecks.isError ? (
            <p role="alert" className="panel-error">
              {healthChecks.error instanceof Error
                ? healthChecks.error.message
                : "Couldn't load health checks."}
            </p>
          ) : (
            <>
              {items.length === 0 && <p className="panel-off">No problems found.</p>}
              {checks.length > 0 && (
                <ul className="system-health-list">
                  {checks.map((check) => (
                    <HealthCheckRow key={check.source} check={check} isAdmin={isAdmin} />
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
        {!healthChecks.isPending && !healthChecks.isError && healthChecks.data && (
          <div className="system-health-footer">
            <span className="mute">
              Checked {new Date(healthChecks.data.checked_at).toLocaleTimeString()}
            </span>
            <button
              className="retry-btn"
              onClick={() => refreshMutation.mutate()}
              disabled={refreshMutation.isPending}
            >
              {refreshMutation.isPending ? "Checking..." : "Check again"}
            </button>
          </div>
        )}
      </CollapsibleSection>

      <CollapsibleSection id="system-now-playing" title="Now playing" defaultOpen={true} embedded>
        <div className="panel-body">
          <SessionsTable />
        </div>
      </CollapsibleSection>

      <CollapsibleSection id="system-about" title="About" defaultOpen={false} embedded>
        <div className="panel-body">
          <p className="system-about-row">
            {health.data ? `Version ${health.data.version}` : "Version —"}
          </p>
          <p className="system-about-row">
            {health.isPending
              ? "Checking..."
              : health.isError
                ? "Build dev"
                : `Build ${
                    typeof health.data?.commit === "string" && health.data.commit.trim()
                      ? health.data.commit.trim()
                      : "dev"
                  }`}
          </p>
          <p className="system-about-row">
            {health.isPending ? "Checking..." : health.isError ? "API offline" : "API online"}
          </p>
          <p className="system-about-row">
            Copyright © 2026 Mike Guffin. Free software: you may redistribute it under the GNU GPL
            version 3, with no warranty.{" "}
            <span className="system-about-links">
              <a
                className="link"
                href={`${PUBLIC_REPO_URL}/blob/main/LICENSE`}
                target="_blank"
                rel="noreferrer"
              >
                License
              </a>
              <a
                className="link"
                href={PUBLIC_REPO_URL}
                target="_blank"
                rel="noreferrer"
              >
                Source code
              </a>
              <a
                className="link"
                href="/third-party-licenses.txt"
                target="_blank"
                rel="noreferrer"
              >
                Third-party licenses
              </a>
            </span>
          </p>
          <p className="system-about-row system-about-tmdb">
            <img src={tmdbLogo} alt="TMDB" />
            This product uses the TMDB API but is not endorsed or certified by TMDB.
          </p>
        </div>
      </CollapsibleSection>

      {isAdmin && (
        <CollapsibleSection id="system-logs" title="Logs" defaultOpen={false} embedded>
          <LogsSection />
        </CollapsibleSection>
      )}

      <CollapsibleSection id="system-activity" title="Activity" defaultOpen={false} embedded>
        <ActivityPage role={role} />
      </CollapsibleSection>
    </div>
  );
}
