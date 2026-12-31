import { checkAgain, checkFailed, currentSession } from "./session";

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
    this.name = "ApiError";
  }
}

/** The message of an error answer that gives no reason, such as one from a proxy. */
export const NO_REASON = "API error";

function extractDetail(body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (Array.isArray(detail)) return "Check the name and password.";
    if (typeof detail === "string") return detail;
  }
  return "";
}

function extractCode(body: unknown): string | undefined {
  if (body && typeof body === "object" && "code" in body) {
    const code = (body as { code: unknown }).code;
    if (typeof code === "string") return code;
  }
  return undefined;
}

/** Calls that belong to signing in and out, so they may cross a change of user. */
const SESSION_PATHS = new Set([
  "/api/v1/auth/setup",
  "/api/v1/auth/me",
  "/api/v1/auth/login",
  "/api/v1/auth/logout",
  "/api/v1/auth/jellyfin",
  "/api/v1/auth/silo",
]);

/** An answer that arrived after its user signed out. */
export class StaleSessionError extends Error {
  constructor() {
    super("The signed-in user changed.");
    this.name = "StaleSessionError";
  }
}

/** Why a change was not sent: it would count for whoever is signed in now, and that is not known. */
const NOT_CHECKED = "Couldn't check who is signed in, so nothing was sent. Try again.";

/** How long a check may take after a failed one, in milliseconds: changes wait for it. */
const CHECK_LIMIT = 10_000;

/** The signed-in user, or null when the session has ended. */
export async function fetchMe(): Promise<unknown> {
  try {
    const signal = checkFailed() ? AbortSignal.timeout(CHECK_LIMIT) : undefined;
    return await fetchApi("/api/v1/auth/me", { signal });
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null;
    throw err;
  }
}

/**
 * `pageUser` is for a change that counts for whoever is signed in, which every tab shares: the user
 * on whose page it was made. The server refuses it when someone else is signed in by now.
 */
export async function fetchApi(path: string, options?: RequestInit, pageUser: number | null = null): Promise<unknown> {
  const session = currentSession();
  const hasBody = options?.body != null && options?.body !== "";
  const headers = {
    ...(hasBody ? { "Content-Type": "application/json" } : {}),
    ...(pageUser !== null ? { "X-Page-User": String(pageUser) } : {}),
  };
  const assertCurrent = () => {
    if (session !== currentSession() && !SESSION_PATHS.has(path)) throw new StaleSessionError();
  };

  // The page stays while the sign-in check fails, but it must not change anything for someone else.
  if (options?.method && options.method !== "GET" && !SESSION_PATHS.has(path) && checkFailed()) {
    const known = await checkAgain();
    assertCurrent();
    if (!known) throw new ApiError(412, NOT_CHECKED);
  }

  try {
    const res = await fetch(path, {
      ...options,
      ...(hasBody || pageUser !== null ? { headers } : {}),
    });

    if (!res.ok) {
      let message = NO_REASON;
      let code: string | undefined;
      try {
        const text = await res.text();
        if (text) {
          const body = JSON.parse(text);
          const detail = extractDetail(body);
          if (detail) message = detail;
          code = extractCode(body);
        }
      } catch {
        /* ignore */
      }
      assertCurrent();
      // Perhaps someone else is signed in: then their page has to come.
      if (res.status === 409 && pageUser !== null) void checkAgain();
      throw new ApiError(res.status, message, code);
    }

    const text = res.status === 204 ? "" : await res.text();
    assertCurrent();
    if (!text) return null;
    return JSON.parse(text);
  } catch (err) {
    if (err instanceof ApiError || err instanceof StaleSessionError) throw err;
    assertCurrent();
    if (err instanceof TypeError || options?.signal?.aborted) {
      throw new ApiError(0, "Can't reach the server. Check that the backend is running.");
    }
    throw err;
  }
}
