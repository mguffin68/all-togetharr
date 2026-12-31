import { createPortal } from "react-dom";
import type { ReactNode } from "react";
import { RailNav, useRailScroll } from "../components/RailNav";
import { useCollapsibleActionsSlot } from "../components/CollapsibleSection";

export default function ExtrasRail({
  label,
  itemCount,
  focusable = false,
  children,
}: {
  label: string;
  itemCount: number;
  focusable?: boolean;
  children: ReactNode;
}) {
  const rail = useRailScroll({ itemCount });
  const actionsSlot = useCollapsibleActionsSlot();

  return (
    <>
      {rail.hasOverflow && actionsSlot
        ? createPortal(
            <RailNav
              label={label}
              backDisabled={rail.atStart}
              forwardDisabled={rail.atEnd}
              onBack={() => rail.slide(-1)}
              onForward={() => rail.slide(1)}
            />,
            actionsSlot,
          )
        : null}
      <div
        role="list"
        className="extras-rail"
        aria-label={label}
        ref={rail.railRef}
        onScroll={rail.updateEdges}
        tabIndex={focusable && rail.hasOverflow ? 0 : undefined}
      >
        {children}
      </div>
    </>
  );
}
