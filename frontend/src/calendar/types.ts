export type CalendarItem = {
  type: "episode" | "movie";
  date: string;
  title_id: number;
  title_name: string;
  year: number | null;
  episode_id: number | null;
  season_number: number | null;
  episode_number: number | null;
  label: string | null;
  episode_name: string | null;
  kind: "cinemas" | "digital" | "physical" | null;
  status: "downloaded" | "downloading" | "missing" | "unaired" | "unmonitored";
  jellyfin_url: string | null;
};

export type CalendarResponse = {
  start: string;
  end: string;
  items: CalendarItem[];
};
