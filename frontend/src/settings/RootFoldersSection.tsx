import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { useRootFolders } from "../sharedQueries";

function formatSpace(bytes: number | null): string | null {
  if (bytes === null) return null;
  const oneTB = 1024 * 1024 * 1024 * 1024;
  const oneGB = 1024 * 1024 * 1024;
  if (bytes >= oneTB) {
    return (bytes / oneTB).toFixed(1) + " TB";
  }
  return (bytes / oneGB).toFixed(1) + " GB";
}

export default function RootFoldersSection({ compact = false }: { compact?: boolean } = {}) {
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [missingPath, setMissingPath] = useState<string | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);

  const { data, isPending, isError, refetch } = useRootFolders();

  const addMutation = useMutation({
    mutationFn: async (body: { path: string; create?: boolean }) =>
      fetchApi("/api/v1/root-folders", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["root-folders"] });
      setMissingPath(null);
      setAdding(false);
    },
    onError: (error: unknown, body: { path: string }) => {
      if (error instanceof ApiError && error.code === "folder_missing") {
        setMissingPath(body.path);
      } else {
        setMissingPath(null);
      }
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (folderId: number) =>
      fetchApi(`/api/v1/root-folders/${folderId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["root-folders"] });
      setDeleteConfirmId(null);
    },
  });

  if (isPending) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Root folders</h2>
        <div className="panel-body">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))}
        </div>
      </section>
    );
  }

  const addError = addMutation.error as ApiError | null;
  const deleteError = (deleteMutation.error as ApiError | null)?.message;

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Root folders</h2>
      <div className="panel-body">
        <table className="settings-table">
          <thead>
            <tr>
              <th className="settings-col-path">Path</th>
              <th className="settings-col-status">Status</th>
              <th className="settings-col-space hide-mobile">Free space</th>
              <th className="settings-col-space hide-mobile">Total space</th>
              <th className="settings-col-actions settings-col-actions--sm"></th>
            </tr>
          </thead>
          <tbody>
            {data?.map((folder) => (
              <tr key={folder.id}>
                <td className="settings-col-path" title={folder.path}>
                  {folder.path}
                </td>
                <td className="settings-col-status">
                  {folder.accessible === false ? (
                    <span className="panel-error">Not accessible</span>
                  ) : (
                    "OK"
                  )}
                </td>
                <td className="hide-mobile">{formatSpace(folder.free_space)}</td>
                <td className="hide-mobile">{formatSpace(folder.total_space)}</td>
                <td className="settings-col-actions">
                  {deleteConfirmId === folder.id ? (
                    <span>
                      <button
                        className="btn btn--danger"
                        onClick={() => deleteMutation.mutate(folder.id)}
                      >
                        Confirm
                      </button>{" "}
                        <button className="btn btn--ghost" onClick={() => setDeleteConfirmId(null)}>
                        Cancel
                      </button>
                    </span>
                  ) : (
                    <button
                      className="btn btn--danger"
                      onClick={() => setDeleteConfirmId(folder.id)}
                      disabled={deleteMutation.isPending}
                    >
                      Remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {data && data.length === 0 && (
              <tr>
                <td colSpan={5} className="panel-off">
                  No root folders yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {!compact && !isPending && !isError && data && data.length === 0 && (
          <p className="help-text">
            Moving from Radarr or Sonarr? <Link to="/settings/migrate" className="link">Import them</Link>
          </p>
        )}
        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load root folders.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}
        {adding && (
          <AddRootFolderForm
            error={addError}
            missingPath={missingPath}
            onSubmit={(body) => addMutation.mutate(body)}
            isPending={addMutation.isPending}
          />
        )}
        {deleteError && (
          <p className="panel-error mt-2">{deleteError}</p>
        )}
        {!adding && data && (
          <button className="btn settings-add-btn" onClick={() => setAdding(true)}>
            Add root folder
          </button>
        )}
      </div>
    </section>
  );
}

function AddRootFolderForm({
  error,
  missingPath,
  onSubmit,
  isPending,
}: {
  error: ApiError | null;
  missingPath: string | null;
  onSubmit: (body: { path: string; create?: boolean }) => void;
  isPending: boolean;
}) {
  const [path, setPath] = useState("");
  const trimmed = path.trim();
  const isFolderMissing = error?.code === "folder_missing";
  const showCreate = isFolderMissing && missingPath !== null && trimmed === missingPath;

  return (
    <form
      className="settings-add-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (trimmed) onSubmit({ path: trimmed });
      }}
    >
      <input
        type="text"
        value={path}
        onChange={(e) => setPath(e.target.value)}
        placeholder="/path/to/folder"
        autoComplete="off"
        className="settings-field"
      />
      <div className="form-actions">
        <button type="submit" className="btn btn--primary" disabled={isPending}>
          Add
        </button>
      </div>
      {isFolderMissing ? (
        showCreate && (
          <p className="mt-1">
            This folder doesn&apos;t exist yet.{" "}
            <button
              type="button"
              className="btn"
              disabled={isPending}
              onClick={() => onSubmit({ path: trimmed, create: true })}
            >
              Create and add
            </button>
          </p>
        )
      ) : (
        error && <p className="panel-error mt-1">{error.message}</p>
      )}
    </form>
  );
}
