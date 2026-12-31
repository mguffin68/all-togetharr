import type { ReactNode } from "react";
import { Link } from "react-router";
import { ThemePicker } from "../shell/ThemePicker";
import CheckFailedNotice from "../auth/CheckFailedNotice";
import SignOutNotice from "../auth/SignOutNotice";

export interface SetupRailItem {
  label: string;
  to?: string;
  state?: string;
  current?: boolean;
}

export interface SetupFrameProps {
  title: string;
  steps?: Array<string | SetupRailItem>;
  current?: number;
  actions?: ReactNode;
  children: ReactNode;
}

/** The six setup steps as they appear on the account screen (no links). */
export const ACCOUNT_RAIL_STEPS: SetupRailItem[] = [
  { label: "Admin account", current: true },
  { label: "TMDB key" },
  { label: "Download client" },
  { label: "Indexers" },
  { label: "Root folders" },
  { label: "Media server", state: "Optional" },
];

export default function SetupFrame({ title, steps, current, actions, children }: SetupFrameProps) {
  const items: SetupRailItem[] | undefined = steps?.map((step) =>
    typeof step === "string" ? { label: step } : step,
  );

  return (
    <div className="shell-root setup-frame">
      <div className="shell-nav">
        <div className="shell-brand">
          <span className="shell-brand-signal">AT</span>
          All-Togetharr
        </div>
        {items && items.length > 0 && (
          <nav aria-label="Setup steps">
            <ol className="setup-step-list">
              {items.map((item, index) => {
                const isCurrent = item.current ?? index === current;
                const row = (
                  <>
                    <span className="setup-step-leading">
                      <span className="setup-step-number">{index + 1}</span>{" "}
                      <span className="setup-step-name">{item.label}</span>
                    </span>
                    {item.state && (
                      <>
                        {" "}
                        <span className="setup-step-state">{item.state}</span>
                      </>
                    )}
                  </>
                );
                return (
                  <li
                    key={`${item.label}-${index}`}
                    className={`setup-step${isCurrent ? " setup-step--current" : ""}`}
                    aria-current={isCurrent ? "step" : undefined}
                  >
                    {item.to ? (
                      <Link
                        to={item.to}
                        className="setup-step-link setup-step-row"
                        aria-current={isCurrent ? "step" : undefined}
                      >
                        {row}
                      </Link>
                    ) : (
                      <span className="setup-step-row">{row}</span>
                    )}
                  </li>
                );
              })}
            </ol>
          </nav>
        )}
      </div>
      <div className="shell-main">
        <header className="shell-topbar setup-topbar">
          <div className="shell-topbar-title-wrap">
            <h1 className="shell-topbar-title" title={title}>
              {title}
            </h1>
          </div>
          <div className="shell-account-group">
            {actions}
            <ThemePicker />
          </div>
        </header>
        <main className="shell-content">
          <CheckFailedNotice />
          <SignOutNotice />
          <div className="shell-outlet">{children}</div>
        </main>
      </div>
    </div>
  );
}
