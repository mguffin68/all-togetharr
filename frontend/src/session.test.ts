import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, fetchApi, fetchMe, StaleSessionError } from "./api";
import { currentSession, setSessionUser, userIdentity, watchSession } from "./session";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

afterEach(() => {
  vi.unstubAllGlobals();
});

const alice = { id: 1, name: "alice" };
const bob = { id: 2, name: "bob" };

function makeClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function seedPersonalData(client: QueryClient): void {
  client.setQueryData(["calendar-feed"], [{ id: 1, title: "Alice's calendar" }]);
  client.setQueryData(["auth-setup"], { required: false });
  client.setQueryData(["health"], { status: "ok" });
  client.getMutationCache().build(client, {
    mutationKey: ["seed"],
    mutationFn: async () => "done",
  });
}

describe("watchSession", () => {
  it("clears personal data when the signed-in user signs out (alice to null)", () => {
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    seedPersonalData(client);
    expect(client.getMutationCache().getAll()).toHaveLength(1);

    const before = currentSession();
    watchSession(client);
    client.setQueryData(["auth-me"], null);

    expect(client.getQueryData(["calendar-feed"])).toBeUndefined();
    expect(client.getQueryData(["auth-setup"])).toEqual({ required: false });
    expect(client.getQueryData(["health"])).toEqual({ status: "ok" });
    expect(client.getMutationCache().getAll()).toHaveLength(0);
    expect(currentSession()).toBe(before + 1);
  });

  it("clears personal data when the signed-in user changes (alice to bob)", () => {
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    seedPersonalData(client);
    expect(client.getMutationCache().getAll()).toHaveLength(1);

    const before = currentSession();
    watchSession(client);
    client.setQueryData(["auth-me"], bob);

    expect(client.getQueryData(["calendar-feed"])).toBeUndefined();
    expect(client.getQueryData(["auth-setup"])).toEqual({ required: false });
    expect(client.getQueryData(["health"])).toEqual({ status: "ok" });
    expect(client.getMutationCache().getAll()).toHaveLength(0);
    expect(currentSession()).toBe(before + 1);
  });

  it("keeps everything for the first signed-in user", () => {
    const client = makeClient();
    seedPersonalData(client);

    const before = currentSession();
    watchSession(client);
    client.setQueryData(["auth-me"], alice);

    expect(client.getQueryData(["calendar-feed"])).toEqual([{ id: 1, title: "Alice's calendar" }]);
    expect(client.getMutationCache().getAll()).toHaveLength(1);
    expect(currentSession()).toBe(before);
  });

  it("keeps everything when the same user is stored with a new setup_state", () => {
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    seedPersonalData(client);

    const before = currentSession();
    watchSession(client);
    client.setQueryData(["auth-me"], { ...alice, setup_state: "ready" });

    expect(client.getQueryData(["calendar-feed"])).toEqual([{ id: 1, title: "Alice's calendar" }]);
    expect(client.getMutationCache().getAll()).toHaveLength(1);
    expect(currentSession()).toBe(before);
  });

  it("stops clearing after the returned function is called", () => {
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    seedPersonalData(client);

    const before = currentSession();
    const stop = watchSession(client);
    stop();
    client.setQueryData(["auth-me"], null);

    expect(client.getQueryData(["calendar-feed"])).toEqual([{ id: 1, title: "Alice's calendar" }]);
    expect(client.getMutationCache().getAll()).toHaveLength(1);
    expect(currentSession()).toBe(before);
  });

  it("reports who left and who came, before the session number changes", () => {
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    const before = currentSession();
    const seen: unknown[] = [];
    const stop = watchSession(client, (person, next) => {
      seen.push([person, next, currentSession() - before]);
    });
    client.setQueryData(["auth-me"], { ...alice, setup_state: "done" });
    client.setQueryData(["auth-me"], null);
    client.setQueryData(["auth-me"], bob);
    client.setQueryData(["auth-me"], alice);
    stop();

    expect(seen).toEqual([
      ["id:1", null, 0],
      ["id:1", "id:2", 1],
      ["id:2", "id:1", 2],
    ]);
  });

  it("reports nothing when the first person signs in", () => {
    const client = makeClient();
    const onChange = vi.fn();
    const stop = watchSession(client, onChange);
    client.setQueryData(["auth-me"], null);
    client.setQueryData(["auth-me"], alice);
    stop();
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("userIdentity", () => {
  it("uses the id when present", () => {
    expect(userIdentity({ id: 1 })).toBe("id:1");
    expect(userIdentity({ id: "x" })).toBe("id:x");
    expect(userIdentity({ id: 1, name: "a" })).toBe("id:1");
  });

  it("falls back to the name", () => {
    expect(userIdentity({ name: "a" })).toBe("name:a");
  });

  it("returns null for null, undefined and values without an id or name", () => {
    expect(userIdentity(null)).toBeNull();
    expect(userIdentity(undefined)).toBeNull();
    expect(userIdentity("alice")).toBeNull();
    expect(userIdentity(42)).toBeNull();
    expect(userIdentity({})).toBeNull();
  });
});

describe("setSessionUser", () => {
  it("stores the signed-in user", async () => {
    const client = makeClient();
    await setSessionUser(client, alice);
    expect(client.getQueryData(["auth-me"])).toEqual(alice);
  });

  it("stores null when signed out", async () => {
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    await setSessionUser(client, null);
    expect(client.getQueryData(["auth-me"])).toBeNull();
  });

  it("drops a late auth-me answer after setSessionUser(null)", async () => {
    const client = makeClient();
    let resolveFetch: (value: unknown) => void = () => {};
    const pending = client.fetchQuery({
      queryKey: ["auth-me"],
      queryFn: () =>
        new Promise<unknown>((resolve) => {
          resolveFetch = (value) => resolve(value);
        }),
    });
    pending.catch(() => {});
    // Let the load start before signing out.
    await new Promise((resolve) => setTimeout(resolve, 0));

    await setSessionUser(client, null);
    expect(client.getQueryData(["auth-me"])).toBeNull();

    resolveFetch({ id: 1, name: "alice" });
    // Give the late answer a chance to land if it were not dropped.
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(client.getQueryData(["auth-me"])).toBeNull();
  });
});

function heldHandler() {
  let answer!: (response: Response) => void;
  const handler: Handler = () =>
    new Promise<Response>((resolve) => {
      answer = resolve;
    });
  return { handler, answer: (response: Response) => answer(response) };
}

describe("fetchApi stale answers", () => {
  it("rejects a 200 answer that arrives after the user changes", async () => {
    const held = heldHandler();
    fakeApi({ "GET /api/v1/x": held.handler });
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    watchSession(client);
    const pending = fetchApi("/api/v1/x");
    pending.catch(() => {});
    client.setQueryData(["auth-me"], bob);
    held.answer(json({ ok: true }));
    await expect(pending).rejects.toThrow(StaleSessionError);
  });

  it("rejects a 204 answer that arrives after the user changes", async () => {
    const held = heldHandler();
    fakeApi({ "GET /api/v1/x": held.handler });
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    watchSession(client);
    const pending = fetchApi("/api/v1/x");
    pending.catch(() => {});
    client.setQueryData(["auth-me"], bob);
    held.answer(noContent());
    await expect(pending).rejects.toThrow(StaleSessionError);
  });

  it("still returns an auth/me answer that arrives after the user changes", async () => {
    const held = heldHandler();
    fakeApi({ "GET /api/v1/auth/me": held.handler });
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    watchSession(client);
    const pending = fetchApi("/api/v1/auth/me");
    client.setQueryData(["auth-me"], bob);
    held.answer(json(alice));
    await expect(pending).resolves.toEqual(alice);
  });

  it("rejects a failed answer that arrives after the user changes", async () => {
    const held = heldHandler();
    fakeApi({ "GET /api/v1/x": held.handler });
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    watchSession(client);
    const pending = fetchApi("/api/v1/x");
    pending.catch(() => {});
    client.setQueryData(["auth-me"], bob);
    held.answer(json({ detail: "Bad gateway" }, 502));
    await expect(pending).rejects.toThrow(StaleSessionError);
  });

  it("rejects a network error that arrives after the user changes", async () => {
    let fail!: (error: unknown) => void;
    fakeApi({
      "GET /api/v1/x": () =>
        new Promise<Response>((_resolve, reject) => {
          fail = reject;
        }),
    });
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    watchSession(client);
    const pending = fetchApi("/api/v1/x");
    pending.catch(() => {});
    client.setQueryData(["auth-me"], bob);
    fail(new TypeError("Failed to fetch"));
    await expect(pending).rejects.toThrow(StaleSessionError);
  });

  it("keeps a sign-in error's own status after the user changes", async () => {
    const held = heldHandler();
    fakeApi({ "POST /api/v1/auth/login": held.handler });
    const client = makeClient();
    client.setQueryData(["auth-me"], alice);
    watchSession(client);
    const pending = fetchApi("/api/v1/auth/login", { method: "POST" });
    pending.catch(() => {});
    client.setQueryData(["auth-me"], bob);
    held.answer(json({ detail: "Invalid name or password" }, 401));
    const err = await pending.catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(401);
  });
});

describe("fetchMe", () => {
  it("returns null on 401", async () => {
    fakeApi({ "GET /api/v1/auth/me": () => json({ detail: "Not authenticated" }, 401) });
    await expect(fetchMe()).resolves.toBeNull();
  });

  it("rejects on 500", async () => {
    fakeApi({ "GET /api/v1/auth/me": () => json({ detail: "boom" }, 500) });
    const err = await fetchMe().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(500);
  });
});
