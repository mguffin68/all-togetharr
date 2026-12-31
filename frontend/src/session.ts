import { createContext, useContext } from "react";
import type { QueryClient } from "@tanstack/react-query";

/** Not personal, or managed on its own: these stay when the user changes. */
export const KEPT_KEYS = new Set<unknown>(["auth-me", "auth-setup", "health"]);

let session = 0;

/** The client of the running app. */
let app: QueryClient | null = null;

/** Why the last check of who is signed in failed. Only an answer to one, or signing in or out here, ends that. */
let failure: Error | null = null;

/** Number of the current session. It changes whenever the signed-in user changes. */
export function currentSession(): number {
  return session;
}

/** Number of the user whose page is drawn. The "auth-me" query can already hold the next one. */
export const PageUserContext = createContext<number | null>(null);

/** For fetchApi: take it when the button is pressed, because a change can be sent much later. */
export const usePageUser = () => useContext(PageUserContext);

/** Stable key of a signed-in user, or null when nobody is signed in. */
export function userIdentity(value: unknown): string | null {
  if (value == null || typeof value !== "object") return null;
  const { id, name } = value as { id?: unknown; name?: unknown };
  if (typeof id === "number" || typeof id === "string") return `id:${id}`;
  return typeof name === "string" ? `name:${name}` : null;
}

/** True while the last check of who is signed in failed. */
export function checkFailed(): boolean {
  return app?.getQueryState(["auth-me"])?.error != null;
}

const waiting: ((known: boolean) => void)[] = [];

/**
 * Asks the server again who is signed in. True when it answered. A newer call replaces a check
 * that still runs; everyone who waits then gets the newest answer, in the order they asked.
 */
export function checkAgain(): Promise<boolean> {
  return new Promise((resolve) => {
    waiting.push(resolve);
    void app?.refetchQueries({ queryKey: ["auth-me"] }).then(() => {
      for (const go of waiting.splice(0)) go(!checkFailed());
    });
  });
}

function clearPersonalData(client: QueryClient): void {
  session += 1;
  client.removeQueries({ predicate: (query) => !KEPT_KEYS.has(query.queryKey[0]) });
  client.getMutationCache().clear();
}

/**
 * Clears everything loaded for the last user as soon as "auth-me" holds someone else or nobody.
 *
 * `onChange` runs just before that, so currentSession() is still the old session. `person` is the
 * last person signed in here, also when their session ended before `next` signed in.
 */
export function watchSession(
  client: QueryClient,
  onChange?: (person: string, next: string | null) => void,
): () => void {
  const read = (data: unknown) => (data === undefined ? undefined : userIdentity(data));
  let last = read(client.getQueryData(["auth-me"]));
  let person = last ?? null;
  app = client;
  failure = client.getQueryState(["auth-me"])?.error ?? null;
  const stop = client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.query.queryKey[0] !== "auth-me") return;
    const { action, query } = event;
    if (action.type === "error") failure = action.error;
    else if (action.type === "success" && !action.manual) failure = null;
    else if (failure && !query.state.error && query.state.data !== undefined) {
      // Written by hand, such as a saved topic: that did not ask who is signed in.
      query.setState({ error: failure, status: "error" });
    }
    const next = read(query.state.data);
    if (next === undefined || next === last) return;
    const first = last === undefined;
    last = next;
    if (person !== null) onChange?.(person, next);
    person = next ?? person;
    if (!first) clearPersonalData(client);
  });
  return () => {
    app = null;
    stop();
  };
}

/** Stores the signed-in user (null = signed out). A session check still running is dropped first. */
export async function setSessionUser(client: QueryClient, user: unknown): Promise<void> {
  await client.cancelQueries({ queryKey: ["auth-me"] });
  failure = null;
  client.setQueryData(["auth-me"], user);
}
