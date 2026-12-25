import { useQuery } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { historyEventDetails, historyTypeLabel } from "./historyEvent";

interface HistoryEvent {
  id: number;
  type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

interface HistoryResponse {
  items: HistoryEvent[];
  total: number;
  page: number;
  page_size: number;
}

export default function HistoryPanel({ titleId, embedded = false }: { titleId: string; embedded?: boolean }) {
  const query = useQuery<HistoryResponse>({
    queryKey: ["title-history", titleId],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${titleId}/history`) as Promise<HistoryResponse>,
  });

  const content = (
    <div>
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof ApiError
            ? query.error.message
            : "Couldn't load history."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : query.isPending ? (
        <p className="panel-off">Looking for history…</p>
      ) : !query.data?.items.length ? (
        <p className="panel-off">No history yet.</p>
      ) : (
        <ol className="m-0 list-none">
          {query.data.items.map((event) => {
            const detail = historyEventDetails(event.type, event.payload);
            return (
              <li
                key={event.id}
                className="flex items-baseline justify-between gap-3 border-b border-(--rule) px-3.5 py-2.5 last:border-b-0"
              >
                <span className="flex flex-col">
                  <span className="font-semibold">
                    {historyTypeLabel(event.type)}
                  </span>
                  {detail !== "" && <span className="mute">{detail}</span>}
                </span>
                <span className="mute">{new Date(event.created_at).toLocaleString()}</span>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );

  if (embedded) return content;

  return (
    <section className="panel mt-6" aria-labelledby="history-panel-title">
      <h2 id="history-panel-title">History</h2>
      {content}
    </section>
  );
}
