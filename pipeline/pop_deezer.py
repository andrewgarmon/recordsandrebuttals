"""Popularity source: Deezer streams.

Deezer gives every track a "rank" from its streams. The album's value is the
mean rank of its most popular tracks, each at its best edition
(albumfacts.deezer_track_score). Closer to what Spotify shows than
ListenBrainz, and free with no key. Deezer's album fan counts aren't used:
they start over when a label re-uploads its catalog.

Values are reused and re-checked after REFRESH_DAYS (at most MAX_REFRESHES
per run). New albums are looked up up to MAX_LOOKUPS per run. A failed
lookup keeps the previous value.

State per album: {"value": score, "checked": ISO date}.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from typing import Any

import albumfacts

NAME = "deezer"
LABEL = "Deezer stream score"
REFRESH_DAYS = 30
MAX_REFRESHES = 25
MAX_LOOKUPS = 60  # all lookups per run, new and stale; about 5 requests each
PAUSE = 0.15  # seconds between requests (Deezer allows 50 per 5 s)


def deezer_score(artist: str, album: str, get_json, pause) -> float | None:
    """The album's Deezer value, or None if Deezer doesn't know it. Raises on failure."""
    editions = albumfacts.matching_deezer_albums(get_json(albumfacts.deezer_search_url(artist, album)), artist, album)
    details = []
    for e in editions[: albumfacts.DEEZER_EDITIONS]:
        pause(PAUSE)
        details.append(get_json(f"https://api.deezer.com/album/{e['id']}") or {})
    return albumfacts.deezer_track_score(details)


def update(albums, previous: dict[int, dict[str, Any]], *, http, today: date, pause) -> dict[int, dict[str, Any]]:
    stale_before = (today - timedelta(days=REFRESH_DAYS)).isoformat()
    states: dict[int, dict[str, Any]] = {}
    looked_up = refreshed = failed = 0
    for a in albums:
        state = previous.get(a.album_id)
        stale = state is not None and (state.get("checked") or "") < stale_before
        due = state is None or (stale and refreshed < MAX_REFRESHES)
        if http is not None and due and looked_up < MAX_LOOKUPS:
            looked_up += 1
            refreshed += stale
            try:
                pause(PAUSE)
                state = {"value": deezer_score(a.artist, a.album, http.get_json, pause), "checked": today.isoformat()}
            except Exception as exc:  # keep the old value; retried next run
                failed += 1
                print(f"warning: Deezer popularity ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
        if state is not None:
            states[a.album_id] = dict(state)
    if looked_up:
        print(f"looked up Deezer popularity for {looked_up} album(s), {failed} failed")
    return states
