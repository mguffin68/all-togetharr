import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { fetchApi, ApiError } from "../api";
import { formatSize } from "../format";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  );
}

export interface DeleteFileDialogProps {
  titleId: string;
  fileId: number;
  filePath: string;
  fileSize: number;
  onClose: () => void;
  onInvalidated: () => void;
}

export default function DeleteFileDialog({
  titleId,
  fileId,
  filePath,
  fileSize,
  onClose,
  onInvalidated,
}: DeleteFileDialogProps) {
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
      getFocusable(dialog)[0]?.focus();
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

      fetchApi(`/api/v1/titles/${titleId}/files/${fileId}`, { method: "DELETE" })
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
            setErrorDetail("Couldn't delete the file.");
          }
        });
    },
    [deleteState, titleId, fileId, onInvalidated, onClose],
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
        aria-labelledby="delete-file-dialog-title"
        onKeyDown={handleTabTrap}
      >
        <h3 id="delete-file-dialog-title">Delete file</h3>

        <p className="remove-dialog-text">
          Delete <strong>{filePath}</strong>?
        </p>

        <p className="remove-dialog-text">
          {formatSize(fileSize)} will be removed from disk.
        </p>

        <p className="remove-dialog-text">
          If this file is a hardlink into a download folder, the space is only freed when the download is removed too.
        </p>

        <form onSubmit={handleDelete}>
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
              {deleteState === "pending" ? "Deleting…" : "Delete"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}