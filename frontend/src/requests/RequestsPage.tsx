import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { isManager } from "../roles";
import StageCell from "../home/StageCell";
import { useRequests, type RequestItem } from "./useRequests";

function seasonsText(item: RequestItem): string {
  if (item.type === "movie") return "—";
  if (item.seasons === null) return "All";
  return item.seasons.map((s) => `S${s}`).join(", ");
}

export default function RequestsPage({ role }: { role: string | null }) {
  const query = useRequests();
  const queryClient = useQueryClient();
  const manager = isManager(role);
  const [confirmId, setConfirmId] = useState<number | null>(null);

  const removeMutation = useMutation({
    mutationFn: (id: number) => fetchApi(`/api/v1/requests/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirmId(null);
      queryClient.invalidateQueries({ queryKey: ["requests"] });
    },
  });

  const items = query.data?.items ?? [];
  const colCount = 4 + (manager ? 2 : 0);

  return (
    <section className="panel" aria-labelledby="requests-panel-title">
      <h2 id="requests-panel-title">Requests</h2>
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof ApiError ? query.error.message : "Couldn't load requests."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : (
        <table>
          <thead>
            <tr>
              <th className="req-col-title">Title</th>
              <th className="hide-mobile">Seasons</th>
              <th className="req-col-stage">Stage</th>
              <th className="hide-mobile">Requested</th>
              {manager && <th className="hide-mobile">User</th>}
              {manager && (
                <th className="req-col-actions">
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {query.isPending || items.length === 0 ? (
              <tr>
                <td className="panel-off" colSpan={colCount}>
                  {query.isPending ? "Loading requests…" : "No requests yet."}
                </td>
              </tr>
            ) : (
              items.map((item) => {
                const deleteFailed =
                  removeMutation.isError && removeMutation.variables === item.id;
                const deleteMessage =
                  removeMutation.error instanceof ApiError
                    ? removeMutation.error.message
                    : "Couldn't remove the request.";
                return (
                  <tr key={item.id} aria-label={item.name}>
                    <td className="t">
                      {item.poster_url ? (
                        <img
                          className="req-thumb"
                          src={item.poster_url}
                          alt=""
                        />
                      ) : (
                        <span className="req-thumb req-thumb--empty" aria-hidden="true" />
                      )}
                      <Link to={`/titles/${item.title_id}`}>{item.name}</Link>
                      {item.year ? <i>{` (${item.year})`}</i> : null}
                    </td>
                    <td className="hide-mobile">{seasonsText(item)}</td>
                    <td>
                      <StageCell stage={item.stage} />
                    </td>
                    <td className="hide-mobile">{new Date(item.created_at).toLocaleDateString()}</td>
                    {manager && <td className="hide-mobile">{item.user.name}</td>}
                    {manager && (
                      <td className="req-actions">
                        {confirmId === item.id ? (
                          <span className="req-actions-buttons">
                            <button
                              className="btn btn--danger"
                              onClick={() => removeMutation.mutate(item.id)}
                              disabled={removeMutation.isPending}
                            >
                              Confirm
                            </button>
                            <button
                              className="btn btn--ghost"
                              onClick={() => setConfirmId(null)}
                              disabled={removeMutation.isPending}
                            >
                              Cancel
                            </button>
                          </span>
                        ) : (
                          <button
                            className="btn btn--danger"
                            onClick={() => setConfirmId(item.id)}
                            disabled={removeMutation.isPending}
                          >
                            Remove
                          </button>
                        )}
                        {deleteFailed && <span className="text-(--red)">{deleteMessage}</span>}
                      </td>
                    )}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      )}
    </section>
  );
}
