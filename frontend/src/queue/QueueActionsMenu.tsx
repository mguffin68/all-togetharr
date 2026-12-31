import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { QueueAction } from "./useQueue";

function OverflowIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <circle cx="4" cy="8" r="1" fill="currentColor" stroke="none" />
      <circle cx="8" cy="8" r="1" fill="currentColor" stroke="none" />
      <circle cx="12" cy="8" r="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

type MenuEntry =
  | { type: "action"; label: string; action: QueueAction }
  | { type: "remove"; label: string };

const ACTION_GROUPS: { heading: string; items: MenuEntry[] }[] = [
  {
    heading: "TORRENT",
    items: [
      { type: "action", label: "Force start", action: "force_start" },
      { type: "action", label: "Recheck", action: "recheck" },
      { type: "action", label: "Reannounce", action: "reannounce" },
    ],
  },
  {
    heading: "QUEUE ORDER",
    items: [
      { type: "action", label: "Move to top", action: "queue_top" },
      { type: "action", label: "Move up", action: "queue_up" },
      { type: "action", label: "Move down", action: "queue_down" },
      { type: "action", label: "Move to bottom", action: "queue_bottom" },
    ],
  },
];

export interface QueueActionsMenuProps {
  rowLabel: string;
  isPending: boolean;
  isAdmin: boolean;
  onAction: (action: QueueAction) => void;
  onRemove: () => void;
}

const MENU_MIN_WIDTH = 200;
const ITEM_HEIGHT = 36;
const HEADING_HEIGHT = 20;
const SEPARATOR_HEIGHT = 9;

/**
 * The ⋯ overflow button and its menu. Desktop: a fixed-position popover
 * right-aligned under the button, flipping above when it would pass the
 * viewport bottom (same approach as ThemePicker). Phone (<768px): a bottom
 * sheet with a dimmed backdrop and the row title as its heading.
 */
export function QueueActionsMenu({
  rowLabel,
  isPending,
  isAdmin,
  onAction,
  onRemove,
}: QueueActionsMenuProps) {
  const [open, setOpen] = useState(false);
  const [menuStyle, setMenuStyle] = useState<React.CSSProperties>({});
  const [menuAbove, setMenuAbove] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const isPhone =
    typeof window !== "undefined" && window.innerWidth < 768;

  // Flat, ordered list of menu items with their focus indices.
  let nextIdx = 0;
  const groups = ACTION_GROUPS.map((group) => ({
    heading: group.heading,
    items: group.items.map((item) => ({ item, idx: nextIdx++ })),
  }));
  const removeIdx = isAdmin ? nextIdx : -1;
  const itemCount = nextIdx + (isAdmin ? 1 : 0);

  const updateMenuPosition = useCallback(() => {
    const button = buttonRef.current;
    if (!button) return;
    const rect = button.getBoundingClientRect();
    const menuEl = menuRef.current;
    // 7 actions + optional Remove, two headings, optional separator + padding.
    const estimateHeight =
      itemCount * ITEM_HEIGHT + 2 * HEADING_HEIGHT + (isAdmin ? SEPARATOR_HEIGHT : 0) + 8;
    // Use scrollHeight so a menu already clamped with max-height still
    // reports its full content height when repositioning.
    const menuHeight = menuEl
      ? Math.max(
          menuEl.getBoundingClientRect().height,
          menuEl.scrollHeight || 0,
        )
      : estimateHeight;

    const bottomBelow = rect.bottom + 4 + menuHeight;
    const belowRoom = window.innerHeight - rect.bottom;
    const aboveRoom = rect.top;
    const clampedTop = 8;

    let top: number;
    let above: boolean;

    if (bottomBelow > window.innerHeight - 8 && aboveRoom > belowRoom) {
      above = true;
      top = rect.top - 4 - menuHeight;
    } else {
      above = false;
      top = rect.bottom + 4;
    }

    // Neither side guarantees room (short windows): clamp the menu inside
    // the viewport so its last item stays reachable, and let it scroll if
    // it is still taller than the viewport allows.
    top = Math.max(clampedTop, Math.min(top, window.innerHeight - 8 - menuHeight));

    const style: React.CSSProperties = {
      position: "fixed",
      top,
      right: Math.max(8, window.innerWidth - rect.right),
      minWidth: MENU_MIN_WIDTH,
    };
    if (menuHeight > window.innerHeight - 16) {
      style.maxHeight = "calc(100vh - 16px)";
      style.overflowY = "auto";
    }

    setMenuAbove(above);
    setMenuStyle(style);
  }, [itemCount, isAdmin]);

  useEffect(() => {
    if (!open) return;
    updateMenuPosition();
    const handleResize = () => updateMenuPosition();
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [open, updateMenuPosition]);

  // Focus the first item when the menu opens.
  useEffect(() => {
    if (open) {
      itemRefs.current[0]?.focus();
    }
  }, [open]);

  // Close on Escape or Tab, returning focus to the ⋯ button; arrow keys,
  // Home and End move focus through the items (wrapping).
  useEffect(() => {
    if (!open) return;

    const handleKey = (e: KeyboardEvent) => {
      const items = itemRefs.current.filter(Boolean) as HTMLButtonElement[];
      const idx = items.indexOf(document.activeElement as HTMLButtonElement);

      if (e.key === "Escape" || e.key === "Tab") {
        e.preventDefault();
        setOpen(false);
        buttonRef.current?.focus();
        return;
      }

      if (e.key === "ArrowDown") {
        e.preventDefault();
        const next = items[idx + 1] ?? items[0];
        next?.focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        const prev = items[idx - 1] ?? items[items.length - 1];
        prev?.focus();
      } else if (e.key === "Home") {
        e.preventDefault();
        items[0]?.focus();
      } else if (e.key === "End") {
        e.preventDefault();
        items[items.length - 1]?.focus();
      }
    };

    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [open]);

  useEffect(() => {
    if (!open) return;

    const handleClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (menuRef.current?.contains(target) || buttonRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
    };

    window.addEventListener("mousedown", handleClick);
    return () => window.removeEventListener("mousedown", handleClick);
  }, [open]);

  const select = useCallback(
    (entry: MenuEntry) => {
      // Return focus to the trigger first so the Remove dialog (opened
      // synchronously below) records ⋯ as its opener.
      buttonRef.current?.focus();
      setOpen(false);
      if (entry.type === "action") {
        onAction(entry.action);
      } else {
        onRemove();
      }
    },
    [onAction, onRemove],
  );

  const renderItem = (entry: MenuEntry, idx: number, extraClass = "") => (
    <button
      key={entry.label}
      ref={(el) => {
        itemRefs.current[idx] = el;
      }}
      type="button"
      role="menuitem"
      disabled={isPending}
      className={`queue-actions-menu-item${extraClass ? ` ${extraClass}` : ""}`}
      onClick={() => select(entry)}
    >
      {entry.label}
    </button>
  );

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className="queue-action-btn"
        aria-disabled={isPending || undefined}
        onClick={() => {
          if (!isPending) setOpen((o) => !o);
        }}
        aria-label={`More actions for ${rowLabel}`}
        title={`More actions for ${rowLabel}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
      >
        <OverflowIcon />
      </button>
      {open && (
        <>
          {isPhone && (
            <div
              className="queue-actions-menu-backdrop"
              onClick={() => setOpen(false)}
            />
          )}
          <div
            ref={menuRef}
            id={menuId}
            role="menu"
            aria-label={`Actions for ${rowLabel}`}
            className={`queue-actions-menu ${
              isPhone ? "queue-actions-menu--phone" : `queue-actions-menu--desktop ${menuAbove ? "queue-actions-menu--above" : "queue-actions-menu--below"}`
            }`}
            style={isPhone ? undefined : menuStyle}
          >
            {isPhone && <h3 className="queue-actions-menu-title">{rowLabel}</h3>}
            {groups.map((group) => (
              <div key={group.heading} role="presentation">
                <span className="queue-actions-menu-heading" role="presentation">
                  {group.heading}
                </span>
                {group.items.map(({ item, idx }) => renderItem(item, idx))}
              </div>
            ))}
            {isAdmin && (
              <>
                <div className="queue-actions-menu-separator" role="presentation" />
                {renderItem({ type: "remove", label: "Remove…" }, removeIdx, "queue-actions-menu-item--remove")}
              </>
            )}
          </div>
        </>
      )}
    </>
  );
}
