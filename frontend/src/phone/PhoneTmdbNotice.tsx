import { ApiError } from "../api";
import { ExternalLinkIcon } from "../components/icons";
import { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";

export { isTmdbKeyMissing };

const FAILURE_REASONS: Record<string, string> = {
  unauthorized: "TMDB rejected the API key.",
  rate_limited: "TMDB is busy. Try again in a minute.",
  network: "Couldn't reach TMDB.",
  bad_response: "TMDB sent an unexpected answer.",
};

/** Short reason for a known TMDB failure code, or null to keep the server's text. */
export function tmdbFailureText(error: unknown): string | null {
  if (!(error instanceof ApiError) || !error.code) return null;
  return FAILURE_REASONS[error.code] ?? null;
}

export function tmdbKeyText(role: string | null | undefined, discover = false): string {
  const start = discover ? "Discover" : "This";
  return role === "admin"
    ? `${start} needs a TMDB API key. It's free. You add it on the full desktop site.`
    : `${start} isn't set up yet. Ask your admin to add a TMDB API key.`;
}

/** Shared "Add your TMDB key" link for admins on the phone. */
export function PhoneTmdbKeyLink() {
  return (
    <a
      href="/settings/media"
      target="_blank"
      rel="noopener noreferrer"
      className="phone-menu-link"
    >
      <span>Add your TMDB key</span>
      <ExternalLinkIcon size={16} />
    </a>
  );
}

interface PhoneTmdbNoticeProps {
  role?: string | null;
  discover?: boolean;
  onRetry: () => void;
}

export default function PhoneTmdbNotice({
  role,
  discover = false,
  onRetry,
}: PhoneTmdbNoticeProps) {
  return (
    <div className="phone-status-body">
      <p className="phone-lead" role="alert">
        {tmdbKeyText(role, discover)}
      </p>
      {role === "admin" && <PhoneTmdbKeyLink />}
      <button type="button" className="phone-btn phone-btn--ghost" onClick={onRetry}>
        Retry
      </button>
    </div>
  );
}
