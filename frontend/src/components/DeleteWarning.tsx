import {
  createContext,
  startTransition,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";

const STORAGE_KEY = "delete-warnings";

/** Whatever the user was doing when the warning appeared must not close it unread. */
const MIN_SHOWN_MS = 500;

/** The database can give the number of a deleted title to a new one, so the number alone is not enough. */
export interface TitleKey {
  titleId: number;
  /** Not known for a warning that an older version of the app stored. */
  addedAt?: string;
}

/** The title that the title page has loaded under this number. */
export function titleOnPage(qc: QueryClient, titleId: number): TitleKey {
  return { titleId, addedAt: qc.getQueryData<{ added_at: string }>(["title", String(titleId)])?.added_at };
}

/** True when `title` had its number before `other`, or is the same one. False when that is not known. */
function isUpTo(title: TitleKey, other: TitleKey) {
  return title.titleId === other.titleId && title.addedAt !== undefined &&
    other.addedAt !== undefined && title.addedAt <= other.addedAt;
}

interface NewDeleteWarning extends TitleKey {
  name: string;
  type: "movie" | "series";
  /** Left out when the title is gone. "unknown": no answer came, so nobody can say. */
  outcome?: "failed" | "unknown";
  text: string;
}

interface DeleteWarning extends NewDeleteWarning {
  user: string | null;
}

const DeleteWarningContext = createContext<{
  warnings: DeleteWarning[];
  show: (warning: NewDeleteWarning) => void;
  isGone: (title: TitleKey) => boolean;
  markGone: (title: TitleKey) => void;
}>({ warnings: [], show: () => {}, isGone: () => false, markGone: () => {} });

/** Shows how a delete ended, on top of any page, until the user closes it. */
export function useShowDeleteWarning() {
  return useContext(DeleteWarningContext).show;
}

/** Remembers which titles are known to be deleted, and takes back "not deleted" about them. */
export function useGoneTitles() {
  const { isGone, markGone } = useContext(DeleteWarningContext);
  return { isGone, markGone };
}

/** True while a warning says that this title is gone, so its page need not ask for it. */
export function useHasDeleteWarning(titleId: string) {
  // What the page has loaded can only be a new title with this number: the deleted one was emptied.
  const open = titleOnPage(useQueryClient(), Number(titleId));
  return useContext(DeleteWarningContext).warnings.some(
    (w) => w.titleId === open.titleId && w.outcome === undefined && !isUpTo(w, open),
  );
}

function heading({ type, outcome }: DeleteWarning) {
  if (outcome === "unknown") return "Couldn't confirm the delete";
  return `${type === "movie" ? "Movie" : "Series"} ${outcome === "failed" ? "not deleted" : "deleted"}`;
}

function isDeleteWarning(value: unknown): value is DeleteWarning {
  const w = value as Partial<Record<keyof DeleteWarning, unknown>> | null;
  return (
    typeof w?.titleId === "number" &&
    (w.addedAt === undefined || typeof w.addedAt === "string") &&
    typeof w.name === "string" &&
    (w.type === "movie" || w.type === "series") &&
    (w.outcome === undefined || w.outcome === "failed" || w.outcome === "unknown") &&
    typeof w.text === "string"
  );
}

function readStored(): DeleteWarning[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(stored) ? stored.filter(isDeleteWarning) : [];
  } catch {
    return [];
  }
}

/**
 * Lives above the router, because the page of a deleted title cannot stay open: it would ask for
 * the title again. The session storage brings an unread warning back after a reload, also when the
 * browser unloaded the tab in the background.
 */
export function DeleteWarningProvider({ user, children }: { user: string | null; children: ReactNode }) {
  const [warnings, setWarnings] = useState(readStored);
  const dialogRef = useRef<HTMLDivElement>(null);
  const focusBefore = useRef<Element | null>(null);
  const shownAt = useRef(0);
  /** For each number, the last title that is known to be gone. The ones before it are gone too. */
  const gone = useRef(new Map<number, TitleKey>());

  useEffect(() => {
    // A warning names folders on the server: drop it when someone else signs in.
    if (user !== null) setWarnings((all) => all.filter((w) => w.user === user));
  }, [user]);

  useEffect(() => {
    try {
      if (warnings.length > 0) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(warnings));
      else sessionStorage.removeItem(STORAGE_KEY);
    } catch {
      /* the warning still shows, but does not survive a reload */
    }
  }, [warnings]);

  // The router changes the page in a transition too, so the warning and the Library appear together.
  // Without this the page of the deleted title stays under the warning for a moment.
  const show = useCallback(
    (warning: NewDeleteWarning) =>
      startTransition(() => setWarnings((all) => [...all, { ...warning, user }])),
    [user],
  );
  const isGone = useCallback((title: TitleKey) => {
    const last = gone.current.get(title.titleId);
    return last !== undefined && isUpTo(title, last);
  }, []);
  const markGone = useCallback((title: TitleKey) => {
    if (!isGone(title)) gone.current.set(title.titleId, title);
    setWarnings((all) => all.filter((w) => w.outcome === undefined || !isUpTo(w, title)));
  }, [isGone]);
  const context = useMemo(() => ({ warnings, show, isGone, markGone }), [warnings, show, isGone, markGone]);
  const current = user === null ? undefined : warnings.find((w) => w.user === user);

  // The focus goes to the dialog, not to OK: someone typing on the page behind would press OK with
  // the next space or Enter. It returns to where it was when the last warning closes.
  useLayoutEffect(() => {
    if (current) {
      focusBefore.current ??= document.activeElement;
      shownAt.current = performance.now();
      dialogRef.current?.focus();
    } else {
      if (focusBefore.current instanceof HTMLElement) focusBefore.current.focus();
      focusBefore.current = null;
    }
  }, [current]);

  const close = useCallback(() => {
    if (performance.now() - shownAt.current < MIN_SHOWN_MS) return;
    setWarnings((all) => all.filter((w) => w !== current));
  }, [current]);

  useLayoutEffect(() => {
    if (!current) return;
    // `inert` does not stop the key handlers that pages and menus have on the document and the
    // window. This one runs first and keeps every key from them.
    const handleKey = (e: KeyboardEvent) => {
      e.stopPropagation();
      if (e.key === "Escape" && !e.repeat) close();
    };
    window.addEventListener("keydown", handleKey, true);
    return () => window.removeEventListener("keydown", handleKey, true);
  }, [current, close]);

  return (
    <DeleteWarningContext value={context}>
      <div className="contents" inert={current !== undefined}>
        {children}
      </div>
      {current && (
        // A click outside does not close it: that click may only have been meant to return to the
        // window. It does not take the focus away either.
        <div
          className="delete-title-overlay delete-warning-overlay"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) e.preventDefault();
          }}
        >
          <div
            ref={dialogRef}
            className="delete-title-dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-warning-title"
            aria-describedby="delete-warning-name delete-warning-text"
            tabIndex={-1}
          >
            <h3 id="delete-warning-title">{heading(current)}</h3>
            <p id="delete-warning-name" className="delete-title-text">{current.name}</p>
            <p id="delete-warning-text" className="delete-title-warning">{current.text}</p>
            <div className="delete-title-actions">
              <button type="button" className="btn btn--primary" onClick={close}>
                OK
              </button>
            </div>
          </div>
        </div>
      )}
    </DeleteWarningContext>
  );
}
