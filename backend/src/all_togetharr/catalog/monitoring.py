"""Season/episode monitoring rules for series."""

from datetime import date

from all_togetharr.catalog.models import MonitorOption, Title


def apply_monitor_option(title: Title, option: MonitorOption, today: date) -> None:
    seasons = list(title.seasons)
    positive = [s.season_number for s in seasons if s.season_number > 0]
    latest = max(positive) if positive else None

    for season in seasons:
        if season.season_number == 0:
            for episode in season.episodes:
                episode.monitored = False
            season.monitored = False
            continue

        if season.episodes:
            monitored_any = False
            for episode in season.episodes:
                if option is MonitorOption.all:
                    episode.monitored = True
                elif option is MonitorOption.missing:
                    episode.monitored = episode.file_id is None
                elif option is MonitorOption.future:
                    episode.monitored = episode.air_date is None or episode.air_date > today
                elif option is MonitorOption.first_season:
                    episode.monitored = season.season_number == 1
                elif option is MonitorOption.latest_season:
                    episode.monitored = season.season_number == latest
                elif option is MonitorOption.pilot:
                    episode.monitored = season.season_number == 1 and episode.episode_number == 1
                elif option is MonitorOption.none:
                    episode.monitored = False
                if episode.monitored:
                    monitored_any = True
            season.monitored = monitored_any
        else:
            if option in (MonitorOption.all, MonitorOption.missing, MonitorOption.future):
                season.monitored = True
            elif option is MonitorOption.latest_season:
                season.monitored = season.season_number == latest
            elif option is MonitorOption.first_season:
                season.monitored = season.season_number == 1
            else:
                season.monitored = False
