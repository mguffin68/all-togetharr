"""Nightly refresh: add new seasons/episodes and update names and air dates for series."""

import logging

from sqlalchemy.orm import Session, selectinload

from all_togetharr.catalog.models import Episode, Season, Title, TitleType
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError

logger = logging.getLogger(__name__)


def refresh_series(db: Session, tmdb: TmdbClient) -> dict:
    """Refresh seasons and episodes for every series title.

    Returns {"checked", "updated", "added", "failed"}.
    """
    titles = (
        db.query(Title)
        .options(selectinload(Title.seasons).selectinload(Season.episodes))
        .filter(Title.type == TitleType.SERIES)
        .all()
    )

    checked = 0
    updated = 0
    added = 0
    failed = 0

    for title in titles:
        checked += 1
        try:
            details = tmdb.details(title.tmdb_id, TitleType.SERIES)
        except TmdbError as exc:
            logger.error(
                "refresh_series: TmdbError for title %d (tmdb_id=%d): %s",
                title.id, title.tmdb_id, exc,
            )
            failed += 1
            continue

        title.backdrop_path = details.backdrop_path
        if details.series_status is not None:
            title.series_status = details.series_status
        if details.origin_country is not None:
            title.origin_country = details.origin_country
        if title.tvdb_id is None:
            title.tvdb_id = details.tvdb_id
        if title.imdb_id is None:
            title.imdb_id = details.imdb_id

        db_seasons = {season.season_number: season for season in title.seasons}

        for season_details in details.seasons:
            season = db_seasons.get(season_details.season_number)
            new_season = season is None
            if new_season:
                season = Season(
                    season_number=season_details.season_number,
                    monitored=title.monitored and season_details.season_number > 0,
                )
                db_seasons[season_details.season_number] = season

            episodes_by_number = {
                ep.episode_number: ep for ep in season.episodes
            }

            for ep_details in season_details.episodes:
                episode = episodes_by_number.get(ep_details.episode_number)
                if episode is None:
                    episode = Episode(
                        episode_number=ep_details.episode_number,
                        name=ep_details.name,
                        air_date=ep_details.air_date,
                        monitored=season.monitored,
                    )
                    season.episodes.append(episode)
                    added += 1
                    continue

                changed = False
                if episode.name != ep_details.name:
                    episode.name = ep_details.name
                    changed = True
                if episode.air_date != ep_details.air_date:
                    episode.air_date = ep_details.air_date
                    changed = True
                if changed:
                    updated += 1

            if new_season:
                title.seasons.append(season)

    db.flush()

    return {"checked": checked, "updated": updated, "added": added, "failed": failed}
