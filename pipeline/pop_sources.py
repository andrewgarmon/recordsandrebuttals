"""Which popularity sources count, and how much.

Each source is a module with NAME, LABEL and
``update(albums, previous, *, http, today, pause) -> {album_id: state}``,
where ``previous`` is the last build's state for each album and every state
holds the raw number as "value" (plus whatever the source caches). A source
may also have ``legacy_state(row)`` to read rows from before it had state.

To add a source, write its module and list it in SOURCES; to drop one or
change how much it counts, edit SOURCES. Nothing else needs to change: the
score (src/popularity.py), the stats, the site and the Worker's live lookup
all work from the scale built here. (The live lookup does need a getter
for a new source in src/albumfacts.py, or it scores albums without it.)
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any

import lookups
import pop_deezer
import pop_listenbrainz
import popularity
from sheet_parser import ClubData

SOURCES = [  # (module, weight)
    (pop_listenbrainz, 1.0),
    (pop_deezer, 1.0),
]

def default_http() -> SimpleNamespace:
    """The real network calls (looked up when called, so tests can swap them)."""
    return SimpleNamespace(get_json=lookups.http_get_json, post_json=lookups.http_post_json)


def describe() -> list[dict[str, Any]]:
    """The sources, for the site to name each raw number."""
    return [{"name": m.NAME, "label": m.LABEL, "weight": w} for m, w in SOURCES]


def _previous(rows: dict[str, dict], album, module) -> dict[str, Any] | None:
    row = rows.get(lookups.album_key(album.artist, album.album))
    if not row:
        return None
    state = (row.get("popularity_sources") or {}).get(module.NAME)
    if isinstance(state, dict):
        return state
    legacy = getattr(module, "legacy_state", None)
    return legacy(row) if legacy else None


def attach(
    data: ClubData, previous: dict | None = None, *, http=None, today: date | None = None, pause=time.sleep,
) -> tuple[ClubData, dict[str, Any]]:
    """A copy of ``data`` with every album's popularity, and the scale.

    ``http`` (see :func:`default_http`) is how sources reach the network;
    without it nothing is looked up and states come from ``previous`` only."""
    today = today or date.today()
    rows = {
        lookups.album_key(r["artist"], r["album"]): r
        for r in (previous or {}).get("albums") or []
        if isinstance(r, dict) and r.get("artist") and r.get("album")
    }
    states = {}
    for module, _ in SOURCES:
        prev = {a.album_id: s for a in data.albums if (s := _previous(rows, a, module)) is not None}
        states[module.NAME] = module.update(data.albums, prev, http=http, today=today, pause=pause)

    def raw(a) -> dict[str, float | None]:
        return {name: (by_id.get(a.album_id) or {}).get("value") for name, by_id in states.items()}

    scale = popularity.build_scale([raw(a) for a in data.albums], {m.NAME: w for m, w in SOURCES})
    albums = [
        replace(
            a,
            popularity=popularity.score(raw(a), scale),
            popularity_sources={name: by_id[a.album_id] for name, by_id in states.items() if a.album_id in by_id},
        )
        for a in data.albums
    ]
    return replace(data, albums=albums), scale
