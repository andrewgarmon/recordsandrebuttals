"""Each album's own Spotify page, for the "Listen on Spotify" link.

Looked up in the GitHub Action, from sources tried in order (SOURCES):

* MusicBrainz: the Spotify links on the releases of the album's release
  group. A group often has several (original, remaster, deluxe); the
  standard edition with the album's own title wins, then the earliest.
* Wikidata: the Spotify album ID (P2205) on the item for that release group,
  for albums MusicBrainz has no link for. One query per run for all of them.

An album with a link is re-checked after REFRESH_DAYS, one without after
RETRY_DAYS, so a link added to MusicBrainz later (by hand or with Harmony)
shows up within a few days of the edit being accepted. Albums with no link
keep the site's Spotify search link.

Links by hand (spotify_links.txt) come before all of these, on every
build: for albums no source has, or to fix a wrong one.

Each source is a function ``(albums, rgs, http, pause) -> {album_id: url}``
taking the albums still without a link; add one to SOURCES to try it too.
"""

from __future__ import annotations

import re
import sys
import time
import urllib.parse
from pathlib import Path
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import albumfacts
import lookups
from sheet_parser import ClubData

REFRESH_DAYS = 90  # an album with a link: re-checked this often, in case it was corrected
RETRY_DAYS = 3  # an album without one: tried again this often, so new MusicBrainz links show up soon
MAX_LOOKUPS = 150  # albums looked up per run (one or two MusicBrainz requests each, about 3 minutes for 150); the rest wait their turn
SPOTIFY_ALBUM = re.compile(r"^https://open\.spotify\.com/(?:intl-[a-z-]+/)?album/([A-Za-z0-9]{22})(?:[/?#].*)?$")
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"


def spotify_url(link: str | None) -> str | None:
    """The plain album URL for a Spotify album link (query and locale dropped), or None."""
    m = SPOTIFY_ALBUM.match((link or "").strip())
    return f"https://open.spotify.com/album/{m.group(1)}" if m else None


def best_release_link(releases: list[dict], album: str) -> str | None:
    """The Spotify link of the best release: the album's own title before
    deluxe/live editions, official before bootleg, then the earliest."""
    found = []
    for rel in releases:
        for rel_url in rel.get("relations") or []:
            url = spotify_url((rel_url.get("url") or {}).get("resource"))
            if url:
                key = (albumfacts.candidate_rank(album, rel.get("title"), "album"),
                       rel.get("status") != "Official", rel.get("date") or "9999")
                found.append((key, url))
    return min(found)[1] if found else None


def from_musicbrainz(albums, rgs: dict[int, str | None], http, pause) -> dict[int, str]:
    get = lookups.with_retries(http.get_json, pause)
    out, failed, asked = {}, 0, 0
    for a in albums:
        if failed >= lookups.MB_GIVE_UP_AFTER:
            print("warning: MusicBrainz keeps failing; no more Spotify links this run", file=sys.stderr)
            break
        try:
            if asked:
                pause(lookups.MB_PAUSE)
            asked += 1
            rg = rgs.get(a.album_id)
            if rg is None:
                best = lookups.musicbrainz_release_group(a.artist, a.album, get)
                rg = rgs[a.album_id] = best and best.get("id")
                if not rg:
                    continue
                pause(lookups.MB_PAUSE)
            found = get(f"{albumfacts.MUSICBRAINZ}/release?release-group={rg}&inc=url-rels&fmt=json&limit=100") or {}
            failed = 0
            url = best_release_link(found.get("releases") or [], a.album)
            if url:
                out[a.album_id] = url
        except Exception as exc:
            failed += 1
            print(f"warning: MusicBrainz Spotify links ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
    return out


def from_wikidata(albums, rgs: dict[int, str | None], http, pause) -> dict[int, str]:
    by_rg = {rg: a.album_id for a in albums if (rg := rgs.get(a.album_id))}
    if not by_rg:
        return {}
    ids = " ".join(f'"{rg}"' for rg in by_rg if re.fullmatch(r"[0-9a-f-]{36}", rg))
    query = f"SELECT ?rg ?sp WHERE {{ VALUES ?rg {{ {ids} }} ?item wdt:P436 ?rg; wdt:P2205 ?sp }}"
    try:
        found = http.get_json(f"{WIKIDATA_SPARQL}?" + urllib.parse.urlencode({"query": query, "format": "json"}))
    except Exception as exc:
        print(f"warning: Wikidata Spotify links: {exc}", file=sys.stderr)
        return {}
    out = {}
    for b in sorted(((found or {}).get("results") or {}).get("bindings") or [], key=lambda b: b["sp"]["value"]):
        album_id = by_rg.get(b.get("rg", {}).get("value"))
        url = spotify_url(f"https://open.spotify.com/album/{b.get('sp', {}).get('value', '')}")
        if album_id is not None and url:
            out.setdefault(album_id, url)
    return out


SOURCES = [from_musicbrainz, from_wikidata]
BY_HAND = Path(__file__).with_name("spotify_links.txt")


def load_by_hand(text: str, *, strict: bool = True) -> dict[str, str]:
    """{album key: link} from spotify_links.txt ("Artist | Album | link" lines).
    A line that doesn't parse raises ValueError naming it, or with
    ``strict=False`` (the build) is skipped with a warning."""
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        url = spotify_url(parts[-1]) if len(parts) == 3 and all(parts) else None
        if url is None:
            problem = f"spotify_links.txt line {n}: want 'Artist | Album | Spotify album link'"
            if strict:
                raise ValueError(problem)
            print(f"warning: {problem}; skipping it", file=sys.stderr)
            continue
        out[lookups.album_key(parts[0], parts[1])] = url
    return out


def cache_from_payload(payload: dict | None) -> dict[str, dict[str, Any]]:
    cache = {}
    for row in (payload or {}).get("albums") or []:
        if isinstance(row, dict) and row.get("spotify_checked") and row.get("artist") and row.get("album"):
            cache[lookups.album_key(row["artist"], row["album"])] = {
                "spotify": spotify_url(row.get("spotify")), "spotify_checked": row["spotify_checked"],
            }
    return cache


def _release_group(a) -> str | None:
    """The release group ListenBrainz popularity already matched (best first), saving a search."""
    groups = ((a.popularity_sources or {}).get("listenbrainz") or {}).get("release_groups") or []
    return groups[0] if groups else None


def attach_links(
    data: ClubData, *, cache: dict[str, dict[str, Any]] | None = None, http=None,
    today: date | None = None, pause=time.sleep, by_hand: dict[str, str] | None = None,
) -> ClubData:
    """A copy of ``data`` with each album's Spotify link. Without ``http``,
    links come from ``cache`` and ``by_hand`` (default: spotify_links.txt) only."""
    cache = cache or {}
    today = today or date.today()
    known = {a.album_id: cache.get(lookups.album_key(a.artist, a.album)) or {} for a in data.albums}
    by_hand = load_by_hand(BY_HAND.read_text(encoding="utf-8"), strict=False) if by_hand is None else by_hand
    # Links by hand win on every build, and those albums aren't looked up.
    for a in data.albums:
        if (url := by_hand.get(lookups.album_key(a.artist, a.album))):
            known[a.album_id] = {"spotify": url, "spotify_checked": known[a.album_id].get("spotify_checked") or today.isoformat()}

    def due(a) -> bool:
        info = known[a.album_id]
        checked = info.get("spotify_checked")
        days = REFRESH_DAYS if info.get("spotify") else RETRY_DAYS
        return checked is None or checked <= (today - timedelta(days=days)).isoformat()

    todo = [a for a in data.albums if due(a) and lookups.album_key(a.artist, a.album) not in by_hand]
    todo.sort(key=lambda a: known[a.album_id].get("spotify_checked") or "")  # never checked first, then oldest
    todo = todo[:MAX_LOOKUPS] if http is not None else []
    if todo:
        rgs = {a.album_id: _release_group(a) for a in todo}
        found: dict[int, str] = {}
        for source in SOURCES:
            left = [a for a in todo if a.album_id not in found]
            if left:
                found.update(source(left, rgs, http, pause))
        for a in todo:
            # Nothing found keeps a link found before (a lookup can fail); an
            # album without one is tried again in RETRY_DAYS.
            link = found.get(a.album_id) or known[a.album_id].get("spotify")
            known[a.album_id] = {"spotify": link, "spotify_checked": today.isoformat()}
        print(f"looked up Spotify links for {len(todo)} album(s), found {len(found)}")
    albums = [replace(a, spotify=known[a.album_id].get("spotify"), spotify_checked=known[a.album_id].get("spotify_checked"))
              for a in data.albums]
    return replace(data, albums=albums)
