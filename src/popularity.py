"""Popularity: any number of outside sources, one 0-100 score.

Each source (ListenBrainz listeners, Deezer streams, ...) gives an album a
raw number on its own scale. To combine them, each raw number becomes the
album's percentile among the club's albums for that source, the percentiles
are averaged (weighted), and that average becomes a percentile again, so the
final score is "where this album ranks among our picks": 50 is a typical
pick, and the four bands split the club's albums into quarters.

The *scale* holds everything needed to score a new album the same way:
the weights and each source's sorted club values. The pipeline builds it
(pipeline/pop_sources.py, which also says which sources there are); the
Worker reads it from KV to score albums looked up live. Nothing here knows
which sources exist. Plain Python, tested without the runtime.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Any, Mapping

# (lowest score, label): quarters of the club's albums.
POPULARITY_BANDS = (
    (0, "Deep cuts"),
    (25, "Under the radar"),
    (50, "Well known"),
    (75, "Massive"),
)
DEEP_CUT_BELOW = POPULARITY_BANDS[1][0]

Scale = Mapping[str, Any]  # {"weights": {source: w}, "sources": {source: [sorted values]}, "combined": [sorted]}


def percentile(value: float, sorted_values: list[float]) -> float:
    """Share of ``sorted_values`` below ``value`` (ties count half), 0-100."""
    if not sorted_values:
        raise ValueError("no values to rank against")
    below = bisect_left(sorted_values, value)
    equal = bisect_right(sorted_values, value) - below
    return 100 * (below + equal / 2) / len(sorted_values)


def combined(raw: Mapping[str, float | None], scale: Scale) -> float | None:
    """Weighted mean of the album's percentile in each source it has."""
    parts = [
        (w, percentile(raw[name], scale["sources"][name]))
        for name, w in scale["weights"].items()
        if w > 0 and raw.get(name) is not None and scale["sources"].get(name)
    ]
    if not parts:
        return None
    return sum(w * p for w, p in parts) / sum(w for w, _ in parts)


def score(raw: Mapping[str, float | None], scale: Scale | None) -> float | None:
    """The album's popularity, 0-100, or None when no source knows it."""
    if not scale or not scale.get("combined"):
        return None
    c = combined(raw, scale)
    return None if c is None else percentile(c, scale["combined"])


def build_scale(raws: list[Mapping[str, float | None]], weights: Mapping[str, float]) -> dict[str, Any]:
    """The scale for a set of albums (one ``{source: raw}`` per album)."""
    scale: dict[str, Any] = {
        "weights": dict(weights),
        "sources": {name: sorted(r[name] for r in raws if r.get(name) is not None) for name in weights},
        "combined": [],
    }
    scale["combined"] = sorted(c for c in (combined(r, scale) for r in raws) if c is not None)
    return scale


def band(value: float) -> str:
    return [label for low, label in POPULARITY_BANDS if value >= low][-1]
