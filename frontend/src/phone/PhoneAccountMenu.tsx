import { useEffect, useRef } from "react";
import type { RefObject } from "react";
import { CloseIcon, ExternalLinkIcon, MoonIcon, SunIcon } from "../components/icons";
import { THEMES, useTheme } from "../theme";

interface PhoneAccountMenuProps {
  open: boolean;
  onClose: () => void;
  triggerRef: RefObject<HTMLButtonElement | null>;
  user: { name: string } | null | undefined;
  role: string | null;
  apiStatus: string | null;
  onLogout: () => void;
}

const LIGHT_THEME = THEMES[0];
const DARK_THEME = THEMES[1];

export default function PhoneAccountMenu({
  open,
  onClose,
  triggerRef,
  user,
  role,
  apiStatus,
  onLogout,
}: PhoneAccountMenuProps) {
  const { theme, setTheme } = useTheme();
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const wasOpenRef = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (open) {
      if (!wasOpenRef.current) {
        wasOpenRef.current = true;
        closeButtonRef.current?.focus();
      }

      const handleKeyDown = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onCloseRef.current();
        }
      };

      document.addEventListener("keydown", handleKeyDown);
      return () => {
        document.removeEventListener("keydown", handleKeyDown);
      };
    }

    if (wasOpenRef.current) {
      wasOpenRef.current = false;
      triggerRef.current?.focus();
    }
    return undefined;
  }, [open, triggerRef]);

  if (!open) return null;

  return (
    <div
      className="phone-menu-backdrop"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="phone-menu"
        role="dialog"
        aria-modal="true"
        aria-label="Account menu"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="phone-menu-head">
          <span className="phone-menu-title">Account</span>
          <button
            ref={closeButtonRef}
            type="button"
            className="phone-icon-btn phone-icon-btn--surface"
            aria-label="Close account menu"
            onClick={onClose}
          >
            <CloseIcon size={20} />
          </button>
        </div>

        <div className="phone-menu-body">
          {user && (
            <div className="phone-menu-identity">
              <div className="phone-menu-name">{user.name}</div>
              {role && <div className="phone-menu-role">{role}</div>}
            </div>
          )}

          <div className="phone-menu-section">
            <div className="phone-menu-label" id="phone-theme-label">
              Theme
            </div>
            <div
              className="phone-segmented"
              role="group"
              aria-labelledby="phone-theme-label"
            >
              <button
                type="button"
                className={`phone-segmented-btn${theme.mode === "light" ? " phone-segmented-btn--active" : ""}`}
                aria-pressed={theme.mode === "light"}
                onClick={() => setTheme(LIGHT_THEME)}
              >
                <SunIcon size={16} />
                Light
              </button>
              <button
                type="button"
                className={`phone-segmented-btn${theme.mode === "dark" ? " phone-segmented-btn--active" : ""}`}
                aria-pressed={theme.mode === "dark"}
                onClick={() => setTheme(DARK_THEME)}
              >
                <MoonIcon size={16} />
                Dark
              </button>
            </div>
          </div>

          <a
            href="/?site=desktop"
            target="_blank"
            rel="noopener noreferrer"
            className="phone-menu-link"
          >
            <span>Open full desktop site</span>
            <ExternalLinkIcon size={16} />
          </a>

          {user && (
            <button
              type="button"
              className="phone-btn phone-btn--ghost"
              onClick={() => {
                onClose();
                onLogout();
              }}
            >
              Sign out
            </button>
          )}
        </div>

        <div className="phone-menu-footer">
          {apiStatus ?? "Checking server…"}
        </div>
      </div>
    </div>
  );
}
