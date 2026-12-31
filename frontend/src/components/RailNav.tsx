import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

// Snapped rails (Discover) rest at the 14 px snap padding, so edge checks
// allow up to 24 px of slack when overflowing by at least 50 px. Unsnapped
// rails (Watching) rest at exact ends and only need 2 px for rounding. Both
// scale down for small overflows so both arrows can never be disabled at once.
export const RAIL_EDGE_SLACK = 24;
export const RAIL_OVERFLOW_SLACK = 2;
export const RAIL_CARD_STEP_OVERLAP = 140;

function slideStep(el: HTMLElement, snaps: boolean): number {
  const normal = Math.max(
    el.clientWidth - RAIL_CARD_STEP_OVERLAP,
    RAIL_CARD_STEP_OVERLAP,
  );
  if (snaps || el.children.length < 2) return normal;
  const stride =
    el.children[1].getBoundingClientRect().left -
    el.children[0].getBoundingClientRect().left;
  if (stride <= 0 || stride > el.clientWidth) return normal;
  return Math.max(1, Math.floor(normal / stride)) * stride;
}

export function useRailScroll({
  enabled = true,
  itemCount,
  snaps = true,
}: {
  enabled?: boolean;
  itemCount: number;
  snaps?: boolean;
}) {
  const railRef = useRef<HTMLDivElement>(null);
  const [hasOverflow, setHasOverflow] = useState(false);
  const [atStart, setAtStart] = useState(true);
  const [atEnd, setAtEnd] = useState(true);

  const updateEdges = useCallback(() => {
    const el = railRef.current;
    if (!el) return;
    const maxScroll = el.scrollWidth - el.clientWidth;
    if (maxScroll <= RAIL_OVERFLOW_SLACK) {
      setHasOverflow(false);
      setAtStart(true);
      setAtEnd(true);
      return;
    }
    const cap = snaps ? RAIL_EDGE_SLACK : RAIL_OVERFLOW_SLACK;
    const slack = Math.min(
      cap,
      Math.floor((maxScroll - RAIL_OVERFLOW_SLACK) / 2),
    );
    setHasOverflow(true);
    setAtStart(el.scrollLeft <= slack);
    setAtEnd(el.scrollLeft >= maxScroll - slack);
  }, [snaps]);

  useLayoutEffect(() => {
    if (enabled) updateEdges();
  }, [enabled, itemCount, updateEdges]);

  const hasItems = itemCount > 0;
  useEffect(() => {
    if (!enabled) return;
    const el = railRef.current;
    if (!el) return;

    let observer: ResizeObserver | undefined;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(updateEdges);
      observer.observe(el);
    }
    window.addEventListener("resize", updateEdges);
    el.addEventListener("load", updateEdges, true);
    el.addEventListener("error", updateEdges, true);

    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", updateEdges);
      el.removeEventListener("load", updateEdges, true);
      el.removeEventListener("error", updateEdges, true);
    };
  }, [enabled, hasItems, updateEdges]);

  const slide = useCallback(
    (dir: -1 | 1) => {
      const el = railRef.current;
      if (!el) return;
      const step = dir * slideStep(el, snaps);
      const behavior = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
        ? "auto"
        : "smooth";
      if (typeof el.scrollBy === "function") {
        el.scrollBy({ left: step, behavior });
      } else {
        const maxScroll = Math.max(0, el.scrollWidth - el.clientWidth);
        el.scrollLeft = Math.max(0, Math.min(maxScroll, el.scrollLeft + step));
        updateEdges();
      }
    },
    [snaps, updateEdges],
  );

  return {
    railRef,
    hasOverflow,
    atStart,
    atEnd,
    updateEdges,
    slide,
  };
}

export function RailNav({
  label,
  backDisabled,
  forwardDisabled,
  onBack,
  onForward,
}: {
  label: string;
  backDisabled: boolean;
  forwardDisabled: boolean;
  onBack: () => void;
  onForward: () => void;
}) {
  return (
    <div className="discover-rail-nav">
      <button
        type="button"
        className="discover-rail-arrow"
        aria-label={`Scroll ${label} back`}
        disabled={backDisabled}
        onClick={onBack}
      >
        ‹
      </button>
      <button
        type="button"
        className="discover-rail-arrow"
        aria-label={`Scroll ${label} forward`}
        disabled={forwardDisabled}
        onClick={onForward}
      >
        ›
      </button>
    </div>
  );
}
