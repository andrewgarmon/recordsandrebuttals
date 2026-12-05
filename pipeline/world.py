"""How the rest of the world rates the club's albums, and how long they are.

Outside facts, looked up in the GitHub Action (never the Worker):

* Popularity: Last.fm's listener count per album, which adds up every
  version of an album. (Deezer's fan counts start over when a label
  re-uploads its catalog, which made classics look obscure.) Needs a
  Last.fm API key in LASTFM_API_KEY; without one, cached counts are kept.
* Album length: total running time and track count, from Deezer.
* Community rating: MusicBrainz's user star rating, converted to the club's
  0-100 scale, with its vote count. Many albums have only a handful of
  votes, so stats only use ratings with at least MIN_VOTES votes.

The previous build's values are reused and each album is re-checked after
REFRESH_DAYS, since fan counts and ratings drift slowly. A full lookup is
about 3 requests per album; MusicBrainz allows one request per second.
"""

from __future__ import annotations

import sys
import time
from urllib.parse import urlencode
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import genres
from sheet_parser import ClubData

REFRESH_DAYS = 30
MAX_REFRESHES = 25  # stale albums re-checked per run; new albums are always looked up
MB_PAUSE = genres.MB_PAUSE
RETRY_WAITS = genres.RETRY_WAITS
MB_GIVE_UP_AFTER = genres.MB_GIVE_UP_AFTER
RATING_SCALE = 20  # MusicBrainz stars are 0-5; the club scores 0-100
LASTFM_URL = "https://ws.audioscrobbler.com/2.0/"
LASTFM_PAUSE = 0.25  # Last.fm asks for at most 5 requests a second
LASTFM_NOT_FOUND = 6  # Last.fm error code: no such album


class LastfmError(RuntimeError):
    """Last.fm answered with an error other than "not found"."""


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


def musicbrainz_rating(artist: str, album: str, get_json, pause=time.sleep) -> tuple[float | None, int]:
    """(rating on 0-100, vote count) for the album's release group."""
    get_json = genres.with_retries(get_json, pause)
    rg = genres.musicbrainz_release_group(artist, album, get_json)
    if rg is None:
        return None, 0
    pause(MB_PAUSE)
    detail = get_json(f"https://musicbrainz.org/ws/2/release-group/{rg['id']}?inc=ratings&fmt=json") or {}
    rating = detail.get("rating") or {}
    value, votes = rating.get("value"), int(rating.get("votes-count") or 0)
    return (value * RATING_SCALE if value is not None and votes else None), votes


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


def lastfm_listeners(artist: str, album: str, get_json, api_key: str) -> int | None:
    """Last.fm listeners for an album, or None when Last.fm doesn't know it.

    Tries the title as written, then without bracketed notes and stray
    symbols ("Anthology*", "Apostrophe (')"). Raises on any other error, so
    the album is retried next run. Never puts the URL (which holds the key)
    in an error message.
    """
    titles = [album]
    plain = genres._BRACKETS.sub("", album).strip(" *'\"")
    if plain and plain != album:
        titles.append(plain)
    for title in titles:
        query = urlencode({
            "method": "album.getinfo", "artist": artist, "album": title,
            "autocorrect": 1, "api_key": api_key, "format": "json",
        })
        try:
            body = get_json(f"{LASTFM_URL}?{query}") or {}
        except Exception as exc:
            raise LastfmError(type(exc).__name__) from None
        if "error" in body:
            if body.get("error") == LASTFM_NOT_FOUND:
                continue
            raise LastfmError(f"Last.fm error {body.get('error')}")
        listeners = (body.get("album") or {}).get("listeners")
        try:
            return int(listeners)
        except (TypeError, ValueError):
            return None
    return None


def attach_listeners(
    data: ClubData,
    *,
    cache: dict[str, dict[str, Any]] | None = None,
    get_json=genres.http_get_json,
    api_key: str | None = None,
    today: date | None = None,
    pause=time.sleep,
) -> ClubData:
    """A copy of ``data`` with Last.fm listener counts filled in.

    Cached counts younger than REFRESH_DAYS are reused. With an API key, new
    albums are looked up, and up to MAX_REFRESHES stale ones. Albums Last.fm
    doesn't know are remembered as checked; failed lookups are retried.
    """
    cache = cache or {}
    today = today or date.today()
    stale_before = (today - timedelta(days=REFRESH_DAYS)).isoformat()
    can_look = bool(api_key) and get_json is not None
    albums, looked_up, refreshed, failed = [], 0, 0, 0
    for a in data.albums:
        info = cache.get(genres.album_key(a.artist, a.album)) or {}
        checked = info.get("listeners_checked")
        stale = checked is not None and checked < stale_before
        if stale and refreshed >= MAX_REFRESHES:
            stale = False
        if can_look and (checked is None or stale):
            refreshed += stale
            if looked_up:
                pause(LASTFM_PAUSE)
            looked_up += 1
            try:
                info = {"listeners": lastfm_listeners(a.artist, a.album, get_json, api_key), "listeners_checked": today.isoformat()}
            except LastfmError as exc:
                failed += 1
                print(f"warning: Last.fm ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
        albums.append(replace(a, listeners=info.get("listeners"), listeners_checked=info.get("listeners_checked")))
    if looked_up:
        print(f"looked up Last.fm listeners for {looked_up} album(s), {failed} failed")
    elif not api_key:
        print("note: LASTFM_API_KEY is not set; keeping cached Last.fm listener counts")
    return replace(data, albums=albums)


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


def listeners_cache_from_payload(payload: dict | None) -> dict[str, dict[str, Any]]:
    """Last.fm counts from the previous build, for :func:`attach_listeners`."""
    return {
        genres.album_key(row["artist"], row["album"]): {
            "listeners": row.get("listeners"), "listeners_checked": row["listeners_checked"],
        }
        for row in (payload or {}).get("albums") or []
        if isinstance(row, dict) and row.get("artist") and row.get("album") and row.get("listeners_checked")
    }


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
