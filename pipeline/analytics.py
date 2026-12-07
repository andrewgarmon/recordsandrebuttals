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
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from itertools import count
from typing import Any

import core
import predict
from albumfacts import LENGTH_BANDS, POPULARITY_BANDS, band
from core import (  # noqa: F401  (re-exported: tests and older callers use analytics.mean etc.)
    SCORE_MAX,
    SCORE_MIN,
    _argbest,
    _fmean,
    _index,
    _Index,
    _pick,
    mean,
    median,
    pearson,
    stdev,
)
from genre_stats import genre_breakdown
from sheet_parser import Album, ClubData

ROUND_DIGITS = 2
TOP_N = 25
BOTTOM_N = 10
SPREAD_N = 10
HOT_TAKES_N = 10
PROFILE_TAKES_N = 3  # hottest takes on each listener's page
HIST_WIDTH = 5  # points per bar in the score histograms
JOIN_RUN = 3  # a member joined at the first of this many heard albums in a row they scored
WORLD_MIN_VOTES = 5  # MusicBrainz ratings with fewer votes are too noisy to compare
WORLD_MIN_SHARED = 8  # albums needed before a correlation means anything
WORLD_GAPS_N = 8
# Band definitions live in src/albumfacts.py, shared with the Worker's live lookup.
DEEP_CUT_BELOW = POPULARITY_BANDS[1][0]  # "deep cuts" in the picker stats
SHARED_TRACK_MIN = 2  # an album page calls out a track this many members named


# --------------------------------------------------------------------------
# Small numeric helpers
# --------------------------------------------------------------------------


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


# --------------------------------------------------------------------------
# Albums
# --------------------------------------------------------------------------


def album_stats(data: ClubData) -> list[dict[str, Any]]:
    """Metadata plus score aggregates for every album, in sheet order."""
    idx = _index(data)
    slugs = album_slugs(data.albums)
    return [{**_album_row(idx, a), "slug": slugs[a.album_id]} for a in data.albums]


def _slugify(text: str) -> str:
    """"The New Abnormal" -> "the-new-abnormal"; accents fold to ASCII."""
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")


def album_slugs(albums: Iterable[Album]) -> dict[int, str]:
    """Each album's name in its page address (/album/<slug>): its title.

    In sheet order, so an album keeps its address when later ones arrive: a
    later album whose title is taken gets its artist in front
    ("the-strokes-the-new-abnormal"), then a number. All-digit titles
    ("1989") also get the artist, since /album/<number> is the old address
    by album number. A title with no letters or digits falls back to
    "album-<id>".
    """
    out: dict[int, str] = {}
    taken: set[str] = set()
    for a in albums:
        title = _slugify(a.album)
        both = "-".join(p for p in (_slugify(a.artist), title) if p)
        candidates = [c for c in (title, both) if c and not c.isdigit()] or [f"album-{a.album_id}"]
        slug = next((c for c in candidates if c not in taken), None) or next(
            s for n in count(2) if (s := f"{candidates[-1]}-{n}") not in taken)
        taken.add(slug)
        out[a.album_id] = slug
    return out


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
        "popularity": a.popularity,
        "popularity_sources": {name: dict(state) for name, state in a.popularity_sources.items()},
        "duration": a.duration,
        "track_count": a.track_count,
        "community": a.community,
        "community_votes": a.community_votes,
        "world_checked": a.world_checked,
        "listen": dict(a.listen) if a.listen else None,
        "listen_checked": a.listen_checked,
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


def overview(data: ClubData) -> dict[str, Any]:
    idx = _index(data)
    scores = [r.score for r in idx.reviews]
    return {
        "album_count": len(data.albums),
        "review_count": len(scores),
        "listener_count": len(idx.listeners),
        "mean": mean(scores),
        "median": median(scores),
        "stdev": stdev(scores),
        "max_score_count": sum(1 for s in scores if s == SCORE_MAX),
        "zero_score_count": sum(1 for s in scores if s == SCORE_MIN),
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
    takes = _all_takes(idx)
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
        mine = [t for t in takes if t["listener"] == lst][:PROFILE_TAKES_N]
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
            # Scores they gave (own picks included) and scores their picks got from others.
            "given_histogram": score_histogram(given_scores),
            "received_histogram": score_histogram(r.score for r in received),
            "hot_takes": mine,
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


def _all_takes(idx: "_Index") -> list[dict[str, Any]]:
    """Every score with what the others gave that album, hottest first.

    ``club_avg`` is the mean of the *other* listeners' scores, so a take
    isn't diluted by itself; albums with only one reviewer are skipped.
    """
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
    return takes


def hot_takes(data: ClubData, n: int = HOT_TAKES_N) -> list[dict[str, Any]]:
    """Single scores furthest from the rest of the club on that album."""
    return _all_takes(_index(data))[:n]


def score_histogram(scores: Iterable[float], width: int = HIST_WIDTH) -> list[dict[str, Any]]:
    """How many scores fall in each ``width``-point band across the whole
    scale, empty bands included. ``hi`` is inclusive; the top band takes the
    perfect score too (95-100), so there's no bar for 100 alone."""
    lows = list(range(int(SCORE_MIN), int(SCORE_MAX), width))
    counts = [0] * len(lows)
    for s in scores:
        counts[min(len(lows) - 1, max(0, int((s - SCORE_MIN) // width)))] += 1
    return [
        {"lo": lo, "hi": SCORE_MAX if i == len(lows) - 1 else lo + width - 1, "count": c}
        for i, (lo, c) in enumerate(zip(lows, counts))
    ]


def release_years(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Albums per release year, every year from the oldest to the newest
    (empty years included, so gaps show). The same albums the decade
    breakdown counts."""
    by_year: dict[int, int] = defaultdict(int)
    for r in rows:
        if r["release_year"] is not None:
            by_year[r["release_year"]] += 1
    if not by_year:
        return []
    return [{"year": y, "count": by_year.get(y, 0)} for y in range(min(by_year), max(by_year) + 1)]


# --------------------------------------------------------------------------
# The world, and album length
# --------------------------------------------------------------------------


def world_comparison(data: ClubData, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The club against outside measures: popularity and MusicBrainz ratings.

    Popularity is the 0-100 score from src/popularity.py (where the album
    ranks among the club's picks, from several sources). Community ratings
    count only with WORLD_MIN_VOTES votes. Listener correlations count
    their own picks, like the genre taste stats.
    """
    idx = _index(data)
    by_id = {r["album_id"]: r for r in rows}
    scored = [r for r in rows if r["mean"] is not None]
    pop = [r for r in scored if r["popularity"] is not None]
    comm = [r for r in scored if r["community"] is not None and r["community_votes"] >= WORLD_MIN_VOTES]
    pop_of = {r["album_id"]: r["popularity"] for r in pop}

    def r_or_none(xs: list[float], ys: list[float]) -> float | None:
        return pearson(xs, ys) if len(xs) >= WORLD_MIN_SHARED else None

    bands = []
    for low, label in POPULARITY_BANDS:
        members = [r for r in pop if band(r["popularity"], POPULARITY_BANDS) == label]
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
        given = idx.by_listener[lst]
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

    bands = []
    for low, label in bands_of:
        members = [r for r in scored if band(minutes[r["album_id"]], bands_of) == label]
        bands.append({"label": label, "album_count": len(members), "album_mean": mean([r["mean"] for r in members])})

    listeners = {}
    for lst in idx.listeners:
        pts = [(rv.score, minutes[rv.album_id]) for rv in idx.by_listener[lst]
               if rv.album_id in minutes]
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
            "popularity_band": band(a.popularity, POPULARITY_BANDS) if a.popularity is not None else None,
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
        "active_window": core.ACTIVE_WINDOW,
        "requesters": idx.requesters,
        "overview": overview(data),
        "albums": rows,
        "leaderboards": leaderboards(rows),
        "tracks": track_counts(data),
        "profiles": profiles,
        "stats": {
            "superlatives": superlatives(profiles, idx.inactive),
            "requesters": requester_leaderboard(data),
            "decades": decade_breakdown(data, rows),
            "year_correlation": year_correlation(rows),
            "score_histogram": score_histogram(r.score for r in idx.reviews),
            "release_years": release_years(rows),
        },
        "genres": genre_breakdown(data, rows, [d["decade"] for d in decade_breakdown(data, rows)]),
        "world": world_comparison(data, rows),
        "length": length_breakdown(data, rows),
        "track_length": track_length_breakdown(data, rows),
        "predictions": preds,
        "album_pages": album_pages(data, guesses),
    }
    return round_floats(payload)
