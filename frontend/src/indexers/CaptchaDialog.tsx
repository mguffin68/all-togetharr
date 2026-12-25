import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
} from "react";

export interface CaptchaChallenge {
  token: string;
  image_base64: string;
  content_type: string;
}

const ALLOWED_IMAGE_TYPES = new Set([
  "image/png",
  "image/jpeg",
  "image/gif",
  "image/webp",
]);

const BASE64_RE = /^[A-Za-z0-9+/]+={0,2}$/;

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
}

export default function CaptchaDialog(props: {
  captcha: CaptchaChallenge;
  onSubmit: (token: string, code: string) => Promise<void>;
  onCancel: () => void;
}): JSX.Element {
  const { captcha, onSubmit, onCancel } = props;
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  // Focus management for aria-modal: remember the opener, move focus into
  // the dialog, and restore focus to the opener when the dialog unmounts.
  useLayoutEffect(() => {
    const active = document.activeElement;
    if (active instanceof HTMLElement && active !== document.body) {
      openerRef.current = active;
    }
    inputRef.current?.focus();
    return () => {
      openerRef.current?.focus();
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onCancel();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onCancel]);

  const mime = captcha.content_type.split(";")[0].trim().toLowerCase();
  const imageAllowed =
    ALLOWED_IMAGE_TYPES.has(mime) && BASE64_RE.test(captcha.image_base64);

  const handleTabTrap = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key !== "Tab") return;
      const items = getFocusable(e.currentTarget);
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;
      if (e.shiftKey) {
        if (active === first || !e.currentTarget.contains(active)) {
          e.preventDefault();
          last.focus();
        }
      } else if (active === last || !e.currentTarget.contains(active)) {
        e.preventDefault();
        first.focus();
      }
    },
    []
  );

  const handleSubmit = useCallback(
    async (event: React.FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      const submittedCode = code.trim();
      if (!submittedCode || pending) {
        return;
      }
      setError(null);
      setCode("");
      setPending(true);
      try {
        await onSubmit(captcha.token, submittedCode);
      } catch (err) {
        setError(err instanceof Error ? err.message : "The captcha check failed.");
      } finally {
        setPending(false);
      }
    },
    [code, pending, onSubmit, captcha.token]
  );

  return (
    <div
      className="remove-dialog-overlay"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onCancel();
        }
      }}
    >
      <div
        ref={dialogRef}
        className="remove-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="captcha-dialog-title"
        onKeyDown={handleTabTrap}
      >
        <h3 id="captcha-dialog-title">Solve the captcha</h3>
        {imageAllowed ? (
          <img
            alt="Captcha"
            src={`data:${mime};base64,${captcha.image_base64}`}
          />
        ) : (
          <p className="remove-dialog-error" role="alert">
            The captcha image can't be shown.
          </p>
        )}
        <p className="remove-dialog-text">
          Can't solve it? Log in to the site in your browser, copy its cookie,
          and paste it into the indexer's Cookie field instead.
        </p>
        <form onSubmit={handleSubmit}>
          <div>
            <label htmlFor="captcha-code" className="block text-sm font-medium">
              Code
            </label>
            <input
              id="captcha-code"
              type="text"
              className="settings-field mt-1"
              ref={inputRef}
              value={code}
              onChange={(event) => setCode(event.target.value)}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
            />
          </div>
          {error ? (
            <p className="remove-dialog-error" role="alert">
              {error}
            </p>
          ) : null}
          <div className="remove-dialog-actions">
            <button type="button" className="btn btn--ghost" onClick={onCancel}>
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={code.trim() === "" || pending}
            >
              {pending ? "Checking…" : "Submit"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
