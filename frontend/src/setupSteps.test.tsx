import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, type ReactNode } from "react";
import { useSetupSteps } from "./setup/useSetupSteps";
import { useSetupState } from "./setup/useSetupState";

type RouterResponse = { status?: number; body?: unknown };
type Router = (url: string, options?: RequestInit) => RouterResponse;

function makeJsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => (typeof body === "string" ? body : JSON.stringify(body ?? null)),
  } as unknown as Response;
}

function stubFetch(router: Router) {
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    const response = router(url, options);
    return makeJsonResponse(response.body, response.status ?? 200);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
}

function makeWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client: queryClient }, children);
  };
}

const TMDB_DONE = { key: "tmdb.api_key", value: null, secret: true, is_set: true };
const TMDB_NOT_SET = { key: "tmdb.api_key", value: null, secret: true, is_set: false };
const CLIENT_ENABLED = {
  id: 1,
  kind: "qbittorrent",
  base_url: "http://localhost:8080",
  username: "",
  has_password: false,
  category: "",
  enabled: true,
};
const CLIENT_DISABLED = { ...CLIENT_ENABLED, enabled: false };
const INDEXERS_ENABLED = [{ id: 1, enabled: true }];
const INDEXERS_DISABLED_ONLY = [{ id: 1, enabled: false }];
const ROOT_ONE = {
  items: [
    { id: 1, path: "/data", accessible: true, free_space: null, total_space: null },
  ],
};
const ROOT_EMPTY = { items: [] };
const MEDIA_DONE = [
  {
    id: 1,
    kind: "jellyfin",
    base_url: "http://localhost:8096",
    has_api_key: true,
    enabled: true,
    path_mappings: [],
    public_url: null,
    is_active: true,
    native_url: null,
  },
];
const MEDIA_INACTIVE = [{ ...MEDIA_DONE[0], is_active: false }];
const MEDIA_DISABLED = [{ ...MEDIA_DONE[0], enabled: false }];

function stepsRouter(
  overrides: Record<string, RouterResponse> = {},
): Router {
  return (url) => {
    if (url in overrides) return overrides[url];
    switch (url) {
      case "/api/v1/settings/tmdb.api_key":
        return { body: TMDB_DONE };
      case "/api/v1/download-client":
        return { body: CLIENT_ENABLED };
      case "/api/v1/indexers":
        return { body: INDEXERS_ENABLED };
      case "/api/v1/root-folders":
        return { body: ROOT_ONE };
      case "/api/v1/media-server/servers":
        return { body: MEDIA_DONE };
      default:
        return { status: 404, body: { detail: "not found" } };
    }
  };
}

function renderSteps(router: Router, options?: { enabled?: boolean }) {
  const queryClient = makeQueryClient();
  const fetchMock = stubFetch(router);
  const { result } = renderHook(() => useSetupSteps(options), {
    wrapper: makeWrapper(queryClient),
  });
  return { result, queryClient, fetchMock };
}

function setupRouter(serverState: string, status = 200): Router {
  return (url) => {
    if (url === "/api/v1/setup") {
      if (status >= 300) return { status, body: { detail: "boom" } };
      return { status, body: { state: serverState } };
    }
    return { status: 404, body: { detail: "not found" } };
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("useSetupSteps", () => {
  it("reports everything missing with firstUnfinished tmdb", async () => {
    const { result } = renderSteps(
      stepsRouter({
        "/api/v1/settings/tmdb.api_key": { body: TMDB_NOT_SET },
        "/api/v1/download-client": { status: 404, body: { detail: "not found" } },
        "/api/v1/indexers": { body: [] },
        "/api/v1/root-folders": { body: ROOT_EMPTY },
        "/api/v1/media-server/servers": { body: [] },
      }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));

    expect(result.current.steps).toEqual([
      { id: "tmdb", title: "TMDB key", required: true, done: false },
      { id: "download-client", title: "Download client", required: true, done: false },
      { id: "indexers", title: "Indexers", required: true, done: false },
      { id: "root-folders", title: "Root folders", required: true, done: false },
      { id: "media-server", title: "Media server", required: false, done: false },
    ]);
    expect(result.current.isError).toBe(false);
    expect(result.current.requiredDone).toBe(0);
    expect(result.current.requiredTotal).toBe(4);
    expect(result.current.allRequiredDone).toBe(false);
    expect(result.current.firstUnfinished).toBe("tmdb");
  });

  it("does not count a disabled download client as done", async () => {
    const { result } = renderSteps(
      stepsRouter({ "/api/v1/download-client": { body: CLIENT_DISABLED } }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));

    expect(result.current.steps.find((s) => s.id === "download-client")?.done).toBe(false);
    expect(result.current.firstUnfinished).toBe("download-client");
  });

  it("does not count only disabled indexers as done", async () => {
    const { result } = renderSteps(
      stepsRouter({ "/api/v1/indexers": { body: INDEXERS_DISABLED_ONLY } }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));

    expect(result.current.steps.find((s) => s.id === "indexers")?.done).toBe(false);
    expect(result.current.firstUnfinished).toBe("indexers");
  });

  it("does not count an inactive media server as done", async () => {
    const { result } = renderSteps(
      stepsRouter({ "/api/v1/media-server/servers": { body: MEDIA_INACTIVE } }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));

    expect(result.current.steps.find((s) => s.id === "media-server")?.done).toBe(false);
  });

  it("does not count a disabled media server as done", async () => {
    const { result } = renderSteps(
      stepsRouter({ "/api/v1/media-server/servers": { body: MEDIA_DISABLED } }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));

    expect(result.current.steps.find((s) => s.id === "media-server")?.done).toBe(false);
  });

  it("counts four required done without a media server", async () => {
    const { result } = renderSteps(
      stepsRouter({ "/api/v1/media-server/servers": { body: [] } }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));

    expect(result.current.requiredDone).toBe(4);
    expect(result.current.requiredTotal).toBe(4);
    expect(result.current.allRequiredDone).toBe(true);
    expect(result.current.firstUnfinished).toBeNull();
    expect(result.current.steps.find((s) => s.id === "media-server")?.done).toBe(false);
  });

  it("isPending until all five have answered", async () => {
    let releaseGate!: () => void;
    const gate = new Promise<void>((resolve) => {
      releaseGate = resolve;
    });
    const router = stepsRouter();
    const fetchMock = vi.fn(async (url: string) => {
      await gate;
      const response = router(url);
      return makeJsonResponse(response.body, response.status ?? 200);
    });
    vi.stubGlobal("fetch", fetchMock);

    const queryClient = makeQueryClient();
    const { result } = renderHook(() => useSetupSteps(), {
      wrapper: makeWrapper(queryClient),
    });

    expect(result.current.isPending).toBe(true);

    releaseGate();
    await waitFor(() => expect(result.current.isPending).toBe(false));
    expect(result.current.allRequiredDone).toBe(true);
  });

  it("reports isError and leaves the failed step not done", async () => {
    const { result } = renderSteps(
      stepsRouter({
        "/api/v1/settings/tmdb.api_key": { status: 500, body: { detail: "boom" } },
      }),
    );

    await waitFor(() => expect(result.current.isError).toBe(true));

    expect(result.current.steps.find((s) => s.id === "tmdb")?.done).toBe(false);
    expect(result.current.isPending).toBe(false);
  });

  it("sends no request when enabled is false", async () => {
    const { result, fetchMock } = renderSteps(stepsRouter(), { enabled: false });

    await waitFor(() => expect(result.current.steps).toHaveLength(5));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("has no earlier answer after a failed first load", async () => {
    const { result } = renderSteps(
      stepsRouter({
        "/api/v1/media-server/servers": { status: 500, body: { detail: "boom" } },
      }),
    );

    await waitFor(() => expect(result.current.isPending).toBe(false));
    expect(result.current.isError).toBe(true);
    expect(result.current.hasData).toBe(false);
  });

  it("keeps hasData and the earlier answer when a background refetch fails", async () => {
    let fail = false;
    const base = stepsRouter();
    const { result, queryClient } = renderSteps((url, options) => {
      if (url === "/api/v1/media-server/servers" && fail) {
        return { status: 500, body: { detail: "boom" } };
      }
      return base(url, options);
    });

    await waitFor(() => expect(result.current.isPending).toBe(false));
    expect(result.current.hasData).toBe(true);
    expect(result.current.steps.find((s) => s.id === "tmdb")?.done).toBe(true);

    fail = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["media-server", "servers"] });
    });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.hasData).toBe(true);
    expect(result.current.steps.find((s) => s.id === "tmdb")?.done).toBe(true);
  });
});

describe("useSetupState", () => {
  it("removes setup_state from auth-me when the server answers done", async () => {
    const queryClient = makeQueryClient();
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      username: "mike",
      role: "admin",
      setup_state: "guide",
    });
    const fetchMock = stubFetch(setupRouter("done"));
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    await act(async () => {
      await result.current.mutateAsync("done");
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/setup",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ state: "done" }),
      }),
    );
    expect(queryClient.getQueryData(["auth-me"])).toEqual({
      id: 1,
      username: "mike",
      role: "admin",
    });
  });

  it("sets setup_state from auth-me when the server answers checklist", async () => {
    const queryClient = makeQueryClient();
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      username: "mike",
      setup_state: "guide",
    });
    stubFetch(setupRouter("checklist"));
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    await act(async () => {
      await result.current.mutateAsync("checklist");
    });

    expect(queryClient.getQueryData(["auth-me"])).toEqual({
      id: 1,
      username: "mike",
      setup_state: "checklist",
    });
  });

  it("follows the server answering done when checklist was asked", async () => {
    const queryClient = makeQueryClient();
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      username: "mike",
      setup_state: "guide",
    });
    stubFetch(setupRouter("done"));
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    await act(async () => {
      await result.current.mutateAsync("checklist");
    });

    expect(queryClient.getQueryData(["auth-me"])).toEqual({
      id: 1,
      username: "mike",
    });
  });

  it("changes nothing in the cache when the PUT fails", async () => {
    const queryClient = makeQueryClient();
    const before = { id: 1, username: "mike", setup_state: "guide" };
    queryClient.setQueryData(["auth-me"], before);
    const resetSpy = vi.spyOn(queryClient, "resetQueries");
    stubFetch(setupRouter("done", 500));
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    let caught: unknown;
    await act(async () => {
      try {
        await result.current.mutateAsync("done");
      } catch (err) {
        caught = err;
      }
    });

    expect(caught).toBeDefined();
    expect(queryClient.getQueryData(["auth-me"])).toEqual(before);
    expect(resetSpy).not.toHaveBeenCalled();
  });

  it("leaves a missing auth-me user alone", async () => {
    const queryClient = makeQueryClient();
    stubFetch(setupRouter("done"));
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    await act(async () => {
      await result.current.mutateAsync("done");
    });

    expect(queryClient.getQueryData(["auth-me"])).toBeUndefined();
  });

  it.each([
    ["guide", { state: "guide" }],
    ["an empty body", {}],
  ])("treats %s as a failed save and changes nothing", async (_label, body) => {
    const queryClient = makeQueryClient();
    const before = { id: 1, username: "mike", setup_state: "guide" };
    queryClient.setQueryData(["auth-me"], before);
    const resetSpy = vi.spyOn(queryClient, "resetQueries");
    stubFetch(() => ({ status: 200, body }));
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    let caught: unknown;
    await act(async () => {
      try {
        await result.current.mutateAsync("checklist");
      } catch (err) {
        caught = err;
      }
    });

    expect(caught).toBeDefined();
    expect(queryClient.getQueryData(["auth-me"])).toEqual(before);
    expect(resetSpy).not.toHaveBeenCalled();
  });

  it("does not update a different user signed in while the save was in flight", async () => {
    const queryClient = makeQueryClient();
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      name: "alice",
      role: "admin",
      setup_state: "guide",
    });
    let resolveResponse!: (response: Response) => void;
    const gate = new Promise<Response>((resolve) => {
      resolveResponse = resolve;
    });
    stubFetch(() => ({ status: 200, body: { state: "checklist" } }));
    const fetchMock = vi.fn(() => gate);
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useSetupState(), {
      wrapper: makeWrapper(queryClient),
    });

    let pending!: Promise<unknown>;
    act(() => {
      pending = result.current.mutateAsync("checklist");
    });
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());

    queryClient.setQueryData(["auth-me"], {
      id: 2,
      name: "bob",
      role: "admin",
      setup_state: "guide",
    });
    await act(async () => {
      resolveResponse(makeJsonResponse({ state: "checklist" }));
      await pending.catch(() => undefined);
    });

    expect(queryClient.getQueryData(["auth-me"])).toEqual({
      id: 2,
      name: "bob",
      role: "admin",
      setup_state: "guide",
    });
  });

  it("resets health-checks and the caller's onSuccess sees the new auth-me", async () => {
    const queryClient = makeQueryClient();
    queryClient.setQueryData(["auth-me"], {
      id: 1,
      username: "mike",
      setup_state: "guide",
    });
    const resetSpy = vi.spyOn(queryClient, "resetQueries");
    stubFetch(setupRouter("done"));
    let seenByCaller: unknown;
    const { result } = renderHook(
      () =>
        useSetupState({
          onSuccess: () => {
            seenByCaller = queryClient.getQueryData(["auth-me"]);
          },
        }),
      { wrapper: makeWrapper(queryClient) },
    );

    await act(async () => {
      await result.current.mutateAsync("done");
    });

    expect(resetSpy).toHaveBeenCalledWith({ queryKey: ["health-checks"] });
    expect(seenByCaller).toEqual({ id: 1, username: "mike" });
    expect(queryClient.getQueryData(["auth-me"])).toEqual({
      id: 1,
      username: "mike",
    });
  });
});
