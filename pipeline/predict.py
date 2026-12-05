"""Predict how each listener will score an album, from their past scores.

A small additive model, fit separately for every listener::

    predicted = listener's average
              + requester effect   (or "own pick" when they requested it)
              + genre effect       (average over the album's first two genres)
              + decade effect
              + popularity effect  (ListenBrainz listener band)
              + length effect      (running time band)

Each effect is how far that listener's scores on such albums sit from what
the other effects already explain, shrunk toward the club-wide effect for
the same thing: with few albums of a kind, a listener's effect stays close
to how the whole club scores that kind. A per-factor ``k`` sets how strongly
(a huge ``k`` switches the factor off); each is picked by cross-validation,
so factors that don't help predict hidden albums drop out.

The backtest hides one album at a time (every listener's score on it), fits
on the rest, and predicts the hidden scores, so it is scored the same way a
new pick is: before anyone has rated it. Pure standard library, like
:mod:`analytics`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any

from sheet_parser import Album, ClubData, Review

FACTORS = ("requester", "genre", "decade", "popularity", "length")
FACTOR_LABELS = {
    "requester": "Requester",
    "genre": "Genre",
    "decade": "Decade",
    "popularity": "Popularity",
    "length": "Length",
}
OWN_PICK = "Own pick"
GENRES_PER_ALBUM = 2
SHRINK_GRID = (1.5, 4.0, 12.0, 40.0, 1e6)  # 1e6: the factor is off
TUNE_FOLDS = 10
TUNE_ROUNDS = 2
PASSES = 4
MIN_REVIEWS = 5  # listeners with fewer scores aren't predicted
SURPRISES_N = 12
CLOSEST_N = 12
CLOSEST_MIN_SWING = 5  # a "closest call" is a score at least this far from the person's usual

Levels = dict[str, list[str]]


def _band(value: float, bands: tuple[tuple[float, str], ...]) -> str:
    return [label for low, label in bands if value >= low][-1]


def album_levels(album: Album) -> Levels:
    """The listener-independent levels of ``album`` for each factor but requester."""
    # Imported here: analytics owns the band definitions and imports nothing from us.
    from analytics import LENGTH_BANDS, POPULARITY_BANDS

    levels: Levels = {"genre": list(album.genres[:GENRES_PER_ALBUM])}
    levels["decade"] = [album.decade] if album.decade else []
    levels["popularity"] = [_band(album.listeners, POPULARITY_BANDS)] if album.listeners is not None else []
    levels["length"] = [_band(album.duration / 60, LENGTH_BANDS)] if album.duration else []
    return levels


def levels_for(album_levels_: Levels, requester: str | None, listener: str) -> Levels:
    out = dict(album_levels_)
    if requester == listener:
        out["requester"] = [OWN_PICK]
    else:
        out["requester"] = [requester] if requester else []
    return out


class Model:
    """Fitted effects. ``predict`` works for any listener and any levels."""

    def __init__(self, club_mean: float, listener_means: dict[str, float],
                 club_effects: dict[str, dict[str, float]],
                 effects: dict[str, dict[str, dict[str, float]]]):
        self.club_mean = club_mean
        self.listener_means = listener_means
        self.club_effects = club_effects
        self.effects = effects

    def effect(self, listener: str, factor: str, level: str) -> float:
        mine = self.effects.get(listener, {}).get(factor, {})
        if level in mine:
            return mine[level]
        return self.club_effects.get(factor, {}).get(level, 0.0)

    def contribution(self, listener: str, factor: str, levels: list[str]) -> float:
        if not levels:
            return 0.0
        return sum(self.effect(listener, factor, lv) for lv in levels) / len(levels)

    def predict(self, listener: str, levels: Levels) -> tuple[float, dict[str, float]]:
        base = self.listener_means.get(listener, self.club_mean)
        parts = {f: self.contribution(listener, f, levels.get(f, [])) for f in FACTORS}
        return base + sum(parts.values()), parts

    def to_json(self) -> dict[str, Any]:
        return {
            "club_mean": self.club_mean,
            "listener_means": self.listener_means,
            "club_effects": self.club_effects,
            "effects": self.effects,
        }


def fit(rows: list[tuple[str, float, Levels]], shrink: dict[str, float]) -> Model:
    """Fit on ``(listener, score, levels)`` rows by backfitting the effects."""
    if not rows:
        return Model(0.0, {}, {f: {} for f in FACTORS}, {})
    club_mean = sum(s for _, s, _ in rows) / len(rows)
    by_listener: dict[str, list[float]] = defaultdict(list)
    for lst, s, _ in rows:
        by_listener[lst].append(s)
    listener_means = {lst: sum(v) / len(v) for lst, v in by_listener.items()}
    resid = [s - listener_means[lst] for lst, s, _ in rows]

    club_effects: dict[str, dict[str, float]] = {f: {} for f in FACTORS}
    effects: dict[str, dict[str, dict[str, float]]] = {lst: {f: {} for f in FACTORS} for lst in by_listener}
    contrib = {f: [0.0] * len(rows) for f in FACTORS}

    # Rows holding each level, for the club and for each listener, with the
    # row's weight on it (1 / number of levels the row has for the factor).
    club_rows: dict[str, dict[str, list[tuple[int, float]]]] = {f: defaultdict(list) for f in FACTORS}
    mine_rows: dict[str, dict[tuple[str, str], list[tuple[int, float]]]] = {f: defaultdict(list) for f in FACTORS}
    for i, (lst, _, levels) in enumerate(rows):
        for f in FACTORS:
            lv = levels.get(f, [])
            for level in lv:
                club_rows[f][level].append((i, 1 / len(lv)))
                mine_rows[f][(lst, level)].append((i, 1 / len(lv)))

    def solve(groups, current, partial, values, prior, k):
        """One Gauss-Seidel sweep over the levels of one factor.

        ``current[i]`` is the row's fitted contribution (sum of weight x
        effect over its levels) and is kept up to date as effects change.
        """
        for key, members in groups.items():
            old = values.get(key, 0.0)
            num = sum(w * (partial[i] - current[i] + w * old) for i, w in members)
            den = sum(w * w for _, w in members)
            new = (num + k * prior(key)) / (den + k)
            values[key] = new
            for i, w in members:
                current[i] += w * (new - old)

    for _ in range(PASSES):
        for f in FACTORS:
            # What's left for this factor once every other factor has had its say.
            partial = [resid[i] - sum(contrib[g][i] for g in FACTORS if g != f) for i in range(len(rows))]
            club_vals = dict(club_effects[f])
            club_current = [0.0] * len(rows)
            for level, members in club_rows[f].items():
                for i, w in members:
                    club_current[i] += w * club_vals.get(level, 0.0)
            for _ in range(2):
                solve(club_rows[f], club_current, partial, club_vals, lambda key: 0.0, shrink[f])
            club_effects[f] = club_vals

            mine_vals = {(lst, lv): v for lst in effects for lv, v in effects[lst][f].items()}
            current = contrib[f]
            for _ in range(2):
                solve(mine_rows[f], current, partial, mine_vals, lambda key: club_vals[key[1]], shrink[f])
            for lst in effects:
                effects[lst][f] = {}
            for (lst, level), v in mine_vals.items():
                effects[lst][f][level] = v

    return Model(club_mean, listener_means, club_effects, effects)


def _rows(data: ClubData, keep: Callable[[Review], bool] = lambda r: True) -> list[tuple[str, float, Levels]]:
    albums = {a.album_id: a for a in data.albums}
    base = {aid: album_levels(a) for aid, a in albums.items()}
    return [
        (r.listener, r.score, levels_for(base[r.album_id], albums[r.album_id].requester, r.listener))
        for r in data.reviews
        if r.album_id in albums and keep(r)
    ]


def backtest(data: ClubData, shrink: dict[str, float], folds: int | None = None) -> list[dict[str, Any]]:
    """Predict every review from a model that never saw its album.

    With ``folds`` albums are hidden in that many groups (faster, for
    tuning); without, one album at a time.
    """
    albums = {a.album_id: a for a in data.albums}
    rows = _rows(data)
    album_of = [r.album_id for r in data.reviews if r.album_id in albums]
    ids = sorted(set(album_of))
    group = {aid: (i % folds if folds else aid) for i, aid in enumerate(ids)}
    out = []
    for g in sorted(set(group.values())):
        train = [row for row, a in zip(rows, album_of) if group[a] != g]
        test = [(row, a) for row, a in zip(rows, album_of) if group[a] == g]
        model = fit(train, shrink)
        for (lst, score, levels), aid in test:
            if lst not in model.listener_means:
                continue  # first-ever review: nothing to go on
            pred, _ = model.predict(lst, levels)
            out.append({
                "album_id": aid,
                "listener": lst,
                "score": score,
                "predicted": _clamp(pred),
                "baseline": model.listener_means[lst],
            })
    return out


def tune(data: ClubData) -> dict[str, float]:
    """Per-factor shrinkage by coordinate search on cross-validated error."""
    def error(shrink: dict[str, float]) -> float:
        rs = backtest(data, shrink, folds=TUNE_FOLDS)
        return _mae([(r["score"], r["predicted"]) for r in rs]) or 0.0

    best = {f: SHRINK_GRID[1] for f in FACTORS}
    best_err = error(best)
    for _ in range(TUNE_ROUNDS):
        changed = False
        for f in FACTORS:
            for k in SHRINK_GRID:
                if k == best[f]:
                    continue
                trial = {**best, f: k}
                err = error(trial)
                if err < best_err - 1e-9:
                    best, best_err, changed = trial, err, True
        if not changed:
            break
    return best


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


def _reasons(parts: dict[str, float], levels: Levels, used: list[str]) -> list[dict[str, Any]]:
    out = [
        {"factor": f, "label": FACTOR_LABELS[f], "levels": levels.get(f, []), "effect": parts[f]}
        for f in used
        if levels.get(f)
    ]
    return sorted(out, key=lambda r: -abs(r["effect"]))


def predictions(data: ClubData) -> dict[str, Any]:
    """Everything the "Who'll like it?" page needs."""
    from analytics import _index

    idx = _index(data)
    eligible = [lst for lst in idx.listeners if len(idx.by_listener.get(lst, [])) >= MIN_REVIEWS]

    shrink = tune(data) if data.reviews else {f: SHRINK_GRID[1] for f in FACTORS}
    results = [r for r in backtest(data, shrink) if r["listener"] in eligible]

    model = fit(_rows(data), shrink)
    used = [f for f in FACTORS if shrink[f] < SHRINK_GRID[-1]]
    upcoming = []
    for a in data.albums:
        if idx.by_album.get(a.album_id):
            continue
        base = album_levels(a)
        preds = []
        for lst in eligible:
            levels = levels_for(base, a.requester, lst)
            value, parts = model.predict(lst, levels)
            preds.append({
                "listener": lst,
                "predicted": _clamp(value),
                "average": model.listener_means[lst],
                "reasons": _reasons(parts, levels, used),
            })
        preds.sort(key=lambda p: (-p["predicted"], p["listener"]))
        # ``details`` is what the "Try an album" form fills itself from: the
        # album's level for each factor, bands already worked out here.
        upcoming.append({"album_id": a.album_id, "requester": a.requester, "details": base, "predictions": preds})

    surprises = sorted(results, key=lambda r: (-abs(r["score"] - r["predicted"]), r["album_id"], r["listener"]))
    # Closest calls: guesses that landed on a score unusual for that person,
    # so a model that just guessed everyone's usual can't score well here.
    swung = [r for r in results if abs(r["score"] - r["baseline"]) >= CLOSEST_MIN_SWING]
    closest = sorted(swung, key=lambda r: (abs(r["score"] - r["predicted"]), -abs(r["score"] - r["baseline"]), r["album_id"], r["listener"]))
    level_options = {f: sorted({lv for _, _, levels in _rows(data) for lv in levels.get(f, []) if lv != OWN_PICK}) for f in FACTORS}

    return {
        "shrink": shrink,
        "factors_used": used,
        "listeners": eligible,
        "upcoming": upcoming,
        "accuracy": _accuracy(results, eligible),
        "surprises": [{**r, "miss": r["score"] - r["predicted"]} for r in surprises[:SURPRISES_N]],
        "closest": [{**r, "miss": r["score"] - r["predicted"]} for r in closest[:CLOSEST_N]],
        "closest_min_swing": CLOSEST_MIN_SWING,
        "model": model.to_json(),
        "levels": level_options,
        "own_pick": OWN_PICK,
        "factors": [{"key": f, "label": FACTOR_LABELS[f]} for f in FACTORS],
        "genres_per_album": GENRES_PER_ALBUM,
    }
