"""Album genres: MusicBrainz first, then Deezer, then iTunes.

The sheet has no genre column, so build_data.py fills each album's genres
from here. Lookups run in the GitHub Action (regular Python), never in the
Worker. To keep the Action quick and polite to the APIs, genres already in
the previous build are reused, so only new albums are looked up.

The matching rules and the genre mapping live in src/albumfacts.py, shared
with the Worker's live lookup. MusicBrainz genres are voted on by its
users, so they're the most accurate source, but they're fine-grained ("post-grunge", "chicago blues"). Each is
folded into one of the site's genres by GENRE_RULES, and the votes are
added up per site genre. Albums with few votes lean on the artist's genres
too. Deezer (broadest first, often just "Pop" or "Rock") and iTunes (one
genre) fill in for albums MusicBrainz doesn't know. The first genre is the
album's primary genre, used for most stats. genre_overrides.json (next to
this file) beats all of them, for albums the lookups miss or get wrong, and
the sheet's optional Genres tab (genre_tab.py) beats that.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from albumfacts import (  # noqa: E402,F401  (re-exported: tests and world.py use genres.*)
    ALIASES, ENOUGH_VOTES, GENRE_EXACT, GENRE_RULES, MAX_GENRES, MIN_SHARE, UMBRELLA,
    candidate_rank, canonical, deezer_search_url, is_special_edition, matching_deezer_album,
    matching_release_groups, rank_genres, release_group_search_url, same_artist, site_genre, vote_shares,
)
from art import USER_AGENT, names_match, normalize  # noqa: E402
from sheet_parser import ClubData  # noqa: E402

OVERRIDES_PATH = Path(__file__).resolve().parent / "genre_overrides.json"


GetJson = Callable[[str], Any]


def album_key(artist: str, album: str) -> str:
    return f"{normalize(artist)}|{normalize(album)}"


def http_get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def http_post_json(url: str, body: Any) -> Any:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def deezer_album(artist: str, album: str, get_json: GetJson) -> dict | None:
    """Deezer's full album record for the best search match, or None."""
    item = matching_deezer_album(get_json(deezer_search_url(artist, album)), artist, album)
    return None if item is None else (get_json(f"https://api.deezer.com/album/{item['id']}") or {})


def deezer_genres(artist: str, album: str, get_json: GetJson) -> list[str]:
    detail = deezer_album(artist, album, get_json) or {}
    names = [g.get("name") for g in (detail.get("genres") or {}).get("data") or []]
    return _dedupe(canonical(n) for n in names if n)


def itunes_genres(artist: str, album: str, get_json: GetJson) -> list[str]:
    q = urlencode({"term": f"{artist} {album}", "entity": "album", "limit": 10})
    for item in (get_json(f"https://itunes.apple.com/search?{q}") or {}).get("results") or []:
        if names_match(artist, item.get("artistName")) and names_match(
            album, item.get("collectionName")
        ):
            name = item.get("primaryGenreName")
            return [canonical(name)] if name else []
    return []


# --------------------------------------------------------------------------
# MusicBrainz
# --------------------------------------------------------------------------

MB_PAUSE = 1.1  # seconds between MusicBrainz requests (their limit is 1/s)
RETRY_WAITS = (3, 6, 12)  # MusicBrainz answers 503 when busy or rate-limiting
MB_GIVE_UP_AFTER = 3  # albums failing in a row before a run stops asking MusicBrainz


def with_retries(get_json: GetJson, pause: Callable[[float], Any]) -> GetJson:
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


def musicbrainz_release_group(artist: str, album: str, get_json: GetJson) -> dict | None:
    """The best-matching release group from a MusicBrainz search, or None."""
    found = musicbrainz_release_groups(artist, album, get_json)
    return found[0] if found else None


def musicbrainz_release_groups(artist: str, album: str, get_json: GetJson) -> list[dict]:
    """Every release group in a MusicBrainz search that matches the artist and
    title, best first."""
    return matching_release_groups(get_json(release_group_search_url(artist, album)), artist, album)


def musicbrainz_genres(
    artist: str, album: str, get_json: GetJson, pause: Callable[[float], Any] = time.sleep
) -> list[str]:
    """Site genres from MusicBrainz votes on the album (and, when the album
    has few, on its artist). [] when MusicBrainz doesn't know the album."""
    get_json = with_retries(get_json, pause)
    rg = musicbrainz_release_group(artist, album, get_json)
    if rg is None:
        return []
    pause(MB_PAUSE)
    detail = get_json(f"https://musicbrainz.org/ws/2/release-group/{rg['id']}?inc=genres&fmt=json") or {}
    album_tags = detail.get("genres") or []
    artist_tags = None
    artist_id = ((rg.get("artist-credit") or [{}])[0].get("artist") or {}).get("id")
    if vote_shares(album_tags)[1] < ENOUGH_VOTES and artist_id:
        pause(MB_PAUSE)
        artist_tags = (get_json(f"https://musicbrainz.org/ws/2/artist/{artist_id}?inc=genres&fmt=json") or {}).get("genres")
    return rank_genres(album_tags, artist_tags)


# --------------------------------------------------------------------------
# All sources
# --------------------------------------------------------------------------

def lookup(
    artist: str, album: str, get_json: GetJson = http_get_json, pause: Callable[[float], Any] = time.sleep,
    *, musicbrainz: bool = True,
) -> tuple[list[str], str | None, bool]:
    """(genres, source, MusicBrainz failed) for one album, primary first;
    ([], None, ...) when no source knows it. The source is None when
    MusicBrainz failed or was skipped, so the album is looked up again next run."""
    sources = [("deezer", deezer_genres), ("itunes", itunes_genres)]
    mb_ok = musicbrainz
    if musicbrainz:
        try:
            found = musicbrainz_genres(artist, album, get_json, pause)
            if found:
                return found, "musicbrainz", False
        except Exception as exc:  # fall back to Deezer, and retry MusicBrainz next run
            mb_ok = False
            print(f"warning: MusicBrainz genres ({artist!r}, {album!r}): {exc}", file=sys.stderr)
    for name, source in sources:
        try:
            found = source(artist, album, get_json)
        except Exception as exc:  # one flaky source shouldn't sink the build
            print(f"warning: {source.__name__}({artist!r}, {album!r}): {exc}", file=sys.stderr)
            continue
        if found:
            return found, (name if mb_ok else None), musicbrainz and not mb_ok
    return [], None, musicbrainz and not mb_ok


def cache_from_payload(payload: dict | None) -> dict[str, tuple[list[str], str]]:
    """(genres, source) per album from a previous club-data payload.

    Only rows with a ``genres_source`` count: builds from before MusicBrainz
    have none (so every album is looked up again once), and neither do
    albums whose MusicBrainz lookup failed or that nobody knew."""
    cache: dict[str, tuple[list[str], str]] = {}
    for row in (payload or {}).get("albums") or []:
        if (
            isinstance(row, dict) and row.get("genres") and row.get("genres_source")
            and row["genres_source"] != "override" and row.get("artist") and row.get("album")
        ):
            cache[album_key(row["artist"], row["album"])] = (list(row["genres"]), row["genres_source"])
    return cache


def load_overrides(path: Path | None = None) -> dict[str, list[str]]:
    """``{"Artist - Album": "Genre" | ["Genre", ...]}`` keyed like album_key."""
    path = path or OVERRIDES_PATH
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for title, genres in raw.items():
        if title.startswith("_"):  # comments
            continue
        artist, sep, album = title.partition(" - ")
        if not sep:
            raise ValueError(f"{path.name}: {title!r} should look like 'Artist - Album'")
        genres = [genres] if isinstance(genres, str) else genres
        out[album_key(artist, album)] = [canonical(g) for g in genres]
    return out


def attach_genres(
    data: ClubData,
    *,
    cache: dict[str, tuple[list[str], str]] | None = None,
    overrides: dict[str, list[str]] | None = None,
    get_json: GetJson | None = http_get_json,
    pause: Callable[[float], Any] = time.sleep,
) -> ClubData:
    """A copy of ``data`` with every album's genres (and their source) filled in.

    Order of precedence: overrides, then the cache, then a live lookup (only
    when ``get_json`` is given). Albums nobody knows keep ``()``. If
    MusicBrainz fails for MB_GIVE_UP_AFTER albums in a row, the rest of the
    run uses Deezer/iTunes only, and those albums are retried next run.
    """
    cache = cache or {}
    overrides = overrides or {}
    albums = []
    looked_up = mb_fails = 0
    for a in data.albums:
        key = album_key(a.artist, a.album)
        if key in overrides:
            genres, source = overrides[key], "override"
        elif key in cache:
            genres, source = cache[key]
        elif get_json is not None:
            use_mb = mb_fails < MB_GIVE_UP_AFTER
            if looked_up:
                pause(MB_PAUSE if use_mb else 0.15)  # MusicBrainz allows 1 request/s
            genres, source, mb_failed = lookup(a.artist, a.album, get_json, pause, musicbrainz=use_mb)
            looked_up += 1
            if use_mb:
                mb_fails = mb_fails + 1 if mb_failed else 0
                if mb_fails == MB_GIVE_UP_AFTER:
                    print("warning: MusicBrainz keeps failing; using Deezer/iTunes genres for the rest of this run", file=sys.stderr)
        else:
            genres, source = [], None
        albums.append(replace(a, genres=tuple(genres), genres_source=source if genres else None))
    if looked_up:
        print(f"looked up genres for {looked_up} album(s)")
    return replace(data, albums=albums)


def _dedupe(names) -> list[str]:
    return list(dict.fromkeys(names))
