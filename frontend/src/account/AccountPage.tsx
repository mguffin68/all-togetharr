import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";

interface LinkableServer {
  kind: string;
  name: string;
  active: boolean;
}

interface Me {
  id: number;
  name: string;
  role: string;
  auth_source: string;
  ntfy_topic?: string | null;
  jellyfin_linked?: boolean;
  silo_linked?: boolean;
  linkable_servers?: LinkableServer[];
}

const ROLE_LABELS: Record<string, string> = {
  admin: "Admin",
  manager: "Manager",
  requester: "Requester",
  viewer: "Viewer",
};

const SOURCE_LABELS: Record<string, string> = {
  local: "Local account",
  jellyfin: "Jellyfin",
  silo: "Silo",
  oidc: "OIDC",
};

const NTFY_TOPIC_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;
const NTFY_TOPIC_HINT = "Use 1 to 64 letters, numbers, - or _.";

function errorMessage(err: unknown): string {
  return err instanceof ApiError ? err.message : "";
}


function AccountLinkPanel({
  server,
  authSource,
  linked,
}: {
  server: LinkableServer;
  authSource: string;
  linked: boolean;
}) {
  const qc = useQueryClient();
  const { kind, name, active } = server;
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const refreshAfterLinkChange = () => {
    qc.invalidateQueries({ queryKey: ["auth-me"] });
    qc.invalidateQueries({ queryKey: ["watching"] });
  };

  const linkMutation = useMutation({
    mutationFn: async (vars: { username: string; password: string; reconnect: boolean }) =>
      fetchApi(`/api/v1/auth/me/${kind}-link`, {
        method: "POST",
        body: JSON.stringify({ username: vars.username, password: vars.password }),
      }),
    onSuccess: (_data, vars) => {
      setUsername("");
      setPassword("");
      setError("");
      setStatus(vars.reconnect ? "Reconnected." : "Linked.");
      refreshAfterLinkChange();
    },
    onError: (err) => {
      setStatus("");
      setPassword("");
      setError(errorMessage(err) || "Couldn't link the account.");
    },
  });

  const unlinkMutation = useMutation({
    mutationFn: async () =>
      fetchApi(`/api/v1/auth/me/${kind}-link`, { method: "DELETE" }),
    onSuccess: () => {
      setUsername("");
      setPassword("");
      setError("");
      setStatus("Unlinked.");
      refreshAfterLinkChange();
    },
    onError: (err) => {
      setStatus("");
      setPassword("");
      setError(errorMessage(err) || "Couldn't unlink the account.");
    },
  });

  // Silo sign-ins expire, so a linked person can sign in again to renew the
  // link. Accounts created through Silo see it too, even though they cannot
  // unlink.
  const showReconnect =
    kind === "silo" && (authSource === "silo" || (active && linked));

  const submitLink = () => {
    setStatus("");
    setError("");
    linkMutation.mutate({
      username: username.trim(),
      password,
      reconnect: showReconnect,
    });
  };

  const unlink = () => {
    setStatus("");
    setError("");
    unlinkMutation.mutate();
  };

  const hintId = `${kind}-name-hint`;
  const hint =
    kind === "silo" ? (
      <p id={hintId} className="mute">
        If your Silo account has more than one profile, type name#Profile. For a profile with a
        PIN, type password#PIN.
      </p>
    ) : null;

  const fields = (
    <>
      <div className="form-row">
        <label htmlFor={`${kind}-name`}>{name} name</label>
        <input
          id={`${kind}-name`}
          className="settings-field"
          type="text"
          autoComplete="username"
          value={username}
          onChange={(e) => {
            setStatus("");
            setError("");
            setUsername(e.target.value);
          }}
          disabled={linkMutation.isPending}
          aria-describedby={kind === "silo" ? hintId : undefined}
        />
      </div>
      <div className="form-row">
        <label htmlFor={`${kind}-password`}>{name} password</label>
        <input
          id={`${kind}-password`}
          className="settings-field"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => {
            setStatus("");
            setError("");
            setPassword(e.target.value);
          }}
          disabled={linkMutation.isPending}
        />
      </div>
    </>
  );

  const errorNode = error ? (
    <p className="panel-error" role="alert">
      {error}
    </p>
  ) : null;

  const statusNode = (
    <p className="mute" role="status" aria-live="polite">
      {status}
    </p>
  );

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (linkMutation.isPending || username.trim() === "") return;
    submitLink();
  };

  const reconnectButton = (
    <button
      type="submit"
      className="btn btn--primary"
      disabled={linkMutation.isPending || username.trim() === ""}
    >
      Reconnect
    </button>
  );

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">{name} account</h2>
      <div className="panel-body">
        {!active && (
          <p className="mute">
            {linked || authSource === kind
              ? `${name} isn't the active server. You're ready to sign in with it after a switch.`
              : `${name} isn't the active server yet. Link it now so you can sign in after a switch.`}
          </p>
        )}
        {authSource === kind ? (
          <form className="requests-group" onSubmit={handleSubmit}>
            <p className="panel-off">
              You sign in with {name}, so this account is already linked.
            </p>
            {showReconnect && (
              <>
                {hint}
                {fields}
                {errorNode}
                <div className="form-actions">{reconnectButton}</div>
                {statusNode}
              </>
            )}
          </form>
        ) : linked ? (
          <form className="requests-group" onSubmit={handleSubmit}>
            <p>{active ? `Linked. What you watch in ${name} shows on Home.` : "Linked."}</p>
            {errorNode}
            <div className="form-actions">
              <button
                type="button"
                className="btn"
                onClick={unlink}
                disabled={unlinkMutation.isPending || linkMutation.isPending}
              >
                Unlink
              </button>
            </div>
            {statusNode}
            {showReconnect && (
              <>
                {hint}
                {fields}
                <div className="form-actions">{reconnectButton}</div>
              </>
            )}
          </form>
        ) : (
          <form className="requests-group" onSubmit={handleSubmit}>
            <p className="mute">
              Sign in to {name} once to link this account. Your {name} password is checked and
              not stored.
            </p>
            {hint}
            {fields}
            {errorNode}
            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={linkMutation.isPending || username.trim() === ""}
              >
                Link
              </button>
            </div>
            {statusNode}
          </form>
        )}
      </div>
    </section>
  );
}

export default function AccountPage({ role }: { role?: string | null }) {
  const qc = useQueryClient();

  const meQuery = useQuery<Me | null>({
    queryKey: ["auth-me"],
    queryFn: () => fetchApi("/api/v1/auth/me") as Promise<Me>,
    refetchOnMount: "always",
  });

  const me = meQuery.data ?? null;

  const [topic, setTopic] = useState(me?.ntfy_topic ?? "");
  useEffect(() => {
    setTopic(me?.ntfy_topic ?? "");
  }, [me?.ntfy_topic]);

  const [topicStatus, setTopicStatus] = useState("");
  const [topicError, setTopicError] = useState("");

  const topicMutation = useMutation({
    mutationFn: async (value: string | null) =>
      fetchApi("/api/v1/auth/me/ntfy-topic", {
        method: "PATCH",
        body: JSON.stringify({ ntfy_topic: value }),
      }),
    onSuccess: (_data, value) => {
      setTopic(value ?? "");
      setTopicError("");
      setTopicStatus("Saved.");
      qc.invalidateQueries({ queryKey: ["auth-me"] });
    },
    onError: (err) => {
      setTopicStatus("");
      setTopicError(errorMessage(err) || "Couldn't save the topic.");
    },
  });

  const saveTopic = () => {
    const value = topic.trim();
    if (!NTFY_TOPIC_PATTERN.test(value)) {
      setTopicStatus("");
      setTopicError(NTFY_TOPIC_HINT);
      return;
    }
    setTopicStatus("");
    setTopicError("");
    topicMutation.mutate(value);
  };

  const clearTopic = () => {
    setTopicStatus("");
    setTopicError("");
    topicMutation.mutate(null);
  };

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [passwordStatus, setPasswordStatus] = useState("");
  const [passwordError, setPasswordError] = useState("");

  const passwordMutation = useMutation({
    mutationFn: async (body: { current_password: string; new_password: string }) =>
      fetchApi("/api/v1/auth/me/password", {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPasswordError("");
      setPasswordStatus("Password changed.");
    },
    onError: (err) => {
      setPasswordStatus("");
      setPasswordError(errorMessage(err) || "Couldn't change the password.");
    },
  });

  const changePassword = () => {
    if (newPassword !== confirmPassword) {
      setPasswordStatus("");
      setPasswordError("The new passwords don't match.");
      return;
    }
    setPasswordStatus("");
    setPasswordError("");
    passwordMutation.mutate({
      current_password: currentPassword,
      new_password: newPassword,
    });
  };

  // Only fail hard when there is nothing to show: a failed background refetch
  // must not wipe the panels or whatever the user has typed.
  if (meQuery.isError && !me) {
    const message = errorMessage(meQuery.error) || "Couldn't load your account.";
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Your details</h2>
        <div className="panel-body">
          <p className="panel-error">{message}</p>
        </div>
      </section>
    );
  }

  // Until we know who the user is, we don't know whether they have a password.
  if (!me) {
    return <p className="mute">Loading your account…</p>;
  }

  const authSource = me.auth_source || "local";
  const sourceLabel = SOURCE_LABELS[authSource] ?? authSource;
  const roleValue = me.role ?? role ?? "";
  const roleLabel = ROLE_LABELS[roleValue] ?? roleValue;
  const linkableServers: LinkableServer[] =
    me.linkable_servers ??
    (meQuery.isFetching ? [] : [{ kind: "jellyfin", name: "Jellyfin", active: true }]);

  return (
    <div>
      <section className="panel settings-panel">
        <h2 className="panel-head">Your details</h2>
        <div className="panel-body">
          <dl className="details-list">
            <dt>Name</dt>
            <dd>{me.name}</dd>
            <dt>Role</dt>
            <dd>{roleLabel}</dd>
            <dt>Signs in with</dt>
            <dd>{sourceLabel}</dd>
          </dl>
        </div>
      </section>

      {linkableServers.map((server) => (
        <AccountLinkPanel
          key={server.kind}
          server={server}
          authSource={authSource}
          linked={
            server.kind === "silo"
              ? me.silo_linked === true
              : me.jellyfin_linked === true
          }
        />
      ))}

      <section className="panel settings-panel">
        <h2 className="panel-head">Personal notifications</h2>
        <div className="panel-body">
          <p className="mute">
            Get a phone notification from ntfy when something you requested is ready or fails.
          </p>
          <div className="requests-group">
            <div className="form-row">
              <label htmlFor="ntfy-topic">ntfy topic</label>
              <input
                id="ntfy-topic"
                className="settings-field"
                type="text"
                value={topic}
                placeholder="my-topic"
                onChange={(e) => {
                  setTopicStatus("");
                  setTopicError("");
                  setTopic(e.target.value);
                }}
                disabled={topicMutation.isPending}
              />
            </div>
            <p className="help-text">The name of the ntfy topic your phone is subscribed to.</p>
            {topicError && (
              <p className="panel-error" role="alert">
                {topicError}
              </p>
            )}
            <div className="form-actions">
              <button
                className="btn btn--primary"
                onClick={saveTopic}
                disabled={topicMutation.isPending}
              >
                Save
              </button>
              <button className="btn" onClick={clearTopic} disabled={topicMutation.isPending}>
                Clear
              </button>
            </div>
            <p className="mute" role="status" aria-live="polite">
              {topicStatus}
            </p>
          </div>
        </div>
      </section>

      <section className="panel settings-panel">
        <h2 className="panel-head">Password</h2>
        <div className="panel-body">
          {authSource === "local" ? (
            <div className="requests-group">
              <div className="form-row">
                <label htmlFor="current-password">Current password</label>
                <input
                  id="current-password"
                  className="settings-field"
                  type="password"
                  value={currentPassword}
                  onChange={(e) => {
                    setPasswordStatus("");
                    setPasswordError("");
                    setCurrentPassword(e.target.value);
                  }}
                  disabled={passwordMutation.isPending}
                />
              </div>
              <div className="form-row">
                <label htmlFor="new-password">New password</label>
                <input
                  id="new-password"
                  className="settings-field"
                  type="password"
                  value={newPassword}
                  onChange={(e) => {
                    setPasswordStatus("");
                    setPasswordError("");
                    setNewPassword(e.target.value);
                  }}
                  disabled={passwordMutation.isPending}
                />
              </div>
              <div className="form-row">
                <label htmlFor="confirm-password">Confirm new password</label>
                <input
                  id="confirm-password"
                  className="settings-field"
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => {
                    setPasswordStatus("");
                    setPasswordError("");
                    setConfirmPassword(e.target.value);
                  }}
                  disabled={passwordMutation.isPending}
                />
              </div>
              {passwordError && (
                <p className="panel-error" role="alert">
                  {passwordError}
                </p>
              )}
              <div className="form-actions">
                <button
                  className="btn btn--primary"
                  onClick={changePassword}
                  disabled={passwordMutation.isPending}
                >
                  Change password
                </button>
              </div>
              <p className="mute" role="status" aria-live="polite">
                {passwordStatus}
              </p>
            </div>
          ) : (
            <p className="panel-off">
              You sign in with {sourceLabel}, so there is no password to change here.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}