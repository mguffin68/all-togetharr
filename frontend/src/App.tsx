import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { UseMutationResult } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route, useLocation, Navigate } from "react-router";
import Shell from "./shell/Shell";
import HomePage from "./home/HomePage";
import { fetchApi, fetchMe, ApiError } from "./api";
import { PageUserContext, currentSession, setSessionUser, userIdentity, watchSession } from "./session";
import { CheckFailedContext } from "./auth/CheckFailedNotice";
import { SignOutContext } from "./auth/SignOutNotice";
import { DeleteWarningProvider } from "./components/DeleteWarning";
import LibraryPage from "./library/LibraryPage";
import LibraryImportPage from "./library/LibraryImportPage";
import QueuePage from "./queue/QueuePage";
import RequestsPage from "./requests/RequestsPage";
import TitlePage from "./titles/TitlePage";
import AddMoviePage from "./add/AddMoviePage";
import SettingsPage from "./settings/SettingsPage";
import AccountPage from "./account/AccountPage";
import SettingsUnavailable from "./settings/SettingsUnavailable";
import WantedPage from "./wanted/WantedPage";
import SystemPage from "./system/SystemPage";
import CalendarPage from "./calendar/CalendarPage";
import DiscoverPage from "./discover/DiscoverPage";
import PreviewPage from "./discover/PreviewPage";
import DiscoverRowPage from "./discover/DiscoverRowPage";
import SearchPage from "./search/SearchPage";
import { useHealthChecks } from "./system/useHealthChecks";
import { isManager, canRequest } from "./roles";
import ManagersOnly from "./shell/ManagersOnly";
import LoginForm from "./auth/LoginForm";
import SetupForm from "./auth/SetupForm";
import SignedOutFrame from "./auth/SignedOutFrame";
import SetupFrame, { ACCOUNT_RAIL_STEPS } from "./setup/SetupFrame";
import SetupPage from "./setup/SetupPage";
import RouteErrorBoundary from "./shell/RouteErrorBoundary";
import PhoneShell, { isPhonePath } from "./phone/PhoneShell";
import { signInServer as resolveSignInServer, type SignInServer } from "./mediaServer";

function MoviesRedirect() {
  const location = useLocation();
  return <Navigate to={"/library" + location.search} replace />;
}

function IndexersRedirect() {
  const location = useLocation();
  return <Navigate to={"/settings/indexers" + location.search} replace />;
}

interface CheckQuery {
  isLoading: boolean;
  data?: unknown;
  error: unknown;
}

/**
 * The failure of a repeated check that got no answer. It says nothing about who is signed in, so
 * the last answer still counts. Any other failure, or one of the first check, is not passing.
 */
function passingFailure({ data, error }: CheckQuery): ApiError | null {
  const unanswered = error instanceof ApiError && (error.status === 0 || error.status >= 500);
  return unanswered && data !== undefined ? error : null;
}

const withoutPassingFailure = (query: CheckQuery): CheckQuery => ({
  isLoading: query.isLoading,
  error: passingFailure(query) ? null : query.error,
});

interface ShellContentProps {
  user: { name: string } | null | undefined;
  role: string | null;
  onLogout: () => void;
  setupQuery: CheckQuery;
  meQuery: CheckQuery;
  setupRequired: boolean;
  setupMutation: UseMutationResult<unknown, Error, { name: string; password: string }>;
  loginMutation: UseMutationResult<unknown, Error, { name: string; password: string }>;
  signInServer: SignInServer | null;
  serverLoginMutation: UseMutationResult<
    unknown,
    Error,
    { kind: "jellyfin" | "silo"; username: string; password: string }
  >;
}

function ShellContent({
  user,
  role,
  onLogout,
  setupQuery,
  meQuery,
  setupRequired,
  setupMutation,
  loginMutation,
  signInServer,
  serverLoginMutation,
}: ShellContentProps) {
  const location = useLocation();
  const isSetupPath =
    location.pathname === "/setup" || location.pathname.startsWith("/setup/");
  const setupState = (user as { setup_state?: string } | null | undefined)?.setup_state;
  const isAdmin = role === "admin";
  const setupActive =
    !!user && isAdmin && (setupState === "guide" || setupState === "checklist");
  const userKey = userIdentity(user);
  const [leavingSetup, setLeavingSetup] = useState<{
    userKey: string;
    path: string;
  } | null>(null);
  const leavingSetupTo =
    user && isAdmin && leavingSetup !== null && leavingSetup.userKey === userKey
      ? leavingSetup.path
      : null;

  const setupIsGuide = !!user && isAdmin && setupState === "guide";

  useEffect(() => {
    // Never carry an exit target across sign-out or a change of user.
    if (
      leavingSetup !== null &&
      (userKey === null || leavingSetup.userKey !== userKey)
    ) {
      setLeavingSetup(null);
    }
  }, [leavingSetup, userKey]);

  useEffect(() => {
    // Keep the target until the auth-me subscription shows the saved state;
    // an earlier render can still carry the old guide value.
    if (!isSetupPath && leavingSetup !== null && !setupIsGuide) {
      setLeavingSetup(null);
    }
  }, [isSetupPath, leavingSetup, setupIsGuide]);

  const handleLeaveSetup = (path: string) => {
    if (userKey === null || !isAdmin) return;
    setLeavingSetup({ userKey, path });
  };

  const healthChecksQuery = useHealthChecks({
    enabled:
      !!user &&
      isManager(role) &&
      !isSetupPath &&
      !(isAdmin && setupState === "guide"),
  });
  const isSettings = location.pathname.startsWith("/settings");
  const isRootSettings = location.pathname === "/settings" || location.pathname === "/settings/";
  const isSettingsDisabled = !isAdmin && (isSettings || isRootSettings);

  const shellSubtitle = (() => {
    if (location.pathname !== "/") return undefined;
    if (healthChecksQuery.isPending || healthChecksQuery.isError) return undefined;
    const items = healthChecksQuery.data?.items;
    if (!items) return undefined;
    return items.length === 0 ? "All clear" : undefined;
  })();

  const setupError = setupQuery.error as ApiError | null;
  const meError = meQuery.error as ApiError | null;

  if (
    setupRequired &&
    !setupQuery.isLoading &&
    !meQuery.isLoading &&
    !setupError &&
    !meError
  ) {
    return (
      <SetupFrame title="Set up All-Togetharr" steps={ACCOUNT_RAIL_STEPS}>
        <SetupForm setupMutation={setupMutation} />
      </SetupFrame>
    );
  }

  if (isSetupPath) {
    if (setupQuery.isLoading || meQuery.isLoading) {
      return <SetupFrame title="Set up All-Togetharr">{null}</SetupFrame>;
    }
    if (setupError || meError) {
      return <p role="alert">{setupError?.message ?? meError?.message}</p>;
    }
    if (!user) {
      return (
        <SetupFrame title="Set up All-Togetharr">
          <LoginForm
            loginMutation={loginMutation}
            serverLoginMutation={serverLoginMutation}
            signInServer={signInServer}
          />
        </SetupFrame>
      );
    }
    if (leavingSetupTo !== null) {
      return <Navigate to={leavingSetupTo} replace />;
    }
    if (!setupActive) {
      return <Navigate to="/" replace />;
    }
    return (
      <Routes key={userKey}>
        <Route
          path="/setup"
          element={<SetupPage onLogout={onLogout} onLeaveSetup={handleLeaveSetup} />}
        />
        <Route
          path="/setup/:step"
          element={<SetupPage onLogout={onLogout} onLeaveSetup={handleLeaveSetup} />}
        />
        <Route path="/setup/*" element={<Navigate to="/setup" replace />} />
      </Routes>
    );
  }

  if (setupIsGuide && leavingSetupTo === null) {
    return <Navigate to="/setup" replace />;
  }

  const renderContent = () => {
    if (setupQuery.isLoading || meQuery.isLoading) {
      return <div>Loading...</div>;
    }
    if (setupError || meError) {
      return <p role="alert">{setupError?.message ?? meError?.message}</p>;
    }
    if (user) {
      if (isSettingsDisabled) {
        return <SettingsUnavailable />;
      }
      return (
        <RouteErrorBoundary key={location.pathname}>
          <Routes>
            <Route path="/" element={<HomePage role={role} setupState={setupState} />} />
            <Route path="/discover" element={<DiscoverPage role={role} />} />
            <Route path="/discover/:row" element={<DiscoverRowPage role={role} />} />
            <Route path="/discover/:type/:tmdbId" element={<PreviewPage role={role} />} />
            <Route path="/search" element={<SearchPage role={role} />} />
            <Route path="/library" element={<LibraryPage role={role} />} />
            <Route path="/movies" element={<MoviesRedirect />} />
            <Route path="/requests" element={canRequest(role) ? <RequestsPage role={role} /> : <p>Requests are for household members who can request.</p>} />
            <Route path="/queue" element={isManager(role) ? <QueuePage role={role} /> : <ManagersOnly />} />
            <Route path="/calendar" element={<CalendarPage role={role} />} />
            <Route path="/activity" element={<Navigate to="/system/activity/history" replace />} />
            <Route path="/activity/history" element={<Navigate to="/system/activity/history" replace />} />
            <Route path="/activity/blocklist" element={<Navigate to="/system/activity/blocklist" replace />} />
            <Route path="/wanted/*" element={isManager(role) ? <WantedPage role={role} /> : <ManagersOnly />} />
            <Route path="/indexers" element={<IndexersRedirect />} />
            <Route path="/system/*" element={isManager(role) ? <SystemPage role={role} /> : <ManagersOnly />} />
            <Route path="/movies/add" element={<AddMoviePage role={role} />} />
            <Route path="/series/add" element={<AddMoviePage role={role} titleType="series" />} />
            <Route path="/movies/import" element={<LibraryImportPage role={role} />} />
            <Route path="/series/import" element={<LibraryImportPage role={role} titleType="series" />} />
            <Route path="/titles/:id" element={<TitlePage role={role} />} />
            <Route path="/account" element={<AccountPage role={role} />} />
            <Route path="/settings/*" element={<SettingsPage />} />
            <Route path="*" element={<p>Page not found.</p>} />
          </Routes>
        </RouteErrorBoundary>
      );
    }
    return (
      <LoginForm
        loginMutation={loginMutation}
        serverLoginMutation={serverLoginMutation}
        signInServer={signInServer}
      />
    );
  };

  if (!user) {
    const signedOutTitle =
      !setupQuery.isLoading && !meQuery.isLoading && !setupError && !meError
        ? "Sign in · All-Togetharr"
        : "All-Togetharr";
    return (
      <SignedOutFrame documentTitle={signedOutTitle}>{renderContent()}</SignedOutFrame>
    );
  }

  return (
    <Shell key={userKey} user={user} onLogout={onLogout} subtitle={shellSubtitle} role={role}>
      {renderContent()}
    </Shell>
  );
}

interface RootRouterProps extends ShellContentProps {
  phoneApiStatus: string | null;
  healthError: unknown;
  onRetry: () => void;
  isRetrying: boolean;
  setupData: unknown;
  onPageChange: () => void;
}

function RootRouter({
  phoneApiStatus,
  healthError,
  onRetry,
  isRetrying,
  setupData,
  onPageChange,
  ...shellProps
}: RootRouterProps) {
  const location = useLocation();
  const onPageChangeRef = useRef(onPageChange);
  onPageChangeRef.current = onPageChange;
  useEffect(() => onPageChangeRef.current(), [location.pathname]);
  if (isPhonePath(location.pathname)) {
    return (
      <PhoneShell
        apiStatus={phoneApiStatus}
        healthError={healthError}
        user={shellProps.user}
        role={shellProps.role}
        onLogout={shellProps.onLogout}
        onRetry={onRetry}
        isRetrying={isRetrying}
        setupQuery={{
          isLoading: shellProps.setupQuery.isLoading,
          data: setupData,
          error: shellProps.setupQuery.error,
        }}
        meQuery={shellProps.meQuery}
        setupRequired={shellProps.setupRequired}
        loginMutation={shellProps.loginMutation}
        signInServer={shellProps.signInServer}
        serverLoginMutation={shellProps.serverLoginMutation}
      />
    );
  }
  const failure = passingFailure(shellProps.setupQuery) ?? passingFailure(shellProps.meQuery);
  return (
    <CheckFailedContext value={failure?.message ?? null}>
      <ShellContent
        {...shellProps}
        setupQuery={withoutPassingFailure(shellProps.setupQuery)}
        meQuery={withoutPassingFailure(shellProps.meQuery)}
      />
    </CheckFailedContext>
  );
}

export default function App() {
  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: async ({ signal }) => {
      const res = await fetch("/api/health", { signal });
      if (!res.ok) throw new Error("API error");
      return res.json();
    },
  });
  const { data, isLoading, error: healthError } = healthQuery;

  const setupQuery = useQuery({
    queryKey: ["auth-setup"],
    queryFn: async () => fetchApi("/api/v1/auth/setup"),
  });

  const meQuery = useQuery({
    queryKey: ["auth-me"],
    queryFn: fetchMe,
    enabled: (setupQuery.data as { required?: boolean } | undefined)?.required === false,
  });

  const queryClient = useQueryClient();

  const signingOutRef = useRef<number | null>(null);
  const [routerKey, setRouterKey] = useState(0);

  useEffect(
    () =>
      watchSession(queryClient, (person, next) => {
        // A session that ended by itself keeps the address, so the same person can go on there.
        const askedFor = signingOutRef.current === currentSession();
        if (next === null ? !askedFor : next === person) return;
        // Replace the address before React draws the change, then start a new router on it.
        // navigate() would draw the old page for the new user first.
        const start = isPhonePath(window.location.pathname) ? "/m/discover" : "/";
        window.history.replaceState(null, "", start);
        setRouterKey((key) => key + 1);
      }),
    [queryClient],
  );

  function resetSignInMutations() {
    setupMutation.reset();
    loginMutation.reset();
    serverLoginMutation.reset();
  }

  const setupMutation = useMutation({
    mutationFn: async (data: { name: string; password: string }) =>
      fetchApi("/api/v1/auth/setup", {
        method: "POST",
        body: JSON.stringify(data),
      }),
    gcTime: 0,
    onSuccess: async (data) => {
      if (data && typeof data === "object" && "name" in data) {
        await setSessionUser(queryClient, data);
      }
      queryClient.setQueryData<{ required?: boolean }>(["auth-setup"], (prev) => ({
        ...(prev ?? {}),
        required: false,
      }));
      resetSignInMutations();
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["auth-setup"] });
    },
  });

  const loginMutation = useMutation({
    mutationFn: async (data: { name: string; password: string }) =>
      fetchApi("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify(data),
      }),
    gcTime: 0,
    onSuccess: async (data) => {
      if (data && typeof data === "object" && "name" in data) {
        await setSessionUser(queryClient, data);
      }
      resetSignInMutations();
    },
  });

  const serverLoginMutation = useMutation<
    unknown,
    Error,
    { kind: "jellyfin" | "silo"; username: string; password: string }
  >({
    mutationFn: async (data) =>
      fetchApi(`/api/v1/auth/${data.kind}`, {
        method: "POST",
        body: JSON.stringify({ username: data.username, password: data.password }),
      }),
    gcTime: 0,
    onSuccess: async (data) => {
      if (data && typeof data === "object" && "name" in data) {
        await setSessionUser(queryClient, data);
      }
      resetSignInMutations();
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.status === 404 || err.status === 409)) {
        void queryClient.invalidateQueries({ queryKey: ["auth-setup"] });
      }
    },
  });

  const [signOutFailure, setSignOutFailure] = useState({ count: 0, session: 0 });
  const logoutMutation = useMutation({
    mutationFn: async () => {
      try {
        await fetchApi("/api/v1/auth/logout", { method: "POST" });
      } catch (err) {
        // A 401 means the session is already gone, which is what was asked for.
        if (!(err instanceof ApiError && err.status === 401)) throw err;
      }
    },
    // Offline, fail at once instead of waiting and signing out later.
    networkMode: "always",
    onMutate: () => currentSession(),
    onSuccess: async (_data, _variables, startedIn) => {
      if (startedIn !== currentSession()) {
        // Someone else signed in meanwhile: ask the server who is signed in now.
        void queryClient.invalidateQueries({ queryKey: ["auth-me"] });
        return;
      }
      await setSessionUser(queryClient, null);
      resetSignInMutations();
    },
    onError: (_error, _variables, startedIn) => {
      setSignOutFailure((last) => {
        const session = startedIn ?? -1;
        if (session !== currentSession()) return last;
        return { count: last.session === session ? last.count + 1 : 1, session };
      });
    },
    onSettled: (_data, _error, _variables, startedIn) => {
      if (signingOutRef.current === startedIn) {
        signingOutRef.current = null;
      }
    },
  });
  const { mutate: sendLogout, isPending: signingOut } = logoutMutation;
  const signOut = useCallback(() => {
    const session = currentSession();
    if (signingOutRef.current === session) return;
    signingOutRef.current = session;
    sendLogout();
  }, [sendLogout]);

  let apiStatus: string | null;
  if (isLoading) {
    apiStatus = null;
  } else if (healthError || !data) {
    apiStatus = "API offline";
  } else {
    const commit =
      typeof data.commit === "string" && data.commit.trim()
        ? data.commit.trim()
        : "dev";
    apiStatus = `API ${data.version} · ${commit}`;
  }

  const setupData = (setupQuery.data as { required?: boolean } | undefined);
  const setupRequired = setupData?.required === true;
  const user = meQuery.data as { id?: number; name: string } | null | undefined;
  const isRetrying = healthQuery.isRefetching || setupQuery.isRefetching || meQuery.isRefetching;

  const handleRetry = () => {
    void healthQuery.refetch();
    void setupQuery.refetch();
    if (setupData?.required === false) {
      void meQuery.refetch();
    }
  };

  // A failure belongs to the session it happened in, never to the next user.
  const failures =
    user && signOutFailure.session === currentSession() ? signOutFailure.count : 0;
  const pending = signingOut && signingOutRef.current === currentSession();
  const signOutState = useMemo(
    () => ({ failures, pending, retry: signOut }),
    [failures, pending, signOut],
  );

  return (
    <DeleteWarningProvider user={userIdentity(user)}>
      <BrowserRouter key={routerKey}>
        <SignOutContext value={signOutState}>
          <PageUserContext value={user?.id ?? null}>
            <RootRouter
              phoneApiStatus={apiStatus}
              healthError={healthError}
              onRetry={handleRetry}
              isRetrying={isRetrying}
              setupData={setupQuery.data}
              user={user}
              onLogout={signOut}
              onPageChange={() => {
                if (failures > 0) setSignOutFailure({ count: 0, session: 0 });
              }}
              setupQuery={setupQuery}
              meQuery={meQuery}
              setupRequired={setupRequired}
              setupMutation={setupMutation}
              loginMutation={loginMutation}
              signInServer={resolveSignInServer(setupQuery.data)}
              serverLoginMutation={serverLoginMutation}
              role={(user as { role?: string } | null | undefined)?.role ?? null}
            />
          </PageUserContext>
        </SignOutContext>
      </BrowserRouter>
    </DeleteWarningProvider>
  );
}
