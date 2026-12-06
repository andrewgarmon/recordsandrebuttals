"""Predict how each listener will score an album, from everyone's past scores.

One regression for the whole club, with a personal adjustment on top::

    predicted = club average
              + listener's anchor        (their usual, pulled toward the club's)
              + genre                    (by the primary genre's shares: Pop Rock is half Pop, half Rock)
              + requester                (whose pick it is: others' picks only)
              + own pick                 (when they picked it themselves)
              + popularity               (0-100 among our picks, src/popularity.py)
              + record age               (years between release and the pick)
              + trend                    (where the album falls in the club's history)

Every effect has a club-wide value plus a personal one for each listener,
all fit together by ridge regression: penalties keep each effect small
unless the scores clearly back it, and keep personal effects close to the
club's where a listener has said little. Recent albums count a little more
than old ones (weights halve every ``HALF_LIFE`` albums back), since taste
and scoring habits drift.

The features and settings were chosen by testing models against the club's
real scores (predicting each album from earlier ones only, the way a new
pick is predicted): decade, length and MusicBrainz ratings didn't help and
are left out; own pick, genre, record age, popularity and trend did.

The backtest hides one album at a time (every listener's score on it), fits
on the rest, and predicts the hidden scores. Pure standard library, like
:mod:`analytics`.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from albumfacts import GENRES_PER_ALBUM
from popularity import POPULARITY_BANDS, band as popularity_band
from sheet_parser import Album, ClubData

FACTORS = ("genre", "requester", "own", "popularity", "age", "trend")
FACTOR_LABELS = {
    "genre": "Genre",
    "requester": "Requester",
    "own": "Own pick",
    "popularity": "Popularity",
    "age": "Record age",
    "trend": "Trend",
}
NUMERIC = ("popularity", "age", "trend")  # one value per album, scaled; the rest are categories
OWN_PICK = "Own pick"

# Ridge penalties (bigger = effects stay closer to zero) and the recency
# half-life, in albums. Picked on the club's scores; results barely moved
# across a wide range around these.
LAMBDA_CLUB = 10.0      # club-wide effects
LAMBDA_PERSONAL = 10.0  # a listener's own effects, on top of the club's
LAMBDA_ANCHOR = 5.0     # a listener's anchor, away from the club average
HALF_LIFE = 40.0
SWEEPS = 400            # coordinate-descent sweeps at most
TOLERANCE = 1e-6

MIN_REVIEWS = 5  # listeners with fewer scores aren't predicted
SURPRISES_N = 12
CLOSEST_N = 12
CLOSEST_MIN_SWING = 5  # a "closest call" is a score at least this far from the person's usual

Feature = tuple[str, str, float]  # (factor, level, value)
Row = tuple[str, float, int, list[Feature]]  # (listener, score, album_id, features)


# --------------------------------------------------------------------------
# Features
# --------------------------------------------------------------------------


def _pick_year(album: Album) -> int | None:
    d = album.date or ""
    return int(d[:4]) if len(d) >= 4 and d[:4].isdigit() else None


def _age(album: Album) -> int | None:
    year = _pick_year(album)
    if year is None or album.release_year is None:
        return None
    return max(0, year - album.release_year)


def _center_scale(values: Iterable[float]) -> list[float]:
    v = list(values)
    if not v:
        return [0.0, 1.0]
    c = sum(v) / len(v)
    s = (sum((x - c) ** 2 for x in v) / len(v)) ** 0.5
    return [c, s or 1.0]


def scales(albums: list[Album]) -> dict[str, list[float]]:
    """``[center, scale]`` per numeric factor: a value enters the model as (x - center) / scale."""
    return {
        "popularity": [50.0, 50.0],
        "age": _center_scale(a for a in (_age(x) for x in albums) if a is not None),
        "trend": _center_scale(a.album_id for a in albums),
    }


def album_inputs(album: Album) -> dict[str, Any]:
    """What the model needs to know about an album, before anyone scores it."""
    return {
        "genre": dict(album.genre_shares),
        "requester": album.requester,
        "popularity": album.popularity,
        "age": _age(album),
        "trend": album.album_id,
    }


def features(inputs: dict[str, Any], listener: str, sc: dict[str, list[float]]) -> list[Feature]:
    """The (factor, level, value) features of an album for one listener."""
    out: list[Feature] = []
    # {top level: share}, or a list of top levels sharing evenly (the form's).
    genres = inputs.get("genre") or []
    shares = genres if isinstance(genres, dict) else {g: 1 / len(genres) for g in genres}
    out += [("genre", g, w) for g, w in shares.items()]
    req = inputs.get("requester")
    if req == listener:
        out.append(("own", OWN_PICK, 1.0))
    elif req:
        out.append(("requester", req, 1.0))
    for f in NUMERIC:
        x = inputs.get(f)
        if x is not None:
            c, s = sc[f]
            out.append((f, f, (x - c) / s))
    return out


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


class Model:
    """Fitted effects. ``predict`` works for any listener and any features."""

    def __init__(self, club_mean: float, listener_means: dict[str, float], anchors: dict[str, float],
                 club: dict[str, dict[str, float]], personal: dict[str, dict[str, dict[str, float]]],
                 sc: dict[str, list[float]]):
        self.club_mean = club_mean            # (recency-weighted) mean of every score
        self.listener_means = listener_means  # each listener's plain average: "their usual"
        self.anchors = anchors                # each listener's offset from club_mean
        self.club = club
        self.personal = personal
        self.scales = sc

    def effect(self, listener: str, factor: str, level: str) -> float:
        return self.club.get(factor, {}).get(level, 0.0) + self.personal.get(listener, {}).get(factor, {}).get(level, 0.0)

    def predict(self, listener: str, feats: list[Feature]) -> tuple[float, dict[str, float]]:
        """The guess and its parts. The parts add up to the guess minus the
        listener's usual; ``anchor`` is how far their starting point sits from it."""
        start = self.club_mean + self.anchors.get(listener, 0.0)
        parts = {f: 0.0 for f in FACTORS}
        for f, level, x in feats:
            parts[f] += x * self.effect(listener, f, level)
        guess = start + sum(parts.values())
        parts["anchor"] = start - self.listener_means.get(listener, self.club_mean)
        return guess, parts

    def to_json(self) -> dict[str, Any]:
        return {
            "club_mean": self.club_mean,
            "listener_means": self.listener_means,
            "anchors": self.anchors,
            "club": self.club,
            "personal": self.personal,
            "scales": self.scales,
        }


def fit(rows: list[Row], sc: dict[str, list[float]], start: Model | None = None) -> Model:
    """Weighted ridge regression, solved by coordinate descent.

    ``start`` warm-starts from an earlier fit, which the backtest uses to
    refit quickly with one album left out.
    """
    if not rows:
        return Model(0.0, {}, {}, {f: {} for f in FACTORS}, {}, sc)
    last = max(aid for _, _, aid, _ in rows)
    wt = [0.5 ** ((last - aid) / HALF_LIFE) for _, _, aid, _ in rows]
    club_mean = sum(w * s for w, (_, s, _, _) in zip(wt, rows)) / sum(wt)
    sums: dict[str, list[float]] = defaultdict(list)
    for lst, s, _, _ in rows:
        sums[lst].append(s)
    listener_means = {lst: sum(v) / len(v) for lst, v in sums.items()}

    # Every parameter, the rows it touches (with the feature value) and its penalty.
    cols: dict[tuple, list[tuple[int, float]]] = defaultdict(list)
    penalty: dict[tuple, float] = {}
    for i, (lst, _, _, feats) in enumerate(rows):
        cols[("anchor", lst)].append((i, 1.0))
        penalty[("anchor", lst)] = LAMBDA_ANCHOR
        for f, level, x in feats:
            cols[("club", f, level)].append((i, x))
            cols[("personal", lst, f, level)].append((i, x))
            penalty[("club", f, level)] = LAMBDA_CLUB
            penalty[("personal", lst, f, level)] = LAMBDA_PERSONAL

    theta = {key: 0.0 for key in cols}
    if start is not None:
        for key in theta:
            if key[0] == "anchor":
                theta[key] = start.anchors.get(key[1], 0.0)
            elif key[0] == "club":
                theta[key] = start.club.get(key[1], {}).get(key[2], 0.0)
            else:
                theta[key] = start.personal.get(key[1], {}).get(key[2], {}).get(key[3], 0.0)
    resid = [s - club_mean for _, s, _, _ in rows]
    for key, members in cols.items():
        if theta[key]:
            for i, x in members:
                resid[i] -= x * theta[key]
    denom = {key: sum(wt[i] * x * x for i, x in members) + penalty[key] for key, members in cols.items()}

    for _ in range(SWEEPS):
        biggest = 0.0
        for key, members in cols.items():
            old = theta[key]
            new = sum(wt[i] * x * (resid[i] + x * old) for i, x in members) / denom[key]
            if new != old:
                for i, x in members:
                    resid[i] -= x * (new - old)
                theta[key] = new
                biggest = max(biggest, abs(new - old))
        if biggest < TOLERANCE:
            break

    anchors: dict[str, float] = {}
    club: dict[str, dict[str, float]] = {f: {} for f in FACTORS}
    personal: dict[str, dict[str, dict[str, float]]] = {lst: {} for lst in listener_means}
    for key, v in theta.items():
        if key[0] == "anchor":
            anchors[key[1]] = v
        elif key[0] == "club":
            club[key[1]][key[2]] = v
        else:
            personal[key[1]].setdefault(key[2], {})[key[3]] = v
    return Model(club_mean, listener_means, anchors, club, personal, sc)


def _rows(data: ClubData, sc: dict[str, list[float]]) -> list[Row]:
    albums = {a.album_id: a for a in data.albums}
    inputs = {aid: album_inputs(a) for aid, a in albums.items()}
    return [
        (r.listener, r.score, r.album_id, features(inputs[r.album_id], r.listener, sc))
        for r in data.reviews
        if r.album_id in albums
    ]


def backtest(data: ClubData, full: Model | None = None) -> list[dict[str, Any]]:
    """Predict every review from a model that never saw its album."""
    sc = scales(data.albums)
    rows = _rows(data, sc)
    out = []
    for aid in sorted({row[2] for row in rows}):
        model = fit([row for row in rows if row[2] != aid], sc, start=full)
        for lst, score, _, feats in (row for row in rows if row[2] == aid):
            if lst not in model.listener_means:
                continue  # first-ever review: nothing to go on
            pred, _ = model.predict(lst, feats)
            out.append({
                "album_id": aid,
                "listener": lst,
                "score": score,
                "predicted": _clamp(pred),
                "baseline": model.listener_means[lst],
            })
    return out


def _clamp(v: float) -> float:
    from analytics import SCORE_MAX, SCORE_MIN

    return max(SCORE_MIN, min(SCORE_MAX, v))


def _mae(pairs: list[tuple[float, float]]) -> float | None:
    return sum(abs(a - b) for a, b in pairs) / len(pairs) if pairs else None


def _accuracy(results: list[dict[str, Any]], listeners: list[str]) -> dict[str, Any]:
    from analytics import pearson

    def summary(rs: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "count": len(rs),
            "model_mae": _mae([(r["score"], r["predicted"]) for r in rs]),
            "baseline_mae": _mae([(r["score"], r["baseline"]) for r in rs]),
            "within_10": sum(1 for r in rs if abs(r["score"] - r["predicted"]) <= 10) / len(rs) if rs else None,
            "pearson_r": pearson([r["predicted"] for r in rs], [r["score"] for r in rs]) if len(rs) >= 3 else None,
        }

    return {
        **summary(results),
        "listeners": {lst: summary([r for r in results if r["listener"] == lst]) for lst in listeners},
    }


def _level_text(factor: str, inputs: dict[str, Any], feats: list[Feature]) -> list[str]:
    """How the page names an album's level for a factor ("Jazz", "Well known", ...)."""
    if factor == "genre":
        return [lv for f, lv, _ in feats if f == "genre"]
    if factor == "requester":
        return [inputs["requester"]]
    if factor == "own":
        return [OWN_PICK]
    if factor == "popularity":
        return [popularity_band(inputs["popularity"])]
    if factor == "age":
        return [str(inputs["age"])]
    return []


def _reasons(parts: dict[str, float], inputs: dict[str, Any], feats: list[Feature]) -> list[dict[str, Any]]:
    present = {f for f, _, _ in feats} | {"anchor"}
    out = [
        {"factor": f, "label": FACTOR_LABELS.get(f, ""), "levels": _level_text(f, inputs, feats), "effect": parts[f]}
        for f in (*FACTORS, "anchor")
        if f in present
    ]
    return sorted(out, key=lambda r: -abs(r["effect"]))


def predictions(data: ClubData) -> dict[str, Any]:
    """Everything the "Who'll like it?" page needs."""
    from analytics import _index

    idx = _index(data)
    eligible = [lst for lst in idx.listeners if len(idx.by_listener.get(lst, [])) >= MIN_REVIEWS]
    sc = scales(data.albums)
    model = fit(_rows(data, sc), sc)
    results = [r for r in backtest(data, full=model) if r["listener"] in eligible]

    upcoming = []
    for a in data.albums:
        if idx.by_album.get(a.album_id):
            continue
        inputs = album_inputs(a)
        preds = []
        for lst in eligible:
            feats = features(inputs, lst, sc)
            value, parts = model.predict(lst, feats)
            preds.append({
                "listener": lst,
                "predicted": _clamp(value),
                "average": model.listener_means[lst],
                "reasons": _reasons(parts, inputs, feats),
            })
        preds.sort(key=lambda p: (-p["predicted"], p["listener"]))
        # ``details`` is what the "Try an album" form fills itself from.
        details = {"genre": list(inputs["genre"])[:GENRES_PER_ALBUM], "year": a.release_year, "popularity": a.popularity}
        upcoming.append({"album_id": a.album_id, "requester": a.requester, "details": details, "predictions": preds})

    surprises = sorted(results, key=lambda r: (-abs(r["score"] - r["predicted"]), r["album_id"], r["listener"]))
    # Closest calls: guesses that landed on a score unusual for that person,
    # so a model that just guessed everyone's usual can't score well here.
    swung = [r for r in results if abs(r["score"] - r["baseline"]) >= CLOSEST_MIN_SWING]
    closest = sorted(swung, key=lambda r: (abs(r["score"] - r["predicted"]), -abs(r["score"] - r["baseline"]), r["album_id"], r["listener"]))
    scored_genres = sorted({g for a in data.albums if idx.by_album.get(a.album_id) for g, _ in a.genre_shares})
    latest = max((a.album_id for a in data.albums), default=0)

    return {
        "factors_used": list(FACTORS),
        "listeners": eligible,
        "upcoming": upcoming,
        "accuracy": _accuracy(results, eligible),
        "surprises": [{**r, "miss": r["score"] - r["predicted"]} for r in surprises[:SURPRISES_N]],
        "closest": [{**r, "miss": r["score"] - r["predicted"]} for r in closest[:CLOSEST_N]],
        "closest_min_swing": CLOSEST_MIN_SWING,
        "model": model.to_json(),
        "levels": {"genre": scored_genres},
        # The "Try an album" form scores an album as the next pick.
        "next_trend": latest if upcoming else latest + 1,
        "own_pick": OWN_PICK,
        "factors": [{"key": f, "label": FACTOR_LABELS[f]} for f in FACTORS],
        "genres_per_album": GENRES_PER_ALBUM,
        # The form's popularity choices: (lowest score, label); it uses each band's middle.
        "popularity_bands": [list(b) for b in POPULARITY_BANDS],
        # Every hidden-album guess, for the album pages (build_payload moves it there).
        "backtest": [{"album_id": r["album_id"], "listener": r["listener"], "predicted": r["predicted"]} for r in results],
    }
