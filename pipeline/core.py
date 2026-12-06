"""What every stats module shares: the score scale, the small numeric
helpers, and the index of albums and reviews.

Kept apart from :mod:`analytics` so other stats modules (:mod:`predict`,
:mod:`genre_stats`) can import it at the top without an import loop.
Standard library only.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from sheet_parser import Album, ClubData, Review

SCORE_MAX = 100  # top of the scoring scale; "perfect" scores equal this
SCORE_MIN = 0
ACTIVE_WINDOW = 10  # members who scored or picked none of the last this-many albums count as inactive


# Plain float arithmetic: the statistics module's exact-fraction stdev is
# several times slower, and CPU time is the budget that matters here.


def mean(values: Sequence[float]) -> float | None:
    return math.fsum(values) / len(values) if values else None


def median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def stdev(values: Sequence[float]) -> float | None:
    """Sample standard deviation; None with fewer than two values."""
    n = len(values)
    if n < 2:
        return None
    m = math.fsum(values) / n
    return math.sqrt(math.fsum((v - m) ** 2 for v in values) / (n - 1))


def _fmean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mx, my = _fmean(xs), _fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy)



def _argbest(items: dict[str, float], *, highest: bool) -> list[str]:
    """All keys tied for the highest (or lowest) value."""
    if not items:
        return []
    best = max(items.values()) if highest else min(items.values())
    return sorted(k for k, v in items.items() if v == best)


def _pick(values: dict[str, float], *, highest: bool, key: str = "listeners", inactive: Iterable[str] | None = None) -> dict[str, Any]:
    """The names tied for best and their value. With `inactive`, also the
    winner among everyone else under "active", for the site's active-only view."""
    names = _argbest(values, highest=highest)
    out: dict[str, Any] = {key: names, "value": values[names[0]] if names else None}
    if inactive is not None:
        out["active"] = _pick({k: v for k, v in values.items() if k not in set(inactive)}, highest=highest, key=key)
    return out


def _index(data: ClubData) -> "_Index":
    """The (memoized) index for this ClubData."""
    idx = data.__dict__.get("_index")
    if idx is None:
        idx = data.__dict__["_index"] = _Index(data)
    return idx


class _Index:
    def __init__(self, data: ClubData):
        self.albums: dict[int, Album] = {a.album_id: a for a in data.albums}
        self.reviews = [r for r in data.reviews if r.album_id in self.albums]
        self.by_album: dict[int, list[Review]] = defaultdict(list)
        self.by_listener: dict[str, list[Review]] = defaultdict(list)
        for r in self.reviews:
            self.by_album[r.album_id].append(r)
            self.by_listener[r.listener].append(r)
        # Listeners in sheet order, then anyone who only shows up in reviews.
        seen = dict.fromkeys(data.listeners)
        for r in self.reviews:
            seen.setdefault(r.listener)
        self.listeners: list[str] = list(seen)
        self.by_requester: dict[str, list[Album]] = defaultdict(list)
        for a in data.albums:
            if a.requester:
                self.by_requester[a.requester].append(a)
        self.requesters: list[str] = sorted(
            {a.requester for a in data.albums if a.requester},
            key=lambda n: (self.listeners.index(n) if n in self.listeners else len(self.listeners), n),
        )
        # Members who neither scored nor picked any of the latest albums
        # (the upcoming pick included).
        recent = sorted(self.albums)[-ACTIVE_WINDOW:]
        seen_lately = {self.albums[aid].requester for aid in recent}
        seen_lately.update(r.listener for aid in recent for r in self.by_album[aid])
        self.inactive: list[str] = [l for l in self.listeners if l not in seen_lately]

    def requester_of(self, album_id: int) -> str | None:
        return self.albums[album_id].requester

    def is_self(self, r: Review) -> bool:
        return self.requester_of(r.album_id) == r.listener
