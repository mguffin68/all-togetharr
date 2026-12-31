import { QueryClient, QueryClientProvider, focusManager, onlineManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { DeleteWarningProvider, useShowDeleteWarning } from "./components/DeleteWarning";
import { fakeApi, healthy, json, unauthorized } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const WARNING = "Deleted the movie. Couldn't remove 1 leftover item in /data/movies/Arrival: Permission denied.";
const STORED = "delete-warnings";
/** Asked for by the app around the page. App replaces the page when one of the sign-in checks fails. */
const AROUND_THE_PAGE = ["/api/health", "/api/v1/auth/setup", "/api/v1/auth/me"];

const movie = {
  id: 7, type: "movie", name: "Arrival", tmdb_id: 1007, year: 2016, overview: null, poster_url: null,
  backdrop_url: null, status: "available", monitored: true, tags: [], added_at: "2026-01-01T00:00:00Z",
  seasons: [], minimum_availability: "released", available: true, watched_by: [],
};
const other = { ...movie, id: 8, name: "Sicario" };
const client = { id: 1, kind: "qbittorrent", base_url: "http://qb", username: "u", has_password: true, category: "c", enabled: true };
const download = { id: 1, release_name: "Arrival", state: "downloading", progress: 0.1, size_bytes: 1, episode_ids: [] };

/** Today in the calendar. */
const calendarItem = (title: { id: number; name: string }) => ({
  type: "movie", date: new Date().toLocaleDateString("sv"), title_id: title.id, title_name: title.name,
  year: 2016, episode_id: null, season_number: null, episode_number: null, label: null, episode_name: null,
  kind: "digital", status: "missing", jellyfin_url: null,
});

/** A signed-in admin with two movies that have an active download. Deleting Arrival leaves a warning. */
function server(text: string | null = WARNING) {
  const now = {
    deleted: false,
    addedAt: movie.added_at,
    name: movie.name,
    reachable: true,
    user: 1 as number | null,
    /** Answers the deletes instead of the server. */
    onDelete: null as (() => Promise<Response>) | null,
  };
  let deleteGate: Promise<void> | null = null;
  let calendarGate: Promise<void> | null = null;
  let userGate: Promise<void> | null = null;
  let callsBefore = 0;
  let callsSeen = 0;
  const answer = (body: unknown) => () => {
    if (!now.reachable) throw new TypeError("Failed to fetch");
    return json(body);
  };
  const arrival = () => ({ ...movie, name: now.name, added_at: now.addedAt });
  const own = (body: unknown) => () =>
    now.deleted ? json({ detail: "Not found" }, 404) : answer(body)();
  const api = fakeApi({
    "GET /api/health": healthy(),
    "GET /api/v1/auth/setup": answer({ required: false }),
    "GET /api/v1/auth/me": async () => {
      if (userGate) await userGate;
      return now.user === null ? unauthorized() : answer({ id: now.user, name: `user${now.user}`, role: "admin" })();
    },
    "GET /api/v1/titles": () =>
      answer({ items: now.deleted ? [other] : [arrival(), other], total: now.deleted ? 1 : 2, page: 1, page_size: 50 })(),
    "GET /api/v1/titles/8": answer(other),
    "GET /api/v1/titles/8/files": answer({ items: [] }),
    "GET /api/v1/titles/8/history": answer({ items: [] }),
    "GET /api/v1/titles/8/downloads": answer({ items: [] }),
    "GET /api/v1/calendar": async () => {
      // What the server knew when it was asked, also if the answer is slow.
      const items = (now.deleted ? [other] : [arrival(), other]).map(calendarItem);
      if (calendarGate) await calendarGate;
      return answer({ start: "", end: "", items })();
    },
    "GET /api/v1/download-client": () =>
      answer({ ...client, base_url: now.deleted ? "http://changed" : client.base_url })(),
    "GET /api/v1/titles/7": () => own(arrival())(),
    "GET /api/v1/titles/7/files": own({ items: [] }),
    "GET /api/v1/titles/7/history": own({ items: [] }),
    "GET /api/v1/titles/7/downloads": own({ items: [download] }),
    "GET /api/v1/titles/7/delete-preview": own({
      name: "Arrival", type: "movie", file_count: 0, size_bytes: 0, folder: null, active_downloads: 1,
    }),
    "GET /api/v1/titles/8/delete-preview": answer({
      name: "Sicario", type: "movie", file_count: 0, size_bytes: 0, folder: null, active_downloads: 0,
    }),
    "DELETE /api/v1/titles/8": () => now.onDelete!(),
    "DELETE /api/v1/titles/7": async () => {
      if (now.onDelete) return now.onDelete();
      if (deleteGate) await deleteGate;
      now.deleted = true;
      callsBefore = api.calls.length;
      return json({ deleted: [], leftovers: [], warning: text });
    },
  });
  return {
    now,
    holdDelete: () => {
      let release = () => {};
      deleteGate = new Promise((resolve) => (release = resolve));
      return () => release();
    },
    holdCalendar: () => {
      let release = () => {};
      calendarGate = new Promise((resolve) => (release = resolve));
      return () => {
        calendarGate = null;
        release();
      };
    },
    holdUser: () => {
      let release = () => {};
      userGate = new Promise((resolve) => (release = resolve));
      return () => release();
    },
    /** Every path asked for since the last call, or since the start. */
    newPaths: () => {
      const paths = api.calls.slice(callsSeen).map((c) => c.path);
      callsSeen = api.calls.length;
      return new Set(paths);
    },
    /** Every path asked for once the title was deleted. */
    afterDelete: () => {
      expect(now.deleted).toBe(true);
      return api.calls.slice(callsBefore).map((c) => c.path);
    },
    /** Requests for the deleted title, or for anything below it, once it was deleted. */
    forDeleted: () => {
      expect(now.deleted).toBe(true);
      return api.calls.slice(callsBefore).map((c) => c.path).filter((path) => /\/titles\/7(\/|$)/.test(path));
    },
  };
}

let queries: QueryClient;

/** Starts the app at the current address, as a reload of the page does. */
function load() {
  cleanup();
  queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queries}>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

async function clickDelete() {
  window.history.pushState(null, "", "/library?type=movie");
  load();
  await userEvent.click(await screen.findByRole("link", { name: "Arrival" }));
  await userEvent.click(await screen.findByRole("button", { name: "Delete movie" }));
  await userEvent.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Delete" }));
}

const warning = () => screen.queryByRole("alertdialog");
const ok = () => within(screen.getByRole("alertdialog")).getByRole("button", { name: "OK" });
const libraryType = async () =>
  ((await screen.findByRole("combobox", { name: "Type" })) as HTMLSelectElement).value;
const address = () => window.location.pathname + window.location.search;
/** For its first half second the warning cannot be closed. */
const canClose = () => act(() => new Promise((resolve) => setTimeout(resolve, 550)));
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 50)));

async function go(steps: number) {
  const popped = new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
  await act(async () => {
    window.history.go(steps);
    await popped;
  });
  await settle();
}

const openPage = (name: string) => userEvent.click(screen.getByRole("link", { name }));

async function returnToTab() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  await settle();
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
  window.history.replaceState(null, "", "/");
  localStorage.clear();
  sessionStorage.clear();
});

describe("the warning after a delete", () => {
  it("opens on top of the Library, says what happened and has the focus", async () => {
    server();
    await clickDelete();

    const dialog = await screen.findByRole("alertdialog", { name: "Movie deleted" });
    const described = dialog.getAttribute("aria-describedby")!.split(" ");
    expect(described.map((id) => document.getElementById(id)?.textContent)).toEqual(["Arrival", WARNING]);
    expect(await libraryType()).toBe("movie");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(dialog);

    await canClose();
    await userEvent.click(ok());
    expect(warning()).toBeNull();
    expect(await libraryType()).toBe("movie");
  });

  it("never shows on top of the deleted title's page, which would ask for the title", async () => {
    server();
    let under: string | null | undefined;
    const observer = new MutationObserver(() => {
      if (warning() && under === undefined) under = document.querySelector(".shell-outlet")!.textContent;
    });
    observer.observe(document.body, { childList: true, subtree: true });
    await clickDelete();
    await screen.findByRole("alertdialog");
    observer.disconnect();

    expect(under).toContain("Titles per page");
  });

  it("stays, without a request for the title, after returning to the tab and reconnecting", async () => {
    const { forDeleted } = server();
    await clickDelete();
    await screen.findByRole("alertdialog");

    await returnToTab();
    act(() => onlineManager.setOnline(false));
    act(() => onlineManager.setOnline(true));
    await settle();

    expect(warning()?.textContent).toContain(WARNING);
    expect(forDeleted()).toEqual([]);
  });

  it("stays when the server cannot be reached for a moment", async () => {
    const { now, forDeleted } = server();
    await clickDelete();
    await screen.findByRole("alertdialog");
    const type = await screen.findByRole("combobox", { name: "Type" });

    now.reachable = false;
    await returnToTab();
    // The Library stays below this message: the same field, not a new one.
    screen.getByText(/Can't reach the server/);
    expect(screen.getByRole("combobox", { name: "Type" })).toBe(type);
    expect(warning()?.textContent).toContain(WARNING);

    now.reachable = true;
    await returnToTab();
    expect(screen.getByRole("combobox", { name: "Type" })).toBe(type);
    expect(warning()?.textContent).toContain(WARNING);
    expect(await libraryType()).toBe("movie");
    expect(forDeleted()).toEqual([]);
  });

  it("does not ask for the title's downloads while it waits", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { forDeleted } = server();
    await clickDelete();
    await screen.findByRole("alertdialog");

    await act(() => vi.advanceTimersByTimeAsync(11_000));
    expect(warning()).not.toBeNull();
    expect(forDeleted()).toEqual([]);
  });

  it("comes back after a reload until it is closed", async () => {
    const { forDeleted } = server();
    await clickDelete();
    await screen.findByRole("alertdialog");

    load();
    expect((await screen.findByRole("alertdialog")).textContent).toContain(WARNING);
    expect(await libraryType()).toBe("movie");
    await canClose();
    await userEvent.click(ok());

    load();
    expect(await libraryType()).toBe("movie");
    expect(warning()).toBeNull();
    expect(forDeleted()).toEqual([]);
  });

  it("shows when the browser blocks the session storage", async () => {
    server();
    for (const method of ["getItem", "setItem", "removeItem"] as const) {
      const real = Storage.prototype[method] as (...args: unknown[]) => unknown;
      vi.spyOn(Storage.prototype, method).mockImplementation(function (this: Storage, ...args: unknown[]) {
        if (this === sessionStorage) throw new DOMException("blocked", "SecurityError");
        return real.apply(this, args) as never;
      });
    }
    await clickDelete();
    await screen.findByRole("alertdialog");
    await canClose();
    await userEvent.click(ok());
    expect(warning()).toBeNull();
  });

  it("stays when the user goes back, and the deleted title does not show", async () => {
    const { forDeleted } = server();
    await clickDelete();
    await screen.findByRole("alertdialog");

    await go(-1);
    expect(warning()?.textContent).toContain(WARNING);
    expect(address()).toBe("/library?type=movie");
    expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull();
    expect(forDeleted()).toEqual([]);
  });

  it("shows when the delete dialog was closed before the answer came", async () => {
    const release = server().holdDelete();
    await clickDelete();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();

    release();
    const dialog = await screen.findByRole("alertdialog");
    expect(document.activeElement).toBe(dialog);
    expect(await libraryType()).toBe("movie");
  });

  it("stays, and keeps the focus, after a click outside", async () => {
    server();
    await clickDelete();
    const dialog = await screen.findByRole("alertdialog");

    await canClose();
    await userEvent.click(dialog.parentElement!);
    expect(warning()).toBe(dialog);
    expect(document.activeElement).toBe(dialog);
  });

  it("is not closed by what the user was doing when it appeared", async () => {
    server();
    await clickDelete();
    const dialog = await screen.findByRole("alertdialog");

    // The second click of a double-click on Delete, or an Escape meant for the page.
    fireEvent.click(ok());
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(warning()).toBe(dialog);

    // An Escape that is still held down, or typing in a field behind it.
    await canClose();
    fireEvent.keyDown(dialog, { key: "Escape", repeat: true });
    await userEvent.keyboard("the matrix{Enter}");
    expect(warning()).toBe(dialog);
  });

  it("closes with Tab and Enter", async () => {
    server();
    await clickDelete();
    const dialog = await screen.findByRole("alertdialog");

    await canClose();
    await userEvent.tab();
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "OK" }));
    await userEvent.keyboard("{Enter}");
    expect(warning()).toBeNull();
  });

  it("makes the page behind it unusable until it closes", async () => {
    server();
    await clickDelete();
    const dialog = await screen.findByRole("alertdialog");
    const search = screen.getByRole("textbox", { name: "Search library and TMDB" });
    expect(search.closest("[inert]")).not.toBeNull();
    expect(dialog.closest("[inert]")).toBeNull();

    await userEvent.keyboard("{Control>}k{/Control}");
    expect(document.activeElement).toBe(dialog);

    await canClose();
    await userEvent.keyboard("{Escape}");
    expect(warning()).toBeNull();
    expect(search.closest("[inert]")).toBeNull();
    await userEvent.keyboard("{Control>}k{/Control}");
    expect(document.activeElement).toBe(search);
  });

  it("waits for the same user, and is dropped when someone else signs in", async () => {
    const { now } = server();
    await clickDelete();
    await screen.findByRole("alertdialog");

    now.user = null;
    await returnToTab();
    await screen.findByRole("button", { name: "Sign in" });
    expect(warning()).toBeNull();
    now.user = 1;
    await returnToTab();
    await screen.findByRole("alertdialog");

    now.user = null;
    await returnToTab();
    now.user = 2;
    await returnToTab();
    await screen.findByRole("link", { name: "Signed in as user2" });
    expect(warning()).toBeNull();
    expect(sessionStorage.getItem(STORED)).toBeNull();
  });

  it("never shows to another user, not even for a moment", () => {
    sessionStorage.setItem(STORED, JSON.stringify([{ user: "id:1", titleId: 7, name: "Arrival", type: "movie", text: "secret" }]));
    const page = (user: string | null) => <DeleteWarningProvider user={user}>page</DeleteWarningProvider>;
    const { container, rerender } = render(page(null));
    const observer = new MutationObserver(() => {});
    observer.observe(container, { childList: true, subtree: true });

    rerender(page("id:2"));
    expect(observer.takeRecords().flatMap((r) => [...r.addedNodes])).toEqual([]);
    expect(sessionStorage.getItem(STORED)).toBeNull();
  });

  it.each([
    ["title", { titleId: undefined }],
    ["name", { name: undefined }],
    ["type", { type: "book" }],
    ["text", { text: 5 }],
    ["outcome", { outcome: "maybe" }],
    ["moment", { addedAt: 5 }],
  ])("ignores a stored warning with a wrong %s", (_label, wrong) => {
    const good = { user: "id:1", titleId: 7, name: "Arrival", type: "movie", text: "first" };
    sessionStorage.setItem(STORED, JSON.stringify([null, { ...good, ...wrong }, { ...good, text: "good" }]));
    render(<DeleteWarningProvider user="id:1">page</DeleteWarningProvider>);
    expect(warning()?.textContent).toContain("good");
  });

  it("shows two warnings one after the other", async () => {
    function Add() {
      const show = useShowDeleteWarning();
      return (
        <button
          onClick={() => {
            show({ name: "Arrival", type: "movie", text: "first", titleId: 7 });
            show({ name: "Andor", type: "series", text: "second", titleId: 8 });
          }}
        >
          Add
        </button>
      );
    }
    render(
      <DeleteWarningProvider user="id:1">
        <Add />
      </DeleteWarningProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(screen.getByRole("alertdialog", { name: "Movie deleted" }).textContent).toContain("first");
    await canClose();
    await userEvent.click(ok());
    const second = screen.getByRole("alertdialog", { name: "Series deleted" });
    expect(second.textContent).toContain("second");
    // The focus moves from OK to the dialog, so a screen reader reads the new warning.
    expect(document.activeElement).toBe(second);
    await userEvent.click(ok());
    expect(warning()).toBe(second);
    await canClose();
    await userEvent.click(ok());
    expect(warning()).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Add" }));
  });
});

describe("an answer that comes after the user has moved on", () => {
  /** Starts the delete and closes the dialog; the answer waits for the returned function. */
  async function slowDelete(text?: string | null) {
    const api = server(text);
    const release = api.holdDelete();
    await clickDelete();
    await userEvent.keyboard("{Escape}");
    return { ...api, release };
  }

  it("leaves the user on another page, and Back sends no request for the title", async () => {
    const { release, forDeleted } = await slowDelete();
    await openPage("Calendar");
    release();
    await screen.findByRole("alertdialog");
    expect(address()).toBe("/calendar");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Calendar");

    await go(-1);
    expect(address()).toBe("/titles/7");
    screen.getByText("Title not found.");
    await returnToTab();
    expect(warning()?.textContent).toContain(WARNING);
    expect(forDeleted()).toEqual([]);

    await go(-1);
    expect(address()).toBe("/library?type=movie");
    await screen.findByRole("link", { name: "Sicario" });
    expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull();
  });

  it("leaves the user on another page after a delete without a warning", async () => {
    const { release, now } = await slowDelete(null);
    await openPage("Calendar");
    release();
    await waitFor(() => expect(now.deleted).toBe(true));
    await settle();
    expect(address()).toBe("/calendar");
    expect(warning()).toBeNull();

    await openPage("Library");
    await screen.findByRole("link", { name: "Sicario" });
    expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull();
  });

  it.each([
    ["with a warning", WARNING],
    ["without a warning", null],
  ])("takes the title out of the page that is open, %s", async (_label, text) => {
    const { release, forDeleted, afterDelete } = await slowDelete(text);
    await openPage("Requests");
    await settle();
    await openPage("Calendar");
    await screen.findByRole("link", { name: "Arrival" });
    release();
    await waitFor(() => expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull());
    await screen.findByRole("link", { name: "Sicario" });
    await settle();
    expect(forDeleted()).toEqual([]);
    // Once, and nothing for the pages that are not open any more.
    expect(afterDelete().filter((path) => path === "/api/v1/calendar")).toHaveLength(1);
    expect(afterDelete()).not.toContain("/api/v1/titles");
    expect(afterDelete()).not.toContain("/api/v1/requests");
  });

  // A page added later belongs in this list. Data that is not in the fake server answers 404, which
  // is enough here: a failed query is asked again too.
  it.each([
    "/", "/library", "/discover", "/discover/movie/5", "/search?q=arr", "/requests", "/queue", "/calendar",
    "/wanted/missing", "/wanted/cutoff", "/system/activity/history", "/system/activity/blocklist",
  ])("loads everything on %s again", async (page) => {
    localStorage.setItem("all-togetharr.sections", JSON.stringify({ "system-activity": true }));
    const { release, forDeleted, newPaths } = await slowDelete(null);
    newPaths();
    act(() => {
      window.history.pushState(null, "", page);
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    await settle();
    const shown = newPaths();
    expect(shown.size).toBeGreaterThan(0);

    release();
    await settle();
    const again = newPaths();
    expect([...shown].filter((path) => !again.has(path) && !AROUND_THE_PAGE.includes(path))).toEqual([]);
    expect(AROUND_THE_PAGE.filter((path) => again.has(path))).toEqual([]);
    expect(address()).toBe(page);
    expect(forDeleted()).toEqual([]);
  });

  it("does not show the title from an answer that was on its way during the delete", async () => {
    const { release, holdCalendar } = await slowDelete(null);
    const answerCalendar = holdCalendar();
    await openPage("Calendar");
    release();
    await settle();
    answerCalendar();
    await screen.findByRole("link", { name: "Sicario" });
    await settle();
    expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull();
  });

  it("keeps what is typed on another page when the server cannot be reached at that moment", async () => {
    const { now, release } = await slowDelete(null);
    await go(-1);
    await openPage("Add movie");
    const search = await screen.findByRole<HTMLInputElement>("textbox", { name: "Search movies" });
    await userEvent.type(search, "the matrix");
    now.reachable = false;
    release();
    await waitFor(() => expect(now.deleted).toBe(true));
    await settle();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(search.isConnected).toBe(true);
    expect(search.value).toBe("the matrix");
  });

  it("does not stop a sign-in check that is on its way", async () => {
    const { now, release, holdUser } = await slowDelete(null);
    await openPage("Calendar");
    const answerUser = holdUser();
    await returnToTab();
    now.user = null;
    release();
    await waitFor(() => expect(now.deleted).toBe(true));
    await settle();
    answerUser();
    await screen.findByRole("button", { name: "Sign in" });
  });

  it("does not load another title's page again", async () => {
    const { release, afterDelete } = await slowDelete(null);
    await go(-1);
    await openPage("Sicario");
    await screen.findByRole("heading", { level: 2, name: "Sicario" });
    release();
    await settle();
    expect(afterDelete().filter((path) => path.startsWith("/api/v1/titles"))).toEqual([]);
  });

  it("does not touch a settings form that is being filled in", async () => {
    const { release, afterDelete } = await slowDelete(null);
    await openPage("Settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Download client" }));
    const url = await screen.findByDisplayValue<HTMLInputElement>("http://qb");
    await userEvent.type(url, "/typed");
    release();
    await settle();
    expect(url.value).toBe("http://qb/typed");
    expect(afterDelete()).toEqual([]);
  });

  it("still opens the Library from the title's own page after a delete without a warning", async () => {
    const { release } = await slowDelete(null);
    release();
    expect(await libraryType()).toBe("movie");
    expect(address()).toBe("/library?type=movie");
  });

  it("leaves the user on another title's page", async () => {
    const { release, forDeleted } = await slowDelete();
    await go(-1);
    await openPage("Sicario");
    await screen.findByRole("heading", { level: 2, name: "Sicario" });
    release();
    await screen.findByRole("alertdialog");
    expect(address()).toBe("/titles/8");
    screen.getByRole("heading", { level: 2, name: "Sicario" });
    expect(forDeleted()).toEqual([]);
  });

  it("takes the title out of the Library when the user is back there, and Forward asks nothing", async () => {
    const { release, forDeleted } = await slowDelete();
    await go(-1);
    await screen.findByRole("link", { name: "Arrival" });
    release();
    await screen.findByRole("alertdialog");
    expect(address()).toBe("/library?type=movie");
    await waitFor(() => expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull());

    await go(1);
    expect(address()).toBe("/titles/7");
    screen.getByText("Title not found.");
    expect(forDeleted()).toEqual([]);
  });

  it("opens the Library when the user has come back to the title's page", async () => {
    const { release, forDeleted } = await slowDelete();
    await go(-1);
    await go(1);
    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    release();
    await screen.findByRole("alertdialog");
    expect(address()).toBe("/library?type=movie");
    expect(forDeleted()).toEqual([]);
  });

  it("returns the focus and the typed text to the page when it closes", async () => {
    const { release } = await slowDelete();
    await openPage("Calendar");
    const search = screen.getByRole<HTMLInputElement>("textbox", { name: "Search library and TMDB" });
    await userEvent.type(search, "the ma");
    release();
    await screen.findByRole("alertdialog");
    await canClose();
    await userEvent.keyboard("trix{Enter}");
    expect(address()).toBe("/calendar");

    await userEvent.click(ok());
    expect(document.activeElement).toBe(search);
    expect(search.value).toBe("the ma");
  });

  it("Escape closes the warning, not a menu that was already open", async () => {
    const { release } = await slowDelete();
    await userEvent.click(screen.getByRole("button", { name: "Choose theme" }));
    release();
    await screen.findByRole("alertdialog");
    await canClose();
    await userEvent.keyboard("{Escape}");
    expect(warning()).toBeNull();
    screen.getByRole("menu", { name: "Themes" });

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu", { name: "Themes" })).toBeNull();
  });
});

describe("a delete that fails", () => {
  const REASON = "The files were deleted, but the download client failed: Download client error: unreachable. The title was kept; try again.";
  const LIBRARY = "/library?type=movie";
  const refused = () => json({ detail: REASON }, 502);

  /** Starts to delete Arrival. Each delete waits until its answer is given, in the order they were sent. */
  async function deleteArrival() {
    const api = server();
    const waiting: { resolve: (answer: Response) => void; reject: (error: Error) => void }[] = [];
    api.now.onDelete = () => new Promise((resolve, reject) => waiting.push({ resolve, reject }));
    await clickDelete();
    return {
      ...api,
      answer: async (nth: number, answer: Response | Error) => {
        if (answer instanceof Error) waiting[nth].reject(answer);
        else waiting[nth].resolve(answer);
        await settle();
      },
    };
  }

  async function confirmDelete() {
    await userEvent.click(await screen.findByRole("button", { name: "Delete movie" }));
    await userEvent.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Delete" }));
  }

  it("is reported on the page that is open now, until it is read", async () => {
    const { answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await openPage("Calendar");
    await answer(0, refused());

    const dialog = screen.getByRole("alertdialog", { name: "Movie not deleted" });
    const described = dialog.getAttribute("aria-describedby")!.split(" ");
    expect(described.map((id) => document.getElementById(id)?.textContent)).toEqual(["Arrival", REASON]);
    expect(document.activeElement).toBe(dialog);
    expect(address()).toBe("/calendar");
    await screen.findByRole("link", { name: "Arrival" });

    await returnToTab();
    expect(warning()).toBe(dialog);
    load();
    await screen.findByRole("alertdialog", { name: "Movie not deleted" });
    await canClose();
    await userEvent.click(ok());
    expect(address()).toBe("/calendar");
    load();
    await screen.findByRole("link", { name: "Arrival" });
    expect(warning()).toBeNull();
  });

  it("is reported on the title's own page, which keeps working", async () => {
    const { answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await answer(0, refused());

    screen.getByRole("alertdialog", { name: "Movie not deleted" });
    expect(address()).toBe("/titles/7");
    screen.getByRole("heading", { level: 2, name: "Arrival" });
    load();
    await screen.findByRole("heading", { level: 2, name: "Arrival" });
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
  });

  it.each([
    ["with a reason", refused, REASON],
    ["without an answer", () => new TypeError("Failed to fetch"), "Can't reach the server. Check that the backend is running."],
    ["because the title is gone", () => json({ detail: "Title not found" }, 404), "Title not found"],
  ])("stays in the delete dialog while that is open, %s", async (_label, result, text) => {
    const { answer } = await deleteArrival();
    await answer(0, result());
    expect(within(screen.getByRole("dialog")).getByRole("alert").textContent).toBe(text);
    expect(warning()).toBeNull();
    expect(sessionStorage.getItem(STORED)).toBeNull();
    expect(address()).toBe("/titles/7");
  });

  it("is reported when the address has changed but the page has not yet", async () => {
    const { answer } = await deleteArrival();
    window.history.pushState(null, "", "/calendar");
    await answer(0, refused());
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
  });

  it.each([
    ["the connection breaks", () => new TypeError("Failed to fetch")],
    ["a proxy stops waiting", () => new Response("<html>Gateway Time-out</html>", { status: 504 })],
    ["a proxy lost the server", () => new Response("<html>Bad Gateway</html>", { status: 502 })],
    ["the server breaks down", () => new Response("Internal Server Error", { status: 500 })],
    ["a proxy does not know the app", () => new Response("404 page not found", { status: 404 })],
    ["the address is wrong", () => json({ detail: "Not Found" }, 404)],
    ["the answer is a web page", () => new Response("<html>Sign in to the proxy</html>")],
  ])("does not claim to know the result when %s", async (_label, result) => {
    const { answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await openPage("Calendar");
    await answer(0, result());
    const dialog = screen.getByRole("alertdialog", { name: "Couldn't confirm the delete" });
    expect(dialog.textContent).toContain("Arrival");
    expect(dialog.textContent).toContain("The movie may or may not be deleted.");
    expect(address()).toBe("/calendar");
    screen.getByRole("link", { name: "Arrival" });
  });

  it("says that a refused delete did not happen, also without a reason", async () => {
    const { answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await answer(0, new Response("<html>Forbidden</html>", { status: 403 }));
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
  });

  it("says nothing when the title was already gone, and takes it out of the page", async () => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await openPage("Calendar");
    await screen.findByRole("link", { name: "Arrival" });
    now.deleted = true;
    await answer(0, json({ detail: "Title not found" }, 404));
    expect(warning()).toBeNull();
    expect(address()).toBe("/calendar");
    await screen.findByRole("link", { name: "Sicario" });
    expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull();
  });

  it.each([null, 2])("says nothing when the app had already noticed the end of the session (now signed in: %s)", async (user) => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    now.user = null;
    await returnToTab();
    await screen.findByRole("button", { name: "Sign in" });
    now.user = user;
    await returnToTab();
    await answer(0, refused());
    expect(warning()).toBeNull();
    expect(sessionStorage.getItem(STORED)).toBeNull();
  });

  it.each([1, 2])("is kept for the same user when the server had ended the session (next user: %s)", async (user) => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    now.user = null;
    await answer(0, unauthorized());
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
    await returnToTab();
    await screen.findByRole("button", { name: "Sign in" });
    expect(warning()).toBeNull();

    now.user = user;
    await returnToTab();
    await screen.findByRole("link", { name: `Signed in as user${user}` });
    if (user === 1) expect(warning()?.textContent).toContain("ArrivalNot authenticated");
    else expect([warning(), sessionStorage.getItem(STORED)]).toEqual([null, null]);
  });

  it("is reported for each of two titles, one after the other", async () => {
    const { answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await go(-1);
    await openPage("Sicario");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await answer(1, refused());
    await answer(0, new TypeError("Failed to fetch"));

    expect(screen.getByRole("alertdialog", { name: "Movie not deleted" }).textContent).toContain("Sicario");
    await canClose();
    await userEvent.click(ok());
    expect(screen.getByRole("alertdialog", { name: "Couldn't confirm the delete" }).textContent).toContain("Arrival");
    await canClose();
    await userEvent.click(ok());
    expect(warning()).toBeNull();
    expect(address()).toBe("/titles/8");
  });

  it("does not take away the report about another title", async () => {
    const { answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await go(-1);
    await openPage("Sicario");
    await confirmDelete();
    await answer(0, refused());
    await answer(1, json({ warning: null }));
    expect(address()).toBe(LIBRARY);
    expect(screen.getByRole("alertdialog", { name: "Movie not deleted" }).textContent).toContain("Arrival");
  });

  it("is taken back when a second delete of the same title works", async () => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await answer(0, refused());
    screen.getByRole("alertdialog", { name: "Movie not deleted" });

    now.deleted = true;
    await answer(1, json({ warning: WARNING }));
    screen.getByRole("alertdialog", { name: "Movie deleted" });
    await canClose();
    await userEvent.click(ok());
    expect(warning()).toBeNull();
    expect(address()).toBe(LIBRARY);
  });

  /** Deletes Arrival twice. The second delete is answered first, and says that the title is gone. */
  async function deletedBySecond(second: Response) {
    const api = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    api.now.deleted = true;
    await api.answer(1, second);
    return api;
  }
  const titleGone = () => json({ detail: "Title not found" }, 404);

  it.each([
    ["a refusal", () => json({ warning: null }), refused],
    ["no answer", () => json({ warning: null }), () => new TypeError("Failed to fetch")],
    ["a proxy's error", () => json({ warning: null }), () => new Response("<html>Gateway Time-out</html>", { status: 504 })],
    ["the end of the session", () => json({ warning: null }), unauthorized],
    ["'already gone'", () => json({ warning: null }), titleGone],
    ["a refusal, after 'already gone'", titleGone, refused],
  ])("is not reported when another delete of the title has worked: %s", async (_label, second, first) => {
    const { answer } = await deletedBySecond(second());
    await answer(0, first());
    expect(warning()).toBeNull();
    expect(sessionStorage.getItem(STORED)).toBeNull();
    expect(address()).toBe(LIBRARY);
    load();
    await screen.findByRole("link", { name: "Sicario" });
    expect(warning()).toBeNull();
  });

  it("leaves only the warning of the delete that worked", async () => {
    const { answer } = await deletedBySecond(json({ warning: WARNING }));
    await answer(0, refused());
    screen.getByRole("alertdialog", { name: "Movie deleted" });
    await canClose();
    await userEvent.click(ok());
    expect(warning()).toBeNull();
  });

  /** Arrival is added again, gets the same number, and its page is opened. */
  async function openNewArrival({ now }: Awaited<ReturnType<typeof deleteArrival>>) {
    now.deleted = false;
    now.addedAt = "2026-02-02T00:00:00Z";
    await returnToTab();
    await userEvent.click(await screen.findByRole("link", { name: "Arrival" }));
    await settle();
    expect(address()).toBe("/titles/7");
  }

  it("is reported for a new title that got the number of a deleted one", async () => {
    const api = await deletedBySecond(json({ warning: null }));
    const { answer } = api;
    await openNewArrival(api);
    // The last answer about the old title does not touch the new one.
    await answer(0, titleGone());
    expect(address()).toBe("/titles/7");

    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await answer(2, refused());
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
  });

  it.each([
    ["it worked", () => json({ warning: null }), null],
    ["it worked, with a leftover", () => json({ warning: WARNING }), WARNING],
    ["the title was already gone", titleGone, null],
  ])("leaves a new title with the same number alone when the old answer comes late: %s", async (_label, late, text) => {
    const api = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    api.now.deleted = true;
    await go(-1);
    await openNewArrival(api);
    // A failure of the new title stays true, and a second try is still running.
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await api.answer(1, refused());
    await api.answer(0, late());

    // The page behind a "deleted" warning is empty until that closes.
    if (!text) screen.getByRole("dialog", { name: "Delete movie" });
    expect(address()).toBe("/titles/7");
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
    await canClose();
    await userEvent.click(ok());
    if (text) {
      expect(screen.getByRole("alertdialog", { name: "Movie deleted" }).textContent).toContain(text);
      await canClose();
      await userEvent.click(ok());
    }
    expect(warning()).toBeNull();
    await screen.findByRole("heading", { level: 2, name: "Arrival" });

    await userEvent.keyboard("{Escape}");
    await api.answer(2, refused());
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
  });

  it("closes a dialog that was left open until a new title took the number", async () => {
    const { now, answer } = await deleteArrival();
    now.addedAt = "2026-02-02T00:00:00Z";
    await returnToTab();
    await answer(0, json({ warning: null }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(address()).toBe("/titles/7");
  });

  it("does not close a dialog that was opened for the new title on the same page", async () => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    now.addedAt = "2026-02-02T00:00:00Z";
    await returnToTab();
    await userEvent.click(screen.getByRole("button", { name: "Delete movie" }));
    await answer(0, json({ warning: null }));
    screen.getByRole("dialog", { name: "Delete movie" });
  });

  it("takes the title out of the page also when its own page is no longer in memory", async () => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await openPage("Calendar");
    await screen.findByRole("link", { name: "Arrival" });
    queries.removeQueries({ queryKey: ["title", "7"] });
    now.deleted = true;
    await answer(0, json({ warning: null }));
    await screen.findByRole("link", { name: "Sicario" });
    expect(screen.queryByRole("link", { name: "Arrival" })).toBeNull();
  });

  it("is not reported about the old title once a new one has its number and the first delete has worked", async () => {
    const api = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    api.now.deleted = true;
    await go(-1);
    await openNewArrival(api);
    await api.answer(0, json({ warning: null }));
    await api.answer(1, refused());
    expect(warning()).toBeNull();
    expect(sessionStorage.getItem(STORED)).toBeNull();
    expect(address()).toBe("/titles/7");
  });

  it("is not reported about any title of a number once a later one is known to be gone", async () => {
    const api = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await go(-1);
    await openNewArrival(api);
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    api.now.deleted = true;
    // The new title is gone, then come the two old answers, then the other one about the new title.
    await api.answer(2, json({ warning: null }));
    for (const [nth, late] of [[0, refused()], [1, json({ warning: null })], [3, refused()]] as const) {
      await api.answer(nth, late);
      expect(warning()).toBeNull();
    }
    expect(address()).toBe(LIBRARY);
  });

  it("is taken back when the delete did work, also when a new title is already on the page behind it", async () => {
    const { now, answer } = await deleteArrival();
    await userEvent.keyboard("{Escape}");
    await confirmDelete();
    await userEvent.keyboard("{Escape}");
    await answer(0, refused());
    screen.getByRole("alertdialog", { name: "Movie not deleted" });
    now.addedAt = "2026-02-02T00:00:00Z";
    await returnToTab();
    await answer(1, json({ warning: null }));
    expect(warning()).toBeNull();
    expect(sessionStorage.getItem(STORED)).toBeNull();
    expect(address()).toBe("/titles/7");
  });

  it("is still shown when an older version of the app stored it, and closes", async () => {
    sessionStorage.setItem(STORED, JSON.stringify([{ titleId: 7, name: "Arrival", type: "movie", text: WARNING, user: "id:1" }]));
    server();
    load();
    await screen.findByRole("alertdialog", { name: "Movie deleted" });
    await canClose();
    await userEvent.click(ok());
    expect(sessionStorage.getItem(STORED)).toBeNull();
  });

  /** Milliseconds that did not have to be waited for. Never goes back, or React would wait for them. */
  let skipped = 0;

  // Walks through random orders of everything that can happen to the titles that had one number. The
  // first is "Arrival 1", the next one with its number "Arrival 2". `messages` is what must be stored.
  it.each(Array.from({ length: 25 }, (_, i) => i + 1))("is reported exactly when it is true and new, order %i", async (seed) => {
    let state = seed * 7919;
    const pick = <T,>(from: readonly T[]): T => {
      state = (state * 48271) % 2147483647;
      return from[state % from.length];
    };
    const clock = performance.now.bind(performance);
    vi.spyOn(performance, "now").mockImplementation(() => clock() + skipped);
    const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 5)));

    type Outcome = "worked" | "leftover" | "refused" | "unclear" | "gone";
    type Request = { title: number; outcome: Outcome | null; answered: boolean; resolve: (answer: Response) => void; reject: (error: Error) => void };
    const answers: Record<Outcome, (request: Request) => void> = {
      worked: (r) => r.resolve(json({ warning: null })),
      leftover: (r) => r.resolve(json({ warning: WARNING })),
      refused: (r) => r.resolve(refused()),
      unclear: (r) => r.reject(new TypeError("Failed to fetch")),
      gone: (r) => r.resolve(titleGone()),
    };
    const { now } = server();
    let title = 1;
    const add = (n: number) => Object.assign(now, { deleted: false, name: `Arrival ${n}`, addedAt: `2026-01-0${n}T00:00:00Z` });
    add(title);
    const requests: Request[] = [];
    now.onDelete = () => new Promise((resolve, reject) => {
      requests.push({ title, outcome: null, answered: false, resolve, reject });
    });

    let messages: { name: string; outcome?: string }[] = [];
    /** The last title of this number that is known to be deleted, and the last one seen on its page. */
    let gone = 0;
    let seen = 0;
    /** The request that the open dialog waits for. */
    let waiting: Request | null = null;
    const steps: string[] = [];

    const onScreen = () => Number(/^Arrival (\d)$/.exec(screen.queryByRole("heading", { level: 2, name: /^Arrival/ })?.textContent ?? "")?.[1] ?? 0);
    const link = () => screen.queryByRole("link", { name: /^Arrival/ });
    const dialog = () => screen.queryByRole("dialog");
    const handle = (request: Request) => {
      request.outcome = now.deleted ? pick(["gone", "unclear"]) : pick(["worked", "leftover", "refused", "unclear"]);
      // Also when the answer gets lost, the delete may have worked.
      if (["worked", "leftover"].includes(request.outcome) || (request.outcome === "unclear" && pick([true, false]))) now.deleted = true;
    };
    const open = async (path: string) => {
      window.history.pushState(null, "", path);
      load();
      // Behind an open message the page cannot be used, but it is there.
      await screen.findByRole("link", { name: "Calendar", hidden: true });
      await settle();
    };

    const handled = () => requests.filter((r) => r.outcome !== null && !r.answered);
    const unhandled = () => requests.filter((r) => r.outcome === null);
    /** How often each step is chosen, when it is possible, and what it does. */
    const actions: Record<string, [weight: number, when: () => boolean, run: () => unknown]> = {
      // A dialog that shows an error tries again.
      delete: [4, () => !warning() && !waiting && !now.deleted && onScreen() === title, async () => {
        if (!dialog()) fireEvent.click(screen.getByRole("button", { name: "Delete movie" }));
        await settle();
        fireEvent.click(within(dialog()!).getByRole("button", { name: "Delete" }));
        await settle();
        waiting = requests[requests.length - 1];
      }],
      closeDialog: [4, () => !warning() && dialog() !== null, () => {
        fireEvent.keyDown(document, { key: "Escape" });
        waiting = null;
      }],
      page: [3, () => !warning() && !dialog(), () => {
        fireEvent.click(link() ?? screen.getByRole("link", { name: pick(["Calendar", "Library"]) }));
      }],
      handle: [2, () => unhandled().length > 0, () => handle(pick(unhandled()))],
      answer: [3, () => handled().length > 0, async () => {
        const request = pick(handled());
        const outcome = request.outcome!;
        const inDialog = waiting === request && dialog() !== null;
        const [path, shown] = [window.location.pathname, onScreen()];
        const known = request.title <= gone || request.title < seen;
        request.answered = true;
        answers[outcome](request);
        await settle();
        if (waiting === request) waiting = null;
        steps.push(`(${outcome} ${request.title})`);

        const name = `Arrival ${request.title}`;
        const confirmed = outcome === "worked" || outcome === "leftover" || (outcome === "gone" && !inDialog);
        if (outcome === "leftover") messages.push({ name });
        if (confirmed || known) {
          gone = Math.max(gone, request.title);
          messages = messages.filter((m) => m.outcome === undefined || Number(m.name.slice(-1)) > request.title);
          // No dialog is left waiting for an answer that has come.
          if (inDialog) expect(dialog()).toBeNull();
        } else if (inDialog) {
          expect(within(dialog()!).getByRole("alert")).toBeTruthy();
        } else {
          messages.push({ name, outcome: outcome === "unclear" ? "unknown" : "failed" });
        }
        // The first news about the title on the page opens the Library. Nothing else moves the user.
        const leaves = confirmed && !known && path === "/titles/7";
        expect(window.location.pathname).toBe(leaves ? "/library" : path);
        if (shown > request.title) expect(onScreen()).toBe(shown);
      }],
      addAgain: [4, () => now.deleted && title < 9, () => {
        // A delete that reaches the server only now would delete the new title. That is not for the app to solve.
        unhandled().forEach(handle);
        title += 1;
        add(title);
      }],
      returnToTab: [2, () => true, async () => {
        act(() => focusManager.setFocused(false));
        act(() => focusManager.setFocused(true));
        await settle();
      }],
      reload: [1, () => messages.length > 0, async () => {
        // The browser drops what is still running. The app starts again and knows only what is stored.
        requests.length = 0;
        waiting = null;
        [gone, seen] = [0, 0];
        await open(window.location.pathname + window.location.search);
      }],
      closeMessage: [4, () => warning() !== null, () => {
        skipped += 600;
        fireEvent.click(ok());
        messages.shift();
      }],
    };

    await open("/titles/7");
    seen = onScreen();
    for (let step = 0; step < 30; step++) {
      const possible = Object.entries(actions).filter(([, [, when]]) => when());
      const [name, [, , run]] = pick(possible.flatMap((action) => Array<typeof action>(action[1][0]).fill(action)));
      steps.push(name);
      try {
        await run();
        await settle();
        // The page went away under the dialog, so the answer is reported like that of a closed one.
        if (!dialog()) waiting = null;
        seen = Math.max(seen, onScreen());
        const stored = JSON.parse(sessionStorage.getItem(STORED) ?? "[]") as { name: string; outcome?: string }[];
        expect(stored.map((w) => ({ name: w.name, outcome: w.outcome })))
          .toEqual(messages.map((m) => ({ name: m.name, outcome: m.outcome })));
        const heading = { failed: "Movie not deleted", unknown: "Couldn't confirm the delete" }[messages[0]?.outcome ?? ""] ?? "Movie deleted";
        if (messages.length === 0) expect(warning()).toBeNull();
        else expect(screen.getByRole("alertdialog", { name: heading }).textContent).toContain(messages[0].name);
      } catch (error) {
        throw new Error(`${steps.join(", ")}: ${(error as Error).message}`);
      }
    }
  }, 30_000);
});
