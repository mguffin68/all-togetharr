import { useCallback, useEffect, useId, useRef, useState } from "react";
import { THEMES, useTheme } from "../theme";

const MENU_MIN_WIDTH = 200;

const SWATCHES: Record<string, { structure: string; ground: string; signal: string }> = {
  station: { structure: "#12306b", ground: "#f4f5f2", signal: "#ffc80a" },
  "station-night": { structure: "#0e1e42", ground: "#0b1a3a", signal: "#ffc80a" },
  heritage: { structure: "#2a2622", ground: "#f2eee6", signal: "#ffc80a" },
  "last-train": { structure: "#1c1030", ground: "#140b22", signal: "#ffc80a" },
};

export function ThemePicker() {
  const { theme, setTheme } = useTheme();
  const [open, setOpen] = useState(false);
  const [menuStyle, setMenuStyle] = useState<React.CSSProperties>({});
  const [menuAbove, setMenuAbove] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const currentIndex = THEMES.findIndex((t) => t.id === theme.id);

  const updateMenuPosition = useCallback(() => {
    const button = buttonRef.current;
    if (!button) return;
    const rect = button.getBoundingClientRect();
    const menuEl = menuRef.current;
    // Estimate height before the first render (4 items × 36px + padding)
    const estimateHeight = 4 * 36 + 8; // 152 px
    const menuHeight = menuEl?.getBoundingClientRect().height ?? estimateHeight;

    const bottomBelow = rect.bottom + 4 + menuHeight;
    const belowRoom = window.innerHeight - rect.bottom;
    const aboveRoom = rect.top;
    const clampedTop = 8;

    let top: number;
    let above: boolean;

    if (bottomBelow > window.innerHeight - 8 && aboveRoom > belowRoom) {
      // Open above the button
      above = true;
      top = Math.max(clampedTop, rect.top - 4 - menuHeight);
    } else {
      above = false;
      top = rect.bottom + 4;
    }

    setMenuAbove(above);
    setMenuStyle({
      position: "fixed",
      top,
      left: Math.max(8, rect.right - MENU_MIN_WIDTH),
      minWidth: MENU_MIN_WIDTH,
    });
  }, []);

  useEffect(() => {
    if (!open) return;
    updateMenuPosition();
    const handleResize = () => updateMenuPosition();
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [open, updateMenuPosition]);

  useEffect(() => {
    if (open) {
      itemRefs.current[currentIndex]?.focus();
    }
  }, [open, currentIndex]);

  useEffect(() => {
    if (!open) return;

    const handleKey = (e: KeyboardEvent) => {
      const items = itemRefs.current.filter(Boolean) as HTMLButtonElement[];
      const idx = items.indexOf(document.activeElement as HTMLButtonElement);

      if (e.key === "Escape") {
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
      if (
        itemRefs.current.some((el) => el?.contains(target)) ||
        buttonRef.current?.contains(target)
      ) {
        return;
      }
      setOpen(false);
    };

    window.addEventListener("mousedown", handleClick);
    return () => window.removeEventListener("mousedown", handleClick);
  }, [open]);

  const handleButtonKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      setOpen(true);
    }
  };

  const handleItemClick = (t: (typeof THEMES)[number]) => {
    setTheme(t);
    setOpen(false);
    buttonRef.current?.focus();
  };

  return (
    <div className="theme-picker">
      <button
        ref={buttonRef}
        type="button"
        className="shell-btn shell-btn--ghost shell-theme-toggle"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label="Choose theme"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={handleButtonKeyDown}
      >
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="5" />
          <path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42" />
        </svg>
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label="Themes"
          className={`theme-picker-menu theme-picker-menu--fixed ${menuAbove ? "theme-picker-menu--above" : "theme-picker-menu--below"}`}
          style={menuStyle}
        >
          {THEMES.map((t, idx) => {
            const swatch = SWATCHES[t.id];
            return (
              <button
                key={t.id}
                type="button"
                role="menuitemradio"
                ref={(el) => {
                  itemRefs.current[idx] = el;
                }}
                aria-checked={t.id === theme.id}
                tabIndex={-1}
                className="theme-picker-item"
                onClick={() => handleItemClick(t)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    handleItemClick(t);
                  }
                }}
              >
                <span className="theme-picker-swatch" aria-hidden="true">
                  <span style={{ backgroundColor: swatch.structure }} />
                  <span style={{ backgroundColor: swatch.ground }} />
                  <span style={{ backgroundColor: swatch.signal }} />
                </span>
                <span className="theme-picker-label">{t.label}</span>
                {t.id === theme.id && (
                  <svg
                    className="theme-picker-check"
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="3"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
