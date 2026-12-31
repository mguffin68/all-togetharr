import { createContext, useContext } from "react";

export interface SignOutState {
  /** Failed sign-outs since the message was last cleared; 0 hides it. */
  failures: number;
  pending: boolean;
  retry: () => void;
}

export const SignOutContext = createContext<SignOutState>({
  failures: 0,
  pending: false,
  retry: () => {},
});

export default function SignOutNotice({ phone = false }: { phone?: boolean }) {
  const { failures, pending, retry } = useContext(SignOutContext);
  if (failures === 0) return null;
  return (
    <div className={`sign-out-notice${phone ? " sign-out-notice--phone" : ""}`}>
      {/* A new key per failure makes screen readers announce a repeated failure. */}
      <p key={failures} role="alert" className="sign-out-notice-text">
        Couldn&apos;t sign out. You&apos;re still signed in.
      </p>
      <button
        type="button"
        className={phone ? "phone-btn phone-btn--banner" : "btn"}
        aria-disabled={pending || undefined}
        onClick={retry}
      >
        {pending ? "Signing out…" : "Try again"}
      </button>
    </div>
  );
}
