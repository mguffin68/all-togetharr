export type Monitor = "all" | "future" | "missing" | "first_season" | "latest_season" | "pilot" | "none";

export const MONITOR_OPTIONS: { value: Monitor; label: string }[] = [
  { value: "all", label: "All episodes" },
  { value: "future", label: "Future episodes" },
  { value: "missing", label: "Missing episodes" },
  { value: "first_season", label: "First season" },
  { value: "latest_season", label: "Latest season" },
  { value: "pilot", label: "Pilot only" },
  { value: "none", label: "None" },
];
