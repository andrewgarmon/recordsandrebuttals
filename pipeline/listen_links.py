"""Each album's own Spotify page, for the "Listen on Spotify" link, from
MusicBrainz and nowhere else.

Looked up in the GitHub Action: the Spotify links on the releases of the
album's release group. A group often has several (original, remaster,
deluxe); the standard edition with the album's own title wins, then the
earliest. An album MusicBrainz has no link for gets no link on the site:
add the link on MusicBrainz (by hand or with Harmony) instead.

An album with a link is re-checked after REFRESH_DAYS, one without after
RETRY_DAYS, so a link added to MusicBrainz shows up within a few days of the
edit being accepted. A lookup that fails changes nothing; it's tried again
on the next run.
"""

from __future__ import annotations

import re
import sys
import time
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


def from_musicbrainz(albums, rgs: dict[int, str | None], http, pause) -> dict[int, str | None]:
    """{album_id: link or None} for each album MusicBrainz answered for;
    albums whose lookup failed are left out."""
    get = lookups.with_retries(http.get_json, pause)
    out: dict[int, str | None] = {}
    failed, asked = 0, 0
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
                rg = best and best.get("id")
                if not rg:
                    out[a.album_id] = None
                    failed = 0
                    continue
                pause(lookups.MB_PAUSE)
            found = get(f"{albumfacts.MUSICBRAINZ}/release?release-group={rg}&inc=url-rels&fmt=json&limit=100") or {}
            failed = 0
            out[a.album_id] = best_release_link(found.get("releases") or [], a.album)
        except Exception as exc:
            failed += 1
            print(f"warning: MusicBrainz Spotify links ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
    return out


def cache_from_payload(payload: dict | None) -> dict[str, dict[str, Any]]:
    cache = {}
    for row in (payload or {}).get("albums") or []:
        if isinstance(row, dict) and row.get("spotify_mb_checked") and row.get("artist") and row.get("album"):
            cache[lookups.album_key(row["artist"], row["album"])] = {
                "spotify": spotify_url(row.get("spotify")), "spotify_mb_checked": row["spotify_mb_checked"],
            }
    return cache


def _release_group(a) -> str | None:
    """The release group ListenBrainz popularity already matched (best first), saving a search."""
    groups = ((a.popularity_sources or {}).get("listenbrainz") or {}).get("release_groups") or []
    return groups[0] if groups else None


def attach_links(
    data: ClubData, *, cache: dict[str, dict[str, Any]] | None = None, http=None,
    today: date | None = None, pause=time.sleep,
) -> ClubData:
    """A copy of ``data`` with each album's Spotify link from MusicBrainz.
    Without ``http``, links come from ``cache`` only."""
    cache = cache or {}
    today = today or date.today()
    known = {a.album_id: cache.get(lookups.album_key(a.artist, a.album)) or {} for a in data.albums}

    def due(a) -> bool:
        info = known[a.album_id]
        checked = info.get("spotify_mb_checked")
        days = REFRESH_DAYS if info.get("spotify") else RETRY_DAYS
        return checked is None or checked <= (today - timedelta(days=days)).isoformat()

    todo = [a for a in data.albums if due(a)]
    todo.sort(key=lambda a: known[a.album_id].get("spotify_mb_checked") or "")  # never checked first, then oldest
    todo = todo[:MAX_LOOKUPS] if http is not None else []
    if todo:
        answered = from_musicbrainz(todo, {a.album_id: _release_group(a) for a in todo}, http, pause)
        for album_id, link in answered.items():
            known[album_id] = {"spotify": link, "spotify_mb_checked": today.isoformat()}
        print(f"looked up Spotify links for {len(answered)} of {len(todo)} album(s) on MusicBrainz, "
              f"found {sum(1 for v in answered.values() if v)}")
    albums = [replace(a, spotify=known[a.album_id].get("spotify"), spotify_mb_checked=known[a.album_id].get("spotify_mb_checked"))
              for a in data.albums]
    return replace(data, albums=albums)
