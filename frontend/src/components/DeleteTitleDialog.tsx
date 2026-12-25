import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { fetchApi, ApiError } from "../api";
import { formatSize } from "../format";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  );
}

interface DeletePreview {
  name: string;
  type: "movie" | "series";
  file_count: number;
  size_bytes: number;
  folder: string | null;
  active_downloads: number;
}

export interface DeleteTitleDialogProps {
  titleId: number;
  titleName: string;
  titleType: "movie" | "series";
  onClose: () => void;
}

export default function DeleteTitleDialog({
  titleId,
  titleName,
  titleType,
  onClose,
}: DeleteTitleDialogProps) {
  const [deleteFiles, setDeleteFiles] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [deleteState, setDeleteState] = useState<
    "idle" | "pending" | "error" | "warning"
  >("idle");
  const [errorDetail, setErrorDetail] = useState("");
  const [warning, setWarning] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const navigate = useNavigate();
  const qc = useQueryClient();

  const { data: preview, isPending: previewPending } = useQuery({
    queryKey: ["delete-preview", titleId],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${titleId}/delete-preview`) as Promise<DeletePreview>,
    enabled: true,
  });

  // Focus management for aria-modal: remember the opener and restore focus
  // to it when the dialog unmounts. On mount the dialog's real controls may
  // not exist yet (the preview is still loading), so focus lands on the
  // dialog container itself and moves to the first control once content is
  // rendered.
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
      (firstCheck ?? getFocusable(dialog)[0] ?? dialog).focus();
    }
    return () => {
      openerRef.current?.focus();
    };
  }, []);

  useEffect(() => {
    if (previewPending) return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const active = document.activeElement;
    // Only move focus in if it is still on the container or outside.
    if (active && dialog.contains(active) && active !== dialog) return;
    const firstCheck = dialog.querySelector<HTMLElement>(
      'input[type="checkbox"]',
    );
    (firstCheck ?? getFocusable(dialog)[0])?.focus();
  }, [previewPending]);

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

  const finishSuccess = useCallback(() => {
    qc.invalidateQueries({ queryKey: ["titles"] });
    qc.invalidateQueries({ queryKey: ["title"] });
    qc.invalidateQueries({ queryKey: ["queue"] });
    qc.invalidateQueries({ queryKey: ["wanted"] });
    qc.invalidateQueries({ queryKey: ["wanted-cutoff"] });
    qc.invalidateQueries({ queryKey: ["requests"] });
    qc.invalidateQueries({ queryKey: ["download-client"] });
    qc.invalidateQueries({ queryKey: ["recently-added"] });
    onClose();
    navigate("/library");
  }, [qc, navigate, onClose]);

  const handleDelete = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      if (deleteState === "pending" || deleteState === "warning") return;
      setDeleteState("pending");
      setErrorDetail("");
      setWarning(null);

      const url = `/api/v1/titles/${titleId}?delete_files=${deleteFiles}`;
      fetchApi(url, { method: "DELETE" })
        .then((body) => {
          const w =
            body && typeof body === "object"
              ? (body as { warning?: unknown }).warning
              : null;
          if (typeof w === "string" && w) {
            // Partial success: the title was deleted but some files could
            // not be removed.  Show the warning and wait for OK.
            setDeleteState("warning");
            setWarning(w);
            return;
          }
          finishSuccess();
        })
        .catch((err) => {
          setDeleteState("error");
          if (err instanceof ApiError) {
            setErrorDetail(err.message);
          } else {
            setErrorDetail("Couldn't delete the title.");
          }
        });
    },
    [deleteFiles, deleteState, titleId, finishSuccess],
  );

  const handleOk = useCallback(() => {
    finishSuccess();
  }, [finishSuccess]);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // The delete already happened in warning state — Escape means OK.
      if (deleteState === "warning") handleOk();
      else handleCancel();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [handleCancel, handleOk, deleteState]);

  // Focus the OK button when the warning appears.
  useEffect(() => {
    if (deleteState !== "warning") return;
    const dialog = dialogRef.current;
    const ok = dialog?.querySelector<HTMLElement>(".delete-title-actions button");
    ok?.focus();
  }, [deleteState]);

  const label = titleType === "movie" ? "Delete movie" : "Delete series";
  const previewData = preview;

  return (
    <div
      className="delete-title-overlay"
      onClick={(e) => {
        if (e.target !== e.currentTarget) return;
        if (deleteState === "warning") handleOk();
        else handleCancel();
      }}
      role="presentation"
    >
      <div
        ref={dialogRef}
        className="delete-title-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-title-dialog-title"
        tabIndex={-1}
        onKeyDown={handleTabTrap}
      >
        <h3 id="delete-title-dialog-title">{label}</h3>

        {previewPending ? (
          <p className="delete-title-text">Loading…</p>
        ) : previewData ? (
          <>
            <p className="delete-title-text">Delete {previewData.name}?</p>

            <p className="delete-title-info">
              {previewData.file_count} file{previewData.file_count !== 1 ? "s" : ""} · {formatSize(previewData.size_bytes)} on disk
            </p>

            {previewData.active_downloads > 0 && (
              <p className="delete-title-info">
                {previewData.active_downloads} active download{previewData.active_downloads !== 1 ? "s" : ""} will be removed from the download client
              </p>
            )}

            {previewData.folder && (
              <p className="delete-title-folder">
                {previewData.folder}
              </p>
            )}

            {deleteState === "warning" ? (
              <>
                <p className="delete-title-warning" role="status">
                  {warning}
                </p>
                <div className="delete-title-actions">
                  <button
                    type="button"
                    className="btn btn--primary"
                    onClick={handleOk}
                  >
                    OK
                  </button>
                </div>
              </>
            ) : (
            <form onSubmit={handleDelete}>
              <label className="delete-title-check">
                <input
                  type="checkbox"
                  checked={deleteFiles}
                  onChange={(e) => {
                    setDeleteFiles(e.target.checked);
                    setConfirmText("");
                  }}
                />
                Delete files from disk
              </label>

              {deleteFiles && (
                <>
                  <label className="delete-title-input">
                    <span>Type {previewData.name} to confirm</span>
                    <input
                      type="text"
                      value={confirmText}
                      onChange={(e) => setConfirmText(e.target.value)}
                      autoFocus
                      autoComplete="off"
                    />
                  </label>

                  {previewData.folder === null && (
                    <p className="delete-title-hint">
                      Only the files will be deleted (no single title folder found).
                    </p>
                  )}
                </>
              )}

              {deleteState === "error" && (
                <p className="delete-title-error" role="alert">
                  {errorDetail}
                </p>
              )}

              <div className="delete-title-actions">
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
                  disabled={
                    deleteState === "pending" ||
                    (deleteFiles && confirmText.trim() !== previewData.name)
                  }
                >
                  {deleteState === "pending" ? "Deleting…" : "Delete"}
                </button>
              </div>
            </form>
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}
