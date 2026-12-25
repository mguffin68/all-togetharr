export type Stage =
  | "requested"
  | "approved"
  | "searching"
  | "downloading"
  | "importing"
  | "available"
  | "failed";

export const STAGE_COLORS: Record<Stage, string> = {
  requested: "flap--blue",
  approved: "flap--blue",
  searching: "flap--yellow",
  downloading: "flap--yellow",
  importing: "flap--yellow",
  available: "flap--green",
  failed: "flap--red",
};

export function stageLabel(stage: Stage, label?: string): string {
  if (label) return label;
  const labels: Record<Stage, string> = {
    requested: "Requested",
    approved: "Approved",
    searching: "Searching",
    downloading: "Downloading",
    importing: "Importing",
    available: "Available",
    failed: "Import failed",
  };
  return labels[stage];
}
