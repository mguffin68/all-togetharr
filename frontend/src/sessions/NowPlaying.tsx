import { useState } from "react";
import type { FocusEvent, ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ApiError, fetchApi } from "../api";
import { RailNav, useRailScroll } from "../components/RailNav";
import { isManager } from "../roles";
import { useMediaServerName } from "../mediaServer";

export type SessionKind = "movie" | "episode" | "other";
export type PlayMethod = "direct_play" | "direct_stream" | "transcode";

export interface Session {
  id: string;
  user: string;
  client: string;
  device: string;
  kind: SessionKind;
  title: string;
  position_seconds: number;
  runtime_seconds: number | null;
  paused: boolean;
  play_method: PlayMethod;
  transcode_reasons: string[];
  video_codec: string | null;
  audio_codec: string | null;
}

export interface SessionsResponse {
  configured: boolean;
  items: Session[];
}

export function useSessions() {
  return useQuery<SessionsResponse>({
    queryKey: ["sessions"],
    queryFn: () => fetchApi("/api/v1/sessions") as Promise<SessionsResponse>,
    refetchInterval: 10_000,
  });
}

export function formatClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, "0");
  if (h > 0) {
    return `${h}:${String(m).padStart(2, "0")}:${ss}`;
  }
  return `${m}:${ss}`;
}

export function progressPercent(s: Session): number | null {
  if (s.runtime_seconds === null || s.runtime_seconds <= 0) {
    return null;
  }
  return Math.min(100, Math.round((s.position_seconds / s.runtime_seconds) * 100));
}

export function playMethodLabel(s: Session): string {
  switch (s.play_method) {
    case "direct_play":
      return "Direct play";
    case "direct_stream":
      return "Direct stream";
    case "transcode":
      return "Transcode";
  }
}

export const REASON_TEXT: Record<string, string> = {
  ContainerNotSupported: "Container not supported",
  VideoCodecNotSupported: "Video codec not supported",
  AudioCodecNotSupported: "Audio codec not supported",
  SubtitleCodecNotSupported: "Subtitles need burning in",
  VideoResolutionNotSupported: "Resolution too high",
  VideoBitrateNotSupported: "Video bitrate too high",
  ContainerBitrateExceedsLimit: "Bitrate over the limit",
  AudioChannelsNotSupported: "Too many audio channels",
  VideoRangeTypeNotSupported: "HDR not supported",
};

function errorMessage(error: Error): string {
  return error instanceof ApiError ? error.message : "Couldn't load sessions.";
}

function deviceLabel(s: Session): string {
  return [s.device, s.client].filter(Boolean).join(" · ");
}

function clockText(s: Session): string {
  const base = formatClock(s.position_seconds);
  return s.runtime_seconds !== null
    ? `${base} / ${formatClock(s.runtime_seconds)}`
    : base;
}

function ProgressBar({ percent, label }: { percent: number; label: string }) {
  return (
    <div
      role="progressbar"
      aria-label={`${label} progress`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      className="meter flex-1"
    >
      <i style={{ width: `${percent}%` }} />
    </div>
  );
}

export function SessionsTable() {
  const { data, isPending, error } = useSessions();
  const serverName = useMediaServerName();

  if (isPending) {
    return <p className="panel-off">Loading…</p>;
  }
  if (error) {
    return (
      <p className="panel-error" role="alert">
        {errorMessage(error)}
      </p>
    );
  }
  if (!data.configured) {
    return (
      <p className="panel-off">
        {serverName === null ? "No media server is connected." : `${serverName} isn't connected.`}
      </p>
    );
  }
  if (data.items.length === 0) {
    return <p className="panel-off">Nobody is watching right now.</p>;
  }

  return (
    <table className="settings-table">
      <thead>
        <tr>
          <th className="now-playing-col-user">User</th>
          <th className="now-playing-col-title">Title</th>
          <th className="now-playing-col-device">Device</th>
          <th className="now-playing-col-progress">Progress</th>
          <th className="now-playing-col-playback">Playback</th>
        </tr>
      </thead>
      <tbody>
        {data.items.map((s) => {
          const percent = progressPercent(s);
          return (
            <tr key={s.id}>
              <td>{s.user}</td>
              <td title={s.title}>{s.title}</td>
              <td title={deviceLabel(s)}>{deviceLabel(s)}</td>
              <td>
                {percent !== null && <ProgressBar percent={percent} label={s.title} />}
                <div>
                  {clockText(s)}
                  {s.paused ? " · Paused" : ""}
                </div>
              </td>
              <td className="now-playing-playback">
                {s.play_method === "transcode" ? (
                  <>
                    <span className="issue-tag issue-tag--warning">Transcode</span>
                    {s.transcode_reasons.length > 0 && (
                      <div className="mute">
                        {s.transcode_reasons.map((r) => REASON_TEXT[r] ?? r).join(", ")}
                      </div>
                    )}
                    {(s.video_codec || s.audio_codec) && (
                      <div className="mute">
                        → {s.video_codec ?? "—"} / {s.audio_codec ?? "—"}
                      </div>
                    )}
                  </>
                ) : (
                  playMethodLabel(s)
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export interface ResumeItem {
  id: string;
  kind: SessionKind;
  title: string;
  position_seconds: number;
  runtime_seconds: number | null;
  jellyfin_url: string | null;
  poster_url: string | null;
  next_up?: boolean;
}

export interface WatchingLiveItem extends Session {
  poster_url: string | null;
}

export interface WatchingResponse {
  configured: boolean;
  linked: boolean;
  reconnect?: boolean;
  live_unavailable?: boolean;
  server?: { kind: string; name: string } | null;
  live: WatchingLiveItem[];
  resume: ResumeItem[];
}

export function useWatching() {
  return useQuery<WatchingResponse>({
    queryKey: ["watching"],
    queryFn: () => fetchApi("/api/v1/watching") as Promise<WatchingResponse>,
    refetchInterval: 10_000,
  });
}

export function remainingText(item: ResumeItem): string {
  if (item.next_up === true) {
    return "Next episode";
  }
  if (item.runtime_seconds === null) {
    return `Stopped at ${formatClock(item.position_seconds)}`;
  }
  const minutes = Math.max(1, Math.round((item.runtime_seconds - item.position_seconds) / 60));
  return `${minutes} min left`;
}

function resumePercent(item: ResumeItem): number | null {
  if (item.next_up === true) {
    return null;
  }
  if (item.runtime_seconds === null || item.runtime_seconds <= 0) {
    return null;
  }
  return Math.min(100, Math.round((item.position_seconds / item.runtime_seconds) * 100));
}

const FOCUS_SCROLL_PAD = 14;
const FOCUS_RING_MARGIN = 4;

function isFocusVisible(el: HTMLElement): boolean {
  try {
    return el.matches(":focus-visible");
  } catch {
    return false;
  }
}

function WatchingRail({
  title,
  itemCount,
  children,
}: {
  title: string;
  itemCount: number;
  children: ReactNode;
}) {
  const rail = useRailScroll({ itemCount, snaps: false });

  function handleFocus(e: FocusEvent<HTMLDivElement>) {
    const el = rail.railRef.current;
    const target = e.target;
    if (!el || !(target instanceof HTMLAnchorElement) || !isFocusVisible(target)) {
      return;
    }
    const card = target.closest("figure");
    if (!card || !el.contains(card)) return;
    const railRect = el.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    if (railRect.width <= 0 || cardRect.width <= 0) return;

    const maxScroll = Math.max(0, el.scrollWidth - el.clientWidth);
    let next = el.scrollLeft;
    if (cardRect.left < railRect.left + FOCUS_RING_MARGIN) {
      next = Math.max(
        0,
        el.scrollLeft - (railRect.left - cardRect.left) - FOCUS_SCROLL_PAD,
      );
    } else if (cardRect.right > railRect.right - FOCUS_RING_MARGIN) {
      next = Math.min(
        maxScroll,
        el.scrollLeft + (cardRect.right - railRect.right) + FOCUS_SCROLL_PAD,
      );
    }
    if (next !== el.scrollLeft) {
      el.scrollLeft = next;
      rail.updateEdges();
    }
  }

  return (
    <>
      <div className="watching-sub-head">
        <h3 className="watching-sub">{title}</h3>
        {rail.hasOverflow && (
          <RailNav
            label={title}
            backDisabled={rail.atStart}
            forwardDisabled={rail.atEnd}
            onBack={() => rail.slide(-1)}
            onForward={() => rail.slide(1)}
          />
        )}
      </div>
      <div
        className="posters discover-rail watching-rail"
        ref={rail.railRef}
        onScroll={rail.updateEdges}
        onFocus={handleFocus}
      >
        {children}
      </div>
    </>
  );
}

export function WatchingPanel({ role }: { role?: string | null }) {
  const { data, isPending, error } = useWatching();
  const setupName = useMediaServerName();
  const disconnectedServerName = data?.server?.name ?? setupName;
  const serverName = disconnectedServerName ?? "Jellyfin";
  const reconnect = data?.reconnect === true;
  const liveUnavailable = data?.live_unavailable === true;
  const [failedPosterUrls, setFailedPosterUrls] = useState<ReadonlySet<string>>(new Set());

  const posterNode = (_id: string, posterUrl: string | null, title: string): ReactNode => {
    if (posterUrl !== null && !failedPosterUrls.has(posterUrl)) {
      return (
        <img
          className="poster"
          src={posterUrl}
          alt=""
          loading="lazy"
          onError={() =>
            setFailedPosterUrls((prev) => {
              const next = new Set(prev);
              next.add(posterUrl);
              return next;
            })
          }
        />
      );
    }
    return (
      <div className="poster poster-nope">
        <span>{title}</span>
      </div>
    );
  };

  let body: ReactNode;
  if (isPending) {
    body = <p className="panel-off">Loading…</p>;
  } else if (error) {
    body = (
      <p className="panel-error" role="alert">
        {errorMessage(error)}
      </p>
    );
  } else if (!data.configured) {
    body = (
      <p className="panel-off">
        {disconnectedServerName === null
          ? "No media server is connected."
          : `${disconnectedServerName} isn't connected.`}
        {role === "admin" && (
          <>
            {" "}
            <Link className="link" to="/settings/media-server">Settings</Link>
          </>
        )}
      </p>
    );
  } else {
    const shown = data.live.slice(0, 5);
    const rest = data.live.length - shown.length;
    body = (
      <>
        {data.live.length > 0 && (
          <>
            <WatchingRail title="Now playing" itemCount={shown.length}>
              {shown.map((s) => {
                const percent = progressPercent(s);
                return (
                  <figure className="watching-card" key={s.id}>
                    {posterNode(s.id, s.poster_url, s.title)}
                    {percent !== null ? (
                      <ProgressBar percent={percent} label={s.title} />
                    ) : (
                      <div className="watching-bar-space" aria-hidden="true" />
                    )}
                    <figcaption title={s.title}>{s.title}</figcaption>
                    <p className="watching-meta mute">
                      {s.user} · {playMethodLabel(s)}
                    </p>
                  </figure>
                );
              })}
            </WatchingRail>
            {rest > 0 && <p className="watching-more mute">+{rest} more</p>}
          </>
        )}
        {liveUnavailable && isManager(role) && (
          <p className="panel-off">Now Playing isn&apos;t available right now.</p>
        )}
        {reconnect ? (
          <p className="panel-off">
            Reconnect your {serverName} account to see what you were watching.{" "}
            <Link className="link" to="/account">Account</Link>
          </p>
        ) : !data.linked ? (
          <p className="panel-off">
            Link your {serverName} account to see what you were watching.{" "}
            <Link className="link" to="/account">Account</Link>
          </p>
        ) : data.resume.length > 0 ? (
          <WatchingRail title="Continue watching" itemCount={data.resume.length}>
            {data.resume.map((item) => {
              const percent = resumePercent(item);
              const poster = posterNode(item.id, item.poster_url, item.title);
              return (
                <figure className="watching-card" key={item.id}>
                  {item.jellyfin_url !== null ? (
                    <a
                      href={item.jellyfin_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={
                        item.next_up === true
                          ? `Play ${item.title} in ${serverName}`
                          : `Resume ${item.title} in ${serverName}`
                      }
                    >
                      {poster}
                    </a>
                  ) : (
                    poster
                  )}
                  {percent !== null ? (
                    <ProgressBar percent={percent} label={item.title} />
                  ) : (
                    <div className="watching-bar-space" aria-hidden="true" />
                  )}
                  <figcaption title={item.title}>{item.title}</figcaption>
                  <p className="watching-meta mute">{remainingText(item)}</p>
                </figure>
              );
            })}
          </WatchingRail>
        ) : null}
        {data.linked && !reconnect && data.live.length === 0 && data.resume.length === 0 && (
          <p className="panel-off">Nothing in progress.</p>
        )}
      </>
    );
  }

  const headerLink: ReactNode =
    isPending || error
      ? null
      : !data.configured
        ? role === "admin"
          ? <Link to="/settings/media-server">Set up</Link>
          : null
        : !data.linked
          ? <Link to="/account">Link account</Link>
          : null;

  return (
    <section className="panel panel-home-watching">
      <h2>
        Watching{" "}
        {headerLink && <small>{headerLink}</small>}
      </h2>
      {body}
    </section>
  );
}