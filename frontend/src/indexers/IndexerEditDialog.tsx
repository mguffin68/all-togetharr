import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import IndexerDefinitionForm from "./IndexerDefinitionForm";

type SavedIndexer = {
  id: number;
  name: string;
  kind: string;
  definition_file: string | null;
  url: string | null;
  categories: number[];
  priority: number;
  enabled: boolean;
  query_limit_per_day: number | null;
  grab_limit_per_day: number | null;
  settings: {
    name: string;
    secret: boolean;
    has_value: boolean;
    value: string | null;
  }[];
};

export default function IndexerEditDialog({
  indexerId,
  onSaved,
  onClose,
}: {
  indexerId: number;
  onSaved: () => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const {
    data: indexer,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery<SavedIndexer>({
    queryKey: ["indexer", indexerId],
    queryFn: () =>
      fetchApi(`/api/v1/indexers/${indexerId}`) as Promise<SavedIndexer>,
  });

  if (isLoading) {
    return (
      <section className="panel settings-panel" aria-busy="true">
        <span className="skeleton" />
      </section>
    );
  }

  if (isError || !indexer) {
    const message =
      error instanceof ApiError ? error.message : "Failed to load indexer";
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Edit indexer</h2>
        <div className="panel-body">
          <p className="panel-error" role="alert">
            {message}
          </p>
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => refetch()}
          >
            Retry
          </button>
          <button type="button" className="btn btn--ghost" onClick={onClose}>
            Close
          </button>
        </div>
      </section>
    );
  }

  if (indexer.kind !== "cardigann" || indexer.definition_file === null) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Edit {indexer.name}</h2>
        <div className="panel-body">
          <p className="help-text">
            This is a custom Torznab indexer. Edit it with the Torznab form in
            Settings &gt; Indexers.
          </p>
          <button type="button" className="btn btn--ghost" onClick={onClose}>
            Close
          </button>
        </div>
      </section>
    );
  }

  const handleSaved = () => {
    queryClient.invalidateQueries({ queryKey: ["indexers"] });
    queryClient.invalidateQueries({ queryKey: ["indexer", indexerId] });
    onSaved();
  };

  return (
    <IndexerDefinitionForm
      file={indexer.definition_file}
      indexer={indexer as never}
      onSaved={handleSaved}
      onCancel={onClose}
    />
  );
}
