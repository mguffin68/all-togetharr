import { Link } from "react-router";
import { useRootFolders } from "./useRootFolders";
import { formatSize } from "../format";

function lastSegment(path: string): string {
  const parts = path.split("/").filter(Boolean);
  return parts[parts.length - 1] || path;
}

export default function DiskPanel({ role }: { role?: string | null }) {
  const { data, isPending, isError, refetch } = useRootFolders({
    enabled: role === "admin",
  });

  if (role !== "admin") {
    return null;
  }

  if (isPending) {
    return (
      <section className="panel disk panel-home-disk">
        <h2>
          Disk
          <small>Root folders</small>
        </h2>
        {Array.from({ length: 2 }).map((_, i) => (
          <div key={i} className="disk-row">
            <span className="disk-label skeleton" />
            <div className="meter">
              <i className="skeleton" />
            </div>
            <span className="disk-status skeleton" />
          </div>
        ))}
      </section>
    );
  }

  if (isError) {
    return (
      <section className="panel disk panel-home-disk">
        <h2>
          Disk
          <small>Root folders</small>
        </h2>
        <p className="panel-error">
          Couldn&apos;t load root folders.{" "}
          <button className="retry-btn" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      </section>
    );
  }

  if (!data || data.length === 0) {
    return (
      <section className="panel disk panel-home-disk">
        <h2>
          Disk
          <small>Root folders</small>
        </h2>
        <p className="panel-off">
          No root folders yet.{" "}
          {role === "admin" && (
            <Link to="/settings/media" className="link">
              Add a root folder
            </Link>
          )}
        </p>
      </section>
    );
  }

  return (
    <section className="panel disk panel-home-disk">
      <h2>
        Disk
        <small>Root folders</small>
      </h2>
      {data.map((folder) => {
        const total = folder.total_space ?? 0;
        const free = folder.free_space ?? 0;
        const pctFree = total > 0 ? (free / total) * 100 : 100;
        const isHot = total > 0 && pctFree < 10;

        return (
          <div key={folder.path} className="disk-row">
            <span
              className="disk-label"
              title={folder.path}
            >
              {lastSegment(folder.path)}
            </span>
            {folder.accessible === false ? (
              <span className="disk-status disk-hot disk-unreachable">
                Not reachable
              </span>
            ) : folder.free_space === null || folder.total_space === null ? (
              <span className="disk-status disk-unknown">
                Unknown
              </span>
            ) : (
              <>
                <div className={`meter${isHot ? " hot" : ""}`}>
                  <i
                    className="meter-fill"
                    style={{ width: `${total === 0 ? 100 : ((total - free) / total) * 100}%` }}
                  />
                </div>
                <span
                  className={`disk-status${isHot ? " disk-hot" : ""}`}
                >
                  {formatSize(free)} free
                </span>
              </>
            )}
          </div>
        );
      })}
    </section>
  );
}
