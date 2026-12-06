"""Popularity source: ListenBrainz listeners.

The album's ListenBrainz listener count (total_user_count) for its
MusicBrainz release group, keeping the matching group with the most
listeners, so a same-named single or live album can't stand in for the
real thing. Free, no key. ListenBrainz's users lean rock and indie, which
is why it's one source of several (pipeline/pop_sources.py).

Each album is matched on MusicBrainz once (at most MAX_MATCHES per run;
albums with no match are retried after REFRESH_DAYS). Every album's count
is then fetched fresh in one request per LISTENBRAINZ_BATCH albums; if
ListenBrainz fails, the previous counts are kept.

State per album: {"value": listeners, "checked": ISO date, "release_groups": [ids]}.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from typing import Any

import albumfacts
import lookups

NAME = "listenbrainz"
LABEL = "ListenBrainz listeners"
REFRESH_DAYS = 30
MAX_MATCHES = 40  # albums matched on MusicBrainz per run; the rest wait for the next run
LISTENBRAINZ_URL = albumfacts.LISTENBRAINZ_URL
LISTENBRAINZ_BATCH = 200  # release-group ids per request


def listenbrainz_listeners(mbids: list[str], post_json) -> dict[str, int]:
    """Listener counts by release-group id, in batches. Ids ListenBrainz
    has no listens for are left out."""
    out: dict[str, int] = {}
    for i in range(0, len(mbids), LISTENBRAINZ_BATCH):
        out.update(albumfacts.listener_counts(post_json(LISTENBRAINZ_URL, {"release_group_mbids": mbids[i:i + LISTENBRAINZ_BATCH]})))
    return out


def legacy_state(row: dict[str, Any]) -> dict[str, Any] | None:
    """State from a payload row written before popularity had sources."""
    if row.get("listeners_checked") and isinstance(row.get("release_groups"), list):
        return {"value": row.get("listeners"), "checked": row["listeners_checked"], "release_groups": list(row["release_groups"])}
    return None


def update(albums, previous: dict[int, dict[str, Any]], *, http, today: date, pause) -> dict[int, dict[str, Any]]:
    stale_before = (today - timedelta(days=REFRESH_DAYS)).isoformat()
    mb_get = lookups.with_retries(http.get_json, pause) if http is not None else None
    states: dict[int, dict[str, Any]] = {}
    matched, failed, mb_down = 0, 0, False
    for a in albums:
        state = dict(previous.get(a.album_id) or {})
        checked = state.get("checked")
        retry = checked is None or (not state.get("release_groups") and checked < stale_before)
        if mb_get is not None and retry and not mb_down and matched + failed < MAX_MATCHES:
            if matched or failed:
                pause(lookups.MB_PAUSE)
            try:
                rgs = lookups.musicbrainz_release_groups(a.artist, a.album, mb_get)
                state = {"value": None, "checked": today.isoformat(), "release_groups": [rg["id"] for rg in rgs if rg.get("id")]}
                matched += 1
            except Exception as exc:
                failed += 1
                print(f"warning: MusicBrainz ({a.artist!r}, {a.album!r}): {exc}", file=sys.stderr)
                mb_down = failed >= lookups.MB_GIVE_UP_AFTER and not matched
        if state:
            states[a.album_id] = state

    all_ids = sorted({rg for s in states.values() for rg in s.get("release_groups") or []})
    counts = None
    if http is not None and all_ids:
        try:
            counts = listenbrainz_listeners(all_ids, http.post_json)
        except Exception as exc:
            print(f"warning: ListenBrainz: {exc}; keeping the previous listener counts", file=sys.stderr)
    if counts is not None:
        for s in states.values():
            known = [counts[rg] for rg in s.get("release_groups") or [] if rg in counts]
            s["value"] = max(known) if known else None
    if matched or failed:
        print(f"matched {matched} album(s) on MusicBrainz for ListenBrainz, {failed} failed")
    if counts is not None:
        print(f"ListenBrainz listener counts for {sum(1 for s in states.values() if s.get('value') is not None)} of {len(albums)} albums")
    return states
