import { QueryClient, QueryClientProvider, notifyManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { type FakeRequest, fakeApi, healthy, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

type Hold = (search: URLSearchParams) => boolean;

/** 148 movies (Film 1-148), then `series` series (Show 1-…). */
function library(series = 3) {
  const make = (type: string, name: string, count: number, firstId: number) =>
    Array.from({ length: count }, (_, i) => ({
      id: firstId + i,
      name: `${name} ${i + 1}`,
      type,
      status: "available",
      added_at: "2026-01-01T00:00:00Z",
    }));
  const all = [...make("movie", "Film", 148, 1000), ...make("series", "Show", series, 5000)];
  let held: Hold = () => false;
  let waiting: (() => void)[] = [];
  let fail = false;
  fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": () => json({ required: false }),
    "GET /api/v1/auth/me": () => json({ id: 1, name: "alice", role: "admin", auth_source: "local" }),
    "GET /api/v1/titles": async (req: FakeRequest) => {
      if (held(req.search)) await new Promise<void>((resolve) => waiting.push(resolve));
      if (fail) return json({ detail: "Internal server error" }, 500);
      const type = req.search.get("type");
      const page = Number(req.search.get("page"));
      const size = Number(req.search.get("page_size"));
      const found = all.filter((i) => !type || i.type === type);
      return json({
        items: size ? found.slice((page - 1) * size, page * size) : found,
        total: found.length,
        page,
        page_size: size,
      });
    },
  });
  return {
    /** Hold matching list answers until the returned function is called. */
    hold: (match: Hold = () => true) => {
      held = match;
      return () =>
        act(async () => {
          held = () => false;
          waiting.forEach((resolve) => resolve());
          waiting = [];
        });
    },
    failLists: (value: boolean) => {
      fail = value;
    },
  };
}

/** Load the app at the current address with an empty cache, as a reload does. */
function load() {
  cleanup();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

function open(url: string) {
  window.history.pushState(null, "", url);
  load();
}

async function travel(steps: number) {
  const popped = new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
  await act(async () => {
    window.history.go(steps);
    await popped;
  });
}

const params = () => Object.fromEntries(new URLSearchParams(window.location.search));
const panel = () => within(screen.getByRole("region", { name: "Library" }));
const title = (name: string) => screen.findByRole("link", { name });
const choose = async (label: string, value: string) =>
  userEvent.selectOptions(await screen.findByRole("combobox", { name: label }), value);
const next = () => userEvent.click(panel().getAllByRole("button", { name: "Next" })[0]);

/** The list on screen starts with `first` and has `count` titles. */
async function expectList(first: string, count: number) {
  await title(first);
  await waitFor(() => {
    const names = panel()
      .getAllByRole("link", { name: /^(Film|Show) \d+$/ })
      .map((link) => link.getAttribute("aria-label"));
    expect([names[0], names.length]).toEqual([first, count]);
  });
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  localStorage.clear();
});

describe("Back and Forward inside the Library", () => {
  it("Back from a short filtered list returns to the later page after a reload", async () => {
    const { hold } = library();
    open("/library?page_size=25&page=5");
    await title("Film 101");
    await choose("Type", "series");
    await title("Show 1");
    load();
    await title("Show 1");

    const release = hold();
    await travel(-1);
    expect(params()).toEqual({ page_size: "25", page: "5" });
    await release();
    await expectList("Film 101", 25);
    expect(params()).toEqual({ page_size: "25", page: "5" });
  });

  it("Back returns to a page that had not loaded yet when the filter was chosen", async () => {
    const { hold } = library();
    open("/library?page_size=25&page=2");
    await title("Film 26");
    const release = hold((s) => s.get("page") === "3");
    await next();
    await choose("Type", "series");
    await title("Show 1");

    await travel(-1);
    expect(params()).toEqual({ page_size: "25", page: "3" });
    await release();
    await expectList("Film 51", 25);
  });

  it("Forward past a short list lands on the later page", async () => {
    const { hold } = library();
    open("/library?page_size=25&type=series");
    await title("Show 1");
    await choose("Type", "");
    await title("Film 1");
    await next();
    await title("Film 26");
    await travel(-2);
    load();
    await title("Show 1");

    const release = hold();
    await travel(2);
    await release();
    await expectList("Film 26", 25);
    expect(params()).toEqual({ page_size: "25", page: "2" });
  });

  it.each(["2", "5"])("shows no page count of the previous list while page %s loads", async (page) => {
    const { hold } = library(30);
    open(`/library?page_size=25&page=${page}`);
    await screen.findAllByText(`Page ${page} of 8`);
    await choose("Type", "series");
    await title("Show 1");
    load();
    await title("Show 1");

    const release = hold();
    await travel(-1);
    expect(screen.queryByText(/^Page \d+ of/)).toBeNull();
    await release();
    expect(await panel().findAllByText(`Page ${page} of 8`)).toHaveLength(2);
  });

  it("Retry after a failed Back loads the page that was there", async () => {
    const { failLists } = library();
    open("/library?page_size=25&page=5");
    await title("Film 101");
    await choose("Type", "series");
    await title("Show 1");
    load();
    await title("Show 1");

    failLists(true);
    await travel(-1);
    const error = await screen.findByRole("alert");
    failLists(false);
    await userEvent.click(within(error).getByRole("button", { name: "Retry" }));
    await expectList("Film 101", 25);
    expect(params()).toEqual({ page_size: "25", page: "5" });
  });

  it("a page that really is past the end still lands on the last page", async () => {
    const { hold } = library();
    const release = hold();
    open("/library?page_size=25&page=9");
    await screen.findByRole("region", { name: "Library" });
    await release();
    await expectList("Show 3", 1);
    expect(params()).toEqual({ page_size: "25", page: "7" });
  });

  it.each(["25", "100", "0"])("Back returns to the old page size after choosing %s", async (size) => {
    library();
    open("/library");
    await title("Film 1");
    await next();
    await title("Film 51");
    await next();
    await title("Film 101");
    await choose("Titles per page", size);
    await expectList("Film 1", Number(size) || 151);

    await travel(-1);
    await expectList("Film 101", 50);
    expect(params().page).toBe("3");
    await travel(-1);
    await expectList("Film 51", 50);
    await travel(-1);
    await expectList("Film 1", 50);
    await travel(3);
    await expectList("Film 1", Number(size) || 151);
  });

  it("Back keeps the old page size through a filter, a search, a sort and a view change", async () => {
    library();
    open("/library?page=2");
    await title("Film 51");
    await choose("Sort", "year");
    await title("Film 1");
    await userEvent.click(screen.getByRole("button", { name: "List" }));
    await userEvent.click(screen.getByRole("button", { name: "Posters" }));
    await choose("Type", "movie");
    await choose("Titles per page", "25");
    await expectList("Film 1", 25);

    await travel(-5);
    await expectList("Film 51", 50);
  });

  it("a new visit to the Library uses the last chosen page size", async () => {
    library();
    open("/library");
    await title("Film 1");
    await choose("Titles per page", "25");
    await expectList("Film 1", 25);
    await userEvent.click(within(screen.getByRole("navigation", { name: "Main navigation" })).getByRole("link", { name: "Library" }));
    await expectList("Film 1", 25);
    expect(params()).toEqual({});
  });
});

describe("The page buttons while a list loads", () => {
  const nextButton = () => panel().getAllByRole<HTMLButtonElement>("button", { name: "Next" })[0];

  it("Next in the same list keeps the count and the focused button", async () => {
    const { hold } = library();
    open("/library?page_size=25");
    await title("Film 1");
    const button = nextButton();
    const release = hold();
    await userEvent.click(button);

    expect(panel().getAllByText("Page 2 of 7")).toHaveLength(2);
    expect(document.activeElement).toBe(button);
    await release();
    await expectList("Film 26", 25);
    expect(document.activeElement).toBe(button);
  });

  it("a new sort order keeps the count", async () => {
    const { hold } = library();
    open("/library?page_size=25");
    await title("Film 1");
    const release = hold();
    await choose("Sort", "year");

    expect(panel().getAllByText("Page 1 of 7")).toHaveLength(2);
    await release();
  });

  it("the count of the previous list does not block Next", async () => {
    const { hold } = library(30);
    open("/library?page_size=25&page=2");
    await title("Film 26");
    await choose("Type", "series");
    await title("Show 1");
    load();
    await title("Show 1");

    const release = hold();
    await travel(-1);
    await userEvent.click(nextButton());
    await release();
    await expectList("Film 51", 25);
    expect(params()).toEqual({ page_size: "25", page: "3" });
  });

  it("Next past the end of a list that was still loading lands on its last page", async () => {
    const { hold } = library();
    open("/library?page_size=25");
    await title("Film 1");
    const release = hold();
    await choose("Type", "series");
    await userEvent.click(nextButton());
    await release();
    await expectList("Show 1", 3);
    expect(params()).toEqual({ page_size: "25", type: "series", page: "1" });
  });
});

describe("A second action before the first one is on screen", () => {
  const button = (name: string) => screen.getAllByRole("button", { name })[0];
  const select = (name: string) => screen.getByRole("combobox", { name });
  const quickly = (...actions: (() => void)[]) => act(async () => actions.forEach((action) => action()));

  it("Next, then a filter: Back returns to both pages", async () => {
    library();
    open("/library");
    await title("Film 1");
    await quickly(
      () => fireEvent.click(button("Next")),
      () => fireEvent.change(select("Type"), { target: { value: "series" } }),
    );
    await expectList("Show 1", 3);
    expect(params()).toEqual({ type: "series" });

    await travel(-1);
    await expectList("Film 51", 50);
    await travel(-1);
    await expectList("Film 1", 50);
  });

  it("Next, then another page size: Back returns to both pages with the old size", async () => {
    library();
    open("/library");
    await title("Film 1");
    await quickly(
      () => fireEvent.click(button("Next")),
      () => fireEvent.change(select("Titles per page"), { target: { value: "25" } }),
    );
    await expectList("Film 1", 25);

    await travel(-1);
    await expectList("Film 51", 50);
    await travel(-1);
    await expectList("Film 1", 50);
  });

  it("Next twice goes two pages on, one entry each", async () => {
    library();
    open("/library");
    await title("Film 1");
    await quickly(
      () => fireEvent.click(button("Next")),
      () => fireEvent.click(button("Next")),
    );
    await expectList("Film 101", 50);

    await travel(-1);
    await expectList("Film 51", 50);
  });

  it("keeps the first action's choice", async () => {
    library();
    open("/library?page=2");
    await title("Film 51");
    await quickly(
      () => fireEvent.change(select("Type"), { target: { value: "movie" } }),
      () => fireEvent.click(button("List")),
    );
    await title("Film 1");
    expect(params()).toEqual({ type: "movie", view: "list" });
  });

  it("does not pull back someone who has just opened a title", async () => {
    library();
    open("/library");
    await title("Film 1");
    await quickly(
      () => fireEvent.click(screen.getByRole("link", { name: "Film 1" })),
      () => fireEvent.click(button("Next")),
    );
    expect(window.location.pathname).toBe("/titles/1000");

    await travel(-1);
    await expectList("Film 1", 50);
    expect(params()).toEqual({});
  });

  it("the past-the-end correction does not overwrite a filter that is not on screen yet", async () => {
    const { hold } = library();
    const release = hold((s) => s.get("page") === "9");
    open("/library?page_size=25&page=9");
    await screen.findByRole("region", { name: "Library" });
    await act(async () => {
      fireEvent.change(select("Type"), { target: { value: "series" } });
      await release();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    await expectList("Show 1", 3);
    expect(params()).toEqual({ page_size: "25", type: "series" });
  });

  it("the controls also work at an address with a slash at the end", async () => {
    library();
    open("/library/");
    await title("Film 1");
    await next();
    await expectList("Film 51", 50);
  });

  it("a Back to a title that shares the search keeps the title's entry", async () => {
    // React Query notifies on a timer by default, so the router would draw the
    // title's page before a held answer lands. Notify in a microtask instead so
    // the answer arrives while the browser is already on the title's address but
    // the router has not drawn it: the correction must leave that entry alone.
    notifyManager.setScheduler(queueMicrotask);
    try {
      const { hold } = library();
      const release = hold((s) => s.get("page") === "9");
      window.history.replaceState(null, "", "/");
      window.history.pushState(null, "", "/titles/1000?page_size=25&page=9");
      window.history.pushState(null, "", "/library?page_size=25&page=9");
      load();
      await screen.findByRole("region", { name: "Library" });
      const popped = new Promise<void>((resolve) =>
        window.addEventListener("popstate", () => resolve(), { once: true }),
      );
      window.history.go(-1);
      await popped;
      await release();
      expect(window.location.pathname).toBe("/titles/1000");
    } finally {
      notifyManager.setScheduler((cb) => setTimeout(cb, 0));
    }
  });

  it("a size change and two Nexts in one batch reach the third page", async () => {
    library();
    open("/library?page_size=100");
    await title("Film 1");
    await quickly(
      () => fireEvent.change(select("Titles per page"), { target: { value: "25" } }),
      () => fireEvent.click(button("Next")),
      () => fireEvent.click(button("Next")),
    );
    await expectList("Film 51", 25);
    expect(params()).toEqual({ page_size: "25", page: "3" });

    await travel(-1);
    await expectList("Film 26", 25);
  });

  it("two Nexts from page 6 of 7 land on page 7", async () => {
    library();
    open("/library?page_size=25&page=6");
    await title("Film 126");
    await quickly(
      () => fireEvent.click(button("Next")),
      () => fireEvent.click(button("Next")),
    );
    await expectList("Show 3", 1);
    expect(params()).toEqual({ page_size: "25", page: "7" });
  });
});
