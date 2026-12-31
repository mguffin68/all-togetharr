import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import type { UseMutationResult } from "@tanstack/react-query";
import { Link, Navigate, Route, Routes, useLocation } from "react-router";
import { ApiError } from "../api";
import {
  AlertTriangleIcon,
  CompassIcon,
  ExternalLinkIcon,
  FilmIcon,
  UserIcon,
  WifiOffIcon,
} from "../components/icons";
import { registerPhoneServiceWorker } from "../pwa/registerSw";
import { useOnlineStatus } from "../pwa/useOnlineStatus";
import { userIdentity } from "../session";
import PhoneAccountMenu from "./PhoneAccountMenu";
import SignOutNotice from "../auth/SignOutNotice";
import PhoneDiscoverView from "./PhoneDiscoverView";
import PhoneLibraryView from "./PhoneLibraryView";
import PhoneLoginView from "./PhoneLoginView";
import type { SignInServer } from "../mediaServer";

export function isPhonePath(pathname: string): boolean {
  return pathname === "/m" || pathname.startsWith("/m/");
}

function isReachabilityError(err: unknown): boolean {
  if (!err) return false;
  if (err instanceof ApiError) {
    return err.status === 0 || err.status >= 500;
  }
  return true;
}

function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return "Something went wrong.";
}

export interface PhoneShellProps {
  apiStatus: string | null;
  healthError: unknown;
  user: { name: string } | null | undefined;
  role: string | null;
  onLogout: () => void;
  onRetry: () => void;
  isRetrying: boolean;
  setupQuery: { isLoading: boolean; data: unknown; error: unknown };
  meQuery: { isLoading: boolean; error: unknown };
  setupRequired: boolean;
  loginMutation: UseMutationResult<unknown, Error, { name: string; password: string }>;
  signInServer: SignInServer | null;
  serverLoginMutation: UseMutationResult<
    unknown,
    Error,
    { kind: "jellyfin" | "silo"; username: string; password: string }
  >;
}

export default function PhoneShell({
  apiStatus,
  healthError,
  user,
  role,
  onLogout,
  onRetry,
  isRetrying,
  setupQuery,
  meQuery,
  setupRequired,
  loginMutation,
  signInServer,
  serverLoginMutation,
}: PhoneShellProps) {
  const location = useLocation();
  const isOnline = useOnlineStatus();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuTriggerRef = useRef<HTMLButtonElement | null>(null);
  const prevOnlineRef = useRef(isOnline);
  const onRetryRef = useRef(onRetry);
  onRetryRef.current = onRetry;

  useEffect(() => {
    return registerPhoneServiceWorker();
  }, []);

  useEffect(() => {
    if (!prevOnlineRef.current && isOnline) {
      onRetryRef.current();
    }
    prevOnlineRef.current = isOnline;
  }, [isOnline]);

  const handleCloseMenu = useCallback(() => setMenuOpen(false), []);

  const setupReachabilityError = isReachabilityError(setupQuery.error);
  const meReachabilityError = isReachabilityError(meQuery.error);
  const coldBootHealthError = Boolean(healthError) && setupQuery.data === undefined;
  const isServerUnreachable =
    isOnline && (setupReachabilityError || meReachabilityError || coldBootHealthError);

  const normalizedPath = location.pathname.replace(/\/+$/, "");
  const isDiscover = normalizedPath === "/m/discover";
  const isLibrary = normalizedPath === "/m/library";
  const headerTitle = !user ? "All-Togetharr" : isLibrary ? "Library" : "Discover";

  const retryButton = (
    <button
      type="button"
      className="phone-btn phone-btn--primary"
      onClick={onRetry}
      disabled={isOnline && isRetrying}
    >
      {isOnline && isRetrying ? "Retrying…" : "Retry"}
    </button>
  );

  const renderBanner = () => {
    if (!user) return null;
    if (!isOnline) {
      return (
        <div className="phone-banner phone-banner--offline" role="alert">
          <div className="phone-banner-text">
            <WifiOffIcon size={18} />
            <span>You&apos;re offline — showing last loaded screen</span>
          </div>
          <button
            type="button"
            className="phone-btn phone-btn--banner"
            onClick={onRetry}
            disabled={isOnline && isRetrying}
          >
            {isOnline && isRetrying ? "Retrying…" : "Retry"}
          </button>
        </div>
      );
    }
    if (isServerUnreachable) {
      return (
        <div className="phone-banner phone-banner--error" role="alert">
          <div className="phone-banner-text">
            <AlertTriangleIcon size={18} />
            <span>Can&apos;t reach the server</span>
          </div>
          <button
            type="button"
            className="phone-btn phone-btn--banner"
            onClick={onRetry}
            disabled={isOnline && isRetrying}
          >
            {isOnline && isRetrying ? "Retrying…" : "Retry"}
          </button>
        </div>
      );
    }
    return null;
  };

  const renderBody = () => {
    if (user) {
      return (
        <Fragment key={userIdentity(user)}>
          <SignOutNotice phone />
          {renderBanner()}
          <Routes>
            <Route path="/m" element={<Navigate to="/m/discover" replace />} />
            <Route path="/m/" element={<Navigate to="/m/discover" replace />} />
            <Route path="/m/discover" element={<PhoneDiscoverView role={role} />} />
            <Route path="/m/library" element={<PhoneLibraryView role={role} />} />
            <Route path="*" element={<Navigate to="/m/discover" replace />} />
          </Routes>
        </Fragment>
      );
    }

    if (!isOnline) {
      return (
        <section className="phone-panel phone-status" role="alert" aria-labelledby="phone-offline-heading">
          <div className="phone-panel-head">
            <h2 id="phone-offline-heading" className="phone-panel-title">
              You&apos;re offline
            </h2>
          </div>
          <div className="phone-panel-body phone-status-body">
            <div className="phone-status-icon">
              <WifiOffIcon size={28} />
            </div>
            <p className="phone-lead">
              The app shell is cached on this device, but you need a connection to sign in or reach your server.
            </p>
            {retryButton}
          </div>
        </section>
      );
    }

    if (isServerUnreachable) {
      return (
        <section className="phone-panel phone-status" role="alert" aria-labelledby="phone-unreachable-heading">
          <div className="phone-panel-head">
            <h2 id="phone-unreachable-heading" className="phone-panel-title">
              Can&apos;t reach the server
            </h2>
          </div>
          <div className="phone-panel-body phone-status-body">
            <div className="phone-status-icon">
              <AlertTriangleIcon size={28} />
            </div>
            <p className="phone-lead">
              Your device appears online, but the All-Togetharr server did not respond. Check that it is running and try again.
            </p>
            {retryButton}
          </div>
        </section>
      );
    }

    if (setupQuery.error || meQuery.error) {
      const err = setupQuery.error ?? meQuery.error;
      return (
        <section className="phone-panel phone-status" role="alert" aria-labelledby="phone-error-heading">
          <div className="phone-panel-head">
            <h2 id="phone-error-heading" className="phone-panel-title">
              Unable to connect
            </h2>
          </div>
          <div className="phone-panel-body phone-status-body">
            <p className="phone-error">{errorMessage(err)}</p>
            {retryButton}
          </div>
        </section>
      );
    }

    if (
      setupQuery.isLoading ||
      meQuery.isLoading ||
      setupQuery.data === undefined ||
      (!setupRequired && user === undefined)
    ) {
      return (
        <section className="phone-panel phone-status" aria-busy="true">
          <div className="phone-panel-body phone-status-body">
            <p className="phone-lead">Connecting to All-Togetharr…</p>
          </div>
        </section>
      );
    }

    if (setupRequired) {
      return (
        <section className="phone-panel phone-status" aria-labelledby="phone-setup-heading">
          <div className="phone-panel-head">
            <h2 id="phone-setup-heading" className="phone-panel-title">
              Finish setup on desktop
            </h2>
          </div>
          <div className="phone-panel-body phone-status-body">
            <p className="phone-lead">
              Initial admin setup is done on the full desktop site. Once your server is set up, return here to sign in.
            </p>
            <a
              href="/?site=desktop"
              target="_blank"
              rel="noopener noreferrer"
              className="phone-menu-link"
            >
              <span>Open full desktop site</span>
              <ExternalLinkIcon size={16} />
            </a>
            {retryButton}
          </div>
        </section>
      );
    }

    return (
      <PhoneLoginView
        loginMutation={loginMutation}
        serverLoginMutation={serverLoginMutation}
        signInServer={signInServer}
      />
    );
  };

  return (
    <div className="phone-root">
      <header className="phone-header">
        <div className="phone-header-brand">
          <span className="phone-brand-signal" aria-hidden="true">
            AT
          </span>
          <h1 className="phone-header-title">{headerTitle}</h1>
        </div>
        <button
          ref={menuTriggerRef}
          type="button"
          className="phone-icon-btn"
          aria-label="Account menu"
          aria-haspopup="dialog"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen(true)}
        >
          <UserIcon size={20} />
        </button>
      </header>

      <main className={`phone-main${user ? " phone-main--with-tabs" : ""}`}>
        {renderBody()}
      </main>

      {user && (
        <nav className="phone-tabbar" aria-label="Phone navigation">
          <Link
            to="/m/discover"
            className={`phone-tabbar-item${isDiscover ? " phone-tabbar-item--active" : ""}`}
            aria-current={isDiscover ? "page" : undefined}
          >
            <CompassIcon size={20} />
            <span>Discover</span>
          </Link>
          <Link
            to="/m/library"
            className={`phone-tabbar-item${isLibrary ? " phone-tabbar-item--active" : ""}`}
            aria-current={isLibrary ? "page" : undefined}
          >
            <FilmIcon size={20} />
            <span>Library</span>
          </Link>
        </nav>
      )}

      <PhoneAccountMenu
        open={menuOpen}
        onClose={handleCloseMenu}
        triggerRef={menuTriggerRef}
        user={user}
        role={role}
        apiStatus={apiStatus}
        onLogout={onLogout}
      />
    </div>
  );
}
