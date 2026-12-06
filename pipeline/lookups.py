"""Shared helpers for looking albums up on MusicBrainz and Deezer.

Lookups run in the GitHub Action (regular Python), never in the Worker:
world.py (length, ratings), pop_listenbrainz.py (popularity) and
spelling.py (Deezer's spellings) use these. Album genres don't come from
here: they come only from the sheet's Genre column (sheet_genres.py).
"""
from __future__ import annotations

import copy
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from albumfacts import (  # noqa: E402,F401  (re-exported for the pipeline)
    candidate_rank, deezer_search_url, is_special_edition, matching_deezer_album,
    matching_release_groups, release_group_search_url, same_artist,
)
from art import USER_AGENT, normalize  # noqa: E402


GetJson = Callable[[str], Any]


def album_key(artist: str, album: str) -> str:
    return f"{normalize(artist)}|{normalize(album)}"


def http_get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def per_run_cache(get_json: GetJson) -> GetJson:
    """get_json that answers a repeat of a URL from memory.

    Several steps of one build search Deezer and MusicBrainz for the same
    new album; with this, each URL goes out once. Make one per build: nothing
    is kept between runs. A failed request raises before anything is stored,
    so it's tried again next time it's asked for. Each caller gets its own
    copy of the answer."""
    answers: dict[str, Any] = {}

    def get(url: str) -> Any:
        if url not in answers:
            answers[url] = get_json(url)
        return copy.deepcopy(answers[url])

    return get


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
