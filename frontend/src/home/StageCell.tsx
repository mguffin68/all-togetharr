import { useRef, useEffect, useState } from "react";
import { STAGE_COLORS, stageLabel, type Stage } from "./stage";

interface StageCellProps {
  stage: Stage;
  label?: string;
}

export default function StageCell({ stage, label }: StageCellProps) {
  const prevStage = useRef<Stage | undefined>(undefined);
  const [flipping, setFlipping] = useState(false);

  useEffect(() => {
    const prev = prevStage.current;
    if (prev !== undefined && prev !== stage) {
      setFlipping(true);
    }
    prevStage.current = stage;
  }, [stage]);

  return (
    <span className={`flap ${STAGE_COLORS[stage]}`}>
      <span
        key={stage}
        className={`flap-inner${flipping ? " flip" : ""}`}
        onAnimationEnd={() => setFlipping(false)}
      >
        <b>{stageLabel(stage, label)}</b>
      </span>
      <span className="sr-only" aria-live="polite">
        {flipping ? stageLabel(stage, label) : ""}
      </span>
    </span>
  );
}
