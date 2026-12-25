import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { UseMutationResult } from "@tanstack/react-query";
import { extractMessage } from "../auth/LoginForm";
import type { ServerLoginVariables } from "../auth/LoginForm";
import type { SignInServer } from "../mediaServer";

interface PhoneLoginViewProps {
  loginMutation: UseMutationResult<unknown, Error, { name: string; password: string }>;
  serverLoginMutation?: UseMutationResult<unknown, Error, ServerLoginVariables>;
  signInServer?: SignInServer | null;
}

export default function PhoneLoginView({
  loginMutation,
  serverLoginMutation,
  signInServer,
}: PhoneLoginViewProps) {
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

  const hasServer = Boolean(signInServer && serverLoginMutation);

  const accountForm = (
    <>
      <form
        className="phone-form"
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const name = (form.elements.namedItem("name") as HTMLInputElement).value;
          const password = (form.elements.namedItem("password") as HTMLInputElement).value;
          serverLoginMutation?.reset();
          loginMutation.mutate({ name, password });
        }}
      >
        <div className="phone-field-group">
          <label htmlFor="phone-login-name" className="phone-label">
            Name
          </label>
          <input
            id="phone-login-name"
            name="name"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            className="phone-input"
            required
          />
        </div>
        <div className="phone-field-group">
          <label htmlFor="phone-login-password" className="phone-label">
            Password
          </label>
          <input
            id="phone-login-password"
            name="password"
            type="password"
            autoComplete="current-password"
            className="phone-input"
            required
          />
        </div>
        <button
          type="submit"
          disabled={loginMutation.isPending}
          className="phone-btn phone-btn--primary"
        >
          {loginMutation.isPending ? "Signing in…" : "Sign in"}
        </button>
        {loginMutation.isError && (
          <p role="alert" className="phone-error">
            {extractMessage(loginMutation.error)}
          </p>
        )}
      </form>
      {serverLoginMutation?.isError && (
        <p role="alert" className="phone-error">
          {extractMessage(serverLoginMutation.error)}
        </p>
      )}
    </>
  );

  return (
    <section className="phone-panel phone-login" aria-labelledby="phone-login-heading">
      <div className="phone-panel-head">
        <h2 id="phone-login-heading" className="phone-panel-title">
          Sign in
        </h2>
      </div>
      <div className="phone-panel-body">
        <p className="phone-lead">
          Use your All-Togetharr account to browse Discover and Library.
        </p>

        {hasServer && signInServer && (
          <div className="phone-tabs" role="tablist" aria-label="Sign in method">
            <button
              ref={accountTabRef}
              id="phone-login-tab-account"
              type="button"
              role="tab"
              aria-selected={activeTab === "account"}
              aria-controls="phone-login-panel-account"
              tabIndex={activeTab === "account" ? 0 : -1}
              className={`phone-tab${activeTab === "account" ? " phone-tab--active" : ""}`}
              onClick={() => switchTab("account")}
              onKeyDown={handleTabKeyDown}
            >
              Account
            </button>
            <button
              ref={serverTabRef}
              id="phone-login-tab-server"
              type="button"
              role="tab"
              aria-selected={activeTab === "server"}
              aria-controls="phone-login-panel-server"
              tabIndex={activeTab === "server" ? 0 : -1}
              className={`phone-tab${activeTab === "server" ? " phone-tab--active" : ""}`}
              onClick={() => switchTab("server")}
              onKeyDown={handleTabKeyDown}
            >
              {signInServer.name}
            </button>
          </div>
        )}

        {hasServer && signInServer && serverLoginMutation ? (
          activeTab === "server" ? (
            <div
              role="tabpanel"
              id="phone-login-panel-server"
              aria-labelledby="phone-login-tab-server"
            >
              <PhoneServerForm
                key={serverKey}
                server={signInServer}
                mutation={serverLoginMutation}
                resetOther={() => loginMutation.reset()}
              />
            </div>
          ) : (
            <div
              role="tabpanel"
              id="phone-login-panel-account"
              aria-labelledby="phone-login-tab-account"
            >
              {accountForm}
            </div>
          )
        ) : (
          accountForm
        )}
      </div>
    </section>
  );
}

function PhoneServerForm({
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
  const hintId = "phone-jf-name-hint";

  return (
    <form
      className="phone-form"
      onSubmit={(e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const username = (form.elements.namedItem("jf-username") as HTMLInputElement).value;
        const password = (form.elements.namedItem("jf-password") as HTMLInputElement).value;
        resetOther();
        mutation.mutate({ kind: server.kind, username, password });
      }}
    >
      <div className="phone-field-group">
        <label htmlFor="phone-jf-name" className="phone-label">
          {name} username
        </label>
        <input
          id="phone-jf-name"
          name="jf-username"
          type="text"
          autoComplete="username"
          autoCapitalize="none"
          autoCorrect="off"
          className="phone-input"
          required
          aria-describedby={isSilo ? hintId : undefined}
        />
        {isSilo && (
          <p id={hintId} className="phone-hint">
            If your Silo account has more than one profile, type name#Profile. For a profile
            with a PIN, type password#PIN.
          </p>
        )}
      </div>
      <div className="phone-field-group">
        <label htmlFor="phone-jf-password" className="phone-label">
          Password
        </label>
        <input
          id="phone-jf-password"
          name="jf-password"
          type="password"
          autoComplete="current-password"
          className="phone-input"
        />
      </div>
      <button
        type="submit"
        disabled={mutation.isPending}
        className="phone-btn phone-btn--primary"
      >
        {mutation.isPending ? "Signing in…" : `Sign in with ${name}`}
      </button>
      <p className="phone-hint">
        Your first sign-in creates a requester account. An admin can change your role.
      </p>
      {mutation.isError && (
        <p role="alert" className="phone-error">
          {extractMessage(mutation.error)}
        </p>
      )}
    </form>
  );
}
