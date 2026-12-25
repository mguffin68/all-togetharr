import { Link } from "react-router";
import { useRequests } from "../requests/useRequests";
import StageCell from "./StageCell";

export default function RequestsPanel({ title, emptyText }: { title: string; emptyText: string }) {
  const { data, isPending, isError, refetch } = useRequests();

  if (isPending) {
    return (
      <section className="panel panel-home-requests">
        <h2>
          {title}
          <small><Link to="/requests">All requests</Link></small>
        </h2>
        <p className="panel-off">Loading…</p>
      </section>
    );
  }

  if (isError) {
    return (
      <section className="panel panel-home-requests">
        <h2>
          {title}
          <small><Link to="/requests">All requests</Link></small>
        </h2>
        <p className="panel-error">
          Couldn&apos;t load requests.{" "}
          <button className="retry-btn" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      </section>
    );
  }

  const items = (data?.items ?? []).slice(0, 5);

  return (
    <section className="panel panel-home-requests">
      <h2>
        {title}
        <small><Link to="/requests">All requests</Link></small>
      </h2>
      {items.length === 0 ? (
        <p className="panel-off">{emptyText}</p>
      ) : (
        <table>
          <colgroup>
            <col />
            <col className="req-panel-stage" />
          </colgroup>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td className="t">
                  <Link to={`/titles/${item.title_id}`}>{item.name}</Link>
                  {item.year ? <i>{` (${item.year})`}</i> : null}
                </td>
                <td>
                  <StageCell stage={item.stage} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
