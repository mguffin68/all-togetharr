import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { fetchApi, ApiError } from "../api";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  );
}

export interface RemoveDownloadDialogProps {
  releaseName: string;
  downloadId: number;
  downloadState: string;
  affectedEpisodes?: string[];
  onClose: () => void;
  onInvalidated: () => void;
}

const EPISODE_LABEL_RE = /^S(\d+)E(\d+)$/;

/** "S01E01-S01E10" for a contiguous run within one season, else a comma list. */
export function summarizeAffectedEpisodes(labels: string[]): string {
  const parsed = labels.map((label) => {
    const match = EPISODE_LABEL_RE.exec(label);
    return match ? { label, season: Number(match[1]), episode: Number(match[2]) } : null;
  });
  if (parsed.every((p): p is NonNullable<typeof p> => p !== null)) {
    const sorted = [...parsed].sort(
      (a, b) => a.season - b.season || a.episode - b.episode,
    );
    const sameSeason = sorted.every((p) => p.season === sorted[0].season);
    const contiguous = sorted.every(
      (p, i) => i === 0 || (p.season === sorted[i - 1].season && p.episode === sorted[i - 1].episode + 1),
    );
    if (sameSeason && contiguous) {
      return `${sorted[0].label}-${sorted[sorted.length - 1].label}`;
    }
    return sorted.map((p) => p.label).join(", ");
  }
  return labels.join(", ");
}

export default function RemoveDownloadDialog({
  releaseName,
  downloadId,
  downloadState,
  affectedEpisodes,
  onClose,
  onInvalidated,
}: RemoveDownloadDialogProps) {
  const [deleteFiles, setDeleteFiles] = useState(
    downloadState !== "completed",
  );
  const [blocklist, setBlocklist] = useState(false);
  const [deleteState, setDeleteState] = useState<
    "idle" | "pending" | "error"
  >("idle");
  const [errorDetail, setErrorDetail] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  // Focus management for aria-modal: remember the opener, move focus into
  // the dialog, and restore focus to the opener when the dialog unmounts.
  useLayoutEffect(() => {
    const active = document.activeElement;
    if (active instanceof HTMLElement && active !== document.body) {
      openerRef.current = active;
    }
    const dialog = dialogRef.current;
    if (dialog) {
      const firstCheck = dialog.querySelector<HTMLElement>(
        'input[type="checkbox"]',
      );
      (firstCheck ?? getFocusable(dialog)[0])?.focus();
    }
    return () => {
      openerRef.current?.focus();
    };
  }, []);

  const handleTabTrap = useCallback((e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Tab") return;
    const items = getFocusable(e.currentTarget);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement as HTMLElement | null;
    if (e.shiftKey) {
      if (active === first || !e.currentTarget.contains(active)) {
        e.preventDefault();
        last.focus();
      }
    } else if (active === last || !e.currentTarget.contains(active)) {
      e.preventDefault();
      first.focus();
    }
  }, []);

  const handleCancel = useCallback(() => {
    onClose();
  }, [onClose]);

  const handleDelete = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      if (deleteState === "pending") return;
      setDeleteState("pending");
      setErrorDetail("");

      const url = `/api/v1/downloads/${downloadId}?delete_files=${deleteFiles}&blocklist=${blocklist}`;
      fetchApi(url, { method: "DELETE" })
        .then(() => {
          setDeleteState("idle");
          onInvalidated();
          onClose();
        })
        .catch((err) => {
          setDeleteState("error");
          if (err instanceof ApiError) {
            setErrorDetail(err.message);
          } else {
            setErrorDetail("Couldn't remove the download.");
          }
        });
    },
    [deleteFiles, blocklist, deleteState, downloadId, onInvalidated, onClose],
  );

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") handleCancel();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [handleCancel]);

  return (
    <div
      className="remove-dialog-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) handleCancel();
      }}
      role="presentation"
    >
      <div
        ref={dialogRef}
        className="remove-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="remove-dialog-title"
        onKeyDown={handleTabTrap}
      >
        <h3 id="remove-dialog-title">Remove download</h3>

        <p className="remove-dialog-text">
          Remove <strong>{releaseName}</strong>?
        </p>

        {affectedEpisodes != null && affectedEpisodes.length > 0 && (
          <p className="remove-dialog-text">
            Removes {affectedEpisodes.length}{" "}
            {affectedEpisodes.length === 1 ? "episode" : "episodes"}:{" "}
            <strong>{summarizeAffectedEpisodes(affectedEpisodes)}</strong>
          </p>
        )}

        <form onSubmit={handleDelete}>
          <label className="remove-dialog-check">
            <input
              type="checkbox"
              checked={deleteFiles}
              onChange={(e) => setDeleteFiles(e.target.checked)}
            />
            Also delete the downloaded data
          </label>

          <label className="remove-dialog-check">
            <input
              type="checkbox"
              checked={blocklist}
              onChange={(e) => setBlocklist(e.target.checked)}
            />
            Add the release to the blocklist so it isn't grabbed again
          </label>

          {deleteState === "error" && (
            <p className="remove-dialog-error" role="alert">
              {errorDetail}
            </p>
          )}

          <div className="remove-dialog-actions">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={handleCancel}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn--danger"
              disabled={deleteState === "pending"}
            >
              {deleteState === "pending" ? "Removing…" : "Remove"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
