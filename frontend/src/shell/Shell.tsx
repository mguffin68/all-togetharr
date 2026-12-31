import { useState, useRef, useEffect, useLayoutEffect } from "react";
import { useLocation, Link, useNavigate } from "react-router";
import { ThemePicker } from "./ThemePicker";
import { useQueryClient } from "@tanstack/react-query";
import { PageTitleProvider, usePageTitleOverride } from "./PageTitle";
import { isManager, canRequest } from "../roles";
import CheckFailedNotice from "../auth/CheckFailedNotice";
import SignOutNotice from "../auth/SignOutNotice";
import MobileSiteLink from "./MobileSiteLink";

type ShellUser = { name: string } | null | undefined;

const NAV_ITEMS = [
  { label: "Home", route: "/", count: undefined, disabled: false, managerOnly: false, requesterOnly: false },
  { label: "Discover", route: "/discover", count: undefined, disabled: false, managerOnly: false, requesterOnly: false },
  { label: "Library", route: "/library", count: undefined, disabled: false, managerOnly: false, requesterOnly: false },
  { label: "Requests", route: "/requests", count: undefined, disabled: false, managerOnly: false, requesterOnly: true },
  { label: "Queue", route: "/queue", count: undefined, disabled: false, managerOnly: true, requesterOnly: false },
  { label: "Calendar", route: "/calendar", count: undefined, disabled: false, managerOnly: false, requesterOnly: false },
  { label: "Wanted", route: "/wanted", count: undefined, disabled: false, managerOnly: true, requesterOnly: false },
];

const BOTTOM_ITEMS = [
  { label: "Settings", route: "/settings", count: undefined, disabled: true, managerOnly: true },
  { label: "System", route: "/system", count: undefined, disabled: false, managerOnly: true },
];

export const MOBILE_QUERY = "(max-width: 767px)";

function useIsMobile() {
  const [isMobile, setIsMobile] = useState(
    typeof window !== "undefined" ? window.matchMedia(MOBILE_QUERY).matches : false,
  );

  useEffect(() => {
    const mql = window.matchMedia(MOBILE_QUERY);
    const handle = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    mql.addEventListener("change", handle);
    return () => mql.removeEventListener("change", handle);
  }, []);

  return isMobile;
}

function Navbar({
  currentRoute,
  settingsDisabled,
  role,
}: {
  currentRoute: string;
  settingsDisabled?: boolean;
  role?: string | null;
}) {
  const navLinks = (
    <>
      {NAV_ITEMS.filter((item) => (!item.managerOnly || isManager(role)) && (!item.requesterOnly || canRequest(role))).map((item) => {
        const active = isNavActive(item.route, currentRoute);
        return (
          <Link
            key={item.route}
            to={item.route}
            className={`shell-nav-item${active ? " shell-nav-item--active" : ""}${item.disabled ? " shell-nav-item--disabled" : ""}`}
            aria-current={active ? "page" : undefined}
            aria-disabled={item.disabled || undefined}
            data-active={active || undefined}
          >
            {item.label}
            {item.count && <span>{item.count}</span>}
          </Link>
        );
      })}
      <div className="shell-nav-spacer" />
      {BOTTOM_ITEMS.filter((item) => !item.managerOnly || isManager(role)).map((item) => {
        const active = isNavActive(item.route, currentRoute);
        const isSettings = item.route === "/settings";
        const isDisabled = isSettings ? settingsDisabled : item.disabled;
        return (
          <Link
            key={item.route}
            to={item.route}
            className={`shell-nav-item${active ? " shell-nav-item--active" : ""}${isDisabled ? " shell-nav-item--disabled" : ""}`}
            aria-current={active ? "page" : undefined}
            aria-disabled={isDisabled || undefined}
            data-active={active || undefined}
          >
            {item.label}
            {item.count && <span>{item.count}</span>}
          </Link>
        );
      })}
    </>
  );

  return (
    <nav className="shell-nav" aria-label="Main navigation">
      <div className="shell-brand">
        <span className="shell-brand-signal">AT</span>
        All-Togetharr
      </div>
      <div className="shell-nav-items">
        {navLinks}
      </div>
    </nav>
  );
}

function MobileMenu({
  currentRoute,
  menuOpen,
  setMenuOpen,
  showAccount,
  user,
  onLogout,
  settingsDisabled,
  role,
  menuButtonRef,
}: {
  currentRoute: string;
  menuOpen: boolean;
  setMenuOpen: (open: boolean) => void;
  showAccount?: boolean;
  user?: ShellUser;
  onLogout?: () => void;
  settingsDisabled?: boolean;
  role?: string | null;
  menuButtonRef: React.RefObject<HTMLButtonElement | null>;
}) {
  const menuRef = useRef<HTMLDivElement>(null);

  // Lock background scrolling while the sheet is open: the page content
  // scrolls in .shell-content, so clamp it (and body as a fallback) and
  // restore the previous values on close and on unmount.
  useEffect(() => {
    if (!menuOpen) return;
    const content = document.querySelector<HTMLElement>(".shell-content");
    const prevBodyOverflow = document.body.style.overflow;
    const prevContentOverflow = content?.style.overflow ?? "";
    document.body.style.overflow = "hidden";
    if (content) content.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevBodyOverflow;
      if (content) content.style.overflow = prevContentOverflow;
    };
  }, [menuOpen]);

  useEffect(() => {
    if (menuOpen) {
      const firstLink = menuRef.current?.querySelector<HTMLAnchorElement>(
        'a[href]:not([aria-disabled="true"])',
      );
      firstLink?.focus();
    }
  }, [menuOpen]);

  useEffect(() => {
    if (!menuOpen) return;

    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMenuOpen(false);
        const btn = document.querySelector<HTMLButtonElement>(
          'button[aria-label="Open navigation"]',
        );
        btn?.focus();
        return;
      }

      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;

      e.preventDefault();
      const links = Array.from(
        menuRef.current?.querySelectorAll<HTMLAnchorElement>('a[href]') ?? [],
      );
      if (!links.length) return;

      const idx = links.indexOf(document.activeElement as HTMLAnchorElement);
      const next =
        e.key === "ArrowDown"
          ? links[idx + 1] ?? links[0]
          : links[idx - 1] ?? links[links.length - 1];
      next?.focus();
    };

    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [menuOpen, setMenuOpen, menuButtonRef]);

  if (!menuOpen) return null;

  const navLinks = (
    <>
      {NAV_ITEMS.filter((item) => (!item.managerOnly || isManager(role)) && (!item.requesterOnly || canRequest(role))).map((item) => {
        const active = isNavActive(item.route, currentRoute);
        return (
          <Link
            key={item.route}
            to={item.route}
            onClick={() => setMenuOpen(false)}
            className={`shell-nav-item${active ? " shell-nav-item--active" : ""}${item.disabled ? " shell-nav-item--disabled" : ""}`}
            aria-current={active ? "page" : undefined}
            aria-disabled={item.disabled || undefined}
            data-active={active || undefined}
          >
            {item.label}
            {item.count && <span>{item.count}</span>}
          </Link>
        );
      })}
      <div className="shell-nav-spacer" />
      {BOTTOM_ITEMS.filter((item) => !item.managerOnly || isManager(role)).map((item) => {
        const active = isNavActive(item.route, currentRoute);
        const isSettings = item.route === "/settings";
        const isDisabled = isSettings ? settingsDisabled : item.disabled;
        return (
          <Link
            key={item.route}
            to={item.route}
            onClick={() => setMenuOpen(false)}
            className={`shell-nav-item${active ? " shell-nav-item--active" : ""}${isDisabled ? " shell-nav-item--disabled" : ""}`}
            aria-current={active ? "page" : undefined}
            aria-disabled={isDisabled || undefined}
            data-active={active || undefined}
          >
            {item.label}
            {item.count && <span>{item.count}</span>}
          </Link>
        );
      })}
    </>
  );

  return (
    <div
      className="shell-mobile-menu-backdrop"
      onClick={(e) => {
        // Only close when the click lands on the backdrop itself; clicks on
        // the sheet (including the position:fixed theme menu, which is a
        // DOM descendant) bubble here but must not close it.
        if (e.target === e.currentTarget) setMenuOpen(false);
      }}
    >
      <div
        id="shell-mobile-menu"
        className="shell-mobile-menu"
        role="dialog"
        aria-modal="true"
        aria-label="Navigation"
        ref={menuRef}
      >
        <div className="shell-brand">
          <span className="shell-brand-signal">AT</span>
          All-Togetharr
        </div>
        <div className="shell-mobile-menu-items">
          {navLinks}
          {showAccount && user && (
            <div className="shell-mobile-account">
              <Link
                to="/account"
                className="shell-topbar-user"
                onClick={() => setMenuOpen(false)}
              >
                Signed in as {user.name}
              </Link>
              <button
                onClick={() => {
                  onLogout?.();
                  setMenuOpen(false);
                }}
                className="shell-btn shell-btn--ghost"
              >
                Sign out
              </button>
              <ThemePicker />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function SearchInput({
  ref,
  value,
  onChange,
  onSubmit,
  searchRef,
}: {
  ref: React.Ref<HTMLInputElement>;
  value: string;
  onChange: (val: string) => void;
  onSubmit: () => void;
  searchRef: React.RefObject<HTMLInputElement | null>;
}) {
  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      onSubmit();
    } else if (e.key === "Escape") {
      e.preventDefault();
      searchRef.current?.blur();
    }
  };

  return (
    <form
      role="search"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
      className="shell-search"
    >
      <input
        ref={ref}
        type="text"
        placeholder="Search library and TMDB"
        className="shell-search-input"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-keyshortcuts="Control+K Meta+K"
        title="Search (Ctrl+K)"
        aria-label="Search library and TMDB"
        onKeyDown={handleKeyDown}
      />
      <kbd className="shell-search-hint">Ctrl+K</kbd>
    </form>
  );
}



function TopBar({
  title,
  subtitle,
  user,
  onLogout,
  onMenuToggle,
  menuOpen,
  isMobile: isMobileProp,
  menuButtonRef,
}: {
  title: string;
  subtitle?: string;
  user: ShellUser;
  onLogout?: () => void;
  onMenuToggle?: () => void;
  menuOpen?: boolean;
  isMobile: boolean;
  menuButtonRef?: React.RefObject<HTMLButtonElement | null>;
}) {
  const searchRef = useRef<HTMLInputElement>(null);
  const [searchValue, setSearchValue] = useState("");
  const queryClient = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();

  // Sync search box with URL when on /search
  useLayoutEffect(() => {
    const params = new URLSearchParams(location.search);
    const q = params.get("q");
    setSearchValue(q ?? "");
  }, [location.search]);

  useEffect(() => {
    const handle = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select?.();
      }
    };
    window.addEventListener("keydown", handle);
    return () => window.removeEventListener("keydown", handle);
  }, []);

  const handleSearchSubmit = () => {
    const trimmed = searchValue.trim();
    if (!trimmed) return;
    navigate(`/search?q=${encodeURIComponent(trimmed)}`);
  };

  return (
    <header className="shell-topbar">
      {onMenuToggle && (
        <button
          ref={menuButtonRef}
          onClick={onMenuToggle}
          className="shell-btn shell-btn--ghost"
          aria-label="Open navigation"
          aria-expanded={Boolean(menuOpen)}
          aria-controls="shell-mobile-menu"
        >
          Menu
        </button>
      )}
      <div className="shell-topbar-title-wrap">
        <h1 className="shell-topbar-title" title={title}>{title}</h1>
        {subtitle && <span className="shell-topbar-subtitle">{subtitle}</span>}
      </div>
      <SearchInput
        ref={searchRef}
        value={searchValue}
        onChange={setSearchValue}
        onSubmit={handleSearchSubmit}
        searchRef={searchRef}
      />
      {!isMobileProp && (
        <div className="shell-account-group">
          {user && (
            <Link to="/account" className="shell-topbar-user" title={`Signed in as ${user.name}`}>
              Signed in as {user.name}
            </Link>
          )}
          {user && onLogout && (
            <button
              onClick={onLogout}
              className="shell-btn shell-btn--ghost"
            >
              Sign out
            </button>
          )}
          <ThemePicker />
        </div>
      )}
    </header>
  );
}

const EXACT_TITLES: Record<string, string> = {
  "/account": "Account",
  "/": "Home",
  "/discover": "Discover",
  "/library": "Library",
  "/requests": "Requests",
  "/queue": "Queue",
  "/calendar": "Calendar",
  "/system": "System",
  "/search": "Search",
};

const PREFIX_TITLES: Array<[string, string]> = [
  ["/discover", "Discover"],
  ["/movies/add", "Add movie"],
  ["/series/add", "Add series"],
  ["/movies/import", "Import movies"],
  ["/series/import", "Import series"],
  ["/library", "Library"],
  ["/titles/", "Library"],
  ["/wanted", "Wanted"],
  ["/calendar", "Calendar"],
  ["/settings", "Settings"],
  ["/queue", "Queue"],
  ["/system", "System"],
  ["/movies", "Library"],
];

/** A nav item is active on its own route and on any page below it ("/" only on "/"). */
export function isNavActive(route: string, pathname: string): boolean {
  if (route === pathname) return true;
  return route !== "/" && pathname.startsWith(`${route}/`);
}

function routeTitle(pathname: string): string {
  const exact = EXACT_TITLES[pathname];
  if (exact) return exact;
  for (const [prefix, title] of PREFIX_TITLES) {
    if (pathname.startsWith(prefix)) return title;
  }
  return "All-Togetharr";
}

export default function Shell(props: {
  children: React.ReactNode;
  user: ShellUser;
  onLogout?: () => void;
  subtitle?: string;
  role?: string | null;
}) {
  return (
    <PageTitleProvider>
      <ShellInner {...props} />
    </PageTitleProvider>
  );
}

function ShellInner({
  children,
  user,
  onLogout,
  subtitle,
  role,
}: {
  children: React.ReactNode;
  user: ShellUser;
  onLogout?: () => void;
  subtitle?: string;
  role?: string | null;
}) {
  const location = useLocation();
  const isMobile = useIsMobile();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const titleOverride = usePageTitleOverride();

  const routeTitleText = routeTitle(location.pathname);
  const title = titleOverride ?? routeTitleText;

  useEffect(() => {
    document.title = `${title} · All-Togetharr`;
  }, [title]);

  const settingsDisabled = role !== "admin";

  return (
    <div className="shell-root">
      {!isMobile && (
        <Navbar
          currentRoute={location.pathname}
          settingsDisabled={settingsDisabled}
          role={role}
        />
      )}
      <div className="shell-main">
        <TopBar
          title={title}
          subtitle={subtitle}
          user={user}
          onLogout={onLogout}
          onMenuToggle={isMobile ? () => setMenuOpen((o) => !o) : undefined}
          menuOpen={menuOpen}
          isMobile={isMobile}
        />
        <main className="shell-content">
          {isMobile && (
            <MobileMenu
              currentRoute={location.pathname}
              menuOpen={menuOpen}
              setMenuOpen={setMenuOpen}
              showAccount={true}
              user={user}
              onLogout={onLogout}
              settingsDisabled={settingsDisabled}
              role={role}
              menuButtonRef={menuButtonRef}
            />
          )}
          <CheckFailedNotice />
          <SignOutNotice />
          <div className="shell-outlet">
            <MobileSiteLink />
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
