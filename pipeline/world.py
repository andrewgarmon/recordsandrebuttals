"""How the rest of the world rates the club's albums, and how long they are.

Outside facts, looked up in the GitHub Action (never the Worker):

* Popularity: ListenBrainz's listener count for the album's MusicBrainz
  release group. (Deezer's fan counts start over when a label re-uploads
  its catalog, which made classics look obscure; Last.fm needs a paid
  account.) Free, no key; all albums in one request per run.
* Album length: total running time and track count, from Deezer.
* Community rating: MusicBrainz's user star rating, converted to the club's
  0-100 scale, with its vote count. Many albums have only a handful of
  votes, so stats only use ratings with at least MIN_VOTES votes.

The previous build's values are reused and each album is re-checked after
REFRESH_DAYS, since fan counts and ratings drift slowly. A full lookup is
about 3 requests per album; MusicBrainz allows one request per second.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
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
LISTENBRAINZ_URL = "https://api.listenbrainz.org/1/popularity/release-group"
LISTENBRAINZ_BATCH = 200  # release-group ids per request
MAX_MATCHES = 40  # albums matched on MusicBrainz per run; the rest wait for the next run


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


def http_post_json(url: str, body: Any) -> Any:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"User-Agent": genres.USER_AGENT, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def listenbrainz_listeners(mbids: list[str], post_json) -> dict[str, int]:
    """Listener counts (total_user_count) by release-group id, in batches.
    Ids ListenBrainz has no listens for are left out."""
    out: dict[str, int] = {}
    for i in range(0, len(mbids), LISTENBRAINZ_BATCH):
        rows = post_json(LISTENBRAINZ_URL, {"release_group_mbids": mbids[i:i + LISTENBRAINZ_BATCH]}) or []
        for row in rows:
            count = row.get("total_user_count") if isinstance(row, dict) else None
            if isinstance(count, int) and row.get("release_group_mbid"):
                out[row["release_group_mbid"]] = count
    return out


def attach_listeners(
    data: ClubData,
    *,
    cache: dict[str, dict[str, Any]] | None = None,
    get_json=genres.http_get_json,
    post_json=http_post_json,
    today: date | None = None,
    pause=time.sleep,
) -> ClubData:
    """A copy of ``data`` with ListenBrainz listener counts filled in.

    Each album is matched to its MusicBrainz release groups once, at most
    MAX_MATCHES per run (albums with no match are retried after
    REFRESH_DAYS). Then every album's count
    is fetched fresh in one ListenBrainz request, keeping the matching
    release group with the most listeners, so a same-named single or live
    album can't stand in for the real thing. If ListenBrainz fails, the
    previous counts are kept.
    """
    cache = cache or {}
    today = today or date.today()
    stale_before = (today - timedelta(days=REFRESH_DAYS)).isoformat()
    mb_get = genres.with_retries(get_json, pause) if get_json is not None else None
    found: dict[int, dict[str, Any]] = {}
    matched, failed, mb_down = 0, 0, False
    for a in data.albums:
        info = dict(cache.get(genres.album_key(a.artist, a.album)) or {})
        checked = info.get("listeners_checked")
        retry = checked is None or (not info.get("release_groups") and checked < stale_before)
        if mb_get is not None and retry and not mb_down and matched + failed < MAX_MATCHES:
            if matched or failed:
                pause(MB_PAUSE)
            try:
                rgs = genres.musicbrainz_release_groups(a.artist, a.album, mb_get)
                info = {"release_groups": [rg["id"] for rg in rgs if rg.get("id")], "listeners": None,
                        "listeners_checked": today.isoformat()}
                matched += 1
            except Exception as exc:
                failed += 1
                print(f"warning: MusicBrainz ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
                mb_down = failed >= MB_GIVE_UP_AFTER and not matched
        found[a.album_id] = info

    all_ids = sorted({rg for info in found.values() for rg in info.get("release_groups") or []})
    counts = None
    if post_json is not None and all_ids:
        try:
            counts = listenbrainz_listeners(all_ids, post_json)
        except Exception as exc:
            print(f"warning: ListenBrainz: {exc}; keeping the previous listener counts", file=sys.stderr)
    albums = []
    for a in data.albums:
        info = found[a.album_id]
        rgs = tuple(info.get("release_groups") or ())
        listeners = info.get("listeners")
        if counts is not None:
            known = [counts[rg] for rg in rgs if rg in counts]
            listeners = max(known) if known else None
        albums.append(replace(a, listeners=listeners, listeners_checked=info.get("listeners_checked"), release_groups=rgs))
    if matched or failed:
        print(f"matched {matched} album(s) on MusicBrainz for ListenBrainz, {failed} failed")
    if counts is not None:
        print(f"ListenBrainz listener counts for {sum(1 for a in albums if a.listeners is not None)} of {len(albums)} albums")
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
    """MusicBrainz matches and counts from the previous build, for
    :func:`attach_listeners`. Rows from before ListenBrainz (no
    ``release_groups`` key) are left out, so those albums get matched."""
    return {
        genres.album_key(row["artist"], row["album"]): {
            "listeners": row.get("listeners"), "listeners_checked": row["listeners_checked"],
            "release_groups": list(row["release_groups"]),
        }
        for row in (payload or {}).get("albums") or []
        if isinstance(row, dict) and row.get("artist") and row.get("album") and row.get("listeners_checked")
        and isinstance(row.get("release_groups"), list)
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
