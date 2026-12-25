import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { fetchApi } from "../api";
import type { CalendarResponse } from "./types";

export function useCalendar(start: string, end: string, unmonitored: boolean) {
  return useQuery<CalendarResponse>({
    queryKey: ["calendar", start, end, unmonitored],
    queryFn: () => {
      const params = new URLSearchParams({ start, end, unmonitored: String(unmonitored) });
      return fetchApi(`/api/v1/calendar?${params}`) as Promise<CalendarResponse>;
    },
    placeholderData: keepPreviousData,
  });
}
