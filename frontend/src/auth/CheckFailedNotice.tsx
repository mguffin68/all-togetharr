import { createContext, useContext } from "react";

/** Why the last sign-in check got no answer, while the page before it stays. Null hides it. */
export const CheckFailedContext = createContext<string | null>(null);

export default function CheckFailedNotice() {
  const message = useContext(CheckFailedContext);
  if (message === null) return null;
  return (
    <div className="sign-out-notice">
      <p role="alert" className="sign-out-notice-text">{message}</p>
    </div>
  );
}
