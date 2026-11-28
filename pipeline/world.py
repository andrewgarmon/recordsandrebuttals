"""How the rest of the world rates the club's albums, and how long they are.

Outside facts, looked up in the GitHub Action (never the Worker):

* Popularity: Deezer's fan count per album (people who saved it), which
  covers nearly everything the club picks.
* Album length: total running time and track count, from the same Deezer
  record.
* Community rating: MusicBrainz's user star rating, converted to the club's
  0-100 scale, with its vote count. Many albums have only a handful of
  votes, so stats only use ratings with at least MIN_VOTES votes.

The previous build's values are reused and each album is re-checked after
REFRESH_DAYS, since fan counts and ratings drift slowly. A full lookup is
about 3 requests per album; MusicBrainz allows one request per second.
"""

from __future__ import annotations

import re
import sys
import time
import urllib.error
from dataclasses import replace
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

import genres
from art import names_match
from sheet_parser import ClubData

REFRESH_DAYS = 30
MAX_REFRESHES = 25  # stale albums re-checked per run; new albums are always looked up
MB_PAUSE = 1.1  # seconds between MusicBrainz requests (their limit is 1/s)
RETRY_WAITS = (3, 6, 12)  # MusicBrainz answers 503 when busy or rate-limiting
MB_GIVE_UP_AFTER = 3  # albums failing in a row before a run stops asking MusicBrainz
RATING_SCALE = 20  # MusicBrainz stars are 0-5; the club scores 0-100

_LUCENE_SPECIAL = re.compile(r'[+\-&|!(){}\[\]^"~*?:\\/]')


def deezer_facts(artist: str, album: str, get_json) -> dict[str, int | None]:
    """Fans, total running time (seconds) and track count from Deezer.

    Length is left out when the only match is a deluxe/anniversary/live
    edition, whose bonus tracks would overstate it."""
    detail = genres.deezer_album(artist, album, get_json) or {}
    num = lambda k: int(detail[k]) if isinstance(detail.get(k), (int, float)) and detail[k] > 0 else None  # noqa: E731
    special = genres.is_special_edition(detail.get("title")) and not genres.is_special_edition(album)
    return {
        "fans": num("fans"),
        "duration": None if special else num("duration"),
        "track_count": None if special else num("nb_tracks"),
    }


def _with_retries(get_json, pause):
    """get_json that waits and retries when MusicBrainz is busy (503/429)."""

    def get(url):
        for wait in (*RETRY_WAITS, None):
            try:
                return get_json(url)
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 503) or wait is None:
                    raise
                pause(wait)
            except urllib.error.URLError:  # e.g. connection reset
                if wait is None:
                    raise
                pause(wait)

    return get


def musicbrainz_rating(artist: str, album: str, get_json, pause=time.sleep) -> tuple[float | None, int]:
    """(rating on 0-100, vote count) for the album's release group."""
    get_json = _with_retries(get_json, pause)
    words = lambda s: " ".join(_LUCENE_SPECIAL.sub(" ", s).split())  # noqa: E731
    query = f"releasegroup:({words(album)}) AND artist:({words(artist)})"
    found = get_json(
        "https://musicbrainz.org/ws/2/release-group/?"
        + urlencode({"query": query, "fmt": "json", "limit": 10})
    ) or {}
    candidates = found.get("release-groups") or []
    # Albums first, then exact titles, so "Illmatic" beats "Illmatic XX".
    candidates.sort(key=lambda rg: genres.candidate_rank(album, rg.get("title"), rg.get("primary-type")))
    for rg in candidates:
        credit = "".join(
            (c.get("name") or "") + (c.get("joinphrase") or "") for c in rg.get("artist-credit") or []
        )
        if names_match(artist, credit) and names_match(album, rg.get("title")):
            pause(MB_PAUSE)
            detail = get_json(
                f"https://musicbrainz.org/ws/2/release-group/{rg['id']}?inc=ratings&fmt=json"
            ) or {}
            rating = detail.get("rating") or {}
            value, votes = rating.get("value"), int(rating.get("votes-count") or 0)
            return (value * RATING_SCALE if value is not None and votes else None), votes
    return None, 0


def lookup(
    artist: str, album: str, get_json=genres.http_get_json, pause=time.sleep, *, musicbrainz: bool = True
) -> dict[str, Any]:
    """Fans and community rating. ``complete`` is False if a source failed
    (or was skipped); ``mb_failed`` says whether MusicBrainz was the one."""
    out: dict[str, Any] = {
        "fans": None, "duration": None, "track_count": None,
        "community": None, "community_votes": 0, "complete": True, "mb_failed": False,
    }
    if not musicbrainz:
        out["complete"] = False
    try:
        out.update(deezer_facts(artist, album, get_json))
    except Exception as exc:
        out["complete"] = False
        print(f"warning: Deezer ({artist!r}, {album!r}): {exc}", file=sys.stderr)
    try:
        if musicbrainz:
            out["community"], out["community_votes"] = musicbrainz_rating(artist, album, get_json, pause)
    except Exception as exc:
        out["complete"], out["mb_failed"] = False, True
        print(f"warning: MusicBrainz ({artist!r}, {album!r}): {exc}", file=sys.stderr)
    return out


def cache_from_payload(payload: dict | None) -> dict[str, dict[str, Any]]:
    cache = {}
    for row in (payload or {}).get("albums") or []:
        if isinstance(row, dict) and row.get("world_checked") and row.get("artist") and row.get("album"):
            cache[genres.album_key(row["artist"], row["album"])] = {
                "fans": row.get("fans"),
                "duration": row.get("duration"),
                "track_count": row.get("track_count"),
                "community": row.get("community"),
                "community_votes": row.get("community_votes") or 0,
                "world_checked": row["world_checked"],
            }
    return cache


def attach_world(
    data: ClubData,
    *,
    cache: dict[str, dict[str, Any]] | None = None,
    get_json=genres.http_get_json,
    today: date | None = None,
    pause=time.sleep,
) -> ClubData:
    """A copy of ``data`` with fans and community ratings filled in.

    Cached values younger than REFRESH_DAYS are reused. When ``get_json`` is
    given, new albums are looked up, and up to MAX_REFRESHES stale ones.
    """
    cache = cache or {}
    today = today or date.today()
    stale_before = (today - timedelta(days=REFRESH_DAYS)).isoformat()
    albums, looked_up, refreshed, mb_fails = [], 0, 0, 0
    for a in data.albums:
        info = cache.get(genres.album_key(a.artist, a.album))
        stale = info is not None and info["world_checked"] < stale_before
        if stale and refreshed >= MAX_REFRESHES:
            stale = False  # next run's turn
        if get_json is not None and (info is None or stale):
            refreshed += stale
            if looked_up and mb_fails < MB_GIVE_UP_AFTER:
                pause(MB_PAUSE)
            use_mb = mb_fails < MB_GIVE_UP_AFTER
            fresh = lookup(a.artist, a.album, get_json, pause, musicbrainz=use_mb)
            looked_up += 1
            if use_mb:
                mb_fails = mb_fails + 1 if fresh["mb_failed"] else 0
                if mb_fails == MB_GIVE_UP_AFTER:
                    print("warning: MusicBrainz keeps failing; skipping it for the rest of this run", file=sys.stderr)
            fresh.pop("mb_failed")
            if fresh.pop("complete"):
                info = {**fresh, "world_checked": today.isoformat()}
            else:
                # Keep what we had (or the partial result) and retry next run.
                info = info or {**fresh, "world_checked": None}
        info = info or {}
        albums.append(
            replace(
                a,
                fans=info.get("fans"),
                duration=info.get("duration"),
                track_count=info.get("track_count"),
                community=info.get("community"),
                community_votes=info.get("community_votes") or 0,
                world_checked=info.get("world_checked"),
            )
        )
    if looked_up:
        print(f"looked up fans and community ratings for {looked_up} album(s)")
    return replace(data, albums=albums)
