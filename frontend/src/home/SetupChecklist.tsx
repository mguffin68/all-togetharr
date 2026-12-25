import { Link } from "react-router";
import { useSetupSteps } from "../setup/useSetupSteps";
import { useSetupState } from "../setup/useSetupState";

const OPTIONAL_STEP = "media-server";

export default function SetupChecklist() {
  const {
    steps,
    isPending,
    isError,
    hasRequiredData,
    requiredDone,
    requiredTotal,
    allRequiredDone,
  } = useSetupSteps();
  const saveState = useSetupState();
  const showError = isError && !hasRequiredData;

  if (isPending) {
    return null;
  }

  return (
    <section className="panel panel-home-setup">
      <h2>
        Finish setting up
        {!showError && (
          <small>
            {allRequiredDone ? "All done" : `${requiredDone} of ${requiredTotal} done`}
          </small>
        )}
      </h2>
      {showError ? (
        <p className="panel-error">Couldn't check the setup.</p>
      ) : (
        steps.map((step) => (
          <div key={step.id} className="warn">
            {step.done ? (
              <span className="tag tag--ok">Done</span>
            ) : (
              <span className="tag tag--neutral">
                {step.id === OPTIONAL_STEP ? "Optional" : "To do"}
              </span>
            )}
            <span className="warn-message">{step.title}</span>
            {!step.done && (
              <Link
                to={`/setup/${step.id}`}
                className="link"
                aria-label={`Set up ${step.title}`}
              >
                Set up
              </Link>
            )}
          </div>
        ))
      )}
      <div className="warn panel-home-setup-footer">
        {!showError && allRequiredDone ? (
          <>
            <span className="warn-message">Setup is complete. Enjoy the ride.</span>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => saveState.mutate("done")}
              disabled={saveState.isPending}
            >
              Close
            </button>
          </>
        ) : (
          <button
            type="button"
            className="btn btn--sm"
            onClick={() => saveState.mutate("done")}
            disabled={saveState.isPending}
          >
            Hide this list
          </button>
        )}
      </div>
      {saveState.isError && (
        <p role="alert" className="panel-error">
          Couldn&apos;t save. Try again.
        </p>
      )}
    </section>
  );
}
