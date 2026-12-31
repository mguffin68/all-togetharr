import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { ApiError, fetchApi } from "../api";
import { currentSession } from "../session";

type PlaybackInfo = {
  playable: boolean;
  reason: string | null;
  stream_url: string | null;
  fallback_url: string | null;
  position_seconds: number;
  runtime_seconds: number | null;
  play_session_id: string | null;
  media_source_id: string | null;
  can_report: boolean;
};

export default function PlayerDialog({
  itemId,
  title,
  onClose,
  serverName = "Jellyfin",
}: {
  itemId: string;
  title: string;
  onClose: () => void;
  serverName?: string;
}) {
  const [info, setInfo] = useState<PlaybackInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needsAccount, setNeedsAccount] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const infoRef = useRef<PlaybackInfo | null>(null);
  const sessionRef = useRef(currentSession());
  const lastReported = useRef(0);
  const started = useRef(false);
  const stopped = useRef(false);

  function report(event: string, seconds: number, isPaused = false) {
    if (sessionRef.current !== currentSession()) return;
    if (!infoRef.current?.can_report) return;
    const body: Record<string, unknown> = {
      position_seconds: Math.max(0, Math.floor(seconds)),
      is_paused: isPaused,
    };
    if (infoRef.current.play_session_id != null) body.play_session_id = infoRef.current.play_session_id;
    if (infoRef.current.media_source_id != null) body.media_source_id = infoRef.current.media_source_id;
    const init: RequestInit = { method: "POST", body: JSON.stringify(body) };
    if (event === "stop") init.keepalive = true;
    void fetchApi(`/api/v1/play/${itemId}/${event}`, init).catch(() => {});
  }

  function stopOnce() {
    if (stopped.current || !infoRef.current) return;
    stopped.current = true;
    report("stop", videoRef.current?.currentTime ?? lastReported.current);
  }

  useEffect(() => {
    closeRef.current?.focus();
    fetchApi(`/api/v1/play/${itemId}/info`, { method: "POST" })
      .then((result) => {
        const loaded = result as PlaybackInfo;
        infoRef.current = loaded;
        setInfo(loaded);
      })
      .catch((err: unknown) => {
        if (err instanceof ApiError) {
          setError(err.message);
          setNeedsAccount(
            err.status === 409 && /^(Link|Reconnect) your .+ account/.test(err.message),
          );
        } else {
          setError("Couldn't start playback.");
        }
      });
    return () => stopOnce();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        stopOnce();
        onClose();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div
      className="player-overlay"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          stopOnce();
          onClose();
        }
      }}
    >
      <div className="player-dialog" role="dialog" aria-modal="true" aria-label={title}>
        <div className="player-head">
          <h3>{title}</h3>
          <button
            ref={closeRef}
            type="button"
            className="btn btn--ghost btn--sm"
            aria-label="Close player"
            onClick={() => {
              stopOnce();
              onClose();
            }}
          >
            Close
          </button>
        </div>
        {error && (
          <p className="panel-error" role="alert">
            {error}
            {needsAccount && (
              <>
                {" "}
                <Link
                  className="link"
                  to="/account"
                  onClick={() => {
                    stopOnce();
                    onClose();
                  }}
                >
                  Account
                </Link>
              </>
            )}
          </p>
        )}
        {!error && !info && <p className="panel-off">Preparing playback…</p>}
        {info && (!info.playable || info.stream_url === null || videoFailed) && (
          <>
            <p className="player-reason">
              {!info.playable
                ? info.reason
                : "This file can't be played in the browser."}
            </p>
            {info.fallback_url && (
              <a className="btn" href={info.fallback_url} target="_blank" rel="noopener noreferrer">
                Open in {serverName}
              </a>
            )}
          </>
        )}
        {info && info.playable && info.stream_url !== null && !videoFailed && (
          <video
            ref={videoRef}
            className="player-video"
            controls
            autoPlay
            playsInline
            src={info.stream_url}
            onLoadedMetadata={() => {
              const v = videoRef.current!;
              const pos = info.position_seconds;
              if (pos > 5 && (info.runtime_seconds == null || pos < info.runtime_seconds - 10)) {
                v.currentTime = pos;
              }
            }}
            onPlaying={() => {
              if (started.current) return;
              started.current = true;
              lastReported.current = videoRef.current?.currentTime ?? 0;
              report("start", lastReported.current);
            }}
            onTimeUpdate={() => {
              const t = videoRef.current?.currentTime ?? 0;
              if (t - lastReported.current >= 10) {
                lastReported.current = t;
                report("progress", t);
              }
            }}
            onPause={() => {
              if (started.current && !stopped.current) {
                report("progress", videoRef.current?.currentTime ?? 0, true);
              }
            }}
            onEnded={() => stopOnce()}
            onError={() => setVideoFailed(true)}
          />
        )}
      </div>
    </div>
  );
}