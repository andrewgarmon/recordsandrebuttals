"""Each album's "Listen on …" link, from MusicBrainz and nowhere else.

Looked up in the GitHub Action: the streaming links on the releases of the
album's release group. SERVICES is the one place that says which services
count and in what order: an album gets the first service on the list that
it has a link for (Spotify, then YouTube, then any other). A group often has
several releases (original, remaster, deluxe); for each service the standard
edition with the album's own title wins, then the earliest. An album
MusicBrainz has no link for gets none on the site: add one on MusicBrainz
(by hand or with Harmony) instead.

An album with a link is re-checked after REFRESH_DAYS, one without after
RETRY_DAYS, so a link added to MusicBrainz shows up within a few days of the
edit being accepted. A lookup that fails changes nothing; it's tried again
on the next run.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

import albumfacts
import lookups
from sheet_parser import ClubData

REFRESH_DAYS = 90  # an album with a link: re-checked this often, in case it was corrected
RETRY_DAYS = 3  # an album without one: tried again this often, so new MusicBrainz links show up soon
MAX_LOOKUPS = 150  # albums looked up per run (one or two MusicBrainz requests each, about 3 minutes for 150); the rest wait their turn


@dataclass(frozen=True)
class Service:
    """A streaming service: its name on the site, the album (or album
    playlist) links it accepts, and the clean URL written from the match.
    Never single tracks, videos, artists or channels."""

    name: str
    pattern: re.Pattern
    url: str  # filled with the pattern's groups, in order

    def clean(self, link: str | None) -> str | None:
        m = self.pattern.match((link or "").strip())
        return self.url.format(*m.groups()) if m else None


def _svc(name: str, pattern: str, url: str) -> Service:
    return Service(name, re.compile(pattern + r"(?:[/?#&].*)?$"), url)


# In order of preference. Adding, dropping or reordering a service is a change here (and its test).
SERVICES = (
    _svc("Spotify", r"^https://open\.spotify\.com/(?:intl-[a-z-]+/)?album/([A-Za-z0-9]{22})", "https://open.spotify.com/album/{}"),
    _svc("YouTube", r"^https://(?:music|www)\.youtube\.com/((?:playlist\?list=|browse/)[A-Za-z0-9_-]+)", "https://music.youtube.com/{}"),
    # Past Spotify and YouTube, whichever of these MusicBrainz has.
    _svc("Bandcamp", r"^https://([a-z0-9-]+\.bandcamp\.com/album/[A-Za-z0-9-]+)", "https://{}"),
    _svc("Deezer", r"^https://(?:www\.)?deezer\.com/(?:[a-z]{2}/)?album/(\d+)", "https://www.deezer.com/album/{}"),
    _svc("Apple Music", r"^https://(?:music|itunes)\.apple\.com/([a-z]{2})/album/(?:[^/?#]+/)?(?:id)?(\d+)", "https://music.apple.com/{}/album/{}"),
    _svc("SoundCloud", r"^https://(?:www\.)?(soundcloud\.com/[A-Za-z0-9_-]+/sets/[A-Za-z0-9_-]+)", "https://{}"),
    _svc("Tidal", r"^https://(?:listen\.)?tidal\.com/(?:browse/)?album/(\d+)", "https://tidal.com/browse/album/{}"),
    _svc("Amazon Music", r"^https://music\.amazon\.[a-z.]+/albums/([A-Z0-9]{10})", "https://music.amazon.com/albums/{}"),
)


def link_for(link: str | None, services=SERVICES) -> dict[str, str] | None:
    """{"service", "url"} for a link one of the services accepts, or None."""
    for svc in services:
        url = svc.clean(link)
        if url:
            return {"service": svc.name, "url": url}
    return None


def best_release_link(releases: list[dict], album: str, services=SERVICES) -> dict[str, str] | None:
    """The first service with a link on any release, and that service's link
    on the best release: the album's own title before deluxe/live editions,
    official before bootleg, then the earliest."""
    for svc in services:
        found = []
        for rel in releases:
            for rel_url in rel.get("relations") or []:
                url = svc.clean((rel_url.get("url") or {}).get("resource"))
                if url:
                    key = (albumfacts.candidate_rank(album, rel.get("title"), "album"),
                           rel.get("status") != "Official", rel.get("date") or "9999")
                    found.append((key, url))
        if found:
            return {"service": svc.name, "url": min(found)[1]}
    return None


def from_musicbrainz(albums, rgs: dict[int, str | None], http, pause) -> dict[int, dict[str, str] | None]:
    """{album_id: link or None} for each album MusicBrainz answered for;
    albums whose lookup failed are left out."""
    get = lookups.with_retries(http.get_json, pause)
    out: dict[int, str | None] = {}
    failed, asked = 0, 0
    for a in albums:
        if failed >= lookups.MB_GIVE_UP_AFTER:
            print("warning: MusicBrainz keeps failing; no more listen links this run", file=sys.stderr)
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
            print(f"warning: MusicBrainz listen links ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
    return out


def cache_from_payload(payload: dict | None) -> dict[str, dict[str, Any]]:
    cache = {}
    for row in (payload or {}).get("albums") or []:
        if not (isinstance(row, dict) and row.get("artist") and row.get("album")):
            continue
        key = lookups.album_key(row["artist"], row["album"])
        if row.get("listen_checked"):
            listen = row.get("listen") or {}
            cache[key] = {"listen": link_for(listen.get("url")) if isinstance(listen, dict) else None,
                          "listen_checked": row["listen_checked"]}
        elif row.get("spotify_mb_checked") and row.get("spotify"):
            # Builds before SERVICES kept only Spotify links. Keep those; albums
            # without one are looked up again for the other services.
            cache[key] = {"listen": link_for(row["spotify"]), "listen_checked": row["spotify_mb_checked"]}
    return cache


def _release_group(a) -> str | None:
    """The release group ListenBrainz popularity already matched (best first), saving a search."""
    groups = ((a.popularity_sources or {}).get("listenbrainz") or {}).get("release_groups") or []
    return groups[0] if groups else None


def attach_links(
    data: ClubData, *, cache: dict[str, dict[str, Any]] | None = None, http=None,
    today: date | None = None, pause=time.sleep,
) -> ClubData:
    """A copy of ``data`` with each album's listen link from MusicBrainz.
    Without ``http``, links come from ``cache`` only."""
    cache = cache or {}
    today = today or date.today()
    known = {a.album_id: cache.get(lookups.album_key(a.artist, a.album)) or {} for a in data.albums}

    def due(a) -> bool:
        info = known[a.album_id]
        checked = info.get("listen_checked")
        days = REFRESH_DAYS if info.get("listen") else RETRY_DAYS
        return checked is None or checked <= (today - timedelta(days=days)).isoformat()

    todo = [a for a in data.albums if due(a)]
    todo.sort(key=lambda a: known[a.album_id].get("listen_checked") or "")  # never checked first, then oldest
    todo = todo[:MAX_LOOKUPS] if http is not None else []
    if todo:
        answered = from_musicbrainz(todo, {a.album_id: _release_group(a) for a in todo}, http, pause)
        for album_id, link in answered.items():
            known[album_id] = {"listen": link, "listen_checked": today.isoformat()}
        print(f"looked up listen links for {len(answered)} of {len(todo)} album(s) on MusicBrainz, "
              f"found {sum(1 for v in answered.values() if v)}")
    albums = [replace(a, listen=known[a.album_id].get("listen"), listen_checked=known[a.album_id].get("listen_checked"))
              for a in data.albums]
    return replace(data, albums=albums)
