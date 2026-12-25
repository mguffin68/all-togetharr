import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

interface FeedData {
  path: string;
}

export default function SubscribePanel({ role }: { role?: string | null }) {
  const queryClient = useQueryClient();
  const [statusText, setStatusText] = useState("");
  const [confirmRegenerate, setConfirmRegenerate] = useState(false);

  const {
    data: feed,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["calendar-feed"],
    queryFn: () => fetchApi("/api/v1/calendar/feed") as Promise<FeedData>,
    enabled: role === "manager" || role === "admin",
  });

  const rotateMut = useMutation({
    mutationFn: () => fetchApi("/api/v1/calendar/feed/rotate", { method: "POST" }) as Promise<FeedData>,
    onSuccess: (data) => {
      queryClient.setQueryData(["calendar-feed"], data);
      setStatusText("New address created. Update your calendar apps.");
    },
  });

  const feedUrl = feed ? window.location.origin + feed.path : "";

  async function handleCopy() {
    setStatusText("");
    const clipboard = navigator.clipboard;
    if (clipboard && typeof clipboard.writeText === "function") {
      try {
        await clipboard.writeText(feedUrl);
        setStatusText("Copied.");
      } catch {
        setStatusText("Select the address and copy it.");
      }
    } else {
      setStatusText("Select the address and copy it.");
    }
  }

  function handleRegenerate() {
    setConfirmRegenerate(false);
    setStatusText("");
    rotateMut.reset();
    rotateMut.mutate();
  }

  if (isLoading) {
    return (
      <section className="panel">
        <h2>Subscribe<small>iCal feed</small></h2>
        <p className="panel-off">Loading…</p>
      </section>
    );
  }

  if (isError) {
    return (
      <section className="panel">
        <h2>Subscribe<small>iCal feed</small></h2>
        <p className="panel-error">
          {error instanceof ApiError ? error.message : "Couldn't load the feed address."}{" "}
          <button className="retry-btn" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      </section>
    );
  }

  if (!feed) {
    return null;
  }

  return (
    <section className="panel">
      <h2>Subscribe<small>iCal feed</small></h2>
      <div className="calendar-subscribe">
        <p className="mute">
          Add this address to Google Calendar, Apple Calendar or Outlook to see what airs.
          Anyone with the link can read the calendar.
        </p>
        <div className="calendar-subscribe-row">
          <input
            type="text"
            readOnly
            aria-label="Feed address"
            value={feedUrl}
            onFocus={(e) => e.currentTarget.select()}
          />
          <button
            className="btn"
            onClick={handleCopy}
            disabled={rotateMut.isPending}
          >
            Copy
          </button>
          {(role === "admin") && (
            confirmRegenerate ? (
              <>
                <span className="mute calendar-subscribe-confirm">Regenerate? The old address stops working.</span>{" "}
                <button
                  className="btn btn--danger"
                  onClick={handleRegenerate}
                  disabled={rotateMut.isPending}
                >
                  Confirm
                </button>{" "}
                <button
                  className="btn btn--ghost"
                  onClick={() => setConfirmRegenerate(false)}
                  disabled={rotateMut.isPending}
                >
                  Cancel
                </button>
              </>
            ) : (
              <button
                className="btn btn--danger"
                onClick={() => setConfirmRegenerate(true)}
                disabled={rotateMut.isPending}
              >
                Regenerate
              </button>
            )
          )}
        </div>
        {rotateMut.isError && (
          <p className="panel-error">
            {rotateMut.error instanceof ApiError ? rotateMut.error.message : "Couldn't regenerate the feed address."}
          </p>
        )}
        <p className="mute calendar-subscribe-status" role="status" aria-live="polite">
          {statusText}
        </p>
      </div>
    </section>
  );
}
