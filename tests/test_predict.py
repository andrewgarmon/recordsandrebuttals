import random

from pytest import approx

import predict
from sheet_parser import Album, ClubData, Review

LISTENERS = ["X", "Y", "Z"]


def club(seed=0, upcoming=True):
    """X loves Jazz, Y hates it, everyone adds 10 to their own picks."""
    rng = random.Random(seed)
    albums, reviews = [], []
    for i in range(1, 41):
        genre = "Jazz" if i % 2 else "Rock"
        req = LISTENERS[i % 3]
        albums.append(Album(i, f"Artist {i}", f"Album {i}", req, decade="1990s", genres=(genre,)))
        for lst in LISTENERS:
            taste = {"X": 15, "Y": -15, "Z": 0}[lst] if genre == "Jazz" else 0
            own = 10 if lst == req else 0
            reviews.append(Review(i, lst, 70 + taste + own + rng.gauss(0, 3)))
    if upcoming:
        albums.append(Album(41, "Next", "Pick", "Y", decade="1990s", genres=("Jazz",)))
    return ClubData(albums, reviews, list(LISTENERS))


def test_levels_mark_own_picks():
    base = predict.album_levels(Album(1, "A", "B", "X", decade="1970s", genres=("Rock", "Pop", "Jazz")))
    assert base == {"genre": ["Rock", "Pop"], "decade": ["1970s"], "popularity": [], "length": []}
    assert predict.levels_for(base, "X", "X")["requester"] == [predict.OWN_PICK]
    assert predict.levels_for(base, "X", "Y")["requester"] == ["X"]
    assert predict.levels_for(base, None, "Y")["requester"] == []


def test_fit_learns_each_listeners_taste_and_own_pick_bump():
    model = predict.fit(predict._rows(club()), {f: 1.0 for f in predict.FACTORS})
    jazz = {"genre": ["Jazz"], "requester": ["Z"]}
    rock = {"genre": ["Rock"], "requester": ["Z"]}
    gap = {lst: model.predict(lst, jazz)[0] - model.predict(lst, rock)[0] for lst in LISTENERS}
    assert gap["X"] == approx(15, abs=3)
    assert gap["Y"] == approx(-15, abs=3)
    assert gap["Z"] == approx(0, abs=3)
    own = model.predict("Y", {"genre": ["Rock"], "requester": [predict.OWN_PICK]})[0]
    assert own - model.predict("Y", {"genre": ["Rock"], "requester": ["X"]})[0] == approx(10, abs=3)


def test_unknown_listener_or_level_falls_back_to_the_club():
    model = predict.fit(predict._rows(club()), {f: 1.0 for f in predict.FACTORS})
    value, parts = model.predict("Newcomer", {"genre": ["Polka"]})
    assert value == approx(model.club_mean)
    assert parts["genre"] == 0


def test_backtest_never_sees_the_hidden_album():
    albums = [Album(i, "A", str(i), "Y", genres=("Rock",)) for i in range(1, 6)]
    albums.append(Album(6, "A", "6", "Y", genres=("Weird",)))
    reviews = [Review(i, "X", 50) for i in range(1, 6)] + [Review(6, "X", 100)]
    results = predict.backtest(ClubData(albums, reviews, ["X"]), {f: 1.0 for f in predict.FACTORS})
    hidden = next(r for r in results if r["album_id"] == 6)
    assert hidden["predicted"] == approx(50)
    assert hidden["baseline"] == approx(50)


def test_predictions_cover_the_upcoming_album_and_beat_the_average():
    p = predict.predictions(club())
    assert [u["album_id"] for u in p["upcoming"]] == [41]
    assert p["upcoming"][0]["requester"] == "Y"
    assert p["upcoming"][0]["details"] == {"genre": ["Jazz"], "decade": ["1990s"], "popularity": [], "length": []}
    preds = {x["listener"]: x for x in p["upcoming"][0]["predictions"]}
    # Y requested it but hates jazz; X loves jazz.
    assert preds["X"]["predicted"] > preds["Z"]["predicted"]
    assert preds["Y"]["reasons"][0]["factor"] in p["factors_used"]
    assert {r["factor"] for x in preds.values() for r in x["reasons"]} <= set(p["factors_used"])
    assert "genre" in p["factors_used"]
    assert p["accuracy"]["model_mae"] < p["accuracy"]["baseline_mae"]
    assert set(p["accuracy"]["listeners"]) == set(LISTENERS)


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


def test_upcoming_details_use_the_sites_bands():
    data = club(upcoming=False)
    data.albums.append(Album(41, "Next", "Pick", "Y", decade="2000s", genres=("Rock", "Pop"), listeners=250_000, duration=40 * 60))
    details = predict.predictions(data)["upcoming"][0]["details"]
    assert details == {"genre": ["Rock", "Pop"], "decade": ["2000s"], "popularity": ["Well known"], "length": ["35–45 min"]}
