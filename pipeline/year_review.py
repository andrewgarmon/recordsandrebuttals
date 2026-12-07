"""Year in review: one calendar year of the club, looked back on.

An album belongs to the year of its date on the sheet. Only albums someone
has scored count (the upcoming pick is left out until it's heard). The
current year is reviewed "so far" and fills in as albums arrive.

Each year's figures reuse the club-wide stats in ``analytics``, run on just
that year's albums and their scores, so a year and the whole club are
always counted the same way. Standard library only.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
from typing import Any

import analytics
from core import SCORE_MAX, _index, _pick, mean
from sheet_parser import ClubData

BEST_N = 5  # best and worst albums listed
DIVISIVE_N = 3
HOT_TAKES_N = 5
TOP_GENRES_N = 3


def _year(value: str | None) -> int | None:
    try:
        return date.fromisoformat(value).year if value else None
    except ValueError:
        return None


def heard(data: ClubData) -> ClubData:
    """The albums someone has scored, with their scores."""
    scored = {r.album_id for r in data.reviews}
    return replace(data, albums=[a for a in data.albums if a.album_id in scored])


def years(data: ClubData) -> list[int]:
    """Every calendar year with a heard album, oldest first."""
    return sorted({y for a in heard(data).albums if (y := _year(a.date))})


def of_year(data: ClubData, year: int) -> ClubData:
    """Just the heard albums dated in ``year``, and their scores."""
    albums = [a for a in heard(data).albums if _year(a.date) == year]
    ids = {a.album_id for a in albums}
    return replace(data, albums=albums, reviews=[r for r in data.reviews if r.album_id in ids])


def review(data: ClubData, year: int, today: date) -> dict[str, Any]:
    """Everything the page says about one year."""
    sub = of_year(data, year)
    idx = _index(sub)
    rows = analytics.album_stats(sub)
    boards = analytics.leaderboards(rows)
    scores = [r.score for r in idx.reviews]
    timed = [a.duration for a in sub.albums if a.duration]
    primary = Counter(a.genres[0] for a in sub.albums if a.genres)
    released = [a.release_year for a in sub.albums if a.release_year]
    dates = sorted(a.date for a in sub.albums)
    return {
        "year": year,
        "so_far": year == today.year,
        "first_date": dates[0] if dates else None,
        "last_date": dates[-1] if dates else None,
        "album_count": len(sub.albums),
        "review_count": len(scores),
        "artist_count": len({a.artist.casefold() for a in sub.albums}),
        "seconds": sum(timed),
        "timed_count": len(timed),  # albums whose length is known (hours count only these)
        "genre_count": len({g for a in sub.albums for g in a.genres}),
        "subgenre_count": len({s.casefold() for a in sub.albums for s in a.subgenres}),
        "top_genres": [{"genre": g, "album_count": n} for g, n in primary.most_common(TOP_GENRES_N)],
        "oldest_release": min(released, default=None),
        "newest_release": max(released, default=None),
        "mean": mean(scores),
        "perfect_count": sum(1 for s in scores if s == SCORE_MAX),
        "best": boards["top"][:BEST_N],
        "worst": boards["bottom"][:BEST_N],
        "most_divisive": boards["most_divisive"][:DIVISIVE_N],
        "hot_takes": analytics.hot_takes(sub, HOT_TAKES_N),
        "pickers": [r for r in analytics.requester_leaderboard(sub) if r["avg_reception"] is not None],
        # Who's inactive is decided club-wide (recent albums), not within the year.
        "most_scores": _pick({l: len(rs) for l, rs in idx.by_listener.items()}, highest=True, inactive=_index(data).inactive),
    }


def year_reviews(data: ClubData, today: date) -> list[dict[str, Any]]:
    """A review of each year, newest first."""
    return [review(data, y, today) for y in reversed(years(data))]
