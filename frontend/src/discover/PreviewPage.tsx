import { useState } from "react";
import { useParams, Link } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { usePageUser } from "../session";
import { usePageTitle } from "../shell/PageTitle";
import StageCell from "../home/StageCell";
import type { TitleSeason } from "./useDiscover";
import { useTitlePreview } from "./useDiscover";
import { canRequest } from "../roles";
import { countryName } from "../countryName";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";
import TitleFacts from "../extras/TitleFacts";
import TitleExtras from "../extras/TitleExtras";

function Header({ title }: { title: { name: string; year: number | null; type: "movie" | "series"; tmdb_id: number; poster_path: string | null; overview: string; origin_country: string | null } }) {
  return (
    <div className="title-header">
      {title.poster_path ? (
        <img
          src={`https://image.tmdb.org/t/p/w342${title.poster_path}`}
          alt={`Poster for ${title.name}`}
          loading="lazy"
          className="title-poster"
        />
      ) : (
        <div className="title-poster-fallback">{title.name.charAt(0).toUpperCase()}</div>
      )}
      <div className="title-text">
        <h2 className="title-name">{title.name}</h2>
        <p className="mute">
          {[
            title.year != null ? String(title.year) : null,
            title.type === "movie" ? "Movie" : "Series",
            title.origin_country ? countryName(title.origin_country) : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
        <TitleFacts type={title.type} tmdbId={title.tmdb_id} />
        <p className="mt-1">{title.overview}</p>
      </div>
    </div>
  );
}

function useRequestTitle(tmdbId: number, type: string) {
  const queryClient = useQueryClient();
  const pageUser = usePageUser();
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: ({ body, pageUser }: { body: Record<string, unknown>; pageUser: number | null }) =>
      fetchApi("/api/v1/requests", {
        method: "POST",
        body: JSON.stringify(body),
      }, pageUser) as Promise<{ request: unknown; already_available: boolean }>,
    onSuccess: (data) => {
      const available = data.already_available || (data as { request: { status: string } }).request?.status === "available";
      setSuccessMsg(available ? "Already available to watch." : "Requested. You'll get it when it's ready.");
      queryClient.invalidateQueries({ queryKey: ["discover"] });
      queryClient.invalidateQueries({ queryKey: ["discover-title"] });
      queryClient.invalidateQueries({ queryKey: ["requests"] });
    },
    onError: (err) => {
      setErrorMsg(err instanceof ApiError ? err.message : "Request failed.");
    },
  });

  const send = (body: Record<string, unknown>) => {
    setErrorMsg(null);
    mutation.mutate({ body, pageUser });
  };

  return { mutation, errorMsg, successMsg, send };
}

function MovieRequest({
  tmdbId,
  onDone,
}: {
  tmdbId: number;
  onDone: () => void;
}) {
  const { mutation, errorMsg, successMsg, send } = useRequestTitle(tmdbId, "movie");

  if (successMsg) {
    return <p className="panel-body">{successMsg}</p>;
  }

  return (
    <div className="panel-body">
      {errorMsg && <p className="text-danger text-sm mb-3">{errorMsg}</p>}
      <button
        className="btn btn--primary"
        onClick={() => send({ tmdb_id: tmdbId, type: "movie" })}
        disabled={mutation.isPending}
      >
        {mutation.isPending ? "Requesting…" : "Request"}
      </button>
    </div>
  );
}

function SeasonPicker({
  tmdbId,
  seasons,
}: {
  tmdbId: number;
  seasons: TitleSeason[];
}) {
  const [checked, setChecked] = useState<Set<number>>(
    new Set(seasons.filter((s) => s.season_number > 0).map((s) => s.season_number)),
  );
  const { mutation, errorMsg, successMsg, send } = useRequestTitle(tmdbId, "series");

  const toggle = (num: number) => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(num)) next.delete(num);
      else next.add(num);
      return next;
    });
  };

  const hasAnyChecked = checked.size > 0;

  if (successMsg) {
    return <p className="panel-body">{successMsg}</p>;
  }

  return (
    <div className="panel-body">
    <fieldset className="m-0 min-w-0 border-0 p-0">
      <legend className="mb-3">Select seasons</legend>
      {seasons.map((s) => (
        <label key={s.season_number} className="block mb-2">
          <input
            type="checkbox"
            checked={checked.has(s.season_number)}
            onChange={() => toggle(s.season_number)}
            className="mr-2"
          />
          {s.name} ({s.episode_count} episodes)
        </label>
      ))}
      {errorMsg && <p className="text-danger text-sm mt-3">{errorMsg}</p>}
      <button
        className="btn btn--primary mt-4"
        onClick={() => {
          const allNonZeroChecked = seasons.filter((s) => s.season_number > 0).every((s) => checked.has(s.season_number));
          const hasSpecials = checked.has(0);
          const body: Record<string, unknown> = { tmdb_id: tmdbId, type: "series" };
          if (!(allNonZeroChecked && !hasSpecials)) {
            body.seasons = [...checked].sort((a, b) => a - b);
          }
          send(body);
        }}
        disabled={!hasAnyChecked || mutation.isPending}
      >
        {mutation.isPending ? "Requesting…" : "Request"}
      </button>
    </fieldset>
    </div>
  );
}

export default function PreviewPage({ role }: { role?: string | null }) {
  const { type, tmdbId } = useParams<{ type: string; tmdbId: string }>();
  const tmdbIdNum = tmdbId ? Number(tmdbId) : 0;

  const query = useTitlePreview(type ?? "", tmdbIdNum);

  if (type !== "movie" && type !== "series") {
    return <p>Page not found.</p>;
  }

  usePageTitle(query.data?.name);

  if (query.isLoading) {
    return <p className="panel-off">Loading…</p>;
  }

  if (!query.data) {
    if (isTmdbKeyMissing(query.error)) {
      return (
        <div>
          <TmdbKeyNeeded role={role} />
        </div>
      );
    }
    return (
      <div>
        <p className="panel-error">
          Couldn't load this title.{" "}
          <button
            className="retry-btn"
            onClick={() => query.refetch()}
          >
            Retry
          </button>
        </p>
      </div>
    );
  }

  const data = query.data;

  return (
    <div>
      <Link to="/discover" className="text-sm underline">Back to Discover</Link>
      <Header title={data} />

      {data.in_library ? (
        <section className="panel mt-6">
          <h2>Library</h2>
          <div className="panel-body flex flex-wrap items-center gap-3">
            <StageCell stage={data.in_library.stage} />
            <Link to={`/titles/${data.in_library.title_id}`} className="underline">
              Open in library
            </Link>
          </div>
        </section>
      ) : data.requested ? (
        <p className="mute mt-6">Requested</p>
      ) : canRequest(role) ? (
        <section className="panel mt-6">
          <h2>Request</h2>
          {data.type === "movie" ? (
            <MovieRequest
              tmdbId={data.tmdb_id}
              onDone={() => {}}
            />
          ) : (
            <SeasonPicker
              tmdbId={data.tmdb_id}
              seasons={data.seasons}
            />
          )}
        </section>
      ) : null}
      <TitleExtras type={data.type} tmdbId={data.tmdb_id} showLoading={false} />
    </div>
  );
}
