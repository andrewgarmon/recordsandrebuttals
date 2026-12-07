import random

from pytest import approx

import predict
from sheet_parser import Album, ClubData, Review

LISTENERS = ["X", "Y", "Z"]


def club(seed=0, upcoming=True, n=40):
    """X loves Jazz, Y hates it, everyone adds 10 to their own picks."""
    rng = random.Random(seed)
    albums, reviews = [], []
    for i in range(1, n + 1):
        genre = "Jazz" if i % 2 else "Rock"
        req = LISTENERS[i % 3]
        albums.append(Album(i, f"Artist {i}", f"Album {i}", req, decade="1990s", genres=(genre,), genre_shares=((genre, 1.0),)))
        for lst in LISTENERS:
            taste = {"X": 15, "Y": -15, "Z": 0}[lst] if genre == "Jazz" else 0
            own = 10 if lst == req else 0
            reviews.append(Review(i, lst, 70 + taste + own + rng.gauss(0, 3)))
    if upcoming:
        albums.append(Album(n + 1, "Next", "Pick", "Y", decade="1990s", genres=("Jazz",), genre_shares=(("Jazz", 1.0),)))
    return ClubData(albums, reviews, list(LISTENERS))


def fitted(data):
    sc = predict.scales(data.albums)
    return predict.fit(predict._rows(data, sc), sc), sc


def test_features_mark_own_picks_and_scale_numbers():
    albums = [Album(1, "A", "B", "X", date="2024-01-01", release_year=1974, genres=("Rock", "Pop", "Jazz"), genre_shares=(("Rock", 0.5), ("Pop", 0.5)), subgenres=("Pop Rock", "Jangle Pop"), popularity=75.0),
              Album(2, "A", "C", "Y", date="2024-02-01", release_year=2024)]
    sc = predict.scales(albums)
    assert sc["age"] == [25.0, 25.0] and sc["trend"] == [1.5, 0.5]
    inputs = predict.album_inputs(albums[0])
    assert inputs == {"genre": {"Rock": 0.5, "Pop": 0.5}, "subgenre": ["Pop Rock", "Jangle Pop"], "requester": "X", "popularity": 75.0, "age": 50, "trend": 1}
    mine = predict.features(inputs, "X", sc)
    assert ("own", predict.OWN_PICK, 1.0) in mine and not any(f == "requester" for f, _, _ in mine)
    theirs = dict(((f, lv), x) for f, lv, x in predict.features(inputs, "Y", sc))
    assert theirs[("requester", "X")] == 1.0
    assert theirs[("genre", "Rock")] == theirs[("genre", "Pop")] == 0.5
    assert theirs[("subgenre", "Pop Rock")] == theirs[("subgenre", "Jangle Pop")] == 0.5
    # The form's plain list of genres shares evenly.
    assert [x for f, _, x in predict.features({"genre": ["Rock", "Jazz"]}, "Y", sc) if f == "genre"] == [0.5, 0.5]
    assert theirs[("popularity", "popularity")] == approx(0.5)
    assert theirs[("age", "age")] == approx(1.0) and theirs[("trend", "trend")] == approx(-1.0)
    # Unknown details just leave their feature out.
    assert predict.features(predict.album_inputs(Album(3, "A", "D")), "Y", sc) == [("trend", "trend", approx(3.0))]


def effects(model, sc):
    jazz = predict.features({"genre": ["Jazz"], "requester": "Z"}, "X", sc)
    rock = predict.features({"genre": ["Rock"], "requester": "Z"}, "X", sc)
    gap = {lst: model.predict(lst, jazz)[0] - model.predict(lst, rock)[0] for lst in ("X", "Y")}
    own = model.predict("Y", predict.features({"genre": ["Rock"], "requester": "Y"}, "Y", sc))[0]
    other = model.predict("Y", predict.features({"genre": ["Rock"], "requester": "X"}, "Y", sc))[0]
    return gap["X"], gap["Y"], own - other


def test_fit_learns_each_listeners_taste_and_own_pick_bump():
    # True effects: X +15 on jazz, Y -15, +10 for an own pick. Ridge shrinks
    # them toward zero, less the more albums back them up (recency weights
    # cap that at about HALF_LIFE / ln 2 albums' worth).
    small = effects(*fitted(club()))
    big = effects(*fitted(club(n=200)))
    assert small[0] > 6 and small[1] < -6 and small[2] > 3
    assert big[0] > 10 and big[1] < -10 and big[2] > 7
    assert abs(big[0]) > abs(small[0]) and big[2] > small[2]


def test_parts_add_up_from_their_usual():
    model, sc = fitted(club())
    feats = predict.features({"genre": ["Jazz"], "requester": "Z", "trend": 41}, "X", sc)
    value, parts = model.predict("X", feats)
    assert value == approx(model.listener_means["X"] + sum(parts.values()))


def test_unknown_listener_or_level_falls_back_to_the_club():
    model, sc = fitted(club())
    value, parts = model.predict("Newcomer", [("genre", "Polka", 1.0)])
    assert value == approx(model.club_mean)
    assert parts["genre"] == 0
    # A known genre carries the club's effect for anyone.
    assert model.predict("Newcomer", [("genre", "Jazz", 1.0)])[0] != approx(model.club_mean)


def test_one_bomb_moves_a_taste_less_than_a_plain_fit_would():
    # Z scores jazz like rock, then gives one jazz album a 20. A squared-error
    # fit lets that one miss drag Z's jazz taste; the robust fit counts it for less.
    def jazz_gap(bomb, huber):
        data = club(upcoming=False)
        if bomb:
            first_jazz = next(a.album_id for a in data.albums if a.genres == ("Jazz",))
            data.reviews = [Review(r.album_id, r.listener, 20.0) if (r.album_id, r.listener) == (first_jazz, "Z") else r for r in data.reviews]
        saved, predict.HUBER = predict.HUBER, huber
        try:
            model, _ = fitted(data)
        finally:
            predict.HUBER = saved
        return model.effect("Z", "genre", "Jazz") - model.effect("Z", "genre", "Rock")

    robust = jazz_gap(False, predict.HUBER) - jazz_gap(True, predict.HUBER)
    squared = jazz_gap(False, float("inf")) - jazz_gap(True, float("inf"))
    assert 0 < robust < squared / 3


def test_warm_start_reaches_the_same_answer():
    data = club()
    sc = predict.scales(data.albums)
    rows = predict._rows(data, sc)
    full = predict.fit(rows, sc)
    cold = predict.fit(rows[3:], sc)
    warm = predict.fit(rows[3:], sc, start=full)
    feats = predict.features({"genre": ["Jazz"], "requester": "Z", "trend": 20}, "Y", sc)
    assert warm.predict("Y", feats)[0] == approx(cold.predict("Y", feats)[0], abs=1e-3)


def test_backtest_never_sees_the_hidden_album():
    albums = [Album(i, "A", str(i), "Y", genres=("Rock",), genre_shares=(("Rock", 1.0),)) for i in range(1, 6)]
    albums.append(Album(6, "A", "6", "Y", genres=("Weird",), genre_shares=(("Weird", 1.0),)))
    reviews = [Review(i, "X", 50) for i in range(1, 6)] + [Review(6, "X", 100)]
    results = predict.backtest(ClubData(albums, reviews, ["X"]))
    hidden = next(r for r in results if r["album_id"] == 6)
    assert hidden["predicted"] == approx(50, abs=1.5)  # only trend, from five identical scores
    assert hidden["baseline"] == approx(50)


def test_predictions_cover_the_upcoming_album_and_beat_the_average():
    p = predict.predictions(club())
    assert [u["album_id"] for u in p["upcoming"]] == [41]
    assert p["upcoming"][0]["requester"] == "Y"
    assert p["upcoming"][0]["details"] == {"genre": ["Jazz"], "subgenre": [], "year": None, "popularity": None}
    preds = {x["listener"]: x for x in p["upcoming"][0]["predictions"]}
    assert preds["X"]["predicted"] > preds["Z"]["predicted"]  # X loves jazz
    assert {r["factor"] for x in preds.values() for r in x["reasons"]} <= set(p["factors_used"]) | {"anchor"}
    own = next(r for r in preds["Y"]["reasons"] if r["factor"] == "own")
    assert own["levels"] == [predict.OWN_PICK] and own["effect"] > 2
    assert p["accuracy"]["model_mae"] < p["accuracy"]["baseline_mae"]
    assert set(p["accuracy"]["listeners"]) == set(LISTENERS)
    assert p["levels"]["genre"] == ["Jazz", "Rock"]
    assert p["next_trend"] == 41
    assert "anchors" in p["model"] and "scales" in p["model"]


def test_reasons_name_levels():
    data = club(upcoming=False)
    data.albums.append(Album(41, "N", "P", "X", date="2025-01-01", release_year=1975, genres=("Rock",), genre_shares=(("Rock", 1.0),), subgenres=("Hard Rock",), popularity=80.0))
    p = predict.predictions(data)
    assert p["upcoming"][0]["details"] == {"genre": ["Rock"], "subgenre": ["Hard Rock"], "year": 1975, "popularity": 80.0}
    reasons = {r["factor"]: r["levels"] for r in p["upcoming"][0]["predictions"][0]["reasons"]}
    assert reasons["popularity"] == ["Massive"] and reasons["age"] == ["50"] and reasons["genre"] == ["Rock"]
    # Nobody has scored Hard Rock, so its effect is zero, but it's still named.
    assert reasons["subgenre"] == ["Hard Rock"]


def test_closest_calls_skip_scores_near_their_usual():
    p = predict.predictions(club())
    assert p["closest"], "expected some closest calls"
    misses = [abs(r["score"] - r["predicted"]) for r in p["closest"]]
    assert misses == sorted(misses)
    assert all(abs(r["score"] - r["baseline"]) >= predict.CLOSEST_MIN_SWING for r in p["closest"])
    assert misses[0] <= min(abs(r["score"] - r["predicted"]) for r in p["surprises"])


def test_listeners_with_few_scores_are_not_predicted():
    data = club()
    data.reviews.append(Review(1, "Rare", 80))
    data.listeners.append("Rare")
    p = predict.predictions(data)
    assert "Rare" not in p["listeners"]
    assert "Rare" not in {x["listener"] for x in p["upcoming"][0]["predictions"]}


def test_no_reviews():
    p = predict.predictions(ClubData([Album(1, "A", "B")], [], []))
    assert [(u["album_id"], u["predictions"]) for u in p["upcoming"]] == [(1, [])]
    assert p["accuracy"]["model_mae"] is None
