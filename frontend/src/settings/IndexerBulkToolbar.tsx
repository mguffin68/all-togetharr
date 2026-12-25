export interface IndexerBulkToolbarProps {
  selectedCount: number;
  pending: null | "enable" | "disable" | "delete";
  confirmDelete: boolean;
  error: string | null;
  onEnable: () => void;
  onDisable: () => void;
  onDeleteRequest: () => void;
  onConfirmDelete: () => void;
  onCancelDelete: () => void;
}

export default function IndexerBulkToolbar({
  selectedCount,
  pending,
  confirmDelete,
  error,
  onEnable,
  onDisable,
  onDeleteRequest,
  onConfirmDelete,
  onCancelDelete,
}: IndexerBulkToolbarProps) {
  if (selectedCount === 0 && !error) return null;

  return (
    <>
      {selectedCount > 0 && (
        <div className="indexers-bulk" role="toolbar" aria-label="Bulk actions">
          {confirmDelete ? (
            <>
              <span>
                Delete {selectedCount} indexer{selectedCount === 1 ? "" : "s"}? This can't be
                undone.
              </span>
              <button
                className="btn btn--danger"
                onClick={onConfirmDelete}
                disabled={pending !== null}
              >
                {pending === "delete" ? "Working…" : "Confirm delete"}
              </button>
              <button
                className="btn btn--ghost"
                onClick={onCancelDelete}
                disabled={pending !== null}
              >
                Cancel
              </button>
            </>
          ) : (
            <>
              <span>{selectedCount} selected</span>
              <button
                className="btn btn--ghost"
                onClick={onEnable}
                disabled={pending !== null}
              >
                {pending === "enable" ? "Working…" : "Enable"}
              </button>
              <button
                className="btn btn--ghost"
                onClick={onDisable}
                disabled={pending !== null}
              >
                {pending === "disable" ? "Working…" : "Disable"}
              </button>
              <button
                className="btn btn--danger"
                onClick={onDeleteRequest}
                disabled={pending !== null}
              >
                Delete
              </button>
            </>
          )}
        </div>
      )}
      {error && (
        <p className="panel-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}