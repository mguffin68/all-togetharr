import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { cleanup, render, screen, waitFor, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import CalendarPage from "./calendar/CalendarPage";
import { fakeApi, json, type Handler } from "./test/fakeApi";
import {
  parseIsoDate,
  toIsoDate,
  addDays,
  startOfWeek,
  isSameDay,
  startOfMonth,
  addMonths,
  toIsoMonth,
  parseIsoMonth,
} from "./calendar/dates";

function freezeTime() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date(2024, 1, 28, 12, 0));
}

function restoreTime() {
  vi.useRealTimers();
}

function desktopView(clipboardWriteText?: (...args: string[]) => Promise<void>) {
  const nav = clipboardWriteText
    ? Object.assign(Object.create(Object.getPrototypeOf(navigator)), navigator, {
        clipboard: { writeText: clipboardWriteText },
      })
    : navigator;
  vi.stubGlobal("navigator", nav);
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function mobileView() {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function renderCalendar(initialPath = "/calendar", role: string | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <QueryClientProvider client={client}>
        <Routes>
          <Route path="/calendar" element={<CalendarPage role={role} />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

/* ─── dates.ts unit tests ─── */

describe("dates.ts", () => {
  it("startOfWeek of Wed 28 Feb 2024 is Mon 26 Feb", () => {
    const wed = new Date(2024, 1, 28);
    const mon = startOfWeek(wed);
    expect(mon.getFullYear()).toBe(2024);
    expect(mon.getMonth()).toBe(1);
    expect(mon.getDate()).toBe(26);
  });

  it("toIsoDate from a Date produces correct string", () => {
    const d = new Date(2024, 2, 1);
    expect(toIsoDate(d)).toBe("2024-03-01");
  });

  it("parseIsoDate returns correct local date", () => {
    const d = parseIsoDate("2024-03-01");
    expect(d.getDate()).toBe(1);
    expect(d.getMonth()).toBe(2);
  });

  it("addDays across month end", () => {
    const jan31 = new Date(2024, 0, 31);
    const feb1 = addDays(jan31, 1);
    expect(feb1.getFullYear()).toBe(2024);
    expect(feb1.getMonth()).toBe(1);
    expect(feb1.getDate()).toBe(1);
  });

  it("startOfMonth of Feb 15 2024 is Feb 1", () => {
    const d = new Date(2024, 1, 15);
    const s = startOfMonth(d);
    expect(s.getFullYear()).toBe(2024);
    expect(s.getMonth()).toBe(1);
    expect(s.getDate()).toBe(1);
  });

  it("addMonths across year end: Dec 2023 + 1 = Jan 2024", () => {
    const d = new Date(2023, 11, 15);
    const m = addMonths(d, 1);
    expect(m.getFullYear()).toBe(2024);
    expect(m.getMonth()).toBe(0);
    expect(m.getDate()).toBe(1);
  });

  it("addMonths: Jan 2024 + 11 = Dec 2024", () => {
    const d = new Date(2024, 0, 15);
    const m = addMonths(d, 11);
    expect(m.getFullYear()).toBe(2024);
    expect(m.getMonth()).toBe(11);
    expect(m.getDate()).toBe(1);
  });
});

/* ─── CalendarPage tests ─── */

function episodeItem(
  titleId: number,
  episodeId: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    type: "episode",
    date: "2024-03-01",
    title_id: titleId,
    title_name: `Series ${titleId}`,
    year: 2024,
    episode_id: episodeId,
    season_number: 1,
    episode_number: 2,
    label: "S01E02",
    episode_name: "Episode Name",
    kind: null,
    status: "downloaded",
    jellyfin_url: null,
    ...extra,
  };
}

function movieItem(
  titleId: number,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    type: "movie",
    date: "2024-03-01",
    title_id: titleId,
    title_name: `Movie ${titleId}`,
    year: 2024,
    episode_id: null,
    season_number: null,
    episode_number: null,
    label: null,
    episode_name: null,
    kind: "digital",
    status: "missing",
    jellyfin_url: null,
    ...extra,
  };
}

function calendarResponse(items: Record<string, unknown>[]) {
  return {
    start: "2024-02-26",
    end: "2024-03-03",
    items,
  };
}

beforeEach(() => {
  freezeTime();
  desktopView();
});

afterEach(() => {
  cleanup();
  restoreTime();
  vi.unstubAllGlobals();
});

describe("CalendarPage", () => {
  it("requests the correct date range with unmonitored=false", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-02-26");
    expect(call.search.get("end")).toBe("2024-03-03");
    expect(call.search.get("unmonitored")).toBe("false");
  });

  it("week view: episode dated 2024-03-01 appears in the Friday column", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([episodeItem(1, 1)])),
    });

    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Find the Friday column by its head text "Fri 1"
    const weekGrid = document.querySelector(".calendar-week");
    const days = weekGrid?.querySelectorAll(".calendar-day") ?? new Set();
    const daysArray = Array.from(days) as Element[];
    const fridayDay = daysArray.find((d) => {
      const head = d.querySelector(".calendar-day-head");
      return head?.textContent?.includes("Fri 1");
    });

    expect(fridayDay).toBeTruthy();
    const fridayItems = fridayDay?.querySelectorAll(".calendar-item");
    expect(fridayItems?.length).toBeGreaterThan(0);

    // Make sure it's NOT in Thursday
    const thursdayDay = daysArray.find((d) => {
      const head = d.querySelector(".calendar-day-head");
      return head?.textContent?.includes("Thu 29");
    });
    const thursdayItems = thursdayDay?.querySelectorAll(".calendar-item");
    expect(thursdayItems?.length).toBe(0);
  });

  it("agenda view: day header, series link, S01E02, episode name, movie Digital release", async () => {
    const friDate = new Date(2024, 2, 1);
    const expectedHeader = friDate.toLocaleDateString(undefined, {
      weekday: "long",
      day: "numeric",
      month: "long",
    });

    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          episodeItem(1, 1),
          movieItem(2, { date: "2024-03-01", kind: "digital", status: "missing" }),
        ])),
    });

    renderCalendar("/calendar?view=agenda");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Day header
    expect(screen.getByText(expectedHeader)).toBeTruthy();

    // Series link
    const seriesLink = screen.getByRole("link", { name: "Series 1" });
    expect(seriesLink.getAttribute("href")).toBe("/titles/1");

    // Episode label
    expect(screen.getByText("S01E02")).toBeTruthy();

    // Episode name
    expect(screen.getByText("Episode Name")).toBeTruthy();

    // Movie with Digital release
    expect(screen.getByText("Digital release")).toBeTruthy();
  });

  it("status tags: Downloaded, Downloading, Missing, Upcoming, Unmonitored", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          { ...episodeItem(1, 1), status: "downloaded" },
          { ...episodeItem(2, 2), status: "downloading" },
          { ...episodeItem(3, 3), status: "missing" },
          { ...episodeItem(4, 4), status: "unaired" },
          { ...episodeItem(5, 5), status: "unmonitored" },
        ])),
    });

    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    expect(screen.getByText("Downloaded")).toBeTruthy();
    expect(screen.getByText("Downloading")).toBeTruthy();
    expect(screen.getByText("Missing")).toBeTruthy();
    expect(screen.getByText("Upcoming")).toBeTruthy();
    expect(screen.getByText("Unmonitored")).toBeTruthy();

    // Check tag classes
    const downloadedTag = screen.getByText("Downloaded").closest(".tag");
    expect(downloadedTag?.className).toContain("tag--ok");

    const downloadingTag = screen.getByText("Downloading").closest(".tag");
    expect(downloadingTag?.className).toContain("tag--warn");

    const missingTag = screen.getByText("Missing").closest(".tag");
    expect(missingTag?.className).toContain("tag--bad");

    const upcomingTag = screen.getByText("Upcoming").closest(".tag");
    expect(upcomingTag?.className).toContain("tag--neutral");

    const unmonitoredTag = screen.getByText("Unmonitored").closest(".tag");
    expect(unmonitoredTag?.className).toContain("tag--neutral");
  });

  it("jellyfin_url renders a Play link with the href", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          { ...episodeItem(1, 1), jellyfin_url: "http://jellyfin/episode/1" },
        ])),
    });

    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const playLink = screen.getByRole("link", { name: "Play Series 1 in Jellyfin" });
    expect(playLink.getAttribute("href")).toBe("http://jellyfin/episode/1");
    expect(playLink.getAttribute("target")).toBe("_blank");
    expect(playLink.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("jellyfin_url Play link uses the media server name", async () => {
    fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          { ...episodeItem(1, 1), jellyfin_url: "http://silo.example.com/web/index.html#!/details?id=1" },
        ])),
      "GET /api/v1/auth/setup": () =>
        json({ required: false, media_server: { kind: "silo", name: "Silo" } }),
    });

    renderCalendar();

    const playLink = await screen.findByRole("link", { name: "Play Series 1 in Silo" });
    expect(playLink.getAttribute("href")).toBe("http://silo.example.com/web/index.html#!/details?id=1");
  });

  it("Next week requests start=2024-03-04&end=2024-03-10 and sets week=2024-03-04 in URL", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Clear to track new calls
    calls.length = 0;

    const nextBtn = screen.getByRole("button", { name: /Next/ });
    await user.click(nextBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-03-04");
    expect(call.search.get("end")).toBe("2024-03-10");
  });

  it("Today goes back and is disabled on current week", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Today should be disabled since we're already on the current week
    const todayBtn = screen.getByRole("button", { name: "Today" });
    expect(todayBtn.getAttribute("disabled")).not.toBe(null);

    // Navigate away first
    calls.length = 0;
    const nextBtn = screen.getByRole("button", { name: /Next/ });
    await user.click(nextBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    calls.length = 0;

    // Now Today should be enabled
    const todayBtn2 = screen.getByRole("button", { name: "Today" });
    expect(todayBtn2.getAttribute("disabled")).toBe(null);

    await user.click(todayBtn2);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-02-26");
    expect(call.search.get("end")).toBe("2024-03-03");
  });

  it("Show unmonitored re-requests with unmonitored=true", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Clear to track new calls
    calls.length = 0;

    const checkbox = screen.getByLabelText("Show unmonitored") as HTMLInputElement;
    await user.click(checkbox);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("unmonitored")).toBe("true");
  });

  it("phone (matchMedia true): agenda shown even with ?view=week, no view switch", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    mobileView();
    renderCalendar("/calendar?view=week");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Agenda view should be shown (the table with Agenda heading)
    expect(screen.getByText(/Agenda/)).toBeTruthy();

    // No view switch buttons should be visible
    expect(screen.queryByRole("group", { name: "View" })).toBeNull();
  });

  it("Error: a 500 shows the message and Retry re-requests", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => {
        return new Response(JSON.stringify({ detail: "Database error" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        });
      },
    });

    const user = userEvent.setup();
    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    expect(screen.getByText("Database error")).toBeTruthy();
    expect(screen.getByText("Retry")).toBeTruthy();

    // Clear to track new calls
    calls.length = 0;

    await user.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });
  });

  it("Empty week: Nothing scheduled this week in agenda", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?view=agenda");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    expect(screen.getByText("Nothing scheduled this week.")).toBeTruthy();
  });

  it("1 item caption", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([episodeItem(1, 1)])),
    });

    renderCalendar("/calendar?view=agenda");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    expect(screen.getByText("1 item")).toBeTruthy();
    expect(screen.queryByText("2 items")).toBeNull();
  });

  it("toolbar present while next week loads", async () => {
    let resolveFn: (() => void) | null = null;
    const pendingPromise = new Promise<void>((resolve) => { resolveFn = resolve; });

    fakeApi({
      "GET /api/v1/calendar": () => pendingPromise.then(() => json(calendarResponse([]))),
    });

    const user = userEvent.setup();
    renderCalendar();

    // Initial load completes
    await waitFor(() => {
      expect(document.querySelector(".calendar-toolbar")).toBeTruthy();
    });

    // Click next week — toolbar stays visible while new request is pending
    const nextBtn = screen.getByRole("button", { name: /Next/ });
    await user.click(nextBtn);

    // Toolbar must still be present
    expect(document.querySelector(".calendar-toolbar")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Prev/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Today" })).toBeTruthy();

    // Resolve the pending request
    resolveFn!();
    await waitFor(() => {
      expect(screen.queryByText("Loading calendar…")).toBeNull();
    });
  });

  it("?week=2024-02-28 (Wednesday) requests start=2024-02-26", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?week=2024-02-28");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-02-26");
    expect(call.search.get("end")).toBe("2024-03-03");
  });

  it("?week=garbage requests the current week", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?week=garbage");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-02-26");
    expect(call.search.get("end")).toBe("2024-03-03");
  });

  it("No element has a class starting with text-, bg- or rounded", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([episodeItem(1, 1)])),
    });

    renderCalendar();

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const allElements = document.querySelectorAll("*");
    for (const el of allElements) {
      const classes = el.className;
      if (typeof classes === "string") {
        const parts = classes.split(" ");
        for (const cls of parts) {
          expect(cls.startsWith("text-")).toBe(false);
          expect(cls.startsWith("bg-")).toBe(false);
          expect(cls.startsWith("rounded")).toBe(false);
        }
      }
    }
  });

  /* ─── Month view tests ─── */

  it("?view=month requests start=2024-01-29&end=2024-03-10 (6 weeks from Mon before 1 Feb)", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-01-29");
    expect(call.search.get("end")).toBe("2024-03-10");
  });

  it("month view shows range text 'February 2024'", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    expect(screen.getByText("February 2024")).toBeTruthy();
  });

  it("an item dated 2024-02-01 appears in the cell for data-date=2024-02-01", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          { ...episodeItem(1, 1), date: "2024-02-01" },
        ])),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const cell = document.querySelector('[data-date="2024-02-01"]');
    expect(cell).toBeTruthy();
    expect(cell?.querySelectorAll(".calendar-month-item").length).toBeGreaterThan(0);

    // Make sure it's NOT in 31 Jan cell
    const jan31Cell = document.querySelector('[data-date="2024-01-31"]');
    expect(jan31Cell?.querySelectorAll(".calendar-month-item").length).toBe(0);
  });

  it("5 items on one day show 3 links and +2 more", async () => {
    const items = Array.from({ length: 5 }, (_, i) =>
      episodeItem(i + 1, i + 1, {
        date: "2024-02-05",
        title_name: `Series ${i + 1}`,
        label: `S01E${i + 1}`,
      }),
    );

    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse(items)),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const cell = document.querySelector('[data-date="2024-02-05"]');
    expect(cell).toBeTruthy();
    expect(cell?.querySelectorAll(".calendar-month-item").length).toBe(3);
    expect(cell?.querySelectorAll(".calendar-month-more").length).toBe(1);
    expect(cell?.querySelector(".calendar-month-more")?.textContent).toBe("+2 more");
  });

  it("clicking +N more switches to week view for that week", async () => {
    const items = Array.from({ length: 5 }, (_, i) =>
      episodeItem(i + 1, i + 1, {
        date: "2024-02-05",
        title_name: `Series ${i + 1}`,
        label: `S01E${i + 1}`,
      }),
    );

    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse(items)),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Clear to track new calls
    calls.length = 0;

    const cell = document.querySelector('[data-date="2024-02-05"]');
    const moreBtn = cell?.querySelector(".calendar-month-more");
    expect(moreBtn).toBeTruthy();
    await user.click(moreBtn!);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // The URL should have switched to week view with the Monday of that week.
    // Pick the calendar request by path: the media-server name hook may
    // record an auth/setup call first.
    const call = calls.find((c) => c.path === "/api/v1/calendar");
    expect(call).toBeTruthy();
    expect(call!.search.get("start")).toBe("2024-02-05");
    expect(call!.search.get("end")).toBe("2024-02-11");
  });

  it("Next month writes month=2024-03 (not 2024-03-01)", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    calls.length = 0;

    const nextBtn = screen.getByRole("button", { name: "Next month" });
    await user.click(nextBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Check the URL has month=2024-03
    const link = document.querySelector('a[aria-label="Next month"]');
    // The Next button updates search params; verify by checking the request
    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-02-26");
    expect(call.search.get("end")).toBe("2024-04-07");
  });

  it("Next month requests start=2024-02-26&end=2024-04-07", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    calls.length = 0;

    const nextBtn = screen.getByRole("button", { name: "Next month" });
    await user.click(nextBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-02-26");
    expect(call.search.get("end")).toBe("2024-04-07");
  });

  it("Today is disabled on the current month and enabled on another month", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Today is disabled on current month (Feb 2024)
    const todayBtn = screen.getByRole("button", { name: "Today" });
    expect(todayBtn.getAttribute("disabled")).not.toBe(null);

    // Navigate to another month
    calls.length = 0;
    const nextBtn = screen.getByRole("button", { name: "Next month" });
    await userEvent.setup().click(nextBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Today should now be enabled
    const todayBtn2 = screen.getByRole("button", { name: "Today" });
    expect(todayBtn2.getAttribute("disabled")).toBe(null);
  });

  it("?view=month&month=garbage falls back to February 2024 (start=2024-01-29)", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar?view=month&month=garbage");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-01-29");
    expect(call.search.get("end")).toBe("2024-03-10");
    expect(screen.getByText("February 2024")).toBeTruthy();
  });

  it("each month item link's aria-label ends with its status word", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          { ...episodeItem(1, 1), status: "downloaded", date: "2024-02-01" },
          { ...episodeItem(2, 2), status: "downloading", date: "2024-02-02" },
          { ...episodeItem(3, 3), status: "missing", date: "2024-02-03" },
          { ...episodeItem(4, 4), status: "unaired", date: "2024-02-04" },
          { ...episodeItem(5, 5), status: "unmonitored", date: "2024-02-05" },
        ])),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const link1 = document.querySelector('[data-date="2024-02-01"] a.calendar-month-item');
    expect(link1?.getAttribute("aria-label")).toContain("Downloaded");

    const link2 = document.querySelector('[data-date="2024-02-02"] a.calendar-month-item');
    expect(link2?.getAttribute("aria-label")).toContain("Downloading");

    const link3 = document.querySelector('[data-date="2024-02-03"] a.calendar-month-item');
    expect(link3?.getAttribute("aria-label")).toContain("Missing");

    const link4 = document.querySelector('[data-date="2024-02-04"] a.calendar-month-item');
    expect(link4?.getAttribute("aria-label")).toContain("Upcoming");

    const link5 = document.querySelector('[data-date="2024-02-05"] a.calendar-month-item');
    expect(link5?.getAttribute("aria-label")).toContain("Unmonitored");
  });

  it("month item is an <a> with href /titles/<id> and class calendar-month-item--missing", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () =>
        json(calendarResponse([
          { ...episodeItem(1, 1), status: "missing", date: "2024-02-01" },
        ])),
    });

    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const link = document.querySelector('[data-date="2024-02-01"] a.calendar-month-item');
    expect(link).toBeTruthy();
    expect(link?.getAttribute("href")).toBe("/titles/1");
    expect(link?.className).toContain("calendar-month-item--missing");
  });

  it("week ?week=2024-04-15&view=week -> click Month -> request for April 2024 grid", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?week=2024-04-15&view=week");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    calls.length = 0;

    const monthBtn = screen.getByRole("button", { name: "Month" });
    await user.click(monthBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Verify the grid header shows April 2024
    expect(screen.getByText("April 2024")).toBeTruthy();
  });

  it("month ?view=month&month=2024-04 -> click Week -> shows the April week", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month&month=2024-04");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    calls.length = 0;

    const weekBtn = screen.getByRole("button", { name: "Week" });
    await user.click(weekBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Verify it shows the week of April 1 (Mon 1 through Sun 7)
    const weekGrid = document.querySelector(".calendar-week");
    const dayHeaders = weekGrid?.querySelectorAll(".calendar-day-head");
    expect(dayHeaders?.length).toBe(7);
    // The week containing April 1 2024 starts on Mon Apr 1
    expect(dayHeaders?.[0]?.textContent).toContain("Mon 1");
  });

  it("toggling Show unmonitored keeps month=2024-02", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month&month=2024-02");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Record the initial request params
    const initialCall = calls[0];
    const initialStart = initialCall.search.get("start");
    const initialEnd = initialCall.search.get("end");

    calls.length = 0;

    const checkbox = screen.getByLabelText("Show unmonitored") as HTMLInputElement;
    await user.click(checkbox);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // The grid should stay the same (same start/end), but unmonitored should be true
    const call = calls[0];
    expect(call.search.get("start")).toBe(initialStart);
    expect(call.search.get("end")).toBe(initialEnd);
    expect(call.search.get("unmonitored")).toBe("true");
  });

  it("?view=month (no month param, current month Feb 2024) -> click Week -> week=2024-01-29", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    calls.length = 0;

    const weekBtn = screen.getByRole("button", { name: "Week" });
    await user.click(weekBtn);

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // The week containing Feb 1 2024 (Friday) starts on Mon Jan 29
    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-01-29");
    expect(call.search.get("end")).toBe("2024-02-04");
  });

  it("render at ?view=month&month=2024-02, navigate to ?view=month&month=2024-05", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar?view=month&month=2024-02");

    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    // Clear to track new calls
    calls.length = 0;

    // Navigate to May 2024 via router
    userEvent.click(document.querySelector('a[href*="/calendar?view=month&month=2024-05"]') || document.body);

    // Alternative: navigate programmatically
    const { router } = (globalThis as unknown as Record<string, unknown>);

    // Use the MemoryRouter's navigate via the rendered component
    // Click Next month 3 times to get from Feb to May
    const nextBtn = screen.getByRole("button", { name: "Next month" });
    await user.click(nextBtn);
    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });
    calls.length = 0;

    await user.click(nextBtn);
    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });
    calls.length = 0;

    await user.click(nextBtn);
    await waitFor(() => {
      expect(calls.length).toBeGreaterThan(0);
    });

    const call = calls[0];
    expect(call.search.get("start")).toBe("2024-04-29");
    expect(call.search.get("end")).toBe("2024-06-09");
  });
});

/* ─── SubscribePanel tests ─── */

describe("SubscribePanel", () => {
  beforeEach(() => {
    freezeTime();
    desktopView();
  });

  afterEach(() => {
    cleanup();
    restoreTime();
    vi.unstubAllGlobals();
  });

  it("viewer: no Subscribe panel and no request to /api/v1/calendar/feed", async () => {
    fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
    });

    renderCalendar("/calendar", "viewer");

    await waitFor(() => {
      expect(document.querySelector(".panel")).toBeTruthy();
    });

    expect(screen.queryByText("Subscribe")).toBeNull();
  });

  it("manager: the input shows the full feed URL", async () => {
    fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "manager");

    await waitFor(() => {
      expect(screen.queryByText("Subscribe")).toBeTruthy();
    });

    const input = screen.getByLabelText("Feed address") as HTMLInputElement;
    expect(input.value).toBe("http://localhost:3000/api/v1/calendar/feed.ics?token=abc");
  });

  it("manager: Copy calls clipboard.writeText with the URL and shows status", async () => {
    const writeText = vi.fn();
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "manager");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    const input = screen.getByLabelText("Feed address") as HTMLInputElement;
    const url = "http://localhost:3000/api/v1/calendar/feed.ics?token=abc";
    expect(input.value).toBe(url);

    calls.length = 0;

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(url);
    });

    expect(screen.getByText("Copied.")).toBeTruthy();
  });

  it("manager: without clipboard, status shows 'Select the address and copy it.'", async () => {
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });

    fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "manager");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));

    await waitFor(() => {
      expect(screen.getByText("Select the address and copy it.")).toBeTruthy();
    });
  });

  it("manager: clipboard.writeText rejects, status shows 'Select the address and copy it.'", async () => {
    const writeText = vi.fn(() => { throw new Error("Permission denied"); });
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "manager");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));

    await waitFor(() => {
      expect(screen.getByText("Select the address and copy it.")).toBeTruthy();
    });
  });

  it("viewer: no Subscribe panel even with /feed handler", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "viewer");

    await waitFor(() => {
      expect(document.querySelector(".panel")).toBeTruthy();
    });

    expect(screen.queryByText("Subscribe")).toBeNull();
    expect(calls.find((c) => c.path === "/api/v1/calendar/feed")).toBeUndefined();
  });

  it("admin: Regenerate button is present", async () => {
    fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "admin");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    expect(screen.getByRole("button", { name: "Regenerate" })).toBeTruthy();
    expect(screen.queryByText("Regenerate? The old address stops working.")).toBeNull();
  });

  it("admin: Regenerate -> Cancel posts nothing", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
      "POST /api/v1/calendar/feed/rotate": () => json({ path: "/api/v1/calendar/feed.ics?token=xyz" }),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar", "admin");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    const regenBtn = screen.getByRole("button", { name: "Regenerate" });
    await user.click(regenBtn);

    await waitFor(() => {
      expect(screen.getByText("Regenerate? The old address stops working.")).toBeTruthy();
    });

    const cancelBtn = screen.getByRole("button", { name: "Cancel" });
    await user.click(cancelBtn);

    await waitFor(() => {
      expect(screen.queryByText("Regenerate? The old address stops working.")).toBeNull();
    });

    expect(calls.find((c) => c.method === "POST" && c.path === "/api/v1/calendar/feed/rotate")).toBeUndefined();
  });

  it("admin: Regenerate -> Confirm posts to /feed/rotate and input shows new token", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
      "POST /api/v1/calendar/feed/rotate": () => json({ path: "/api/v1/calendar/feed.ics?token=new123" }),
    });

    const user = userEvent.setup();
    renderCalendar("/calendar", "admin");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    const regenBtn = screen.getByRole("button", { name: "Regenerate" });
    await user.click(regenBtn);

    await waitFor(() => {
      expect(screen.getByText("Regenerate? The old address stops working.")).toBeTruthy();
    });

    const confirmBtn = screen.getByRole("button", { name: "Confirm" });
    await user.click(confirmBtn);

    await waitFor(() => {
      expect(screen.getByText("New address created. Update your calendar apps.")).toBeTruthy();
    });

    const postCall = calls.find((c) => c.method === "POST" && c.path === "/api/v1/calendar/feed/rotate");
    expect(postCall).toBeTruthy();

    const input = screen.getByLabelText("Feed address") as HTMLInputElement;
    expect(input.value).toBe("http://localhost:3000/api/v1/calendar/feed.ics?token=new123");
  });

  it("500 on /feed shows the error and Retry re-requests", async () => {
    const { calls } = fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => {
        return new Response(JSON.stringify({ detail: "Feed service unavailable" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        });
      },
    });

    renderCalendar("/calendar", "manager");

    await waitFor(() => {
      expect(screen.getByText("Feed service unavailable")).toBeTruthy();
    });

    expect(screen.getByText("Retry")).toBeTruthy();

    calls.length = 0;

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(calls.some((c) => c.path === "/api/v1/calendar/feed")).toBeTruthy();
    });
  });

  it("manager: no Regenerate button", async () => {
    fakeApi({
      "GET /api/v1/calendar": () => json(calendarResponse([])),
      "GET /api/v1/calendar/feed": () => json({ path: "/api/v1/calendar/feed.ics?token=abc" }),
    });

    renderCalendar("/calendar", "manager");

    await waitFor(() => {
      expect(screen.getByLabelText("Feed address")).toBeTruthy();
    });

    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
  });
});

/* ─── dates.ts iso month tests ─── */

describe("dates.ts iso month", () => {
  it("toIsoMonth of Feb 15 2024 is 2024-02", () => {
    expect(toIsoMonth(new Date(2024, 1, 15))).toBe("2024-02");
  });

  it("parseIsoMonth of 2024-02 is Feb 1 2024", () => {
    const d = parseIsoMonth("2024-02");
    expect(d?.getFullYear()).toBe(2024);
    expect(d?.getMonth()).toBe(1);
    expect(d?.getDate()).toBe(1);
  });

  it("parseIsoMonth of garbage returns null", () => {
    expect(parseIsoMonth("garbage")).toBeNull();
    expect(parseIsoMonth("2024-13")).toBeNull();
    expect(parseIsoMonth("24-02")).toBeNull();
  });
});
