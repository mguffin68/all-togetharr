import { Link } from "react-router";
import { useHealthChecks } from "../system/useHealthChecks";
import { SOURCE_LINKS } from "../system/healthLinks";

const SETUP_SOURCES = new Set([
  "tmdb",
  "download_client",
  "indexers",
  "root_folders",
]);

export default function NeedsAttentionPanel({
  role,
  hideSetup = false,
}: {
  role?: string | null;
  hideSetup?: boolean;
}) {
  const { data, isPending, isError } = useHealthChecks();

  if (isPending || isError) {
    return null;
  }

  const allItems = data?.items ?? [];
  const items = hideSetup
    ? allItems.filter(
        (item) => !(item.todo === true && SETUP_SOURCES.has(item.source)),
      )
    : allItems;

  if (items.length === 0) {
    return null;
  }

  const shown = items.slice(0, 5);
  const extra = items.length - shown.length;

  return (
    <section className="panel panel-home-needs-attention">
      <h2>Needs attention</h2>
      {shown.map((item, i) => {
        const link = role === "admin" ? SOURCE_LINKS[item.source] : undefined;
        return (
          <div key={i} className="warn">
            {item.todo ? (
              <span className="tag tag--neutral">To do</span>
            ) : (
              <span className={`issue-tag issue-tag--${item.level === "error" ? "error" : "warning"}`}>
                {item.level === "error" ? "Error" : "Warning"}
              </span>
            )}
            <span className="warn-message">{item.message}</span>
            {link && (
              <Link to={link} className="link">
                {item.todo ? "Set up" : "Settings"}
              </Link>
            )}
          </div>
        );
      })}
      {extra > 0 && (
        <div className="warn warn-more">
          <Link to="/system" className="link">
            View all on the System page
          </Link>
          <span className="mute"> and {extra} more</span>
        </div>
      )}
    </section>
  );
}
