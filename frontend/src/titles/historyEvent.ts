export const HISTORY_TYPE_WORDS: Record<string, string> = {
  added: "Added",
  requested: "Requested",
  grabbed: "Grabbed",
  download_failed: "Download failed",
  imported: "Imported",
  import_failed: "Import failed",
  deleted: "Deleted",
  seeding_done: "Seeding stopped",
};

const SEEDING_ACTION_WORDS: Record<string, string> = {
  pause: "Stop torrent",
  remove: "Remove torrent",
  remove_with_files: "Remove torrent and its files",
};

export function historyTypeLabel(type: string): string {
  return HISTORY_TYPE_WORDS[type] ?? type;
}

const PREFERRED_KEYS: Record<string, string[]> = {
  added: ["name"],
  grabbed: ["release_name"],
  download_failed: ["reason"],
  imported: ["path"],
  import_failed: ["reason"],
};

export function historyEventDetails(
  type: string,
  payload: Record<string, unknown>,
): string {
  if (type === "seeding_done") {
    const action = payload.action;
    const word =
      typeof action === "string" && action !== ""
        ? SEEDING_ACTION_WORDS[action] ?? action
        : "";
    return word === "" ? "Seeding stopped" : `Seeding stopped · ${word}`;
  }
  const shouldPrefixEpisode = type === "grabbed" || type === "download_failed";
  if (shouldPrefixEpisode) {
    const epLabel = payload.episode_label;
    if (typeof epLabel === "string" && epLabel !== "") {
      const normalDetails = historyEventDetailsNormal(type, payload);
      return `${epLabel} · ${normalDetails}`;
    }
  }
  return historyEventDetailsNormal(type, payload);
}

function historyEventDetailsNormal(
  type: string,
  payload: Record<string, unknown>,
): string {
  for (const key of PREFERRED_KEYS[type] ?? []) {
    const value = payload[key];
    if (value !== undefined && value !== null && value !== "") {
      return String(value);
    }
  }
  const parts: string[] = [];
  for (const [key, value] of Object.entries(payload)) {
    if (value === null || value === undefined || value === "") continue;
    if (key === "episode_ids" || key === "episode_label") continue;
    parts.push(`${key}: ${value}`);
  }
  return parts.join(", ");
}
