"""Album genres: MusicBrainz first, then Deezer, then iTunes.

Lookups run in the GitHub Action (regular Python), never in the Worker, and
keep the *raw* genres each source gave: MusicBrainz's voted tags ("indie
rock" x12, "afrobeat" x1), or Deezer's and iTunes' names. Those are kept in
the payload and reused, so only new albums are looked up, and every build
places them afresh with the genre tree (genre_tree.py): editing the tree or
its top levels re-sorts every album on the next refresh, with no lookups.

MusicBrainz votes are the most accurate source. Albums with few votes lean
on the artist's genres too; Deezer and iTunes fill in for albums
MusicBrainz doesn't know. The first genre is the album's primary genre,
used for most stats. Hand-set genres beat all of them: the sheet's Genre
column first, then genre_overrides.json (next to this file), both placed
by the same tree.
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
    ENOUGH_VOTES, GENRE_RULES, MAX_GENRES, MIN_SHARE, UMBRELLA, Placer,
    candidate_rank, deezer_search_url, is_special_edition, make_placer, matching_deezer_album,
    matching_release_groups, place_names, rank_genres, release_group_search_url, rule_genre, same_artist, vote_shares,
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
    """Deezer's genre names for the album, broadest first, as Deezer spells them."""
    detail = deezer_album(artist, album, get_json) or {}
    names = [g.get("name") for g in (detail.get("genres") or {}).get("data") or []]
    return _dedupe(n for n in names if n)


def itunes_genres(artist: str, album: str, get_json: GetJson) -> list[str]:
    q = urlencode({"term": f"{artist} {album}", "entity": "album", "limit": 10})
    for item in (get_json(f"https://itunes.apple.com/search?{q}") or {}).get("results") or []:
        if names_match(artist, item.get("artistName")) and names_match(
            album, item.get("collectionName")
        ):
            name = item.get("primaryGenreName")
            return [name] if name else []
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


def musicbrainz_tags(
    artist: str, album: str, get_json: GetJson, pause: Callable[[float], Any] = time.sleep
) -> dict | None:
    """MusicBrainz's genre votes for the album, and for its artist when the
    album has few: {"album": [[name, votes], ...], "artist": [...] or None}.
    None when MusicBrainz doesn't know the album or nobody has tagged it."""
    get_json = with_retries(get_json, pause)
    rg = musicbrainz_release_group(artist, album, get_json)
    if rg is None:
        return None
    pause(MB_PAUSE)
    detail = get_json(f"https://musicbrainz.org/ws/2/release-group/{rg['id']}?inc=genres&fmt=json") or {}
    album_tags = detail.get("genres") or []
    artist_tags = None
    artist_id = ((rg.get("artist-credit") or [{}])[0].get("artist") or {}).get("id")
    if sum(t.get("count") or 0 for t in album_tags) < ENOUGH_VOTES and artist_id:
        pause(MB_PAUSE)
        artist_tags = (get_json(f"https://musicbrainz.org/ws/2/artist/{artist_id}?inc=genres&fmt=json") or {}).get("genres")
    if not album_tags and not artist_tags:
        return None
    pairs = lambda tags: [[t["name"], t.get("count") or 0] for t in tags or [] if t.get("name")]  # noqa: E731
    return {"album": pairs(album_tags), "artist": pairs(artist_tags) if artist_tags is not None else None}


def place_tags(tags: dict | None, place: Placer | None = None) -> list[str]:
    """An album's top levels from its raw genres (see lookup), primary first."""
    if not tags:
        return []
    if tags.get("source") == "musicbrainz":
        as_dicts = lambda pairs: [{"name": n, "count": c} for n, c in pairs or []]  # noqa: E731
        artist = tags.get("artist")
        return rank_genres(as_dicts(tags.get("album")), as_dicts(artist) if artist is not None else None, place)
    return place_names(tags.get("names") or [], place)


# --------------------------------------------------------------------------
# All sources
# --------------------------------------------------------------------------

def lookup(
    artist: str, album: str, get_json: GetJson = http_get_json, pause: Callable[[float], Any] = time.sleep,
    *, musicbrainz: bool = True,
) -> tuple[dict | None, bool]:
    """(raw genres, final) for one album; (None, ...) when no source knows it.

    Raw genres are {"source": "musicbrainz", "album": [[name, votes], ...],
    "artist": [...] or None} or {"source": "deezer" | "itunes", "names": [...]}.
    ``final`` is False when MusicBrainz failed or was skipped, so the album
    is looked up again next run instead of being kept."""
    mb_ok = musicbrainz
    if musicbrainz:
        try:
            found = musicbrainz_tags(artist, album, get_json, pause)
            if found:
                return {"source": "musicbrainz", **found}, True
        except Exception as exc:  # fall back to Deezer, and retry MusicBrainz next run
            mb_ok = False
            print(f"warning: MusicBrainz genres ({artist!r}, {album!r}): {exc}", file=sys.stderr)
    for name, source in (("deezer", deezer_genres), ("itunes", itunes_genres)):
        try:
            names = source(artist, album, get_json)
        except Exception as exc:  # one flaky source shouldn't sink the build
            print(f"warning: {source.__name__}({artist!r}, {album!r}): {exc}", file=sys.stderr)
            continue
        if names:
            return {"source": name, "names": names}, mb_ok
    return None, mb_ok


def cache_from_payload(payload: dict | None) -> dict[str, dict]:
    """Raw genres per album from a previous club-data payload.

    Only rows with ``genre_tags`` count: builds from before raw genres were
    kept have none (so every album is looked up again once), and neither do
    albums whose MusicBrainz lookup failed or that nobody knew."""
    cache: dict[str, dict] = {}
    for row in (payload or {}).get("albums") or []:
        if isinstance(row, dict) and isinstance(row.get("genre_tags"), dict) and row.get("artist") and row.get("album"):
            cache[album_key(row["artist"], row["album"])] = row["genre_tags"]
    return cache


def load_overrides(path: Path | None = None) -> dict[str, list[str]]:
    """``{"Artist - Album": "Genre" | ["Genre", ...]}`` keyed like album_key.
    Genre names as written; the genre tree places them, like the sheet's."""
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
        out[album_key(artist, album)] = list(genres)
    return out


def attach_genres(
    data: ClubData,
    *,
    cache: dict[str, dict] | None = None,
    overrides: dict[str, list[str]] | None = None,
    get_json: GetJson | None = http_get_json,
    pause: Callable[[float], Any] = time.sleep,
    place: Placer | None = None,
) -> ClubData:
    """A copy of ``data`` with every album's genres (and their source) filled in.

    Order of precedence: the sheet's Genre column ("sheet"), then
    ``overrides`` ("override"), then the album's raw genres from the cache
    or a live lookup (only when ``get_json`` is given), all placed with
    ``place``. Names that place nowhere fall through to the next source.
    Albums nobody knows keep ``()``. If MusicBrainz fails for
    MB_GIVE_UP_AFTER albums in a row, the rest of the run uses Deezer/iTunes
    only, and those albums are retried next run.
    """
    cache = cache or {}
    overrides = overrides or {}
    albums = []
    looked_up = mb_fails = 0
    for a in data.albums:
        key = album_key(a.artist, a.album)
        tags = cache.get(key)
        genres, source = place_names(list(a.genre_names), place), "sheet"
        if not genres and key in overrides:
            genres, source = place_names(overrides[key], place), "override"
        if not genres:
            if tags is None and get_json is not None:
                use_mb = mb_fails < MB_GIVE_UP_AFTER
                if looked_up:
                    pause(MB_PAUSE if use_mb else 0.15)  # MusicBrainz allows 1 request/s
                found, final = lookup(a.artist, a.album, get_json, pause, musicbrainz=use_mb)
                looked_up += 1
                if use_mb:
                    mb_fails = 0 if final else mb_fails + 1
                    if mb_fails == MB_GIVE_UP_AFTER:
                        print("warning: MusicBrainz keeps failing; using Deezer/iTunes genres for the rest of this run", file=sys.stderr)
                genres = place_tags(found, place)
                source = found["source"] if found and genres else None
                tags = found if final else None  # not kept: looked up again next run
            else:
                genres = place_tags(tags, place)
                source = tags["source"] if tags and genres else None
        albums.append(replace(a, genres=tuple(genres), genres_source=source if genres else None, genre_tags=tags))
    if looked_up:
        print(f"looked up genres for {looked_up} album(s)")
    return replace(data, albums=albums)


def _dedupe(names) -> list[str]:
    return list(dict.fromkeys(names))
