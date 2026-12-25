import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "./test/fakeApi";
import {
  mergeDiscoverPages,
  nextDiscoverPage,
  useDiscoverRow,
  useDiscoverRowPages,
  type DiscoverItem,
  type DiscoverPage,
} from "./discover/useDiscover";

afterEach(() => {
  vi.unstubAllGlobals();
});

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

const item = (id: number, type: "movie" | "series" = "movie"): DiscoverItem => ({
  tmdb_id: id,
  type,
  name: `T${id}`,
  year: 2020,
  overview: "",
  poster_path: null,
  in_library: null,
  requested: false,
});

describe("nextDiscoverPage", () => {
  it("returns the next page when more pages exist", () => {
    expect(nextDiscoverPage({ items: [], page: 1, total_pages: 3 })).toBe(2);
  });

  it("returns undefined on the last page", () => {
    expect(nextDiscoverPage({ items: [], page: 3, total_pages: 3 })).toBeUndefined();
  });

  it("returns undefined for a single-page result", () => {
    expect(nextDiscoverPage({ items: [], page: 1, total_pages: 1 })).toBeUndefined();
  });

  it("returns undefined for an empty result", () => {
    expect(nextDiscoverPage({ items: [], page: 1, total_pages: 0 })).toBeUndefined();
  });
});

describe("mergeDiscoverPages", () => {
  it("merges pages in order without repeats by type + tmdb_id", () => {
    const pages = [
      { items: [item(1), item(2)], page: 1, total_pages: 2 },
      { items: [item(2), item(3), item(2, "series")], page: 2, total_pages: 2 },
    ];
    const merged = mergeDiscoverPages(pages);
    expect(merged.map((i) => `${i.type}-${i.tmdb_id}`)).toEqual([
      "movie-1",
      "movie-2",
      "movie-3",
      "series-2",
    ]);
  });

  it("returns an empty array for undefined pages", () => {
    expect(mergeDiscoverPages(undefined)).toEqual([]);
  });

  it("tolerates a page body without items", () => {
    const merged = mergeDiscoverPages([
      { page: 1, total_pages: 1 } as unknown as DiscoverPage,
      { items: [item(5)], page: 2, total_pages: 2 },
    ]);
    expect(merged).toHaveLength(1);
    expect(merged[0].tmdb_id).toBe(5);
  });
});

describe("useDiscoverRowPages", () => {
  const route = "GET /api/v1/discover/trending";

  it("loads page 1, then page 2 on fetchNextPage", async () => {
    const { calls } = fakeApi({
      [route]: (req) => json({
        items: [item(Number(req.search.get("page")) * 10)],
        page: Number(req.search.get("page")),
        total_pages: 3,
      }),
    });
    const { result } = renderHook(() => useDiscoverRowPages("trending"), {
      wrapper: wrapper(),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls.map((c) => c.search.get("page"))).toEqual(["1"]);

    act(() => {
      result.current.fetchNextPage();
    });
    await waitFor(() => expect(result.current.data!.pages.length).toBe(2));
    expect(result.current.data!.pages.map((p) => p.items.map((i) => i.tmdb_id))).toEqual([
      [10],
      [20],
    ]);
    expect(result.current.hasNextPage).toBe(true);
  });

  it("stops at the last page and makes no further request", async () => {
    const { calls } = fakeApi({
      [route]: (req) => {
        const page = Number(req.search.get("page"));
        return json({ items: [item(page * 10)], page, total_pages: 2 });
      },
    });
    const { result } = renderHook(() => useDiscoverRowPages("trending"), {
      wrapper: wrapper(),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    act(() => {
      result.current.fetchNextPage();
    });
    await waitFor(() => expect(result.current.data!.pages.length).toBe(2));
    expect(result.current.hasNextPage).toBe(false);

    act(() => {
      result.current.fetchNextPage();
    });
    expect(calls.length).toBe(2);
  });

  it("keeps the first page when a later page fails", async () => {
    fakeApi({
      [route]: (req) => {
        if (req.search.get("page") === "2") return json({ detail: "boom" }, 502);
        return json({ items: [item(10)], page: 1, total_pages: 3 });
      },
    });
    const { result } = renderHook(() => useDiscoverRowPages("trending"), {
      wrapper: wrapper(),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    act(() => {
      result.current.fetchNextPage();
    });
    await waitFor(() => expect(result.current.isFetchNextPageError).toBe(true));
    expect(result.current.data!.pages.length).toBe(1);
  });
});

describe("useDiscoverRow enabled option", () => {
  const route = "GET /api/v1/discover/trending";

  it("makes no request when disabled", async () => {
    const { calls } = fakeApi({
      [route]: () => json({ items: [], page: 1, total_pages: 1 }),
    });
    const { result } = renderHook(() => useDiscoverRow("trending", { enabled: false }), {
      wrapper: wrapper(),
    });
    expect(result.current.isPending).toBe(true);
    expect(result.current.fetchStatus).toBe("idle");
    expect(calls.length).toBe(0);
  });

  it("requests page=1 exactly once when enabled", async () => {
    const { calls } = fakeApi({
      [route]: () => json({ items: [], page: 1, total_pages: 1 }),
    });
    const { result } = renderHook(() => useDiscoverRow("trending"), {
      wrapper: wrapper(),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls.length).toBe(1);
    expect(calls[0].search.get("page")).toBe("1");
  });
});