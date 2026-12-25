import { useQuery } from "@tanstack/react-query";
import { fetchApi } from "../api";

export interface HealthCheckItem {
  source: string;
  level: "warning" | "error";
  message: string;
  fix: string;
  todo?: boolean;
}

export type HealthCheckStatus =
  | "error"
  | "warning"
  | "passed"
  | "not_set_up"
  | "not_needed"
  | "not_checked";

export interface HealthCheckEntry {
  source: string;
  name: string;
  description: string;
  status: HealthCheckStatus;
  detail: string | null;
  problems: HealthCheckItem[];
}

export interface HealthChecksResponse {
  items: HealthCheckItem[];
  checks: HealthCheckEntry[];
  checked_at: string;
}

export function useHealthChecks({ enabled = true }: { enabled?: boolean } = {}) {
  return useQuery<HealthChecksResponse>({
    queryKey: ["health-checks"],
    queryFn: () => fetchApi("/api/v1/health/checks") as Promise<HealthChecksResponse>,
    refetchInterval: 60_000,
    enabled,
  });
}
