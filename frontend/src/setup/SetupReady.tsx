import { useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import SetupFrame, { type SetupRailItem } from "./SetupFrame";
import { useSetupSteps, type SetupStepId } from "./useSetupSteps";
import { useSetupState } from "./useSetupState";

const STEP_QUERY_KEYS: string[][] = [
  ["settings", "tmdb.api_key"],
  ["download-client"],
  ["indexers"],
  ["root-folders"],
  ["media-server", "servers"],
];

const SAVE_FAILED = "Couldn't save. Try again.";
const STEPS_FAILED = "Couldn't load the setup steps.";

function railItems(
  steps: Array<{ id: SetupStepId; title: string; required: boolean; done: boolean }>,
): SetupRailItem[] {
  return [
    { label: "Admin account", state: "Done" },
    ...steps.map((step) => ({
      label: step.title,
      to: `/setup/${step.id}`,
      state: step.done ? "Done" : step.required ? undefined : "Optional",
    })),
  ];
}

export default function SetupReady({
  onLogout,
  onLeaveSetup,
}: {
  onLogout?: () => void;
  onLeaveSetup?: (path: string) => void;
}) {
  const stepsQuery = useSetupSteps();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const pendingNavRef = useRef<string | null>(null);
  const savingRef = useRef(false);
  const signedOutRef = useRef(false);

  const save = useSetupState();

  const signOut = () => {
    signedOutRef.current = true;
    pendingNavRef.current = null;
    onLogout?.();
  };

  const headingRef = useRef<HTMLHeadingElement>(null);
  const stepsUnavailable = stepsQuery.isError && !stepsQuery.hasData;

  useEffect(() => {
    if (!stepsQuery.isPending && !stepsUnavailable) {
      headingRef.current?.focus();
    }
  }, [stepsQuery.isPending, stepsUnavailable]);

  const leave = (path: string) => {
    if (savingRef.current || save.isPending) return;
    savingRef.current = true;
    pendingNavRef.current = path;
    save.mutate(stepsQuery.allRequiredDone ? "done" : "checklist", {
      onSuccess: (data) => {
        savingRef.current = false;
        const target = pendingNavRef.current;
        pendingNavRef.current = null;
        if (signedOutRef.current || !target) return;
        if (data?.state !== "checklist" && data?.state !== "done") return;
        if (onLeaveSetup) onLeaveSetup(target);
        else navigate(target);
      },
      onError: () => {
        savingRef.current = false;
        pendingNavRef.current = null;
      },
    });
  };

  const linkClick = (path: string) => (event: React.MouseEvent<HTMLAnchorElement>) => {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    event.preventDefault();
    leave(path);
  };

  const retrySteps = () => {
    for (const key of STEP_QUERY_KEYS) {
      void queryClient.invalidateQueries({ queryKey: key });
    }
  };

  const actions = (
    <button
      type="button"
      className="shell-btn shell-btn--ghost"
      onClick={signOut}
    >
      Sign out
    </button>
  );

  const rail = railItems(stepsQuery.steps);

  if (stepsQuery.isPending) {
    return (
      <SetupFrame title="Set up All-Togetharr" steps={rail} actions={actions}>
        {null}
      </SetupFrame>
    );
  }

  if (stepsUnavailable) {
    return (
      <SetupFrame title="Set up All-Togetharr" steps={rail} actions={actions}>
        {save.isError && (
          <p role="alert" className="setup-save-error">
            {SAVE_FAILED}
          </p>
        )}
        <section className="panel settings-panel setup-steps-error">
          <div className="panel-body">
            <p>{STEPS_FAILED}</p>
            <button type="button" className="btn" onClick={retrySteps}>
              Retry
            </button>
            <button type="button" className="btn" onClick={() => leave("/")}>
              Go to Home
            </button>
          </div>
        </section>
      </SetupFrame>
    );
  }

  const allDone = stepsQuery.allRequiredDone;
  const missingTitles = stepsQuery.steps
    .filter((step) => step.required && !step.done)
    .map((step) => step.title);

  return (
    <SetupFrame title="Set up All-Togetharr" steps={rail} actions={actions}>
      {save.isError && (
        <p role="alert" className="setup-save-error">
          {SAVE_FAILED}
        </p>
      )}
      <div className="setup-ready">
        {allDone ? (
          <section
            className="panel settings-panel setup-ready-panel"
            aria-labelledby="setup-ready-heading"
          >
            <h2
              className="panel-head"
              id="setup-ready-heading"
              ref={headingRef}
              tabIndex={-1}
            >
              All set
            </h2>
            <div className="panel-body">
              <p className="setup-ready-text">
                TMDB, downloads, indexers and folders are connected. Time for the first arrival.
              </p>
              <div className="setup-ready-actions">
                <Link
                  to="/movies/add"
                  className="btn btn--primary"
                  onClick={linkClick("/movies/add")}
                >
                  Add your first movie
                </Link>
                <button type="button" className="btn" onClick={() => leave("/")}>
                  Go to Home
                </button>
              </div>
            </div>
          </section>
        ) : (
          <section
            className="panel settings-panel setup-ready-panel"
            aria-labelledby="setup-ready-heading"
          >
            <h2
              className="panel-head"
              id="setup-ready-heading"
              ref={headingRef}
              tabIndex={-1}
            >
              Almost there
            </h2>
            <div className="panel-body">
              <p className="setup-ready-text">
                Still to do: {missingTitles.join(", ")}.
              </p>
              <p className="setup-ready-text">They wait for you on Home.</p>
              <div className="setup-ready-actions">
                <button type="button" className="btn btn--primary" onClick={() => leave("/")}>
                  Go to Home
                </button>
              </div>
            </div>
          </section>
        )}
        <div className="setup-ready-footer">
          <p>
            Already have movies or series on disk?{" "}
            <Link to="/movies/import" className="link" onClick={linkClick("/movies/import")}>
              Import movies
            </Link>{" "}
            ·{" "}
            <Link to="/series/import" className="link" onClick={linkClick("/series/import")}>
              Import series
            </Link>
          </p>
          <p>Later, in Settings: Users, Requests, Notifications.</p>
        </div>
      </div>
    </SetupFrame>
  );
}
