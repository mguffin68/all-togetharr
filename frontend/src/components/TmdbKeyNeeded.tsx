import { Link } from "react-router";
import { ApiError } from "../api";

export function isTmdbKeyMissing(error: unknown): boolean {
  return error instanceof ApiError && error.status === 503 && error.code === "not_configured";
}

export default function TmdbKeyNeeded({
  role,
  discover = false,
}: {
  role?: string | null;
  discover?: boolean;
}) {
  const admin = role === "admin";
  const start = discover ? "Discover" : "This";
  return (
    <p className="panel-off">
      {admin ? (
        <>
          {start} needs a TMDB API key. It&apos;s free.{" "}
          <Link to="/settings/media" className="link">Add your TMDB key</Link>
        </>
      ) : (
        <>{start} isn&apos;t set up yet. Ask your admin to add a TMDB API key.</>
      )}
    </p>
  );
}
