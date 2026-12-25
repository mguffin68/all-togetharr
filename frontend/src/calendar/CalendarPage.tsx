import { useState, useEffect, useMemo, Fragment } from "react";
import { useSearchParams, Link } from "react-router";
import { useCalendar } from "./useCalendar";
import {
  parseIsoDate,
  toIsoDate,
  addDays,
  startOfWeek,
  isSameDay,
  startOfMonth as startOfMonthDate,
  addMonths as addMonthsDate,
  toIsoMonth,
  parseIsoMonth,
} from "./dates";
import type { CalendarItem } from "./types";
import { ApiError } from "../api";
import { StatusTag, ItemTitle, itemText, statusWordMap } from "./ItemParts";
import SubscribePanel from "./SubscribePanel";

const WEEKDAYS_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/* ─── Agenda view ─── */

function AgendaView({ items, todayStr }: { items: CalendarItem[]; todayStr: string }) {
  if (items.length === 0) {
    return (
      <div className="panel">
        <h2>Agenda<small>0 items</small></h2>
        <table>
          <colgroup>
            <col style={{ width: "100%" }} />
            <col style={{ width: "120px" }} />
          </colgroup>
          <tbody>
            <tr>
              <td className="panel-off" colSpan={2}>Nothing scheduled this week.</td>
            </tr>
          </tbody>
        </table>
      </div>
    );
  }

  const grouped: Record<string, CalendarItem[]> = {};
  for (const item of items) {
    (grouped[item.date] ??= []).push(item);
  }

  const sortedDates = Object.keys(grouped).sort();

  return (
    <div className="panel">
      <h2>
        Agenda<small>{items.length === 1 ? "1 item" : `${items.length} items`}</small>
      </h2>
      <table>
        <colgroup>
          <col style={{ width: "100%" }} />
          <col style={{ width: "120px" }} />
        </colgroup>
        <tbody>
          {sortedDates.map((dateStr) => {
            const dayDate = parseIsoDate(dateStr);
            const isToday = dateStr === todayStr;
            const headerText = dayDate.toLocaleDateString(undefined, {
              weekday: "long",
              day: "numeric",
              month: "long",
            });
            return (
              <Fragment key={dateStr}>
                <tr className={`calendar-day-row${isToday ? " calendar-day-row--today" : ""}`}>
                  <th colSpan={2} scope="colgroup">
                    {headerText}
                    {isToday && <span className="mute"> Today</span>}
                  </th>
                </tr>
                {grouped[dateStr].map((item) => (
                  <tr key={`${item.type}-${item.episode_id ?? item.title_id}-${item.kind ?? ""}`}>
                    <td className="t calendar-col-title">
                      <ItemTitle item={item} />
                    </td>
                    <td className="calendar-col-status">
                      <StatusTag item={item} />
                    </td>
                  </tr>
                ))}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* ─── Week view ─── */

function WeekView({ items, weekStart, todayStr }: { items: CalendarItem[]; weekStart: Date; todayStr: string }) {
  const days = useMemo(() => {
    const result: { date: Date; dateStr: string; dayItems: CalendarItem[] }[] = [];
    for (let i = 0; i < 7; i++) {
      const d = addDays(weekStart, i);
      const dateStr = toIsoDate(d);
      const dayItems = items.filter((item) => item.date === dateStr);
      result.push({ date: d, dateStr, dayItems });
    }
    return result;
  }, [items, weekStart]);

  return (
    <div className="panel">
      <h2>
        Week<small>{items.length === 1 ? "1 item" : `${items.length} items`}</small>
      </h2>
      <div className="calendar-week">
        {days.map((day) => {
          const isToday = day.dateStr === todayStr;
          return (
            <div
              key={day.dateStr}
              className={`calendar-day${isToday ? " calendar-day--today" : ""}`}
            >
              <div className="calendar-day-head">
                {WEEKDAYS_SHORT[day.date.getDay() === 0 ? 6 : day.date.getDay() - 1]}{" "}
                {day.date.getDate()}
              </div>
              {day.dayItems.map((item) => (
                <div key={`${item.type}-${item.episode_id ?? item.title_id}-${item.kind ?? ""}`} className="calendar-item">
                  <Link to={`/titles/${item.title_id}`}>{item.title_name}</Link>
                  <div className="calendar-item-meta">
                    {item.type === "episode" ? (
                      <span>{item.label ?? ""}</span>
                    ) : (
                      <span>
                        {item.kind === "cinemas"
                          ? "In cinemas"
                          : item.kind === "digital"
                            ? "Digital release"
                            : item.kind === "physical"
                              ? "Physical release"
                              : ""}
                      </span>
                    )}
                    <StatusTag item={item} />
                  </div>
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ─── Month view ─── */

function MonthView({
  items,
  monthDate,
  todayStr,
  onMoreWeek,
}: {
  items: CalendarItem[];
  monthDate: Date;
  todayStr: string;
  onMoreWeek: (date: Date) => void;
}) {
  const gridDays = useMemo(() => {
    const firstOfMonth = startOfMonthDate(monthDate);
    const gridStart = startOfWeek(firstOfMonth);
    const result: { date: Date; dateStr: string; isCurrentMonth: boolean; dayItems: CalendarItem[] }[] = [];
    for (let i = 0; i < 42; i++) {
      const d = addDays(gridStart, i);
      const dateStr = toIsoDate(d);
      const isCurrentMonth = d.getMonth() === firstOfMonth.getMonth() && d.getFullYear() === firstOfMonth.getFullYear();
      const dayItems = items.filter((item) => item.date === dateStr);
      result.push({ date: d, dateStr, isCurrentMonth, dayItems });
    }
    return result;
  }, [items, monthDate]);

  const statusClsMap: Record<string, string> = {
    downloaded: "calendar-month-item--downloaded",
    downloading: "calendar-month-item--downloading",
    missing: "calendar-month-item--missing",
    unaired: "calendar-month-item--unaired",
    unmonitored: "calendar-month-item--unmonitored",
  };

  return (
    <div className="panel">
      <h2>
        Month<small>{items.length === 1 ? "1 item" : `${items.length} items`}</small>
      </h2>
      <div className="calendar-month-header">
        {WEEKDAYS_SHORT.map((wd) => (
          <span key={wd} className="calendar-month-weekday">
            {wd}
          </span>
        ))}
      </div>
      <div className="calendar-month">
        {gridDays.map((day) => (
          <div
            key={day.dateStr}
            data-date={day.dateStr}
            className={`calendar-month-day${day.isCurrentMonth ? "" : " calendar-month-day--out"}${day.dateStr === todayStr ? " calendar-month-day--today" : ""}`}
          >
            <span className="calendar-month-day-number">{day.date.getDate()}</span>
            {day.dayItems.slice(0, 3).map((item) => {
              const text = itemText(item);
              const word = statusWordMap[item.status] ?? item.status;
              return (
                <Link
                  key={`${item.type}-${item.episode_id ?? item.title_id}-${item.kind ?? ""}`}
                  to={`/titles/${item.title_id}`}
                  className={`calendar-month-item ${statusClsMap[item.status] ?? ""}`}
                  aria-label={`${text}, ${word}`}
                >
                  {text}
                </Link>
              );
            })}
            {day.dayItems.length > 3 && (
              <button
                className="btn btn--ghost calendar-month-more"
                onClick={() => onMoreWeek(day.date)}
              >
                +{day.dayItems.length - 3} more
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/* ─── Calendar page ─── */

export default function CalendarPage({ role }: { role?: string | null }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const [isMobile, setIsMobile] = useState(
    typeof window !== "undefined"
      ? window.matchMedia("(max-width: 767px)").matches
      : false,
  );

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 767px)");
    const handler = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);

  const weekParam = searchParams.get("week");
  const monthParam = searchParams.get("month");
  const viewParam = searchParams.get("view");

  const now = new Date();
  const todayStr = toIsoDate(now);
  const currentMonthStart = startOfMonthDate(now);

  /* derive viewMonth from URL param */
  let viewMonth: Date;
  if (monthParam) {
    const parsed = parseIsoMonth(monthParam);
    viewMonth = parsed ? startOfMonthDate(parsed) : currentMonthStart;
  } else {
    viewMonth = currentMonthStart;
  }

  /* derive weekStartLocal from URL param */
  let weekStartLocal: Date;
  if (weekParam) {
    const parsed = parseIsoDate(weekParam);
    weekStartLocal = isNaN(parsed.getTime()) ? startOfWeek(now) : startOfWeek(parsed);
  } else {
    weekStartLocal = startOfWeek(now);
  }

  const weekEnd = addDays(weekStartLocal, 6);

  /* determine effective view */
  const effectiveView = isMobile ? "agenda" : (viewParam === "agenda" || viewParam === "week" || viewParam === "month" ? viewParam : "week");

  /* determine query range based on view */
  let startStr: string;
  let endStr: string;

  if (effectiveView === "month") {
    const gridStart = startOfWeek(viewMonth);
    const gridEnd = addDays(gridStart, 41);
    startStr = toIsoDate(gridStart);
    endStr = toIsoDate(gridEnd);
  } else {
    startStr = toIsoDate(weekStartLocal);
    endStr = toIsoDate(weekEnd);
  }

  const unmonitored = searchParams.get("unmonitored") === "true";

  const { data, isLoading, isError, error, refetch } = useCalendar(
    startStr,
    endStr,
    unmonitored,
  );

  const items = data?.items ?? [];

  function navigateWeek(delta: number) {
    const newStart = addDays(weekStartLocal, delta * 7);
    setSearchParams({ week: toIsoDate(newStart), view: effectiveView });
  }

  function goToToday() {
    setSearchParams({ view: effectiveView });
  }

  function setView(v: "agenda" | "week" | "month") {
    if (effectiveView === "month") {
      // From month -> week/agenda: use startOfWeek(viewMonth)
      setSearchParams({ week: toIsoDate(startOfWeek(viewMonth)), view: v });
    } else {
      // From week/agenda -> month: use startOfMonth(weekStartLocal)
      if (v === "month") {
        setSearchParams({ month: toIsoMonth(startOfMonthDate(weekStartLocal)), view: v });
      } else {
        setSearchParams({ week: toIsoDate(weekStartLocal), view: v });
      }
    }
  }

  function navigateMonth(delta: number) {
    const newMonth = addMonthsDate(viewMonth, delta);
    setSearchParams({ month: toIsoMonth(newMonth), view: "month" });
  }

  function goToMonthToday() {
    setSearchParams({ month: toIsoMonth(currentMonthStart), view: "month" });
  }

  function toggleUnmonitored() {
    const next = !unmonitored;
    const params = new URLSearchParams(searchParams);
    params.set("unmonitored", String(next));
    setSearchParams(params);
  }

  function handleMoreWeek(date: Date) {
    const mon = startOfWeek(date);
    setSearchParams({ week: toIsoDate(mon), view: "week" });
  }

  /* Toolbar range text */
  let rangeText: string;
  let prevLabel: string;
  let nextLabel: string;
  const isCurrentMonth = isSameDay(viewMonth, currentMonthStart);

  if (effectiveView === "month") {
    rangeText = viewMonth.toLocaleDateString(undefined, { month: "long", year: "numeric" });
    prevLabel = "Previous month";
    nextLabel = "Next month";
  } else {
    rangeText = weekStartLocal.toLocaleDateString(undefined, {
      day: "numeric",
      month: "short",
    }) + " – " + weekEnd.toLocaleDateString(undefined, {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
    prevLabel = "Previous week";
    nextLabel = "Next week";
  }

  const isCurrentWeek = isSameDay(weekStartLocal, startOfWeek(now));

  return (
    <div>
      <div className="calendar-toolbar">
        <button
          className="btn btn--ghost"
          onClick={effectiveView === "month" ? () => navigateMonth(-1) : () => navigateWeek(-1)}
          aria-label={prevLabel}
        >
          ‹ Prev
        </button>
        <button
          className="btn btn--ghost"
          onClick={effectiveView === "month" ? goToMonthToday : goToToday}
          disabled={effectiveView === "month" ? isCurrentMonth : isCurrentWeek}
        >
          Today
        </button>
        <button
          className="btn btn--ghost"
          onClick={effectiveView === "month" ? () => navigateMonth(1) : () => navigateWeek(1)}
          aria-label={nextLabel}
        >
          Next ›
        </button>
        <h2 className="calendar-range">{rangeText}</h2>
        {!isMobile && (
          <div className="calendar-view" role="group" aria-label="View">
            <button
              className={`btn${effectiveView === "agenda" ? " calendar-view--on" : ""}`}
              onClick={() => setView("agenda")}
              aria-pressed={effectiveView === "agenda"}
            >
              Agenda
            </button>
            <button
              className={`btn${effectiveView === "week" ? " calendar-view--on" : ""}`}
              onClick={() => setView("week")}
              aria-pressed={effectiveView === "week"}
            >
              Week
            </button>
            <button
              className={`btn${effectiveView === "month" ? " calendar-view--on" : ""}`}
              onClick={() => setView("month")}
              aria-pressed={effectiveView === "month"}
            >
              Month
            </button>
          </div>
        )}
        <label className="calendar-unmonitored-label">
          <input
            type="checkbox"
            checked={unmonitored}
            onChange={toggleUnmonitored}
          />{" "}
          Show unmonitored
        </label>
      </div>
      <div className="calendar-panels">
        {isLoading ? (
          <section className="panel">
            <h2>{effectiveView === "agenda" ? "Agenda" : effectiveView === "month" ? "Month" : "Week"}</h2>
            <p className="panel-off">Loading calendar…</p>
          </section>
        ) : isError ? (
          <section className="panel">
            <h2>{effectiveView === "agenda" ? "Agenda" : effectiveView === "month" ? "Month" : "Week"}</h2>
            <p className="panel-error">
              {error instanceof ApiError ? error.message : "Couldn't load the calendar."}{" "}
              <button className="retry-btn" onClick={() => refetch()}>
                Retry
              </button>
            </p>
          </section>
        ) : effectiveView === "agenda" ? (
          <AgendaView items={items} todayStr={todayStr} />
        ) : effectiveView === "month" ? (
          <MonthView items={items} monthDate={viewMonth} todayStr={todayStr} onMoreWeek={handleMoreWeek} />
        ) : (
          <WeekView items={items} weekStart={weekStartLocal} todayStr={todayStr} />
        )}
        <SubscribePanel role={role} />
      </div>
    </div>
  );
}
