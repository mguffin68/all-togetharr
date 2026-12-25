import { useState, useCallback, createElement, createContext, useContext } from "react";
import type { ReactNode } from "react";

const STORAGE_KEY = "all-togetharr.sections";

const CollapsibleActionsContext = createContext<HTMLElement | null>(null);

/**
 * Returns the header's actions-slot DOM node when called from inside an
 * open CollapsibleSection body, or null otherwise. Body content can use
 * it with createPortal to place controls in the section header.
 */
export function useCollapsibleActionsSlot(): HTMLElement | null {
  return useContext(CollapsibleActionsContext);
}

/**
 * Read stored section states from localStorage, wrapped in try/catch.
 * Returns the parsed object or null on failure.
 */
function readStoredStates(): Record<string, boolean> | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return parsed as Record<string, boolean>;
  } catch {
    return null;
  }
}

/**
 * Write section states to localStorage, wrapped in try/catch.
 */
function writeStoredStates(states: Record<string, boolean>): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(states));
  } catch {
    // storage blocked — silently ignore
  }
}

/**
 * A collapsible section whose header bar is a `<button>` spanning the whole
 * head (uppercase panel-head type, 36px, 14px padding), with a chevron
 * (▸ collapsed / ▾ open, aria-hidden), the heading text, and an optional
 * right-aligned summary string (meta type, muted) shown ONLY when collapsed.
 *
 * Persistence: open/closed per `id` in localStorage key
 * `all-togetharr.sections` as `{ [id]: boolean }`. When nothing is stored,
 * falls back to `defaultOpen`. If localStorage throws, it still works in
 * memory.
 *
 * `embedded` drops the hard-coded `mt-6` top margin (used inside a grid or
 * stack that already provides its own spacing); the default keeps the
 * title-page look.
 */
export default function CollapsibleSection({
  id,
  title,
  summary,
  defaultOpen = false,
  embedded = false,
  children,
  headingLevel = 2,
}: {
  id: string;
  title: string;
  summary?: string;
  defaultOpen?: boolean;
  embedded?: boolean;
  children: ReactNode;
  headingLevel?: number;
}) {
  const [open, setOpen] = useState(() => {
    const stored = readStoredStates();
    return stored?.[id] ?? defaultOpen;
  });

  const handleToggle = useCallback(() => {
    setOpen((prev) => {
      const next = !prev;
      const stored = readStoredStates();
      writeStoredStates({ ...(stored ?? {}), [id]: next });
      return next;
    });
  }, [id]);

  const headingTag = `h${headingLevel}` as "h1" | "h2" | "h3" | "h4" | "h5" | "h6";
  const [actionsSlot, setActionsSlot] = useState<HTMLDivElement | null>(null);

  return (
    <section className={embedded ? "panel" : "panel mt-6"}>
      <div className="collapsible-head-row">
        <button
          type="button"
          className="collapsible-head"
          aria-expanded={open}
          aria-controls={`${id}-body`}
          onClick={handleToggle}
        >
          <span className="collapsible-chevron" aria-hidden="true">
            {open ? "▾" : "▸"}
          </span>
          <span className="collapsible-title">
            {createElement(headingTag, { id: `${id}-title` }, title)}
          </span>
          {!open && summary ? <span className="collapsible-summary">{summary}</span> : null}
        </button>
        <div className="collapsible-actions" ref={setActionsSlot} />
      </div>
      {open && (
        <CollapsibleActionsContext.Provider value={actionsSlot}>
          <div id={`${id}-body`}>{children}</div>
        </CollapsibleActionsContext.Provider>
      )}
    </section>
  );
}
