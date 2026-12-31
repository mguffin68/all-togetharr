import { useState, Fragment } from "react";
import { ApiError } from "../api";
import { useSavedForm } from "../useSavedForm";
import {
  useChannels,
  useSettings,
  useSaveSettings,
  useCreateChannel,
  useUpdateChannel,
  useDeleteChannel,
  useTestChannel,
  EVENT_OPTIONS,
  EVENT_LABELS,
  type EventName,
  type ChannelType,
  type Channel,
  type SettingsForm,
  type SettingsResponse,
} from "./useNotifications";

// ── ntfy server settings panel ─────────────────────────────────────

function savedValues(data: SettingsResponse | undefined): SettingsForm {
  return { ntfy_base_url: data?.ntfy_base_url ?? "", app_url: data?.app_url ?? "" };
}

function NtfyServerPanel() {
  const settingsQuery = useSettings();
  const { form, changed, edit, keep, finish } = useSavedForm(savedValues(settingsQuery.data));
  const normalizedUrl = form.ntfy_base_url.trim().toLowerCase();
  let isNtfySh = false;
  if (normalizedUrl) {
    try {
      isNtfySh = new URL(normalizedUrl).hostname === "ntfy.sh";
    } catch {
      // Invalid, non-empty URLs are treated as self-hosted.
    }
  }
  const showHelp = normalizedUrl !== "" && !isNtfySh;

  const saveMutation = useSaveSettings((answer, sent) => finish(sent, savedValues(answer)));

  const error = (saveMutation.error as ApiError | null)?.message ?? null;

  if (!settingsQuery.data) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">ntfy server</h2>
        <div className="panel-body">
          {settingsQuery.isPending ? (
            <div className="settings-row">
              <span className="skeleton" />
              <span className="skeleton" />
            </div>
          ) : (
            <p className="panel-error">
              Couldn&apos;t load the ntfy server settings.{" "}
              <button className="retry-btn" onClick={() => settingsQuery.refetch()}>
                Retry
              </button>
            </p>
          )}
        </div>
      </section>
    );
  }

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">ntfy server</h2>
      <div className="panel-body">
        <label htmlFor="ntfy-base-url">Base URL</label>
        <input
          id="ntfy-base-url"
          className="settings-field"
          type="url"
          placeholder="https://ntfy.sh"
          value={form.ntfy_base_url}
          onChange={(e) => edit({ ntfy_base_url: e.target.value })}
          disabled={saveMutation.isPending}
          aria-describedby={showHelp ? "ntfy-server-help" : undefined}
        />
        {showHelp && (
          <p className="help-text mt-2" id="ntfy-server-help">
            Self-hosted server and iPhone? iOS push needs two settings in your
            ntfy server.yml: <code>base-url</code> set to this server's public
            URL, and <code>upstream-base-url: "https://ntfy.sh"</code>. Without
            them, messages only appear when the ntfy app is open.{" "}
            <a
              href="https://docs.ntfy.sh/config/#ios-instant-notifications"
              target="_blank"
              rel="noreferrer"
            >
              ntfy docs
            </a>
          </p>
        )}
        <label htmlFor="app-url" className="mt-2">
          App URL for links in notifications
        </label>
        <input
          id="app-url"
          className="settings-field"
          type="url"
          placeholder="https://media.example.com"
          value={form.app_url}
          onChange={(e) => edit({ app_url: e.target.value })}
          disabled={saveMutation.isPending}
          aria-describedby="app-url-help"
        />
        <p className="help-text mt-1" id="app-url-help">
          Optional. When set, notification links (e.g. in Discord embeds) point
          here. Leave empty for no links.
        </p>
        {error && <p className="panel-error mt-2">{error}</p>}
        <button
          className="btn btn--primary mt-2"
          onClick={() => {
            keep();
            saveMutation.mutate(form);
          }}
          disabled={saveMutation.isPending}
        >
          Save
        </button>
        <p className="mute mt-2" role="status" aria-live="polite">
          {saveMutation.isSuccess && !changed ? "Saved." : ""}
        </p>
      </div>
    </section>
  );
}

// ── Channel form (add / edit) ──────────────────────────────────────

// Bug 3: only the fields that belong to each type per the contract table
const TYPE_SETTINGS: Record<ChannelType, string[]> = {
  discord: ["webhook_url", "username", "avatar_url"],
  ntfy: ["topic", "token"],
  pushover: ["user_key", "app_token", "device", "priority", "sound"],
  webhook: ["url"],
};

// Human labels and placeholders for the per-type setting fields
const FIELD_LABELS: Record<string, string> = {
  webhook_url: "Discord webhook URL",
  username: "Bot name (optional)",
  avatar_url: "Avatar image URL (optional)",
  url: "Webhook URL",
  topic: "Topic",
  token: "Access token (optional)",
  user_key: "User or group key",
  app_token: "Application API token",
  device: "Devices (optional)",
  priority: "Priority",
  sound: "Sound (optional)",
};

const FIELD_PLACEHOLDERS: Record<string, string> = {
  webhook_url: "https://discord.com/api/webhooks/…",
  username: "all-togetharr",
  avatar_url: "https://…",
  url: "https://example.com/hook",
  topic: "family-media",
  token: "Optional",
  user_key: "30 letters or numbers",
  app_token: "30 letters or numbers",
  device: "phone,tablet",
  sound: "pushover",
};

// Pushover priority: a fixed set of levels, chosen from a dropdown
const PRIORITY_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Normal (default)" },
  { value: "-2", label: "Lowest (no alert)" },
  { value: "-1", label: "Low (quiet)" },
  { value: "1", label: "High" },
];

// Fields the user types blind; the rest are plain text inputs
const SECRET_FIELDS = new Set([
  "webhook_url",
  "url",
  "token",
  "user_key",
  "app_token",
]);

function ChannelForm({
  channel,
  typeOptions,
  onSubmit,
  isPending,
  error,
  onCancel,
}: {
  channel: Channel | null;
  typeOptions: { value: ChannelType; label: string }[];
  onSubmit: (body: {
    type?: ChannelType;
    name: string;
    enabled: boolean;
    events: EventName[];
    settings: Record<string, string>;
  }) => void;
  isPending: boolean;
  error: string | null;
  onCancel: () => void;
}) {
  const isEditing = channel !== null;

  const [name, setName] = useState(channel?.name ?? "");
  const [enabled, setEnabled] = useState(channel?.enabled ?? true);
  const [events, setEvents] = useState<EventName[]>(channel?.events ?? []);
  const [type, setType] = useState<ChannelType>(channel?.type ?? "discord");
  const [settings, setSettings] = useState<Record<string, string>>(
    channel?.settings ?? {},
  );

  const currentType: ChannelType = isEditing ? channel!.type : type;
  const secretsSet = new Set(channel?.secrets_set ?? []);

  const handleEventToggle = (event: EventName) => {
    setEvents((prev) =>
      prev.includes(event) ? prev.filter((e) => e !== event) : [...prev, event],
    );
  };

  // Bug 3: when Type changes, reset settings to {} for the new type
  const handleTypeChange = (newType: ChannelType) => {
    setType(newType);
    setSettings({});
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    // Bug 3: build body only from this type's fields
    const baseSettings: Record<string, string> = {};
    TYPE_SETTINGS[currentType].forEach((field) => {
      const val = settings[field];
      if (val !== undefined) {
        baseSettings[field] = val;
      }
    });
    // For editing, include secret fields that have saved values (even if blank)
    if (isEditing && channel) {
      TYPE_SETTINGS[currentType].forEach((field) => {
        if (channel.secrets_set.includes(field) && !(field in baseSettings)) {
          baseSettings[field] = "";
        }
      });
    }
    if (isEditing) {
      onSubmit({
        name: name.trim(),
        enabled,
        events,
        settings: baseSettings,
      } as {
        name: string;
        enabled: boolean;
        events: EventName[];
        settings: Record<string, string>;
      });
    } else {
      onSubmit({
        type: currentType,
        name: name.trim(),
        enabled,
        events,
        settings: baseSettings,
      });
    }
  };

  const handleCancel = () => {
    setName(channel?.name ?? "");
    setEnabled(channel?.enabled ?? true);
    setEvents(channel?.events ?? []);
    setType(channel?.type ?? "discord");
    setSettings(channel?.settings ?? {});
    onCancel();
  };

  // Bug 4: ntfy has topic + token only (no url); url belongs to webhook.
  // One div.form-row per field: the label sits above its input (AccountPage pattern).
  const renderSettingField = (fieldName: string) => {
    const isSecret = SECRET_FIELDS.has(fieldName);
    const placeholder =
      isSecret && secretsSet.has(fieldName)
        ? "Saved. Leave blank to keep."
        : (FIELD_PLACEHOLDERS[fieldName] ?? "");
    return (
      <div className="form-row" key={fieldName}>
        <label htmlFor={`channel-${fieldName}`}>
          {FIELD_LABELS[fieldName] ?? fieldName}
        </label>
        {fieldName === "priority" ? (
          <select
            id={`channel-${fieldName}`}
            className="settings-field"
            value={settings[fieldName] ?? ""}
            onChange={(e) =>
              setSettings((prev) => ({ ...prev, [fieldName]: e.target.value }))
            }
          >
            {PRIORITY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        ) : (
          <input
            id={`channel-${fieldName}`}
            className="settings-field"
            type={isSecret ? "password" : "text"}
            placeholder={placeholder}
            value={settings[fieldName] ?? ""}
            autoComplete={isSecret ? "off" : undefined}
            onChange={(e) =>
              setSettings((prev) => ({ ...prev, [fieldName]: e.target.value }))
            }
          />
        )}
      </div>
    );
  };

  return (
    <form
      className="settings-add-form settings-stack"
      onSubmit={handleSubmit}
      noValidate
    >
      {/* Type: select only when adding, read-only text when editing */}
      <div className="form-row">
        {isEditing ? (
          <>
            <label>Type</label>
            <span className="mute">{TYPE_LABELS[currentType]}</span>
          </>
        ) : (
          <>
            <label htmlFor="channel-type">Type</label>
            <select
              id="channel-type"
              className="settings-field"
              value={type}
              onChange={(e) => handleTypeChange(e.target.value as ChannelType)}
              disabled={isPending}
            >
              {typeOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </>
        )}
      </div>

      {/* Name */}
      <div className="form-row">
        <label htmlFor="channel-name">Name</label>
        <input
          id="channel-name"
          className="settings-field"
          type="text"
          placeholder="Channel name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={isPending}
        />
      </div>

      {/* Enabled checkbox — one row of its own */}
      <label className="form-row--check">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => setEnabled(e.target.checked)}
          disabled={isPending}
        />
        Enabled
      </label>

      {/* Type-specific settings, one row per field */}
      {TYPE_SETTINGS[currentType].map((fieldName) =>
        renderSettingField(fieldName),
      )}

      {/* Events checklist — heading + one checkbox per line (bug 6) */}
      <div className="form-row">
        <span className="requests-group-head">Events</span>
        {EVENT_OPTIONS.map((event) => (
          <label key={event} className="form-row--check">
            <input
              type="checkbox"
              checked={events.includes(event)}
              onChange={() => handleEventToggle(event)}
              disabled={isPending}
            />
            {EVENT_LABELS[event]}
          </label>
        ))}
      </div>

      {error && <p className="panel-error mt-1">{error}</p>}

      <div className="form-actions">
        <button type="submit" className="btn btn--primary" disabled={isPending}>
          {isEditing ? "Save" : "Add"}
        </button>
        <button
          type="button"
          className="btn btn--ghost"
          onClick={handleCancel}
          disabled={isPending}
        >
          Cancel
        </button>
      </div>
    </form>
  );
}

// ── Channels panel ─────────────────────────────────────────────────

const TYPE_LABELS: Record<ChannelType, string> = {
  discord: "Discord",
  ntfy: "ntfy",
  pushover: "Pushover",
  webhook: "Webhook",
};

const TYPE_OPTIONS: { value: ChannelType; label: string }[] = [
  { value: "discord", label: "Discord" },
  { value: "ntfy", label: "ntfy" },
  { value: "pushover", label: "Pushover" },
  { value: "webhook", label: "Webhook" },
];

/** Tells channels apart. The id alone does not: a new channel can get the id of a deleted one. */
const channelKey = (channel: Channel) => `${channel.id} ${channel.created_at}`;

function ChannelsPanel() {
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Channel | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);
  const [testResults, setTestResults] = useState<Record<number, string>>({});
  const [deleteErrors, setDeleteErrors] = useState<Record<string, string>>({});

  const { data: channels, isPending, isError, refetch } = useChannels();

  const createMutation = useCreateChannel(() => {
    setAdding(false);
  });

  const updateMutation = useUpdateChannel(() => {
    setEditing(null);
  });

  const deleteMutation = useDeleteChannel(() => {
    setDeleteConfirmId(null);
  });

  const testMutation = useTestChannel();

  // Bug 2: include mutation.isPending so row re-enables after success/error
  const isRowPending = (id: number) => {
    return (
      (deleteMutation.isPending && deleteMutation.variables === id) ||
      (testMutation.isPending && testMutation.variables === id)
    );
  };

  const addError = (createMutation.error as ApiError | null)?.message ?? null;
  const editError = (updateMutation.error as ApiError | null)?.message ?? null;

  const handleAdd = () => {
    createMutation.reset();
    updateMutation.reset();
    setEditing(null);
    setAdding(true);
  };

  const handleEdit = (channel: Channel) => {
    createMutation.reset();
    updateMutation.reset();
    setAdding(false);
    setEditing(channel);
  };

  const handleCancelAdd = () => {
    createMutation.reset();
    updateMutation.reset();
    setAdding(false);
    setEditing(null);
  };

  const handleCancelEdit = () => {
    createMutation.reset();
    updateMutation.reset();
    setEditing(null);
  };

  const handleTest = (id: number) => {
    setTestResults((prev) => ({ ...prev, [id]: "" }));
    testMutation.mutate(id, {
      onSuccess: () => {
        setTestResults((prev) => ({ ...prev, [id]: "Test sent." }));
      },
      onError: (err) => {
        const message = (err as ApiError).message ?? "Failed";
        setTestResults((prev) => ({ ...prev, [id]: message }));
      },
    });
  };

  // Not mutate's own onError: that is skipped when another delete starts meanwhile.
  const handleDelete = (channel: Channel) => {
    setDeleteErrors({});
    deleteMutation.mutateAsync(channel.id).catch((err: Error) => {
      setDeleteErrors((prev) => ({ ...prev, [channelKey(channel)]: err.message }));
    });
  };

  const handleCancelDelete = (channel: Channel) => {
    setDeleteConfirmId(null);
    setDeleteErrors((prev) => ({ ...prev, [channelKey(channel)]: "" }));
  };

  if (isPending) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Channels</h2>
        <div className="panel-body">
          <p className="mute">
            Channels let you send notifications when media pipeline events happen.
          </p>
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

  // Bug 9: if the first GET fails, show only error + Retry, not empty table
  if (!channels) {
    return (
      <section className="panel settings-panel">
        <h2 className="panel-head">Channels</h2>
        <div className="panel-body">
          <p className="panel-error mt-2">
            Couldn&apos;t load channels.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        </div>
      </section>
    );
  }

  return (
    <section className="panel settings-panel">
      <h2 className="panel-head">Channels</h2>
      <div className="panel-body">
        <p className="mute">
          Channels let you send notifications when media pipeline events happen.
        </p>

        {channels && channels.length === 0 && !adding && !editing && (
          <p className="panel-off">No channels yet.</p>
        )}

        {channels && channels.length > 0 && (
          <table className="settings-table">
            <thead>
              <tr>
                <th className="settings-col-name">Name</th>
                <th className="hide-mobile">Type</th>
                <th className="hide-mobile">Events</th>
                <th className="hide-mobile">Enabled</th>
                <th className="settings-col-actions">Actions</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((ch) => {
                const testMsg = testResults[ch.id] ?? "";
                const deleteError = deleteErrors[channelKey(ch)];
                return (
                  <Fragment key={ch.id}>
                    <tr>
                      <td className="settings-col-name">{ch.name}</td>
                      <td className="hide-mobile">{TYPE_LABELS[ch.type]}</td>
                      <td className="hide-mobile">
                        {ch.events.length}{" "}
                        {ch.events.length === 1 ? "event" : "events"}
                      </td>
                      <td className="hide-mobile">
                        {ch.enabled ? "Yes" : "No"}
                      </td>
                      <td className="settings-col-actions">
                        <span>
                          <button
                            className="btn"
                            onClick={() => handleEdit(ch)}
                            disabled={isRowPending(ch.id)}
                          >
                            Edit
                          </button>{" "}
                          <button
                            className="btn"
                            onClick={() => handleTest(ch.id)}
                            disabled={isRowPending(ch.id)}
                          >
                            Test
                          </button>{" "}
                          {deleteConfirmId === ch.id ? (
                            <span>
                              <button
                                className="btn btn--danger"
                                onClick={() => handleDelete(ch)}
                                disabled={isRowPending(ch.id)}
                              >
                                Confirm
                              </button>{" "}
                              <button
                                className="btn btn--ghost"
                                onClick={() => handleCancelDelete(ch)}
                                disabled={isRowPending(ch.id)}
                              >
                                Cancel
                              </button>
                            </span>
                          ) : (
                            <button
                              className="btn btn--danger"
                              onClick={() => setDeleteConfirmId(ch.id)}
                              disabled={isRowPending(ch.id)}
                            >
                              Delete
                            </button>
                          )}
                        </span>
                        {testMsg && (
                          <p
                            className={
                              testMsg === "Test sent."
                                ? "mute mt-1"
                                : "panel-error mt-1"
                            }
                          >
                            {testMsg}
                          </p>
                        )}
                      </td>
                    </tr>
                    {deleteError && (
                      <tr className="indexers-test-row">
                        <td colSpan={5}>
                          <span className="text-danger" role="alert">
                            Couldn&apos;t delete this channel: {deleteError}
                          </span>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        )}

        {isError && (
          <p className="panel-error mt-2">
            Couldn&apos;t load channels.{" "}
            <button className="retry-btn" onClick={() => refetch()}>
              Retry
            </button>
          </p>
        )}

        {adding && (
          <ChannelForm
            key="new"
            channel={null}
            typeOptions={TYPE_OPTIONS}
            onSubmit={(body) =>
              createMutation.mutate(body as Parameters<
                typeof createMutation.mutate
              >[0])
            }
            isPending={createMutation.isPending}
            error={addError}
            onCancel={handleCancelAdd}
          />
        )}

        {editing && (
          <ChannelForm
            key={editing.id}
            channel={editing}
            typeOptions={TYPE_OPTIONS}
            onSubmit={(body) =>
              updateMutation.mutate({ id: editing.id, body })
            }
            isPending={updateMutation.isPending}
            error={editError}
            onCancel={handleCancelEdit}
          />
        )}

        {!adding && !editing && channels && (
          <button className="btn settings-add-btn" onClick={handleAdd}>
            Add channel
          </button>
        )}
      </div>
    </section>
  );
}

// ── Export ──────────────────────────────────────────────────────────

export default function NotificationsSection() {
  return (
    <>
      <NtfyServerPanel />
      <ChannelsPanel />
    </>
  );
}
