"""What a shared album link shows: one small card per album.

The Worker (src/share.py) fills an album page's Open Graph tags from these,
so a link pasted into a chat shows the cover, the album and its score. They
go to KV as their own key (build_data.py --cards-out), keyed by the album's
page address, so the Worker reads a few kilobytes instead of the whole
payload. Standard library only.
"""

from __future__ import annotations

from typing import Any


def share_cards(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{slug: {id, artist, album, requester, mean, count}} for every album."""
    return {
        a["slug"]: {
            "id": a["album_id"],
            "artist": a["artist"],
            "album": a["album"],
            "requester": a.get("requester"),
            "mean": a.get("mean"),
            "count": a.get("count") or 0,
        }
        for a in payload["albums"]
        if a.get("slug")
    }
