import type { UseMutationResult } from "@tanstack/react-query";
import { useState } from "react";
import { extractMessage } from "./LoginForm";

export default function SetupForm({ setupMutation }: { setupMutation: UseMutationResult<unknown, Error, { name: string; password: string }> }) {
  const [password, setPassword] = useState("");
  const [repeatPassword, setRepeatPassword] = useState("");
  const [submitAttempt, setSubmitAttempt] = useState(false);
  const [mismatch, setMismatch] = useState(false);

  return (
    <section className="mt-4 max-w-sm">
      <h2 className="text-xl font-semibold">Welcome aboard</h2>
      <p className="mt-2 text-sm text-gray-600 dark:text-gray-300">
        One library, one queue, one place to look when something is late. First, create the
        admin account. It can change every setting.
      </p>
      <h3 className="mt-6 font-semibold">Create the admin account</h3>
      <form
        className="mt-3 space-y-3 max-w-sm"
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const name = (form.elements.namedItem("name") as HTMLInputElement).value;
          if (password.length < 8) {
            setSubmitAttempt(true);
            setMismatch(false);
            setupMutation.reset();
            return;
          }
          if (repeatPassword !== password) {
            setSubmitAttempt(false);
            setMismatch(true);
            setupMutation.reset();
            return;
          }
          setSubmitAttempt(false);
          setMismatch(false);
          setupMutation.mutate({ name, password });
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
            autoComplete="new-password"
            aria-describedby="password-hint"
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              if (mismatch) setMismatch(false);
            }}
            className="settings-field mt-1"
          />
          <p id="password-hint" className="help-text">
            At least 8 characters.
          </p>
        </div>
        <div>
          <label htmlFor="repeat-password" className="block text-sm font-medium">
            Repeat password
          </label>
          <input
            id="repeat-password"
            name="repeat-password"
            type="password"
            autoComplete="new-password"
            value={repeatPassword}
            onChange={(e) => {
              setRepeatPassword(e.target.value);
              if (mismatch) setMismatch(false);
            }}
            className="settings-field mt-1"
          />
        </div>
        <button
          type="submit"
          disabled={setupMutation.isPending}
          className="btn btn--primary"
        >
          Create admin account
        </button>
        {setupMutation.isError && (
          <p role="alert" className="text-red-600 dark:text-red-400">
            {extractMessage(setupMutation.error)}
          </p>
        )}
        {submitAttempt && password.length < 8 && (
          <p role="alert" className="text-red-600 dark:text-red-400">
            Password must be at least 8 characters
          </p>
        )}
        {mismatch && (
          <p role="alert" className="text-red-600 dark:text-red-400">
            The passwords don&apos;t match.
          </p>
        )}
      </form>
      <p className="help-text mt-4">
        Next: connect TMDB, a download client, indexers and your folders. You can skip any step and come back.
      </p>
    </section>
  );
}
