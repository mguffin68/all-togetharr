import { Link } from "react-router";
import { AlertTriangleIcon, CheckIcon, MinusIcon } from "../components/icons";
import { SOURCE_LINKS } from "./healthLinks";
import type { HealthCheckEntry } from "./useHealthChecks";

const GREY_LABELS: Record<string, string> = {
  not_set_up: "Not set up",
  not_needed: "Not needed",
  not_checked: "Not checked",
};

export default function HealthCheckRow({
  check,
  isAdmin,
}: {
  check: HealthCheckEntry;
  isAdmin: boolean;
}) {
  const isProblem = check.status === "error" || check.status === "warning";
  const onlyTodo =
    isProblem && check.problems.length > 0 && check.problems.every((p) => p.todo);
  const link = SOURCE_LINKS[check.source];
  return (
    <li
      className={`system-health-row${check.status === "error" && !onlyTodo ? " system-health-row--error" : ""}`}
    >
      <span
        className={`system-health-icon system-health-icon--${onlyTodo ? "not_set_up" : check.status}`}
      >
        {check.status === "passed" ? (
          <CheckIcon size={18} />
        ) : isProblem && !onlyTodo ? (
          <AlertTriangleIcon size={18} />
        ) : (
          <MinusIcon size={18} />
        )}
      </span>
      <div className="system-health-text">
        <div className="system-health-message">{check.name}</div>
        <div className="system-health-fix">{check.description}</div>
        {check.status === "passed" ? (
          <span className="sr-only">Passed</span>
        ) : isProblem ? (
          <>
            {check.problems.map((problem, i) => (
              <div key={i} className="system-health-problem">
                {problem.todo ? (
                  <span className="tag tag--neutral">To do</span>
                ) : (
                  <span className={`issue-tag issue-tag--${problem.level}`}>
                    {problem.level === "error" ? "Error" : "Warning"}
                  </span>
                )}
                <div className="system-health-message">{problem.message}</div>
                <div className="system-health-fix">{problem.fix}</div>
              </div>
            ))}
            {isAdmin && link && (
              <Link to={link} className="link">
                Settings
              </Link>
            )}
          </>
        ) : (
          <>
            <span className="tag tag--neutral system-health-state">{GREY_LABELS[check.status]}</span>
            {check.detail && <div className="system-health-fix">{check.detail}</div>}
          </>
        )}
      </div>
    </li>
  );
}
