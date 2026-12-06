"""How Deezer spells each album: artist, title and track names.

Used only by the sheet check (``validate``) to spot typos like "Led Zepplin"
or a track name that splits the Tracks page in two. Looked up in the GitHub
Action, two Deezer requests per album, and kept in the payload under
``spelling`` so later builds only look up new albums (and re-try ones Deezer
didn't have after RETRY_DAYS). Standard library only.
"""

from __future__ import annotations

import difflib
import re
import sys
import time
import unicodedata
from datetime import date, timedelta
from typing import Any, Callable

import albumfacts
import lookups
from sheet_parser import ClubData

RETRY_DAYS = 30  # albums Deezer didn't have are looked up again after this long
PAUSE = 0.15  # Deezer allows 50 requests per 5 seconds
SURE = 0.9  # one of artist/title must match at least this well...
LIKELY = 0.6  # ...and the other at least this well, for a search result to be the album
TRACK_LIKELY = 0.75  # a track pick this close to a real track name is probably that track

_BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def key(s: str | None) -> str:
    """Letters and digits only, no accents, any case, "&" as "and", no leading "the"."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold().replace("&", " and ")
    s = re.sub(r"^\s*the\s+", "", s)
    return "".join(c for c in s if c.isalnum())


def bare(s: str | None) -> str:
    """``key`` without bracketed notes ("(Remastered)", "[Deluxe]"), unless that's all there is."""
    return key(_BRACKETS.sub("", s or "")) or key(s)


def words(s: str | None) -> set[str]:
    """``key`` of each word: "Paul & Linda McCartney" -> {paul, and, linda, mccartney}."""
    return {k for k in (key(w) for w in re.split(r"[\s/\-]+", _BRACKETS.sub("", s or ""))) if k}


def same_name(a: str | None, b: str | None) -> bool:
    """Equal once spelling noise is gone, or one has all the other's words
    ("Paul McCartney" for "Paul & Linda McCartney", "Wu-Tang" for "Wu-Tang Clan")."""
    if bare(a) == bare(b):
        return True
    wa, wb = words(a), words(b)
    return bool(wa and wb) and (wa <= wb or wb <= wa)


_EDITION_NOTE = re.compile(r"\s*[\(\[][^\)\]]*(remaster|live|mix|edition|version|mono|stereo|bonus|demo|deluxe)[^\)\]]*[\)\]]", re.I)


def plain_title(title: str) -> str:
    """A Deezer title without edition notes: "Eleanor Rigby (Remastered 2009)" -> "Eleanor Rigby"."""
    return _EDITION_NOTE.sub("", title).strip() or title


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def lookup(artist: str, album: str, get_json: Callable[[str], Any]) -> dict[str, Any]:
    """Deezer's names for the album, or Nones if it isn't there."""
    found = get_json(albumfacts.deezer_search_url(artist, album)) or {}
    best, best_score = None, 0.0
    for item in found.get("data") or []:
        sa = similarity(key(artist), key((item.get("artist") or {}).get("name")))
        st = similarity(bare(album), bare(item.get("title")))
        if max(sa, st) >= SURE and min(sa, st) >= LIKELY and sa + st > best_score:
            best, best_score = item, sa + st
    if best is None:
        return {"artist": None, "album": None, "tracks": []}
    tracks = get_json(f"https://api.deezer.com/album/{int(best['id'])}/tracks?limit=200") or {}
    return {
        "artist": (best.get("artist") or {}).get("name"),
        "album": best.get("title"),
        "tracks": [t.get("title") for t in tracks.get("data") or [] if t.get("title")],
    }


def cache_from_payload(payload: dict | None) -> dict[str, dict[str, Any]]:
    cache = (payload or {}).get("spelling") or {}
    return {k: v for k, v in cache.items() if isinstance(v, dict) and v.get("checked")}


def spellings(
    data: ClubData,
    *,
    cache: dict[str, dict[str, Any]] | None = None,
    get_json: Callable[[str], Any] | None = lookups.http_get_json,
    today: date | None = None,
    pause: Callable[[float], Any] = time.sleep,
) -> dict[str, dict[str, Any]]:
    """Deezer's spelling for every album, by ``lookups.album_key``.

    Cached entries are reused; an album Deezer didn't have is re-tried after
    RETRY_DAYS. Without ``get_json`` nothing new is looked up.
    """
    cache = cache or {}
    today = today or date.today()
    retry_before = (today - timedelta(days=RETRY_DAYS)).isoformat()
    out, looked_up = {}, 0
    for a in data.albums:
        k = lookups.album_key(a.artist, a.album)
        entry = cache.get(k)
        due = entry is None or (entry.get("artist") is None and entry["checked"] < retry_before)
        if get_json is not None and due:
            if looked_up:
                pause(PAUSE)
            looked_up += 1
            try:
                entry = {**lookup(a.artist, a.album, get_json), "checked": today.isoformat()}
            except Exception as exc:  # noqa: BLE001 - a spelling check must never stop the build
                print(f"warning: Deezer spelling ({a.artist!r}, {a.album!r}): {type(exc).__name__}", file=sys.stderr)
        if entry is not None:
            out[k] = entry
    if looked_up:
        print(f"looked up Deezer spellings for {looked_up} album(s)")
    return out
