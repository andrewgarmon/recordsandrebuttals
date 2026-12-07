"""Genre stats: shares, tastes, camps, variety and superlatives.

Albums count toward top-level genres by their primary genre's shares (filled
by pipeline/sheet_genres.py). Called from :func:`analytics.build_payload`.
Standard library only.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from core import _argbest, _index, _pick, mean
from sheet_parser import ClubData

GENRE_MAX = 7  # at most this many named genres in charts (+ "Other"): the palette has 8 colors
GENRE_FEW_REVIEWS = 3  # the listener page fades a genre with fewer of their scores (shown, not hidden)
OTHER = "Other"
UNKNOWN = "Unknown"


def _wmean(pairs: Iterable[tuple[float, float]]) -> float | None:
    """The mean of (value, weight) pairs; None with no weight."""
    pairs = list(pairs)
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def prior_albums(groups: Iterable[tuple[list[tuple[float, float]], float]]) -> float | None:
    """How many phantom albums at a listener's usual to blend into each genre
    average so few-album genres don't win on luck (empirical Bayes shrinkage).

    `groups` holds, per listener and genre, the (score, weight) pairs and how
    far that average sits from the listener's usual. It's the noise within a
    genre over the real spread between genres: noisy scores or genres that
    barely differ mean more phantoms. None when the data can't say.
    """
    groups = [(pairs, lean) for pairs, lean in groups if pairs]
    ss = dof = 0.0
    for pairs, _ in groups:
        avg = _wmean(pairs)
        ss += sum(w * (v - avg) ** 2 for v, w in pairs)
        dof += max(sum(w for _, w in pairs) - 1, 0)
    if not dof:
        return None
    noise = ss / dof  # spread of one score around its genre average
    num = den = 0.0
    for pairs, lean in groups:
        n = sum(w for _, w in pairs)
        num += n * (lean * lean - noise / n)  # a lean's square, less what noise alone gives
        den += n
    spread = num / den  # spread of real leanings between genres
    return noise / spread if spread > 0 else None


def _add(counts: dict[str, float], key: str, w: float) -> None:
    counts[key] = round(counts.get(key, 0) + w, 4)  # shares are halves and quarters; keep float noise out


def genre_breakdown(data: ClubData, rows: list[dict[str, Any]], decades: Sequence[str] = ()) -> dict[str, Any]:
    """Genre stats, by each album's primary genre, in fractions.

    An album counts toward each top level by its primary genre's share of it
    (``genre_shares``): a Pop Rock album is half Pop, half Rock, so counts
    can be fractional and every average weighs each album by its share.
    ``genres`` lists every top level with a share (plus "Unknown" for albums
    with none). Charts use ``chart_genres``: the biggest few, with the rest
    folded into "Other" (whose stats are ``other``). Listener tastes exclude
    self-scores, like the other reception stats, since people tend to pick
    (and rate) their own genres. ``by_decade`` follows ``decades``' order.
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

    named = [g["genre"] for g in genres if g["genre"] != UNKNOWN][:GENRE_MAX]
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
    groups: list[tuple[list[tuple[float, float]], float]] = []
    for lst in idx.listeners:
        given = idx.by_listener[lst]  # own picks count: picking a genre is part of liking it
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
        eligible = {g: v for g, v in affinity.items() if v is not None and g != OTHER}
        groups += [(by_bucket[g], affinity[g]) for g in chart_genres if affinity[g] is not None]
        tastes[lst] = {
            "mean": overall,
            "avg": avg,
            "affinity": affinity,
            "counts": weight,
            # Both need two genres to compare: with one, it's not a preference.
            "favorite": _argbest(eligible, highest=True) if len(eligible) > 1 else [],
            "least_favorite": _argbest(eligible, highest=False) if len(eligible) > 1 else [],
        }

    # Predicted: each genre average blended with `prior` albums at their usual,
    # so one great Metal album doesn't outrank ten nearly-as-good Indie ones.
    prior = prior_albums(groups)
    for t in tastes.values():
        t["predicted"] = {
            g: (t["mean"] + t["affinity"][g] * t["counts"][g] / (t["counts"][g] + prior)
                if prior is not None and t["affinity"][g] is not None else None)
            for g in chart_genres
        }
        eligible = {g: v for g, v in t["predicted"].items() if v is not None and g != OTHER}
        t["predicted_favorite"] = _argbest(eligible, highest=True) if len(eligible) > 1 else []
        t["predicted_least_favorite"] = _argbest(eligible, highest=False) if len(eligible) > 1 else []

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
    # many less (anyone who's scored any of it). The most even split, with
    # at least one each side, splits us into camps; a tie goes to the genre
    # whose leanings sit furthest apart.
    def split_by(listeners: Iterable[str]) -> tuple[dict[str, dict[str, int]], dict[str, Any]]:
        camps, gaps = {}, {}
        for g in named:
            leans = [tastes[l]["affinity"][g] for l in listeners if tastes[l]["affinity"].get(g) is not None]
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
        "min_reviews": GENRE_FEW_REVIEWS,
        "prior_albums": round(prior, 1) if prior is not None else None,  # the listener page fades genres with fewer of someone's scores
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
