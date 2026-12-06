"""All club statistics, computed from parsed albums and reviews.

Pure Python standard library: no Workers imports, no pandas. Everything is
joined on ``album_id`` and kept at full precision until :func:`build_payload`
rounds the final output.

Conventions:

* "Self" scores are a listener's scores on albums they requested. They count
  toward what a listener *gave*, but never toward what a requester
  *received* (requester leaderboard, avg received, the received breakdown).
* Ties are kept: "favorite album", "top album", superlatives etc. return
  every tied entry, never an arbitrary first one.
* ``None`` means "no data" (no overlap, a single score for a std dev,
  the diagonal of the deviation matrix). It is never replaced with 0.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sheet_parser import Album, ClubData, Review

import predict
from albumfacts import LENGTH_BANDS, POPULARITY_BANDS
from popularity import band as popularity_band

SCORE_MAX = 100  # top of the scoring scale; "perfect" scores equal this
SCORE_MIN = 0
ROUND_DIGITS = 2
TOP_N = 25
BOTTOM_N = 10
SPREAD_N = 10
HOT_TAKES_N = 10
ACTIVE_WINDOW = 10  # members who scored or picked none of the last this-many albums count as inactive
GENRE_MIN_ALBUMS = 3  # genres with fewer albums fold into "Other" in charts
GENRE_MAX = 7  # at most this many named genres in charts (+ "Other")
JOIN_RUN = 3  # a member joined at the first of this many heard albums in a row they scored
GENRE_MIN_REVIEWS = 3  # a listener's favorite genre needs this many of their scores
OTHER = "Other"
WORLD_MIN_VOTES = 5  # MusicBrainz ratings with fewer votes are too noisy to compare
WORLD_MIN_SHARED = 8  # albums needed before a correlation means anything
WORLD_GAPS_N = 8
# Band definitions live in src/albumfacts.py, shared with the Worker's live lookup.
DEEP_CUT_BELOW = POPULARITY_BANDS[1][0]  # "deep cuts" in the picker stats
UNKNOWN = "Unknown"
SHARED_TRACK_MIN = 2  # an album page calls out a track this many members named


# --------------------------------------------------------------------------
# Small numeric helpers
# --------------------------------------------------------------------------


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


def trend_line(xs: Sequence[float], ys: Sequence[float], fit_xs: Sequence[float] | None = None) -> dict[str, Any] | None:
    """The least-squares line through the points, as its two ends for a chart.

    ``fit_xs`` is what the line is fit on when the chart's axis is a
    transform of ``xs`` (log listeners on a log axis); the ends are given in
    ``xs`` units. None with fewer than 3 points or no spread."""
    fx = list(fit_xs if fit_xs is not None else xs)
    if len(fx) != len(ys) or len(fx) < 3:
        return None
    mx, my = _fmean(fx), _fmean(ys)
    sxx = sum((x - mx) ** 2 for x in fx)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(fx, ys)) / sxx
    lo, hi = min(range(len(fx)), key=fx.__getitem__), max(range(len(fx)), key=fx.__getitem__)
    at = lambda i: my + slope * (fx[i] - mx)  # noqa: E731
    return {"x": [xs[lo], xs[hi]], "y": [at(lo), at(hi)]}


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


def round_floats(obj: Any, digits: int = ROUND_DIGITS) -> Any:
    """Round every float in a nested structure (for serialization only)."""
    t = type(obj)
    if t is float:
        return round(obj, digits)
    if t is dict:
        return {k: round_floats(v, digits) for k, v in obj.items()}
    if t is list or t is tuple:
        if obj and all(type(v) in _SCALARS for v in obj):
            return [round(v, digits) if type(v) is float else v for v in obj]
        return [round_floats(v, digits) for v in obj]
    return obj


_SCALARS = (float, int, str, bool, type(None))


# --------------------------------------------------------------------------
# Indexes
# --------------------------------------------------------------------------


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


# --------------------------------------------------------------------------
# Albums
# --------------------------------------------------------------------------


def album_stats(data: ClubData) -> list[dict[str, Any]]:
    """Metadata plus score aggregates for every album, in sheet order."""
    idx = _index(data)
    return [_album_row(idx, a) for a in data.albums]


def _album_row(idx: _Index, a: Album) -> dict[str, Any]:
    scores = [r.score for r in idx.by_album.get(a.album_id, [])]
    return {
        "album_id": a.album_id,
        "artist": a.artist,
        "album": a.album,
        "requester": a.requester,
        "date": a.date,
        "release_year": a.release_year,
        "decade": a.decade,
        "genre": a.genres[0] if a.genres else None,
        "genres": list(a.genres),
        "genre_shares": dict(a.genre_shares),
        "genre_names": list(a.genre_names),
        "subgenres": list(a.subgenres),
        "fans": a.fans,
        "popularity": a.popularity,
        "popularity_sources": {name: dict(state) for name, state in a.popularity_sources.items()},
        "duration": a.duration,
        "track_count": a.track_count,
        "community": a.community,
        "community_votes": a.community_votes,
        "world_checked": a.world_checked,
        "count": len(scores),
        "mean": mean(scores),
        "median": median(scores),
        "stdev": stdev(scores),
        "min": min(scores) if scores else None,
        "max": max(scores) if scores else None,
    }


def leaderboards(rows: Iterable[dict[str, Any]]) -> dict[str, list[int]]:
    """Album ids for the top/bottom/divisive/unanimous lists."""
    scored = [r for r in rows if r["count"] > 0]
    multi = [r for r in scored if r["count"] >= 2]
    by_mean_desc = sorted(scored, key=lambda r: (-r["mean"], r["album_id"]))
    by_mean_asc = sorted(scored, key=lambda r: (r["mean"], r["album_id"]))
    divisive = sorted(multi, key=lambda r: (-r["stdev"], -r["mean"], r["album_id"]))
    unanimous = sorted(multi, key=lambda r: (r["stdev"], -r["mean"], r["album_id"]))
    ids = lambda rs, n: [r["album_id"] for r in rs[:n]]  # noqa: E731
    return {
        "top": ids(by_mean_desc, TOP_N),
        "bottom": ids(by_mean_asc, BOTTOM_N),
        "most_divisive": ids(divisive, SPREAD_N),
        "most_unanimous": ids(unanimous, SPREAD_N),
    }


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------


def overview(data: ClubData, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    idx = _index(data)
    rows = rows if rows is not None else album_stats(data)
    scores = [r.score for r in idx.reviews]
    means = {str(r["album_id"]): r["mean"] for r in rows if r["count"] > 0}
    return {
        "album_count": len(data.albums),
        "review_count": len(scores),
        "listener_count": len(idx.listeners),
        "mean": mean(scores),
        "median": median(scores),
        "stdev": stdev(scores),
        "max_score_count": sum(1 for s in scores if s == SCORE_MAX),
        "zero_score_count": sum(1 for s in scores if s == SCORE_MIN),
        "top_album_ids": [int(k) for k in _argbest(means, highest=True)],
        "bottom_album_ids": [int(k) for k in _argbest(means, highest=False)],
        "scores": scores,
    }


# --------------------------------------------------------------------------
# Tracks
# --------------------------------------------------------------------------


def _rank(value: float, values: list[float]) -> float:
    """Where ``value`` sits among ``values`` (which include it), 0 to 1.

    The lowest value is 0 and the highest 1; tied values share the middle of
    the places they cover. With only one value it gets 0.5.
    """
    if len(values) < 2:
        return 0.5
    below = sum(1 for v in values if v < value)
    equal = sum(1 for v in values if v == value)
    return (below + (equal - 1) / 2) / (len(values) - 1)


def track_counts(data: ClubData) -> dict[str, list[dict[str, Any]]]:
    """Favorite / least favorite tracks, ranked by a score that weighs each pick.

    A pick is weighted by where its album's club average ranks among every
    album's (:func:`_rank`): 1 for the club's top album, 0 for its bottom one.
    A favorite adds that rank, a least favorite subtracts 1 minus it. So the
    best song on an album the club loved counts for a lot, the best song on
    one it panned barely counts, and the reverse for least favorites. Both
    lists carry the same net score; ``favorite`` is ordered best first and
    ``least_favorite`` worst first.
    """
    idx = _index(data)
    album_mean = {aid: mean([r.score for r in rs]) for aid, rs in idx.by_album.items() if rs}
    all_means = list(album_mean.values())
    club_rank = {aid: _rank(m, all_means) for aid, m in album_mean.items()}
    picks: dict[tuple[int, str], dict[str, list[str]]] = defaultdict(lambda: {"fav": [], "least": []})
    score: dict[tuple[int, str], float] = defaultdict(float)
    for r in idx.reviews:
        liked = club_rank[r.album_id]
        if r.favorite_track:
            key = (r.album_id, r.favorite_track)
            picks[key]["fav"].append(r.listener)
            score[key] += liked
        if r.least_favorite_track:
            key = (r.album_id, r.least_favorite_track)
            picks[key]["least"].append(r.listener)
            score[key] -= 1 - liked

    def rows(side: str) -> list[dict[str, Any]]:
        out = []
        for (aid, track), who in picks.items():
            if not who[side]:
                continue
            out.append({
                "album_id": aid,
                "track": track,
                "score": round(score[(aid, track)], 2),
                "count": len(who[side]),
                "listeners": sorted(who[side]),
                "favorite_count": len(who["fav"]),
                "least_favorite_count": len(who["least"]),
            })
        best_first = side == "fav"
        return sorted(out, key=lambda t: (-t["score"] if best_first else t["score"], -t["count"], t["album_id"], t["track"]))

    return {"favorite": rows("fav"), "least_favorite": rows("least")}


# --------------------------------------------------------------------------
# Listener x requester
# --------------------------------------------------------------------------


def listener_requester_matrix(data: ClubData) -> dict[str, dict[str, float | None]]:
    """matrix[listener][requester] = listener's mean score on that requester's picks.

    The diagonal (a listener scoring their own picks) is included as data;
    summary stats elsewhere exclude it.
    """
    idx = _index(data)
    cells: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in idx.reviews:
        req = idx.requester_of(r.album_id)
        if req:
            cells[r.listener][req].append(r.score)
    return {
        lst: {req: mean(cells[lst][req]) for req in idx.requesters}
        for lst in idx.listeners
    }


# --------------------------------------------------------------------------
# Deviation (pairwise RMSE)
# --------------------------------------------------------------------------


def deviation_matrix(data: ClubData) -> dict[str, Any]:
    """Pairwise RMSE between listeners over the albums both scored.

    ``matrix[a][b]`` is None on the diagonal and where a and b share no
    albums. ``average[b]`` is the mean of b's column over real values only.
    """
    idx = _index(data)
    by_listener = {l: {r.album_id: r.score for r in idx.by_listener[l]} for l in idx.listeners}
    matrix: dict[str, dict[str, float | None]] = {}
    overlap: dict[str, dict[str, int]] = {}
    for a in idx.listeners:
        matrix[a], overlap[a] = {}, {}
        for b in idx.listeners:
            common = by_listener[a].keys() & by_listener[b].keys()
            overlap[a][b] = len(common)
            if a == b or not common:
                matrix[a][b] = None
                continue
            sq = [(by_listener[a][k] - by_listener[b][k]) ** 2 for k in common]
            matrix[a][b] = math.sqrt(_fmean(sq))
    average = {
        b: mean([matrix[a][b] for a in idx.listeners if matrix[a][b] is not None])
        for b in idx.listeners
    }
    return {"matrix": matrix, "average": average, "overlap": overlap}


# --------------------------------------------------------------------------
# Listener profiles
# --------------------------------------------------------------------------


def listener_profiles(
    data: ClubData,
    matrix: dict[str, dict[str, float | None]] | None = None,
    deviation: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    idx = _index(data)
    matrix = matrix if matrix is not None else listener_requester_matrix(data)
    deviation = deviation if deviation is not None else deviation_matrix(data)
    profiles: dict[str, dict[str, Any]] = {}
    for lst in idx.listeners:
        given = idx.by_listener[lst]
        given_scores = [r.score for r in given]
        by_album = {str(r.album_id): r.score for r in given}
        received = [
            r
            for a in idx.by_requester.get(lst, [])
            for r in idx.by_album.get(a.album_id, [])
            if r.listener != lst
        ]
        received_by: dict[str, list[float]] = defaultdict(list)
        for r in received:
            received_by[r.listener].append(r.score)
        joined, owed = makeups(idx, lst)
        profiles[lst] = {
            "review_count": len(given_scores),
            "avg_given": mean(given_scores),
            "median_given": median(given_scores),
            "stdev_given": stdev(given_scores),
            "favorite_album_ids": [int(k) for k in _argbest(by_album, highest=True)],
            "least_favorite_album_ids": [int(k) for k in _argbest(by_album, highest=False)],
            "requested_album_ids": [a.album_id for a in idx.by_requester.get(lst, [])],
            "joined_album_id": joined,
            "makeup_album_ids": owed,
            "avg_received": mean([r.score for r in received]),
            "received_count": len(received),
            "given_by_requester": dict(matrix.get(lst, {})),
            "received_by_listener": {
                other: mean(received_by[other]) for other in idx.listeners if other != lst
            },
            "deviation": {
                other: v for other, v in deviation["matrix"].get(lst, {}).items() if other != lst
            },
        }
    return profiles


def makeups(idx: "_Index", listener: str) -> tuple[int | None, list[int]]:
    """(the album a member joined at, the albums they've missed since).

    Only albums someone has scored count (not the upcoming pick). A member
    joined at the first of JOIN_RUN heard albums in a row they scored, so a
    late joiner's catch-up scores on old albums (Aug's #1 and #18) don't
    make everything before their real start owed; with no such run, at
    their first score. Makeups are the heard albums from there on that they
    haven't scored, oldest first, inactive members included.
    """
    heard = sorted(aid for aid in idx.albums if idx.by_album.get(aid))
    scored = {r.album_id for r in idx.by_listener.get(listener, [])}
    marks = [aid in scored for aid in heard]
    start = next((i for i in range(len(heard)) if marks[i:i + JOIN_RUN] == [True] * JOIN_RUN), None)
    if start is None:
        start = next((i for i, m in enumerate(marks) if m), None)
    if start is None:
        return None, []
    return heard[start], [aid for aid in heard[start:] if aid not in scored]


# --------------------------------------------------------------------------
# Stats page
# --------------------------------------------------------------------------


def superlatives(profiles: dict[str, dict[str, Any]], inactive: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
    active = {l: p for l, p in profiles.items() if p["review_count"] > 0}
    avg = {l: p["avg_given"] for l, p in active.items()}
    spread = {l: p["stdev_given"] for l, p in active.items() if p["stdev_given"] is not None}
    count = {l: float(p["review_count"]) for l, p in active.items()}
    inactive = None if inactive is None else list(inactive)

    def pick(values: dict[str, float], highest: bool) -> dict[str, Any]:
        return _pick(values, highest=highest, inactive=inactive)

    return {
        "harshest": pick(avg, highest=False),
        "most_generous": pick(avg, highest=True),
        "most_consistent": pick(spread, highest=False),
        "most_volatile": pick(spread, highest=True),
        "most_active": pick(count, highest=True),
    }


def requester_leaderboard(data: ClubData) -> list[dict[str, Any]]:
    """How each requester's picks were received, excluding their own scores."""
    idx = _index(data)
    out = []
    for req in idx.requesters:
        picks = idx.by_requester.get(req, [])
        pick_means: dict[str, float] = {}
        all_scores: list[float] = []
        for a in picks:
            others = [r.score for r in idx.by_album.get(a.album_id, []) if r.listener != req]
            all_scores.extend(others)
            if others:
                pick_means[str(a.album_id)] = _fmean(others)
        out.append(
            {
                "requester": req,
                "picks": len(picks),
                "review_count": len(all_scores),
                "avg_reception": mean(list(pick_means.values())),
                "avg_score": mean(all_scores),
                "best_album_ids": [int(k) for k in _argbest(pick_means, highest=True)],
                "worst_album_ids": [int(k) for k in _argbest(pick_means, highest=False)],
            }
        )
    return sorted(
        out,
        key=lambda r: (r["avg_reception"] is None, -(r["avg_reception"] or 0), r["requester"]),
    )


def decade_breakdown(data: ClubData, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    idx = _index(data)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r["decade"]:
            groups[r["decade"]].append(r)
    out = []
    for dec, members in groups.items():
        scores = [rv.score for m in members for rv in idx.by_album.get(m["album_id"], [])]
        years = [m["release_year"] for m in members if m["release_year"] is not None]
        means = {str(m["album_id"]): m["mean"] for m in members if m["mean"] is not None}
        out.append(
            {
                "decade": dec,
                "album_count": len(members),
                "review_count": len(scores),
                "mean": mean(scores),
                "album_mean": mean(list(means.values())),
                # by club average; ties all listed, like the genre table's
                "best_album_ids": [int(k) for k in _argbest(means, highest=True)],
                "worst_album_ids": [int(k) for k in _argbest(means, highest=False)],
                "_sort": min(years) if years else _decade_sort_key(dec),
            }
        )
    out.sort(key=lambda d: (d["_sort"], d["decade"]))
    for d in out:
        del d["_sort"]
    return out


def _decade_sort_key(decade: str) -> int:
    digits = "".join(ch for ch in decade if ch.isdigit())
    if not digits:
        return 10**6
    n = int(digits)
    if n < 100:  # "60s" -> 1960, "00s" -> 2000, "20s" -> 2020
        n += 1900 if n >= 30 else 2000
    return n


def year_correlation(rows: list[dict[str, Any]]) -> dict[str, Any]:
    points = [
        {"album_id": r["album_id"], "release_year": r["release_year"], "mean": r["mean"]}
        for r in rows
        if r["release_year"] is not None and r["mean"] is not None
    ]
    return {
        "pearson_r": pearson([p["release_year"] for p in points], [p["mean"] for p in points]),
        "trend": trend_line([p["release_year"] for p in points], [p["mean"] for p in points]),
        "points": points,
    }


def timeline(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reviewed albums in date order with a running count. Undated albums
    and ones nobody has scored yet (the upcoming pick) are left out."""
    dated = [r for r in rows if r["date"] and _is_iso_date(r["date"]) and r["mean"] is not None]
    dated.sort(key=lambda r: (r["date"], r["album_id"]))
    return [
        {"date": r["date"], "album_id": r["album_id"], "mean": r["mean"], "cumulative": i}
        for i, r in enumerate(dated, start=1)
    ]


def _is_iso_date(value: str) -> bool:
    return len(value) == 10 and value[4] == "-" and value[7] == "-"


def hot_takes(data: ClubData, n: int = HOT_TAKES_N) -> list[dict[str, Any]]:
    """Single scores furthest from the rest of the club on that album.

    ``club_avg`` is the mean of the *other* listeners' scores, so a take
    isn't diluted by itself; albums with only one reviewer are skipped.
    """
    idx = _index(data)
    takes = []
    for r in idx.reviews:
        others = [o.score for o in idx.by_album[r.album_id] if o.listener != r.listener]
        if not others:
            continue
        club_avg = _fmean(others)
        takes.append(
            {
                "album_id": r.album_id,
                "listener": r.listener,
                "score": r.score,
                "club_avg": club_avg,
                "delta": r.score - club_avg,
            }
        )
    takes.sort(key=lambda t: (-abs(t["delta"]), t["album_id"], t["listener"]))
    return takes[:n]


# --------------------------------------------------------------------------
# Payload
# --------------------------------------------------------------------------


def _wmean(pairs: Iterable[tuple[float, float]]) -> float | None:
    """The mean of (value, weight) pairs; None with no weight."""
    pairs = list(pairs)
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def _add(counts: dict[str, float], key: str, w: float) -> None:
    counts[key] = round(counts.get(key, 0) + w, 4)  # shares are halves and quarters; keep float noise out


def genre_breakdown(data: ClubData, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Genre stats, by each album's primary genre, in fractions.

    An album counts toward each top level by its primary genre's share of it
    (``genre_shares``): a Pop Rock album is half Pop, half Rock, so counts
    can be fractional and every average weighs each album by its share.
    ``genres`` lists every top level with a share (plus "Unknown" for albums
    with none). Charts use ``chart_genres``: the biggest few, with the rest
    folded into "Other" (whose stats are ``other``). Listener tastes exclude
    self-scores, like the other reception stats, since people tend to pick
    (and rate) their own genres.
    """
    idx = _index(data)
    shares = {r["album_id"]: dict(r["genre_shares"]) or {UNKNOWN: 1.0} for r in rows}

    def stats(g: str, ms: list[tuple[dict[str, Any], float]]) -> dict[str, Any]:
        scores = [(rv.score, w) for m, w in ms for rv in idx.by_album.get(m["album_id"], [])]
        means = {str(m["album_id"]): m["mean"] for m, _ in ms if m["mean"] is not None}
        count = round(sum(w for _, w in ms), 4)
        requesters: dict[str, float] = {}
        for m, w in ms:
            if m["requester"]:
                _add(requesters, m["requester"], w)
        return {
            "genre": g,
            "album_count": count,
            "review_count": round(sum(w for _, w in scores), 4),
            "share": count / len(rows) if rows else None,
            "mean": _wmean(scores),
            "album_mean": _wmean((m["mean"], w) for m, w in ms if m["mean"] is not None),
            # how much listeners disagree on a typical album of this genre
            "avg_album_stdev": _wmean((m["stdev"], w) for m, w in ms if m["stdev"] is not None),
            "best_album_ids": [int(k) for k in _argbest(means, highest=True)],
            "worst_album_ids": [int(k) for k in _argbest(means, highest=False)],
            "requesters": requesters,
        }

    members: dict[str, list[tuple[dict[str, Any], float]]] = defaultdict(list)
    for r in rows:
        for g, w in shares[r["album_id"]].items():
            members[g].append((r, w))
    genres = [stats(g, ms) for g, ms in members.items()]
    genres.sort(key=lambda g: (g["genre"] == UNKNOWN, -g["album_count"], g["genre"]))

    named = [
        g["genre"] for g in genres
        if g["genre"] != UNKNOWN and g["album_count"] >= GENRE_MIN_ALBUMS
    ][:GENRE_MAX]
    # Each album's shares of the chart's genres, the rest folded into Other.
    bucket: dict[int, dict[str, float]] = {}
    for aid, sh in shares.items():
        bucket[aid] = {}
        for g, w in sh.items():
            _add(bucket[aid], g if g in named else OTHER, w)
    others = [(r, bucket[r["album_id"]][OTHER]) for r in rows if OTHER in bucket[r["album_id"]]]
    chart_genres = named + ([OTHER] if others else [])

    # Listener tastes: average score per genre bucket, and how far that sits
    # from the listener's own average (so harsh and generous scorers compare).
    tastes: dict[str, dict[str, Any]] = {}
    for lst in idx.listeners:
        given = [r for r in idx.by_listener[lst] if not idx.is_self(r)]
        overall = mean([r.score for r in given])
        by_bucket: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for r in given:
            for g, w in bucket[r.album_id].items():
                by_bucket[g].append((r.score, w))
        weight = {g: round(sum(w for _, w in by_bucket[g]), 4) for g in chart_genres}
        avg = {g: _wmean(by_bucket[g]) for g in chart_genres}
        affinity = {
            g: (avg[g] - overall if avg[g] is not None and overall is not None else None)
            for g in chart_genres
        }
        eligible = {
            g: v for g, v in affinity.items()
            if v is not None and g != OTHER and weight[g] >= GENRE_MIN_REVIEWS
        }
        tastes[lst] = {
            "mean": overall,
            "avg": avg,
            "affinity": affinity,
            "counts": weight,
            # Both need two genres to compare: with one, it's not a preference.
            "favorite": _argbest(eligible, highest=True) if len(eligible) > 1 else [],
            "least_favorite": _argbest(eligible, highest=False) if len(eligible) > 1 else [],
        }

    by_requester: dict[str, dict[str, float]] = {}
    for req in idx.requesters:
        by_requester[req] = {}
        for a in idx.by_requester.get(req, []):
            for g, w in bucket[a.album_id].items():
                _add(by_requester[req], g, w)
    variety = {
        req: float(len({g for a in idx.by_requester.get(req, []) for g in shares[a.album_id]} - {UNKNOWN}))
        for req in idx.requesters
    }
    by_decade: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        if r["decade"]:
            for g, w in bucket[r["album_id"]].items():
                _add(by_decade[r["decade"]], g, w)
    decades = [d["decade"] for d in decade_breakdown(data, rows)]

    ranked = {
        g["genre"]: g for g in genres
        if g["genre"] in named and g["mean"] is not None
    }

    def pick(field: str, highest: bool) -> dict[str, Any]:
        values = {g: v[field] for g, v in ranked.items() if v[field] is not None}
        names = _argbest(values, highest=highest)
        return {"genres": names, "value": values[names[0]] if names else None}

    def pick_requester(values: dict[str, float]) -> dict[str, Any]:
        return _pick(values, highest=True, key="requesters", inactive=idx.inactive)

    # Camps: how many listeners like each genre more than their usual, and how
    # many less (each with GENRE_MIN_REVIEWS of it). The most even split, with
    # at least one each side, splits us into camps; a tie goes to the genre
    # whose leanings sit furthest apart.
    def split_by(listeners: Iterable[str]) -> tuple[dict[str, dict[str, int]], dict[str, Any]]:
        camps, gaps = {}, {}
        for g in named:
            leans = [tastes[l]["affinity"][g] for l in listeners
                     if tastes[l]["affinity"].get(g) is not None and tastes[l]["counts"][g] >= GENRE_MIN_REVIEWS]
            camps[g] = {"more": sum(v > 0 for v in leans), "less": sum(v < 0 for v in leans)}
            gaps[g] = (max(leans) - min(leans)) if leans else 0.0
        even = {g: (min(c["more"], c["less"]), gaps[g]) for g, c in camps.items() if min(c["more"], c["less"]) > 0}
        top = max(even.values(), default=None)
        most = sorted(g for g, v in even.items() if v == top)
        return camps, {"genres": most, **(camps[most[0]] if most else {})}

    camps, most_split = split_by(idx.listeners)
    active_camps, most_split["active"] = split_by([l for l in idx.listeners if l not in set(idx.inactive)])
    for g in genres:
        if g["genre"] in camps:
            g["camps"] = {**camps[g["genre"]], "active": active_camps[g["genre"]]}

    return {
        "genres": genres,
        "chart_genres": chart_genres,
        "other": stats(OTHER, others) if others else None,
        # Each album's biggest chart genre (the first on a tie), for coloring it.
        "album_genre": {str(aid): max(b, key=b.get) for aid, b in bucket.items()},
        "album_shares": {str(aid): b for aid, b in bucket.items()},
        "tastes": tastes,
        "by_requester": by_requester,
        # Distinct top-level genres each requester has picked.
        "variety": variety,
        "by_decade": {d: by_decade[d] for d in decades if d in by_decade},
        "unknown_count": sum(1 for sh in shares.values() if UNKNOWN in sh),
        "superlatives": {
            "most_picked": pick("album_count", highest=True),
            "most_loved": pick("mean", highest=True),
            "least_loved": pick("mean", highest=False),
            "most_divisive": pick("avg_album_stdev", highest=True),
            "most_split": most_split,
            "most_varied_picker": pick_requester(variety),
        },
    }


def world_comparison(data: ClubData, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The club against outside measures: popularity and MusicBrainz ratings.

    Popularity is the 0-100 score from src/popularity.py (where the album
    ranks among the club's picks, from several sources). Community ratings
    count only with WORLD_MIN_VOTES votes. Listener correlations leave out
    their own picks, like the other taste stats.
    """
    idx = _index(data)
    by_id = {r["album_id"]: r for r in rows}
    scored = [r for r in rows if r["mean"] is not None]
    pop = [r for r in scored if r["popularity"] is not None]
    comm = [r for r in scored if r["community"] is not None and r["community_votes"] >= WORLD_MIN_VOTES]
    pop_of = {r["album_id"]: r["popularity"] for r in pop}

    def r_or_none(xs: list[float], ys: list[float]) -> float | None:
        return pearson(xs, ys) if len(xs) >= WORLD_MIN_SHARED else None

    def band_of(value: float) -> str:
        return [label for low, label in POPULARITY_BANDS if value >= low][-1]

    bands = []
    for low, label in POPULARITY_BANDS:
        members = [r for r in pop if band_of(r["popularity"]) == label]
        means = {str(r["album_id"]): r["mean"] for r in members}
        bands.append(
            {
                "label": label,
                "min": low,
                "album_count": len(members),
                "album_mean": mean(list(means.values())),
                "best_album_ids": [int(k) for k in _argbest(means, highest=True)],
            }
        )

    by_pop = sorted(pop, key=lambda r: (r["popularity"], r["album_id"]))
    quarter = max(1, len(by_pop) // 4)
    obscure = {str(r["album_id"]): r["mean"] for r in by_pop[:quarter]}
    famous = {str(r["album_id"]): r["mean"] for r in by_pop[-quarter:]}

    gap = mean([r["mean"] - r["community"] for r in comm])
    rel = sorted(
        (
            {
                "album_id": r["album_id"],
                "club": r["mean"],
                "community": r["community"],
                "votes": r["community_votes"],
                # beyond the usual gap between the club and MusicBrainz raters
                "delta": (r["mean"] - r["community"]) - gap,
            }
            for r in comm
        ),
        key=lambda d: (-d["delta"], d["album_id"]),
    )

    listeners: dict[str, dict[str, Any]] = {}
    for lst in idx.listeners:
        given = [rv for rv in idx.by_listener[lst] if not idx.is_self(rv)]
        p = [(rv.score, pop_of[rv.album_id]) for rv in given if rv.album_id in pop_of]
        c = [
            (rv.score, by_id[rv.album_id]["community"])
            for rv in given
            if by_id[rv.album_id]["community"] is not None
            and by_id[rv.album_id]["community_votes"] >= WORLD_MIN_VOTES
        ]
        listeners[lst] = {
            "popularity_r": r_or_none([x for x, _ in p], [y for _, y in p]),
            "popularity_n": len(p),
            "community_r": r_or_none([x for x, _ in c], [y for _, y in c]),
            "community_n": len(c),
        }

    requesters = []
    for req in idx.requesters:
        values = [a.popularity for a in idx.by_requester.get(req, []) if a.popularity is not None]
        requesters.append(
            {
                "requester": req,
                "picks": len(idx.by_requester.get(req, [])),
                "median_popularity": median(values),
                "deep_cuts": sum(1 for v in values if v < DEEP_CUT_BELOW),
            }
        )
    requesters.sort(key=lambda r: (r["median_popularity"] is None, r["median_popularity"] or 0, r["requester"]))

    def pick(values: dict[str, float], highest: bool, key: str = "listeners") -> dict[str, Any]:
        return _pick(values, highest=highest, key=key, inactive=idx.inactive)

    pop_r = {l: v["popularity_r"] for l, v in listeners.items() if v["popularity_r"] is not None}
    comm_r = {l: v["community_r"] for l, v in listeners.items() if v["community_r"] is not None}
    median_pop = {r["requester"]: r["median_popularity"] for r in requesters if r["median_popularity"] is not None}
    ids = lambda d: [int(k) for k in d]  # noqa: E731

    return {
        "popularity": {
            "album_count": len(pop),
            "pearson_r": r_or_none([r["mean"] for r in pop], [r["popularity"] for r in pop]),
            "trend": trend_line([r["popularity"] for r in pop], [r["mean"] for r in pop]),
            "median": median([r["popularity"] for r in pop]),
            "deep_cut_below": DEEP_CUT_BELOW,
            "bands": bands,
            "hidden_gem_ids": ids(_argbest(obscure, highest=True)),
            "overhyped_ids": ids(_argbest(famous, highest=False)),
            "most_popular_ids": [by_pop[-1]["album_id"]] if by_pop else [],
            "least_popular_ids": [by_pop[0]["album_id"]] if by_pop else [],
        },
        "community": {
            "album_count": len(comm),
            "min_votes": WORLD_MIN_VOTES,
            "pearson_r": r_or_none([r["mean"] for r in comm], [r["community"] for r in comm]),
            "trend": trend_line([r["community"] for r in comm], [r["mean"] for r in comm]),
            "avg_gap": gap,
            "we_loved_more": [d for d in rel if d["delta"] > 0][:WORLD_GAPS_N],
            "world_loved_more": [d for d in rel[::-1] if d["delta"] < 0][:WORLD_GAPS_N],
        },
        "listeners": listeners,
        "requesters": requesters,
        "superlatives": {
            "most_mainstream": pick(pop_r, highest=True),
            "biggest_hipster": pick(pop_r, highest=False),
            "most_in_tune": pick(comm_r, highest=True),
            "most_contrarian": pick(comm_r, highest=False),
            "deepest_digger": pick(median_pop, highest=False, key="requesters"),
            "most_mainstream_picker": pick(median_pop, highest=True, key="requesters"),
        },
    }


# Average track length bands, in minutes.
TRACK_LENGTH_BANDS = ((0, "Under 3 min"), (3, "3–4 min"), (4, "4–5 min"), (5, "Over 5 min"))


def _minutes_breakdown(data: ClubData, rows: list[dict[str, Any]], minutes: dict[int, float],
                       bands_of: tuple[tuple[float, str], ...]) -> dict[str, Any]:
    """Scores against a length in minutes per album: bands, the club's lean,
    each listener's, and the extremes. Shared by album and track length."""
    idx = _index(data)
    scored = [r for r in rows if r["album_id"] in minutes and r["mean"] is not None]

    def band_of(m: float) -> str:
        return [label for low, label in bands_of if m >= low][-1]

    bands = []
    for low, label in bands_of:
        members = [r for r in scored if band_of(minutes[r["album_id"]]) == label]
        bands.append({"label": label, "album_count": len(members), "album_mean": mean([r["mean"] for r in members])})

    listeners = {}
    for lst in idx.listeners:
        pts = [(rv.score, minutes[rv.album_id]) for rv in idx.by_listener[lst]
               if rv.album_id in minutes and not idx.is_self(rv)]
        listeners[lst] = {
            "r": pearson([x for x, _ in pts], [y for _, y in pts]) if len(pts) >= WORLD_MIN_SHARED else None,
            "n": len(pts),
        }
    by_r = {l: v["r"] for l, v in listeners.items() if v["r"] is not None}

    def pick(highest: bool) -> dict[str, Any]:
        return _pick(by_r, highest=highest, inactive=idx.inactive)

    keyed = {str(aid): m for aid, m in minutes.items()}
    return {
        "album_count": len(minutes),
        "median_minutes": median(list(minutes.values())),
        "longest_ids": [int(k) for k in _argbest(keyed, highest=True)],
        "shortest_ids": [int(k) for k in _argbest(keyed, highest=False)],
        "pearson_r": pearson([r["mean"] for r in scored], [minutes[r["album_id"]] for r in scored])
        if len(scored) >= WORLD_MIN_SHARED else None,
        "trend": trend_line([minutes[r["album_id"]] for r in scored], [r["mean"] for r in scored]),
        "bands": bands,
        "listeners": listeners,
        "superlatives": {"likes_them_long": pick(True), "likes_them_short": pick(False)},
    }


def length_breakdown(data: ClubData, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Album running times (from Deezer) against club scores."""
    timed = [r for r in rows if r["duration"]]
    minutes = {r["album_id"]: r["duration"] / 60 for r in timed}
    tracks = [r["track_count"] for r in timed if r["track_count"]]
    return {
        **_minutes_breakdown(data, rows, minutes, LENGTH_BANDS),
        "total_hours": sum(minutes.values()) / 60,
        "avg_tracks": mean([float(t) for t in tracks]),
    }


def track_length_breakdown(data: ClubData, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Average track length (running time over track count) against club
    scores, and whether newer albums have shorter tracks."""
    minutes = {r["album_id"]: r["duration"] / 60 / r["track_count"] for r in rows if r["duration"] and r["track_count"]}
    dated = [r for r in rows if r["album_id"] in minutes and r["release_year"]]
    years, lengths = [r["release_year"] for r in dated], [minutes[r["album_id"]] for r in dated]
    return {
        **_minutes_breakdown(data, rows, minutes, TRACK_LENGTH_BANDS),
        "year_r": pearson(years, lengths) if len(dated) >= WORLD_MIN_SHARED else None,
    }


# --------------------------------------------------------------------------
# Album pages
# --------------------------------------------------------------------------


def album_pages(data: ClubData, guesses: Iterable[Mapping[str, Any]] = ()) -> dict[str, dict[str, Any]]:
    """What each album's own page shows, keyed by album id (as a string).

    ``rank`` is the album's place by club average (1 is the best; ties
    share a place) among ``ranked`` scored albums. Each review carries the
    member's tracks, their usual score (mean over all their scores) and,
    from ``guesses`` (the model's backtest, which never saw the album), what
    it guessed they'd give. ``shared`` lists tracks that more than one
    member named, favorite or least favorite.
    """
    idx = _index(data)
    guessed = {(g["album_id"], g["listener"]): g["predicted"] for g in guesses}
    usual = {lst: mean([r.score for r in rs]) for lst, rs in idx.by_listener.items()}
    means = {aid: mean([r.score for r in rs]) for aid, rs in idx.by_album.items() if rs}
    ordered = sorted(means.values(), reverse=True)
    pages: dict[str, dict[str, Any]] = {}
    for a in data.albums:
        rs = idx.by_album.get(a.album_id, [])
        reviews = sorted(
            (
                {
                    "listener": r.listener,
                    "score": r.score,
                    "favorite_track": r.favorite_track,
                    "least_favorite_track": r.least_favorite_track,
                    "usual": usual[r.listener],
                    "vs_usual": r.score - usual[r.listener],
                    "predicted": guessed.get((a.album_id, r.listener)),
                }
                for r in rs
            ),
            key=lambda r: (-r["score"], r["listener"]),
        )
        shared = []
        for side, field_ in (("favorite", "favorite_track"), ("least_favorite", "least_favorite_track")):
            who: dict[str, list[str]] = defaultdict(list)
            for r in reviews:
                if r[field_]:
                    who[r[field_]].append(r["listener"])
            shared += [
                {"side": side, "track": t, "listeners": sorted(ls)}
                for t, ls in sorted(who.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                if len(ls) >= SHARED_TRACK_MIN
            ]
        guessed_reviews = [r for r in reviews if r["predicted"] is not None]
        m = means.get(a.album_id)
        pages[str(a.album_id)] = {
            "rank": ordered.index(m) + 1 if m is not None else None,
            "ranked": len(ordered),
            "reviews": reviews,
            # What the model guessed for the members it predicts, and what those members gave.
            "predicted_mean": mean([r["predicted"] for r in guessed_reviews]),
            "predicted_actual_mean": mean([r["score"] for r in guessed_reviews]),
            "predicted_count": len(guessed_reviews),
            "shared": shared,
            "popularity_band": popularity_band(a.popularity) if a.popularity is not None else None,
        }
    return pages


def build_payload(data: ClubData) -> dict[str, Any]:
    """Everything the frontend needs, as one JSON-ready dict."""
    rows = album_stats(data)
    matrix = listener_requester_matrix(data)
    deviation = deviation_matrix(data)
    profiles = listener_profiles(data, matrix=matrix, deviation=deviation)
    idx = _index(data)
    preds = predict.predictions(data)
    guesses = preds.pop("backtest")
    payload = {
        "score_scale": {"min": SCORE_MIN, "max": SCORE_MAX},
        "listeners": idx.listeners,
        "inactive_listeners": idx.inactive,
        "active_window": ACTIVE_WINDOW,
        "requesters": idx.requesters,
        "overview": overview(data, rows),
        "albums": rows,
        "leaderboards": leaderboards(rows),
        "tracks": track_counts(data),
        "listener_requester": matrix,
        "deviation": deviation,
        "profiles": profiles,
        "stats": {
            "superlatives": superlatives(profiles, idx.inactive),
            "requesters": requester_leaderboard(data),
            "decades": decade_breakdown(data, rows),
            "year_correlation": year_correlation(rows),
            "timeline": timeline(rows),
            "hot_takes": hot_takes(data),
        },
        "genres": genre_breakdown(data, rows),
        "world": world_comparison(data, rows),
        "length": length_breakdown(data, rows),
        "track_length": track_length_breakdown(data, rows),
        "predictions": preds,
        "album_pages": album_pages(data, guesses),
    }
    return round_floats(payload)
