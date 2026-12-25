import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { fetchApi } from "../api";
import { useRootFolders } from "../sharedQueries";
import type { TitleItem } from "./types";

export default function RecentlyAddedPanel({ role }: { role?: string | null }) {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["recently-added"],
    queryFn: () =>
      fetchApi(
        "/api/v1/titles?sort=added_at&order=desc&page_size=8",
      ) as Promise<{ items: TitleItem[] }>,
  });
  const foldersQuery = useRootFolders({ enabled: role === "admin" });

  if (isPending) {
    return (
      <section className="panel panel-home-recently-added">
        <h2>
          Recently added
        </h2>
        <div className="posters">
          {Array.from({ length: 8 }).map((_, i) => (
            <figure key={i}>
              <div className="poster skeleton" />
              <figcaption className="skeleton" />
            </figure>
          ))}
        </div>
      </section>
    );
  }

  if (isError) {
    return (
      <section className="panel panel-home-recently-added">
        <h2>
          Recently added
        </h2>
        <p className="panel-error">
          Couldn&apos;t load recently added titles.{" "}
          <button className="retry-btn" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      </section>
    );
  }

  const items = data?.items ?? [];

  if (items.length === 0) {
    const noRootFolders =
      role === "admin" && foldersQuery.isSuccess && foldersQuery.data.length === 0;
    return (
      <section className="panel panel-home-recently-added">
        <h2>
          Recently added
        </h2>
        <p className="panel-off">
          Your library is waiting.{" "}
          {noRootFolders ? (
            <>
              <Link to="/settings/media" className="link">
                Add a root folder
              </Link>{" "}
              first, then your first movie.
            </>
          ) : (
            <Link to="/movies/add" className="link">
              Add your first movie
            </Link>
          )}
        </p>
      </section>
    );
  }

  return (
    <section className="panel panel-home-recently-added">
      <h2>
        Recently added
        <small>Latest 8</small>
      </h2>
      <div className="posters">
        {items.map((item) => (
          <figure key={item.id}>
            <Link to={`/titles/${item.id}`}>
              {item.poster_url ? (
                <img
                  src={item.poster_url}
                  alt=""
                  className="poster"
                  loading="lazy"
                />
              ) : (
                <div className="poster poster-nope">
                  <span>{item.name}</span>
                </div>
              )}
            </Link>
            <figcaption>{item.name}</figcaption>
          </figure>
        ))}
      </div>
    </section>
  );
}
