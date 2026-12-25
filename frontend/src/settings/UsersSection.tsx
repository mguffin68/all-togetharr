import { Fragment, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { resolveActiveServer, useSavedMediaServers } from "../mediaServer";

export interface User {
  id: number;
  name: string;
  role: "admin" | "manager" | "requester" | "viewer";
  auth_source: "local" | "jellyfin" | "silo" | "oidc";
  jellyfin_user_id: string | null;
  silo_linked?: boolean;
  created_at: string;
}

interface JellyfinUser {
  id: string;
  name: string;
}

interface UsersResponse {
  items: User[];
}

function formatAuthSource(source: string): string {
  switch (source) {
    case "local":
      return "Local";
    case "jellyfin":
      return "Jellyfin";
    case "silo":
      return "Silo";
    case "oidc":
      return "OIDC";
    default:
      return source;
  }
}

function formatDate(dateStr: string): string {
  return new Date(dateStr).toLocaleDateString();
}

export default function UsersSection() {
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [resetPasswordId, setResetPasswordId] = useState<number | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);
  const [siloUnlinkConfirmId, setSiloUnlinkConfirmId] = useState<number | null>(null);
  const [statusMsg, setStatusMsg] = useState("");

  const setupQuery = useQuery({
    queryKey: ["auth-setup"],
    queryFn: () => fetchApi("/api/v1/auth/setup"),
    staleTime: Infinity,
  });
  const serversQuery = useSavedMediaServers();
  const activeServer = resolveActiveServer(setupQuery.data, serversQuery.data);
  const siloActive = activeServer?.kind === "silo";
  const serverName = activeServer?.name ?? "Jellyfin";
  const setupData = setupQuery.data as { media_server?: unknown } | undefined;
  const waitingForServers =
    setupQuery.isLoading ||
    (setupData !== undefined &&
      "media_server" in setupData &&
      setupData.media_server === null &&
      serversQuery.isLoading);

  const meQuery = useQuery({
    queryKey: ["auth-me"],
    queryFn: () => (fetchApi("/api/v1/auth/me") as Promise<User>),
    retry: false,
  });

  const { data, isPending, isError, error: listError, refetch } = useQuery<User[]>({
    queryKey: ["users"],
    queryFn: () => (fetchApi("/api/v1/users") as Promise<UsersResponse>).then((res) => res.items),
  });

  const jellyfinUsersQuery = useQuery({
    queryKey: ["jellyfin-users"],
    queryFn: () =>
      (
        fetchApi("/api/v1/import-lists/jellyfin-users") as Promise<{
          items: JellyfinUser[];
        }>
      ).then((res) => res.items),
    enabled: !siloActive && !waitingForServers,
    retry: false,
  });

  const roleMutation = useMutation({
    mutationFn: async ({ id, role }: { id: number; role: string }) =>
      fetchApi(`/api/v1/users/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ role }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
    },
    onError: () => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
    },
  });

  const linkMutation = useMutation({
    mutationFn: async ({ id, jellyfin_user_id }: { id: number; jellyfin_user_id: string | null }) =>
      fetchApi(`/api/v1/users/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ jellyfin_user_id }),
      }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      const name = data?.find((u) => u.id === variables.id)?.name ?? "";
      setStatusMsg(`Jellyfin link saved for ${name}.`);
    },
    onError: (err) => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      setStatusMsg((err as ApiError).message);
    },
  });

  const siloUnlinkMutation = useMutation({
    mutationFn: async (user: User) =>
      fetchApi(`/api/v1/users/${user.id}`, {
        method: "PATCH",
        body: JSON.stringify({ silo_user_id: null }),
      }),
    onSuccess: (_data, user) => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      setSiloUnlinkConfirmId(null);
      setStatusMsg(`Silo link removed for ${user.name}.`);
    },
    onError: (err, user) => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      setSiloUnlinkConfirmId(null);
      setStatusMsg((err as ApiError).message);
    },
  });

  const passwordMutation = useMutation<User, ApiError, { id: number; password: string }>({
    mutationFn: async ({ id, password }) =>
      fetchApi(`/api/v1/users/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ password }),
      }) as Promise<User>,
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      setResetPasswordId(null);
      setStatusMsg(`Password changed for ${data.name}. They need to sign in again.`);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (userId: number) =>
      fetchApi(`/api/v1/users/${userId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      setDeleteConfirmId(null);
    },
  });

  const addMutation = useMutation({
    mutationFn: async (body: { name: string; role: string; password: string }) =>
      fetchApi("/api/v1/users", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      setAdding(false);
    },
  });

  const signedInUserId = meQuery.data?.id;
  const jellyfinUsers = jellyfinUsersQuery.data;

  if (isPending) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Users</h2>
        <div className="panel-body">
          <p className="mute">Requesters can browse and request titles. Viewers can only browse. People who sign in with {serverName} are added here automatically.</p>
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ))}
        </div>
      </section>
    );
  }

  const roleError = (roleMutation.error as ApiError | null)?.message ?? null;
  const passwordError = (passwordMutation.error as ApiError | null)?.message ?? null;
  const deleteError = (deleteMutation.error as ApiError | null)?.message ?? null;
  const addError = (addMutation.error as ApiError | null)?.message ?? null;

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Users</h2>
      <div className="panel-body">
        <p className="mute">Requesters can browse and request titles. Viewers can only browse. People who sign in with {serverName} are added here automatically.</p>
        <table className="settings-table users-table">
          <thead>
            <tr>
              <th className="settings-col-name">Name</th>
              <th>Role</th>
              <th className="hide-mobile">Signs in with</th>
              <th className="hide-mobile">{siloActive ? "Silo account" : "Jellyfin user"}</th>
              <th className="hide-mobile">Added</th>
              <th className="settings-col-actions">Actions</th>
            </tr>
          </thead>
          <tbody>
            {data?.map((user) => {
              const isMe = user.id === signedInUserId;
              const storedJellyfinId = user.jellyfin_user_id;
              return (
                <Fragment key={user.id}>
                  <tr>
                    <td className="settings-col-name">
                      {user.name}{isMe && <>{" "}<span className="mute">(you)</span></>}
                    </td>
                    <td>
                      <select
                        className="settings-field"
                        aria-label={`Role for ${user.name}`}
                        value={user.role}
                        onChange={(e) => {
                          const newRole = e.target.value;
                          if (newRole === user.role) return;
                          roleMutation.mutate({ id: user.id, role: newRole });
                        }}
                        disabled={roleMutation.isPending}
                      >
                        <option value="admin">Admin</option>
                        <option value="manager">Manager</option>
                        <option value="requester">Requester</option>
                        <option value="viewer">Viewer</option>
                      </select>
                    </td>
                    <td className="hide-mobile">{formatAuthSource(user.auth_source)}</td>
                    <td className="hide-mobile">
                      {siloActive ? (
                        siloUnlinkConfirmId === user.id ? (
                          <span>
                            <button
                              className="btn btn--danger"
                              onClick={() => siloUnlinkMutation.mutate(user)}
                              disabled={siloUnlinkMutation.isPending}
                            >
                              Confirm
                            </button>{" "}
                            <button
                              className="btn btn--ghost"
                              onClick={() => setSiloUnlinkConfirmId(null)}
                              disabled={siloUnlinkMutation.isPending}
                            >
                              Cancel
                            </button>
                          </span>
                        ) : (
                          <span>
                            {user.silo_linked === true ? "Linked" : "Not linked"}
                            {user.silo_linked === true && user.auth_source !== "silo" && (
                              <>
                                {" "}
                                <button
                                  className="btn"
                                  onClick={() => setSiloUnlinkConfirmId(user.id)}
                                  disabled={siloUnlinkMutation.isPending}
                                >
                                  Unlink
                                </button>
                              </>
                            )}
                          </span>
                        )
                      ) : user.auth_source === "jellyfin" ? (
                        jellyfinUsers?.find((ju) => ju.id === storedJellyfinId)?.name ?? "Linked"
                      ) : jellyfinUsers ? (
                        <select
                          className="settings-field"
                          aria-label={`Jellyfin user for ${user.name}`}
                          value={storedJellyfinId ?? ""}
                          onChange={(e) => {
                            const value = e.target.value;
                            linkMutation.mutate({ id: user.id, jellyfin_user_id: value || null });
                          }}
                          disabled={linkMutation.isPending}
                        >
                          <option value="">Not linked</option>
                          {jellyfinUsers.map((ju) => (
                            <option key={ju.id} value={ju.id}>{ju.name}</option>
                          ))}
                          {storedJellyfinId && !jellyfinUsers.some((ju) => ju.id === storedJellyfinId) && (
                            <option value={storedJellyfinId}>Unknown Jellyfin user</option>
                          )}
                        </select>
                      ) : (
                        storedJellyfinId ? "Linked" : "Not linked"
                      )}
                    </td>
                    <td className="hide-mobile">{formatDate(user.created_at)}</td>
                    <td className="settings-col-actions">
                      <span>
                        {user.auth_source === "local" && resetPasswordId !== user.id && (
                          <button
                            className="btn"
                            onClick={() => setResetPasswordId(user.id)}
                            disabled={passwordMutation.isPending}
                          >
                            Reset password
                          </button>
                        )}
                        {!isMe && (
                          <>
                            {deleteConfirmId === user.id ? (
                              <span>
                                <button
                                  className="btn btn--danger"
                                  onClick={() => deleteMutation.mutate(user.id)}
                                  disabled={deleteMutation.isPending}
                                >
                                  Confirm
                                </button>{" "}
                                <button
                                  className="btn btn--ghost"
                                  onClick={() => setDeleteConfirmId(null)}
                                  disabled={deleteMutation.isPending}
                                >
                                  Cancel
                                </button>
                              </span>
                            ) : (
                              <button
                                className="btn btn--danger"
                                onClick={() => setDeleteConfirmId(user.id)}
                                disabled={deleteMutation.isPending}
                              >
                                Remove
                              </button>
                            )}
                          </>
                        )}
                      </span>
                    </td>
                  </tr>
                  {resetPasswordId === user.id && (
                    <tr className="users-reset-row">
                      <td colSpan={6}>
                        <ResetPasswordForm
                          userId={user.id}
                          userName={user.name}
                          onSubmit={(password) => passwordMutation.mutate({ id: user.id, password })}
                          onCancel={() => setResetPasswordId(null)}
                          isPending={passwordMutation.isPending}
                          error={passwordError}
                        />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {data && data.length === 0 && (
              <tr>
                <td colSpan={6} className="panel-off">
                  No users yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {(roleError || deleteError) && (
          <p className="panel-error mt-2">{roleError ?? deleteError}</p>
        )}
        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load users.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}
        {adding && (
          <AddUserForm
            error={addError ?? null}
            onSubmit={(name, role, password) => addMutation.mutate({ name, role, password })}
            isPending={addMutation.isPending}
            onCancel={() => setAdding(false)}
          />
        )}
        {!adding && data && (
          <button className="btn settings-add-btn" onClick={() => setAdding(true)}>
            Add user
          </button>
        )}
        <p className="mute" role="status" aria-live="polite">{statusMsg}</p>
      </div>
    </section>
  );
}

function ResetPasswordForm({
  userId,
  userName,
  onSubmit,
  onCancel,
  isPending,
  error,
}: {
  userId: number;
  userName: string;
  onSubmit: (password: string) => void;
  onCancel: () => void;
  isPending: boolean;
  error: string | null;
}) {
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <form
      className="settings-add-form users-reset-form"
      onSubmit={(e) => {
        e.preventDefault();
        const password = inputRef.current?.value;
        if (password) onSubmit(password);
      }}
    >
      <input
        ref={inputRef}
        type="password"
        aria-label={`New password for ${userName}`}
        placeholder={`New password for ${userName}`}
        autoComplete="new-password"
        className="settings-field"
        autoFocus
      />
      <div className="form-actions">
        <button type="submit" className="btn btn--primary" disabled={isPending}>
          Save
        </button>
        <button type="button" className="btn btn--ghost" onClick={onCancel} disabled={isPending}>
          Cancel
        </button>
      </div>
      {error && <p className="panel-error mt-1">{error}</p>}
    </form>
  );
}

function AddUserForm({
  error,
  onSubmit,
  isPending,
  onCancel,
}: {
  error: string | null;
  onSubmit: (name: string, role: string, password: string) => void;
  isPending: boolean;
  onCancel: () => void;
}) {
  const nameRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const [role, setRole] = useState("requester");

  return (
    <form
      className="settings-add-form"
      onSubmit={(e) => {
        e.preventDefault();
        const name = nameRef.current?.value?.trim();
        const password = passwordRef.current?.value;
        if (name && password) onSubmit(name, role, password);
      }}
    >
      <input
        ref={nameRef}
        type="text"
        placeholder="Name"
        autoComplete="off"
        aria-label="Name"
        className="settings-field"
      />
      <select
        className="settings-field"
        aria-label="Role"
        value={role}
        onChange={(e) => setRole(e.target.value)}
      >
        <option value="admin">Admin</option>
        <option value="manager">Manager</option>
        <option value="requester">Requester</option>
        <option value="viewer">Viewer</option>
      </select>
      <input
        ref={passwordRef}
        type="password"
        placeholder="Password"
        autoComplete="off"
        aria-label="Password"
        className="settings-field"
      />
      <p className="mute">At least 8 characters.</p>
      <div className="form-actions">
        <button type="submit" className="btn btn--primary" disabled={isPending}>
          Add
        </button>
        <button type="button" className="btn btn--ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>
      {error && <p className="panel-error mt-1">{error}</p>}
    </form>
  );
}
