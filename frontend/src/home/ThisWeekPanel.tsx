import { useMemo } from "react";
import { Link } from "react-router";
import { useCalendar } from "../calendar/useCalendar";
import { toIsoDate, addDays, parseIsoDate } from "../calendar/dates";
import { StatusTag, ItemTitle } from "../calendar/ItemParts";
import type { CalendarItem } from "../calendar/types";

export default function ThisWeekPanel() {
  const now = new Date();
  const todayStr = toIsoDate(now);
  const endDate = addDays(now, 6);
  const endStr = toIsoDate(endDate);

  const { data, isPending, isError, refetch } = useCalendar(
    todayStr,
    endStr,
    false,
  );

  const todayItems = useMemo<CalendarItem[]>(() => {
    return data?.items ?? [];
  }, [data]);

  const displayItems = useMemo(() => {
    return todayItems.slice(0, 8);
  }, [todayItems]);

  const overflow = todayItems.length > 8 ? todayItems.length - 8 : 0;

  if (isPending) {
    return (
      <section className="panel panel-home-this-week">
        <h2>
          This week
          <small><Link to="/calendar">Calendar</Link></small>
        </h2>
        <p className="panel-off">Loading…</p>
      </section>
    );
  }

  if (isError) {
    return (
      <section className="panel panel-home-this-week">
        <h2>
          This week
          <small><Link to="/calendar">Calendar</Link></small>
        </h2>
        <p className="panel-error">
          Couldn&apos;t load this week.{" "}
          <button className="retry-btn" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      </section>
    );
  }

  if (todayItems.length === 0) {
    return (
      <section className="panel panel-home-this-week">
        <h2>
          This week
          <small><Link to="/calendar">Calendar</Link></small>
        </h2>
        <p className="panel-off">Nothing airs in the next 7 days.</p>
      </section>
    );
  }

  return (
    <section className="panel panel-home-this-week">
      <h2>
        This week
        <small><Link to="/calendar">Calendar</Link></small>
      </h2>
      <table>
        <colgroup>
          <col style={{ width: "56px" }} />
          <col style={{ width: "100%" }} />
          <col style={{ width: "104px" }} />
        </colgroup>
        <tbody>
          {displayItems.map((item) => {
            const d = parseIsoDate(item.date);
            const isToday = item.date === todayStr;
            const dayLabel = isToday ? "Today" : d.toLocaleDateString(undefined, { weekday: "short" });
            return (
              <tr key={`${item.type}-${item.episode_id ?? item.title_id}-${item.kind ?? ""}`}>
                <td className="this-week-col-day">{dayLabel}</td>
                <td className="t">
                  <ItemTitle item={item} />
                </td>
                <td className="this-week-col-status">
                  <StatusTag item={item} />
                </td>
              </tr>
            );
          })}
          {overflow > 0 && (
            <tr>
              <td className="panel-off" colSpan={3}>
                <Link to="/calendar">+{overflow} more in the calendar</Link>
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </section>
  );
}
