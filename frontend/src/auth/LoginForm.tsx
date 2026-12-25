import type { UseMutationResult } from "@tanstack/react-query";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { SignInServer } from "../mediaServer";

export function extractMessage(err: unknown): string {
  if (err && typeof err === "object" && "message" in err) {
    return (err as { message: unknown }).message as string;
  }
  return "An error occurred";
}

export type ServerLoginVariables = {
  kind: "jellyfin" | "silo";
  username: string;
  password: string;
};

interface LoginFormProps {
  loginMutation: UseMutationResult<unknown, Error, { name: string; password: string }>;
  serverLoginMutation?: UseMutationResult<unknown, Error, ServerLoginVariables>;
  signInServer?: SignInServer | null;
}

export default function LoginForm({
  loginMutation,
  serverLoginMutation,
  signInServer,
}: LoginFormProps) {
  const [activeTab, setActiveTab] = useState<"account" | "server">("account");
  const serverKey = signInServer ? `${signInServer.kind}:${signInServer.name}` : null;
  const previousServerKey = useRef<string | null>(serverKey);
  const accountTabRef = useRef<HTMLButtonElement>(null);
  const serverTabRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (previousServerKey.current === serverKey) return;
    previousServerKey.current = serverKey;
    if (serverKey === null) setActiveTab("account");
  }, [serverKey]);

  const switchTab = (tab: "account" | "server") => {
    setActiveTab(tab);
    loginMutation.reset();
    serverLoginMutation?.reset();
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const next = activeTab === "account" ? "server" : "account";
    switchTab(next);
    (next === "account" ? accountTabRef : serverTabRef).current?.focus();
  };

  if (signInServer && serverLoginMutation) {
    return (
      <>
        <h2 className="text-xl font-semibold mt-4">Sign in</h2>
        <nav className="settings-tabs" role="tablist" aria-label="Sign in tabs">
          <button
            ref={accountTabRef}
            id="login-tab-account"
            type="button"
            role="tab"
            aria-selected={activeTab === "account"}
            aria-controls="login-panel-account"
            tabIndex={activeTab === "account" ? 0 : -1}
            className={`settings-tab${activeTab === "account" ? " settings-tab--active" : ""}`}
            onClick={() => switchTab("account")}
            onKeyDown={handleTabKeyDown}
          >
            Account
          </button>
          <button
            ref={serverTabRef}
            id="login-tab-server"
            type="button"
            role="tab"
            aria-selected={activeTab === "server"}
            aria-controls="login-panel-server"
            tabIndex={activeTab === "server" ? 0 : -1}
            className={`settings-tab${activeTab === "server" ? " settings-tab--active" : ""}`}
            onClick={() => switchTab("server")}
            onKeyDown={handleTabKeyDown}
          >
            {signInServer.name}
          </button>
        </nav>
        {activeTab === "account" ? (
          <div role="tabpanel" id="login-panel-account" aria-labelledby="login-tab-account">
            <AccountForm
              loginMutation={loginMutation}
              serverLoginMutation={serverLoginMutation}
            />
          </div>
        ) : (
          <div role="tabpanel" id="login-panel-server" aria-labelledby="login-tab-server">
            <ServerLoginForm
              key={serverKey}
              server={signInServer}
              mutation={serverLoginMutation}
              resetOther={() => loginMutation.reset()}
            />
          </div>
        )}
      </>
    );
  }

  return (
    <>
      <h2 className="text-xl font-semibold mt-4">Sign in</h2>
      <AccountForm
        loginMutation={loginMutation}
        serverLoginMutation={serverLoginMutation}
      />
      {serverLoginMutation?.isError && (
        <p role="alert" className="text-red-600 dark:text-red-400">
          {extractMessage(serverLoginMutation.error)}
        </p>
      )}
    </>
  );
}

function AccountForm({
  loginMutation,
  serverLoginMutation,
}: {
  loginMutation: UseMutationResult<unknown, Error, { name: string; password: string }>;
  serverLoginMutation?: UseMutationResult<unknown, Error, ServerLoginVariables>;
}) {
  return (
    <form
      className="mt-4 space-y-3 max-w-sm"
      onSubmit={(e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const name = (form.elements.namedItem("name") as HTMLInputElement).value;
        const password = (form.elements.namedItem("password") as HTMLInputElement).value;
        serverLoginMutation?.reset();
        loginMutation.mutate({ name, password });
      }}
    >
      <div>
        <label htmlFor="name" className="block text-sm font-medium">
          Name
        </label>
        <input
          id="name"
          name="name"
          type="text"
          autoComplete="username"
          className="settings-field mt-1"
        />
      </div>
      <div>
        <label htmlFor="password" className="block text-sm font-medium">
          Password
        </label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="current-password"
          className="settings-field mt-1"
        />
      </div>
      <button
        type="submit"
        disabled={loginMutation.isPending}
        className="btn btn--primary"
      >
        Sign in
      </button>
      {loginMutation.isError && (
        <p role="alert" className="text-red-600 dark:text-red-400">
          {extractMessage(loginMutation.error)}
        </p>
      )}
    </form>
  );
}

function ServerLoginForm({
  server,
  mutation,
  resetOther,
}: {
  server: SignInServer;
  mutation: UseMutationResult<unknown, Error, ServerLoginVariables>;
  resetOther: () => void;
}) {
  const name = server.name;
  const isSilo = server.kind === "silo";
  const hintId = "jf-name-hint";

  return (
    <form
      className="mt-4 space-y-3 max-w-sm"
      onSubmit={(e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const username = (form.elements.namedItem("jf-name") as HTMLInputElement).value;
        const password = (form.elements.namedItem("jf-password") as HTMLInputElement).value;
        resetOther();
        mutation.mutate({ kind: server.kind, username, password });
      }}
    >
      <div>
        <label htmlFor="jf-name" className="block text-sm font-medium">
          {name} username
        </label>
        <input
          id="jf-name"
          name="jf-name"
          type="text"
          autoComplete="username"
          className="settings-field mt-1"
          aria-describedby={isSilo ? hintId : undefined}
        />
        {isSilo && (
          <p id={hintId} className="text-gray-500 dark:text-gray-400 text-sm">
            If your Silo account has more than one profile, type name#Profile. For a profile
            with a PIN, type password#PIN.
          </p>
        )}
      </div>
      <div>
        <label htmlFor="jf-password" className="block text-sm font-medium">
          Password
        </label>
        <input
          id="jf-password"
          name="jf-password"
          type="password"
          autoComplete="current-password"
          className="settings-field mt-1"
        />
      </div>
      <button
        type="submit"
        disabled={mutation.isPending}
        className="btn btn--primary"
      >
        Sign in with {name}
      </button>
      <p className="text-gray-500 dark:text-gray-400 text-sm">
        Your first sign-in creates a requester account. An admin can change your role.
      </p>
      {mutation.isError && (
        <p role="alert" className="text-red-600 dark:text-red-400">
          {extractMessage(mutation.error)}
        </p>
      )}
    </form>
  );
}
