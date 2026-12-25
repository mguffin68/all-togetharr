import { useEffect, useRef, useState } from "react";
import { Navigate, useNavigate, useParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { fetchApi } from "../api";
import SetupFrame, { type SetupRailItem } from "./SetupFrame";
import SetupReady from "./SetupReady";
import { useSetupSteps, type SetupStepId } from "./useSetupSteps";
import { useSetupState } from "./useSetupState";
import TmdbSection from "../settings/TmdbSection";
import DownloadClientSection, { failureSentence } from "../settings/DownloadClientSection";
import IndexersSection from "../settings/IndexersSection";
import RootFoldersSection from "../settings/RootFoldersSection";
import MediaServerSection from "../settings/MediaServerSection";
import { ProwlarrPanel, RootFoldersPanel } from "../settings/MigrationSection";
import CollapsibleSection from "../components/CollapsibleSection";

const STEP_IDS: SetupStepId[] = [
  "tmdb",
  "download-client",
  "indexers",
  "root-folders",
  "media-server",
];

const STEP_QUERY_KEYS: string[][] = [
  ["settings", "tmdb.api_key"],
  ["download-client"],
  ["indexers"],
  ["root-folders"],
  ["media-server", "servers"],
];

const STEP_CONTENT: Record<
  SetupStepId,
  { number: number; title: string; intro: string; extra?: string; line: string }
> = {
  tmdb: {
    number: 2,
    title: "TMDB key",
    intro: "TMDB supplies the titles, posters and release dates.",
    extra:
      "Coming from Radarr, Sonarr or Prowlarr? Steps 4 and 5 can copy your indexers and root folders.",
    line: "Save a key to continue, or skip this step for now.",
  },
  "download-client": {
    number: 3,
    title: "Download client",
    intro:
      "This is what downloads your files. The built-in engine is already running next to the app if you used the example compose file.",
    line: "Save a download client to continue, or skip this step for now.",
  },
  indexers: {
    number: 4,
    title: "Indexers",
    intro: "Indexers are the sites the app searches for releases. One is enough to start.",
    line: "Add an indexer to continue, or skip this step for now.",
  },
  "root-folders": {
    number: 5,
    title: "Root folders",
    intro:
      "Root folders are where your movies and series end up. Use the path as this container sees it. With the example compose file: /data/media/movies and /data/media/tv.",
    line: "Add a root folder to continue, or skip this step for now.",
  },
  "media-server": {
    number: 6,
    title: "Media server",
    intro: "Optional. Connect Jellyfin or Silo to play titles and keep track of what you watched.",
    line: "Nothing here is needed for your first download.",
  },
};

const TMDB_REJECTED =
  "TMDB rejected this key. Save another key, or skip this step for now.";
const TMDB_UNREACHABLE =
  "Couldn't reach TMDB. Try again, or skip this step for now.";
const SAVE_FAILED = "Couldn't save. Try again.";
const STEPS_FAILED = "Couldn't load the setup steps.";

function isStepId(value: string | undefined): value is SetupStepId {
  return value != null && (STEP_IDS as string[]).includes(value);
}

function railItems(
  steps: Array<{ id: SetupStepId; title: string; required: boolean; done: boolean }>,
  currentId: SetupStepId | null,
): SetupRailItem[] {
  return [
    { label: "Admin account", state: "Done" },
    ...steps.map((step) => ({
      label: step.title,
      to: `/setup/${step.id}`,
      state: step.done ? "Done" : step.required ? undefined : "Optional",
      current: step.id === currentId,
    })),
  ];
}

export default function SetupPage({
  onLogout,
  onLeaveSetup,
}: {
  onLogout?: () => void;
  onLeaveSetup?: (path: string) => void;
}) {
  const { step } = useParams();
  if (step === "ready") {
    return <SetupReady onLogout={onLogout} onLeaveSetup={onLeaveSetup} />;
  }
  return (
    <SetupStepPage step={step} onLogout={onLogout} onLeaveSetup={onLeaveSetup} />
  );
}

function SetupStepPage({
  step,
  onLogout,
  onLeaveSetup,
}: {
  step: string | undefined;
  onLogout?: () => void;
  onLeaveSetup?: (path: string) => void;
}) {
  const stepsQuery = useSetupSteps();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [checking, setChecking] = useState(false);
  const [checkMessage, setCheckMessage] = useState<string | null>(null);
  const attemptRef = useRef(0);
  const checkingRef = useRef(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const pendingNavRef = useRef<string | null>(null);
  const savingRef = useRef(false);
  const signedOutRef = useRef(false);

  const saveState = useSetupState();

  const isIndex = step === undefined;
  const currentId: SetupStepId | null = isStepId(step) ? step : null;
  const unknown = step !== undefined && currentId === null;

  useEffect(() => {
    attemptRef.current += 1;
    checkingRef.current = false;
    setChecking(false);
    setCheckMessage(null);
    if (currentId) {
      headingRef.current?.focus();
    }
    return () => {
      attemptRef.current += 1;
      checkingRef.current = false;
    };
  }, [currentId]);

  if (unknown) {
    return <Navigate to="/setup" replace />;
  }

  const rail = railItems(stepsQuery.steps, currentId);

  const signOut = () => {
    signedOutRef.current = true;
    pendingNavRef.current = null;
    onLogout?.();
  };

  const finishLater = () => {
    if (savingRef.current || saveState.isPending) return;
    savingRef.current = true;
    pendingNavRef.current = "/";
    saveState.mutate("checklist", {
      onSuccess: (data) => {
        savingRef.current = false;
        const path = pendingNavRef.current;
        pendingNavRef.current = null;
        if (signedOutRef.current || !path) return;
        if (data?.state !== "checklist" && data?.state !== "done") return;
        if (onLeaveSetup) onLeaveSetup(path);
        else navigate(path);
      },
      onError: () => {
        savingRef.current = false;
        pendingNavRef.current = null;
      },
    });
  };

  const actions = (
    <>
      <button
        type="button"
        className="shell-btn"
        onClick={finishLater}
        disabled={saveState.isPending}
      >
        Finish later
      </button>
      <button
        type="button"
        className="shell-btn shell-btn--ghost"
        onClick={signOut}
      >
        Sign out
      </button>
    </>
  );

  const saveError = saveState.isError ? (
    <p role="alert" className="setup-save-error">
      {SAVE_FAILED}
    </p>
  ) : null;

  const retrySteps = () => {
    for (const key of STEP_QUERY_KEYS) {
      void queryClient.invalidateQueries({ queryKey: key });
    }
  };

  if (isIndex) {
    if (stepsQuery.isPending) {
      return (
        <SetupFrame title="Set up All-Togetharr" steps={rail} actions={actions}>
          {saveError}
        </SetupFrame>
      );
    }
    if (stepsQuery.isError && !stepsQuery.hasData) {
      return (
        <SetupFrame title="Set up All-Togetharr" steps={rail} actions={actions}>
          {saveError}
          <section className="panel settings-panel setup-steps-error">
            <div className="panel-body">
              <p>{STEPS_FAILED}</p>
              <button type="button" className="btn" onClick={retrySteps}>
                Retry
              </button>
            </div>
          </section>
        </SetupFrame>
      );
    }
    const target = stepsQuery.firstUnfinished
      ? `/setup/${stepsQuery.firstUnfinished}`
      : "/setup/ready";
    return <Navigate to={target} replace />;
  }

  const id = currentId!;
  const meta = STEP_CONTENT[id];
  const stepData = stepsQuery.steps.find((item) => item.id === id)!;
  const stepIndex = STEP_IDS.indexOf(id);
  const nextPath =
    stepIndex < STEP_IDS.length - 1
      ? `/setup/${STEP_IDS[stepIndex + 1]}`
      : "/setup/ready";
  const isMedia = id === "media-server";
  const done = stepData.done;
  const canContinue = isMedia ? true : done;

  const goBack = () => {
    if (stepIndex <= 0) return;
    navigate(`/setup/${STEP_IDS[stepIndex - 1]}`);
  };

  const skip = () => {
    navigate(nextPath);
  };

  const continueStep = async () => {
    if (isMedia) {
      navigate(nextPath);
      return;
    }
    if (!done || checkingRef.current) return;
    if (id === "indexers" || id === "root-folders") {
      navigate(nextPath);
      return;
    }

    checkingRef.current = true;
    setChecking(true);
    setCheckMessage(null);
    const attempt = ++attemptRef.current;

    try {
      if (id === "tmdb") {
        const result = (await fetchApi("/api/v1/settings/tmdb/test", {
          method: "POST",
        })) as { ok: boolean; error?: string };
        if (attempt !== attemptRef.current) return;
        if (result?.ok) {
          navigate(nextPath);
          return;
        }
        setCheckMessage(result?.error === "unauthorized" ? TMDB_REJECTED : TMDB_UNREACHABLE);
      } else {
        const result = (await fetchApi("/api/v1/download-client/test", {
          method: "POST",
        })) as { ok: boolean; error_kind?: string | null };
        if (attempt !== attemptRef.current) return;
        if (result?.ok) {
          navigate(nextPath);
          return;
        }
        const client = queryClient.getQueryData<{ kind?: string } | null>(["download-client"]);
        setCheckMessage(failureSentence(result?.error_kind, client?.kind ?? null));
      }
    } catch {
      if (attempt !== attemptRef.current) return;
      if (id === "tmdb") {
        setCheckMessage(TMDB_UNREACHABLE);
      } else {
        const client = queryClient.getQueryData<{ kind?: string } | null>(["download-client"]);
        setCheckMessage(failureSentence(undefined, client?.kind ?? null));
      }
    } finally {
      if (attempt === attemptRef.current) {
        checkingRef.current = false;
        setChecking(false);
      }
    }
  };

  const renderForm = () => {
    switch (id) {
      case "tmdb":
        return <TmdbSection compact />;
      case "download-client":
        return <DownloadClientSection compact />;
      case "indexers":
        return <IndexersSection compact />;
      case "root-folders":
        return <RootFoldersSection compact />;
      case "media-server":
        return <MediaServerSection />;
    }
  };

  return (
    <SetupFrame title="Set up All-Togetharr" steps={rail} actions={actions}>
      {saveError}
      <section className="setup-step-body" aria-labelledby="setup-step-heading">
        <h2
          id="setup-step-heading"
          ref={headingRef}
          tabIndex={-1}
          className="setup-step-heading"
        >
          Step {meta.number} of 6: {meta.title}
        </h2>
        <p className="setup-step-intro">{meta.intro}</p>
        {meta.extra && <p className="setup-step-extra">{meta.extra}</p>}

        <div className="setup-step-form">{renderForm()}</div>

        {id === "indexers" && (
          <div className="setup-move-panel">
            <CollapsibleSection
              id="setup-prowlarr"
              title="Moving from Prowlarr?"
              headingLevel={3}
              embedded
            >
              <ProwlarrPanel />
            </CollapsibleSection>
          </div>
        )}
        {id === "root-folders" && (
          <div className="setup-move-panel">
            <CollapsibleSection
              id="setup-radarr"
              title="Moving from Radarr or Sonarr?"
              headingLevel={3}
              embedded
            >
              <RootFoldersPanel />
            </CollapsibleSection>
          </div>
        )}

        <div className="setup-step-footer">
          {!done && <p className="setup-step-hint">{meta.line}</p>}
          {checkMessage && (
            <p role="alert" className="setup-step-error">
              {checkMessage}
            </p>
          )}
          <div className="setup-step-actions">
            {meta.number > 2 ? (
              <button type="button" className="btn" onClick={goBack}>
                Back
              </button>
            ) : (
              <span />
            )}
            <div className="setup-step-actions-right">
              {meta.number < 6 && (
                <button type="button" className="btn btn--ghost" onClick={skip}>
                  Skip for now
                </button>
              )}
              <button
                type="button"
                className={`btn${canContinue ? " btn--primary" : ""}`}
                disabled={!canContinue || checking}
                onClick={() => void continueStep()}
              >
                {checking ? "Checking…" : "Continue"}
              </button>
            </div>
          </div>
        </div>
      </section>
    </SetupFrame>
  );
}
