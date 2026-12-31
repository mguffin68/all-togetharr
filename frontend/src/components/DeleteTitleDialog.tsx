import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { Query, QueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router";
import { fetchApi, ApiError, NO_REASON, StaleSessionError } from "../api";
import { formatSize } from "../format";
import { libraryReturn } from "../library/libraryReturn";
import { KEPT_KEYS } from "../session";
import { titleOnPage, useGoneTitles, useShowDeleteWarning } from "./DeleteWarning";
import type { TitleKey } from "./DeleteWarning";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  );
}

/** Queries about a single title. This title is gone, and another title's page cannot show it. */
const ONE_TITLE_KEY = /^(title|title-.+|artwork|delete-preview)$/;

/** Pages with forms. They show no titles, and loading them again could undo what is typed there. */
const FORM_PAGE = /^\/(settings|setup|account)(\/|$)/;

/**
 * Loads what the open page shows again. The sign-in and status checks around the page are left
 * alone: App replaces the whole page when a sign-in check fails, and what is typed there is lost.
 */
async function refreshOpenPage(qc: QueryClient) {
  const predicate = ({ queryKey: [key] }: Query) =>
    !KEPT_KEYS.has(key) && !ONE_TITLE_KEY.test(String(key));
  // An answer that is still on its way can be from before the delete.
  await qc.cancelQueries({ predicate });
  await qc.refetchQueries({ type: "active", predicate });
}

/** The app's own words when it has no such title. A 404 with other words is from something else. */
const TITLE_GONE = "Title not found";

/** The connection broke, or something in front of the app answered: the delete may still have worked. */
function isUnclear(err: unknown) {
  if (!(err instanceof ApiError)) return true;
  return err.status === 0 || err.status === 404 || (err.status >= 500 && err.message === NO_REASON);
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
    "idle" | "pending" | "error"
  >("idle");
  const [errorDetail, setErrorDetail] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const openRef = useRef(false);
  const navigate = useNavigate();
  const { state } = useLocation();
  const qc = useQueryClient();
  const showWarning = useShowDeleteWarning();
  const { isGone, markGone } = useGoneTitles();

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
    openRef.current = true;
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
      openRef.current = false;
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

  /** Another delete worked meanwhile, or the page already shows a new title with this number. */
  const isOver = useCallback((title: TitleKey) => {
    const { addedAt } = titleOnPage(qc, titleId);
    return isGone(title) || (addedAt !== undefined && addedAt !== title.addedAt);
  }, [qc, titleId, isGone]);

  const finishSuccess = useCallback((titlePath: string, title: TitleKey) => {
    const over = isOver(title);
    markGone(title);
    // Only the first news about this title changes the page.
    if (over) {
      if (openRef.current) onClose();
      return;
    }
    // The Library shows its cached list until the new one arrives.
    qc.setQueriesData<{ items: { id: number }[] }>(
      { queryKey: ["titles"] },
      (list) => list && { ...list, items: list.items.filter((item) => item.id !== titleId) },
    );
    // Empty this title's cache entry. Its page is still open, so invalidating or
    // removing the entry would ask the server for the deleted title.
    qc.getQueryCache().find({ queryKey: ["title", String(titleId)] })?.reset();
    onClose();
    // Someone who has opened another page meanwhile stays there. The router draws that page a
    // moment later, so ask the browser.
    const { pathname } = window.location;
    if (pathname !== titlePath) {
      if (!FORM_PAGE.test(pathname)) void refreshOpenPage(qc);
      return;
    }
    qc.invalidateQueries({ queryKey: ["titles"] });
    qc.invalidateQueries({ queryKey: ["queue"] });
    qc.invalidateQueries({ queryKey: ["wanted"] });
    qc.invalidateQueries({ queryKey: ["wanted-cutoff"] });
    qc.invalidateQueries({ queryKey: ["requests"] });
    qc.invalidateQueries({ queryKey: ["download-client"] });
    qc.invalidateQueries({ queryKey: ["recently-added"] });
    // Replace, so the Back button does not open the deleted title.
    navigate(libraryReturn(state), { replace: true });
  }, [qc, navigate, onClose, state, titleId, isOver, markGone]);

  const handleDelete = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      if (deleteState === "pending") return;
      setDeleteState("pending");
      setErrorDetail("");

      const url = `/api/v1/titles/${titleId}?delete_files=${deleteFiles}`;
      const titlePath = window.location.pathname;
      const title = titleOnPage(qc, titleId);
      fetchApi(url, { method: "DELETE" })
        .then((body) => {
          const w =
            body && typeof body === "object"
              ? (body as { warning?: unknown }).warning
              : null;
          if (typeof w === "string" && w) {
            // Partial success: the title was deleted but some files could
            // not be removed.  The warning stays when this page closes.
            showWarning({ ...title, name: titleName, type: titleType, text: w });
          }
          finishSuccess(titlePath, title);
        })
        .catch((err) => {
          // Someone else may be signed in by now, and this is not for them.
          if (err instanceof StaleSessionError) return;
          if (isOver(title)) return finishSuccess(titlePath, title);
          // The router takes a closed page away a moment later, so ask the browser too.
          if (!openRef.current || window.location.pathname !== titlePath) {
            // Already gone, for example by an earlier click: that is what was asked for.
            if (err instanceof ApiError && err.status === 404 && err.message === TITLE_GONE) return finishSuccess(titlePath, title);
            const unclear = isUnclear(err);
            showWarning({
              ...title,
              name: titleName,
              type: titleType,
              outcome: unclear ? "unknown" : "failed",
              text: unclear
                ? `No clear answer came from the server, for example because the connection was lost. The ${titleType} may or may not be deleted. Reload the Library to see if it is still there.`
                : err.message,
            });
            return;
          }
          setDeleteState("error");
          if (err instanceof ApiError) {
            setErrorDetail(err.message);
          } else {
            setErrorDetail("Couldn't delete the title.");
          }
        });
    },
    [deleteFiles, deleteState, titleId, titleName, titleType, showWarning, isOver, finishSuccess, qc],
  );

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") handleCancel();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [handleCancel]);

  const label = titleType === "movie" ? "Delete movie" : "Delete series";
  const previewData = preview;

  return (
    <div
      className="delete-title-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) handleCancel();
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
          </>
        ) : null}
      </div>
    </div>
  );
}
