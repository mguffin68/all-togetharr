import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";

type CustomDefinition = {
  file: string;
  id: string | null;
  name: string | null;
  error: string | null;
  shadows: boolean;
};

type CustomListResponse = { items: CustomDefinition[] };
type CustomFileResponse = { file: string; yaml: string };
type CustomAddedResponse = { file: string; id: string; name: string; custom: true };

const LIST_KEY = ["custom-definitions"];
const INDEXER_KEY = ["indexer-definitions"];
const PREFIX = "custom definition: ";

function splitDetail(message: string): { path: string | null; text: string } {
  const stripped = message.startsWith(PREFIX) ? message.slice(PREFIX.length) : message;
  const match = stripped.match(/^([A-Za-z0-9_.-]+): ([^\n]*)$/);
  if (match) return { path: match[1], text: match[2] };
  return { path: null, text: stripped };
}

function DetailError({ message }: { message: string }) {
  const { path, text } = splitDetail(message);
  return (
    <p
      id="custom-def-error"
      className="panel-error"
      role="alert"
      style={path ? undefined : { whiteSpace: "pre-wrap" }}
    >
      {path ? (
        <>
          Field <code>{path}</code>: {text}
        </>
      ) : (
        text
      )}
    </p>
  );
}

export default function CustomDefinitionDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [source, setSource] = useState<"yaml" | "url">("yaml");
  const [yaml, setYaml] = useState("");
  const [url, setUrl] = useState("");
  const [addedName, setAddedName] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [confirmFile, setConfirmFile] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const listQuery = useQuery<CustomListResponse>({
    queryKey: LIST_KEY,
    queryFn: async () =>
      (await fetchApi("/api/v1/indexer-definitions/custom")) as CustomListResponse,
  });

  const addMutation = useMutation<CustomAddedResponse, ApiError, { yaml?: string; url?: string }>({
    mutationFn: async (body) =>
      (await fetchApi("/api/v1/indexer-definitions/custom", {
        method: "POST",
        body: JSON.stringify(body),
      })) as CustomAddedResponse,
    onSuccess: (data) => {
      setAddedName(data.name ?? data.file);
      setErrorDetail(null);
      setYaml("");
      setUrl("");
      queryClient.invalidateQueries({ queryKey: LIST_KEY });
      queryClient.invalidateQueries({ queryKey: INDEXER_KEY });
    },
    onError: (error) => {
      setAddedName(null);
      setErrorDetail(error instanceof ApiError ? error.message : String(error));
    },
  });

  const editMutation = useMutation<CustomFileResponse, ApiError, string>({
    mutationFn: async (file) =>
      (await fetchApi(
        `/api/v1/indexer-definitions/custom/${encodeURIComponent(file)}`,
      )) as CustomFileResponse,
    onSuccess: (data) => {
      setSource("yaml");
      setYaml(data.yaml);
      setErrorDetail(null);
      setAddedName(null);
      setListError(null);
    },
    onError: (error) => {
      setListError(error instanceof ApiError ? error.message : String(error));
    },
  });

  const deleteMutation = useMutation<null, ApiError, string>({
    mutationFn: async (file) =>
      (await fetchApi(
        `/api/v1/indexer-definitions/custom/${encodeURIComponent(file)}`,
        { method: "DELETE" },
      )) as null,
    onSuccess: () => {
      setConfirmFile(null);
      setListError(null);
      queryClient.invalidateQueries({ queryKey: LIST_KEY });
      queryClient.invalidateQueries({ queryKey: INDEXER_KEY });
    },
    onError: (error) => {
      setConfirmFile(null);
      setListError(error instanceof ApiError ? error.message : String(error));
    },
  });

  const changeActive = (value: string) => {
    setErrorDetail(null);
    setAddedName(null);
    if (source === "yaml") setYaml(value);
    else setUrl(value);
  };

  const switchSource = (next: "yaml" | "url") => {
    setSource(next);
    setErrorDetail(null);
    setAddedName(null);
  };

  const activeValue = source === "yaml" ? yaml : url;
  const addDisabled = activeValue.trim().length === 0 || addMutation.isPending;

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (addDisabled) return;
    if (source === "yaml") {
      addMutation.mutate({ yaml });
    } else {
      addMutation.mutate({ url: url.trim() });
    }
  };

  const overlayClick = (event: React.MouseEvent<HTMLDivElement>) => {
    if (event.target === event.currentTarget) onClose();
  };

  const invalidProps: React.AriaAttributes = errorDetail
    ? { "aria-invalid": true, "aria-describedby": "custom-def-error" }
    : {};

  return (
    <div className="remove-dialog-overlay custom-def-overlay" role="presentation" onClick={overlayClick}>
      <div
        className="remove-dialog custom-def-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="custom-def-title"
      >
        <h3 id="custom-def-title">Custom definitions</h3>

        <form onSubmit={submit} className="settings-stack">
          <div className="form-row">
            <label htmlFor="custom-def-source-yaml">
              <input
                id="custom-def-source-yaml"
                type="radio"
                name="source"
                value="yaml"
                checked={source === "yaml"}
                onChange={() => switchSource("yaml")}
              />{" "}
              Paste YAML
            </label>
            <label htmlFor="custom-def-source-url">
              <input
                id="custom-def-source-url"
                type="radio"
                name="source"
                value="url"
                checked={source === "url"}
                onChange={() => switchSource("url")}
              />{" "}
              From URL
            </label>
          </div>

          {source === "yaml" ? (
            <div className="form-row">
              <label htmlFor="custom-def-yaml">Definition YAML</label>
              <textarea
                id="custom-def-yaml"
                rows={14}
                spellCheck={false}
                value={yaml}
                onChange={(event) => changeActive(event.target.value)}
                {...invalidProps}
              />
            </div>
          ) : (
            <div className="form-row">
              <label htmlFor="custom-def-url">Definition URL</label>
              <input
                id="custom-def-url"
                type="url"
                value={url}
                onChange={(event) => changeActive(event.target.value)}
                {...invalidProps}
              />
            </div>
          )}

          {errorDetail && <DetailError message={errorDetail} />}
          {addedName && (
            <p className="help-text" role="status">
              Added {addedName}.
            </p>
          )}

          <button type="submit" className="btn btn--primary" disabled={addDisabled}>
            {addMutation.isPending ? "Adding…" : "Add"}
          </button>
        </form>

        <section className="custom-def-list" aria-labelledby="custom-def-list-title">
          <h4 id="custom-def-list-title">Your definitions</h4>
          {listError && (
            <p className="panel-error" role="alert">
              {listError}
            </p>
          )}
          {listQuery.isLoading && <span className="skeleton" />}
        {listQuery.isError && (
          <>
            <p className="panel-error" role="alert">
              Couldn't load your custom definitions.
            </p>
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() => listQuery.refetch()}
            >
              Retry
            </button>
          </>
        )}
          {listQuery.isSuccess &&
            (listQuery.data.items.length === 0 ? (
              <p className="help-text">No custom definitions yet.</p>
            ) : (
              <ul>
                {listQuery.data.items.map((item) => {
                  const label = item.name ?? item.file;
                  return (
                    <li key={item.file}>
                      {item.name === null ? (
                        <strong>{item.file}</strong>
                      ) : (
                        <>
                          <strong>{item.name}</strong>{" "}
                          <span className="help-text">{item.file}</span>
                        </>
                      )}
                      {item.shadows && (
                        <span className="tag tag--info">Replaces the catalogue version</span>
                      )}
                      {item.error && (
                        <p className="panel-error">This file doesn't load: {item.error}</p>
                      )}{" "}
                      {confirmFile === item.file ? (
                        <>
                          <span>Delete {label}?</span>{" "}
                          <button
                            type="button"
                            className="btn btn--danger"
                            aria-label={`Confirm delete ${label}`}
                            disabled={deleteMutation.isPending}
                            onClick={() => deleteMutation.mutate(item.file)}
                          >
                            Confirm
                          </button>{" "}
                          <button
                            type="button"
                            className="btn btn--ghost"
                            aria-label={`Cancel delete ${label}`}
                            onClick={() => setConfirmFile(null)}
                          >
                            Cancel
                          </button>
                        </>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="btn btn--ghost"
                            aria-label={`Edit ${label}`}
                            disabled={editMutation.isPending}
                            onClick={() => editMutation.mutate(item.file)}
                          >
                            Edit
                          </button>{" "}
                          <button
                            type="button"
                            className="btn btn--danger"
                            aria-label={`Delete ${label}`}
                            onClick={() => setConfirmFile(item.file)}
                          >
                            Delete
                          </button>
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            ))}
        </section>

        <button type="button" className="btn btn--ghost" onClick={onClose}>
          Close
        </button>
      </div>
    </div>
  );
}
