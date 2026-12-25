import { Link } from "react-router";
import type { Stage } from "./stage";
import StageCell from "./StageCell";

export interface DepartureRow {
  id: number;
  title: string;
  titleId: number;
  year?: number | null;
  episode?: string | null;
  stage: Stage;
  stageLabel?: string;
  progress: string;
  progressError?: boolean;
  from: string;
  eta: string;
}

interface DepartureTableProps {
  rows: DepartureRow[];
}

export default function DeparturesTable({ rows }: DepartureTableProps) {
  return (
    <table>
      <thead>
        <tr>
          <th className="departures-col-title">Title</th>
          <th style={{ width: "150px" }}>Stage</th>
          <th className="hide-mobile">Progress</th>
          <th style={{ width: "20%" }} className="hide-mobile">From</th>
          <th style={{ width: "84px" }} className="hide-mobile">ETA</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.id}>
            <td className="t">
              {row.episode ? (
                <span className="title-cell">
                  <Link to={`/titles/${row.titleId}`}>{row.title}</Link>
                  <span className="episode-label">{row.episode}</span>
                </span>
              ) : (
                <>
                  <Link to={`/titles/${row.titleId}`}>{row.title}</Link>
                  {row.year ? <i>{row.year}</i> : null}
                </>
              )}
            </td>
            <td>
              <StageCell stage={row.stage} label={row.stageLabel} />
            </td>
            <td className="mute hide-mobile">
              {row.progressError ? <span className="text-(--red)">{row.progress}</span> : row.progress}
            </td>
            <td className="mute hide-mobile">{row.from}</td>
            <td className="mute hide-mobile">{row.eta}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
