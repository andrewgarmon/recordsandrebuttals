import json
import math

import pytest

import analytics
import core
from sheet_parser import Album, ClubData, Review

# Fixture recap (0-100 scale), album_id: requester -> scores
#   1 Abbey Road   (Alice): Alice 90, Bob 70,  Carol 80
#   2 Let It Bleed (Bob):   Alice 80, Bob 90,  Carol 70
#   3 IV           (Carol): Alice 70, Bob 100, Carol 90
#   4 OK Computer  (Bob):   Alice 0,  Bob 100


def approx(x):
    return pytest.approx(x, rel=1e-9, abs=1e-9)


def test_helpers():
    assert analytics.mean([]) is None
    assert analytics.stdev([5.0]) is None
    assert analytics.stdev([1.0, 3.0]) == approx(math.sqrt(2))
    assert analytics.pearson([1, 2, 3], [2, 4, 6]) == approx(1.0)
    assert analytics.pearson([1, 1, 1], [2, 4, 6]) is None
    assert analytics.round_floats({"a": [1.23456, None, 2]}) == {"a": [1.23, None, 2]}


def test_album_stats(club):
    rows = {r["album_id"]: r for r in analytics.album_stats(club)}
    assert rows[1]["mean"] == approx(80) and rows[1]["stdev"] == approx(10)
    assert rows[3]["mean"] == approx(260 / 3)
    assert rows[4]["count"] == 2 and rows[4]["min"] == 0 and rows[4]["max"] == 100
    assert rows[4]["median"] == approx(50)


def test_album_slugs_are_titles_and_stay_put():
    albums = [
        Album(1, "Glass Harbor", "Tidewater"),
        Album(2, "Moss Choir", "Tidewater"),  # title taken: artist in front
        Album(3, "Paper Lanterns", "1989"),  # all digits: artist in front
        Album(4, "Café Mirage", "Señales del Sur!"),
        Album(5, "???", "!!!"),
        Album(6, "Moss Choir", "Tidewater"),  # both taken: numbered
    ]
    assert analytics.album_slugs(albums) == {
        1: "tidewater", 2: "moss-choir-tidewater", 3: "paper-lanterns-1989",
        4: "senales-del-sur", 5: "album-5", 6: "moss-choir-tidewater-2",
    }
    # A later album never changes an earlier one's address.
    assert analytics.album_slugs(albums[:2]) == {1: "tidewater", 2: "moss-choir-tidewater"}


def test_album_with_no_reviews_has_none_stats():
    data = ClubData(albums=[Album(1, "A", "B")], reviews=[], listeners=["X"])
    row = analytics.album_stats(data)[0]
    assert row["count"] == 0 and row["mean"] is None and row["stdev"] is None
    assert analytics.leaderboards([row]) == {
        "top": [], "bottom": [], "most_divisive": [], "most_unanimous": []
    }


def test_leaderboards(club):
    lb = analytics.leaderboards(analytics.album_stats(club))
    assert lb["top"] == [3, 1, 2, 4]  # 1 and 2 tie on mean -> album_id order
    assert lb["bottom"] == [4, 1, 2, 3]
    assert lb["most_divisive"][0] == 4
    # 1 and 2 tie on stdev (10) and mean (80) -> album_id order
    assert lb["most_unanimous"][:2] == [1, 2]


def test_unanimous_breaks_stdev_ties_by_higher_mean():
    albums = [Album(1, "A", "Low"), Album(2, "A", "High")]
    reviews = [
        Review(1, "X", 40), Review(1, "Y", 50),
        Review(2, "X", 90), Review(2, "Y", 100),
    ]
    rows = analytics.album_stats(ClubData(albums, reviews, ["X", "Y"]))
    assert analytics.leaderboards(rows)["most_unanimous"] == [2, 1]


def test_overview(club):
    ov = analytics.overview(club)
    assert ov["album_count"] == 4
    assert ov["review_count"] == 11
    assert ov["listener_count"] == 3
    assert ov["max_score_count"] == 2
    assert ov["zero_score_count"] == 1
    assert ov["mean"] == approx(840 / 11)


def test_track_counts(club):
    tracks = analytics.track_counts(club)
    fav = {(t["album_id"], t["track"]): t["count"] for t in tracks["favorite"]}
    assert fav[(1, "Come Together")] == 1
    least = tracks["least_favorite"]
    assert {(t["album_id"], t["track"]) for t in least} == {(1, "Octopus's Garden"), (3, "Four Sticks")}


def test_track_counts_aggregate_same_track():
    albums = [Album(1, "A", "B")]
    reviews = [Review(1, "X", 50, "Song"), Review(1, "Y", 60, "Song"), Review(1, "Z", 70, "Other")]
    fav = analytics.track_counts(ClubData(albums, reviews, ["X", "Y", "Z"]))["favorite"]
    assert fav[0] == {
        "album_id": 1, "track": "Song", "score": 1.0, "count": 2, "listeners": ["X", "Y"],
        "favorite_count": 2, "least_favorite_count": 0,
    }


def test_rank():
    assert analytics._rank(90, [90, 30, 60]) == 1
    assert analytics._rank(30, [90, 30, 60]) == 0
    assert analytics._rank(60, [90, 30, 60]) == 0.5
    assert analytics._rank(80, [80, 80, 50]) == 0.75  # ties share places 1 and 2
    assert analytics._rank(70, [70]) == 0.5


def test_track_score_weights_picks_by_album_club_rank():
    albums = [Album(1, "A", "Loved"), Album(2, "B", "Panned"), Album(3, "C", "Middling")]
    reviews = [
        # The club's top album (avg 80) gives a full-weight favorite and a
        # harmless least favorite; its bottom album (avg 40) the reverse.
        Review(1, "X", 90, "Hit", "Filler"),
        Review(2, "X", 30, "Single", "Dud"),
        Review(3, "X", 60),
        Review(1, "Z", 70, "Hit"),
        Review(2, "Z", 50),
    ]
    tracks = analytics.track_counts(ClubData(albums, reviews, ["X", "Z"]))
    fav = [(t["track"], t["score"]) for t in tracks["favorite"]]
    least = [(t["track"], t["score"]) for t in tracks["least_favorite"]]
    assert fav == [("Hit", 2.0), ("Single", 0.0)]
    assert least == [("Dud", -1.0), ("Filler", 0.0)]


def test_track_picked_both_ways_nets_out():
    # Album 1 sits in the middle of the club's ranking, so each pick weighs 0.5.
    albums = [Album(1, "A", "One"), Album(2, "B", "Two"), Album(3, "C", "Three")]
    reviews = [
        Review(1, "X", 70, "Song"), Review(2, "X", 40), Review(3, "X", 90),
        Review(1, "Y", 70, None, "Song"), Review(2, "Y", 50), Review(3, "Y", 95),
    ]
    tracks = analytics.track_counts(ClubData(albums, reviews, ["X", "Y"]))
    song = tracks["favorite"][0]
    assert (song["score"], song["favorite_count"], song["least_favorite_count"]) == (0.0, 1, 1)
    assert tracks["least_favorite"][0]["score"] == 0.0


def test_tracks_join_on_album_id_not_title():
    # Two different albums with the same title must not be merged.
    albums = [Album(1, "Artist One", "Greatest Hits"), Album(2, "Artist Two", "Greatest Hits")]
    reviews = [Review(1, "X", 50, "Song"), Review(2, "X", 90, "Song")]
    data = ClubData(albums, reviews, ["X"])
    fav = analytics.track_counts(data)["favorite"]
    assert sorted((t["album_id"], t["count"]) for t in fav) == [(1, 1), (2, 1)]
    rows = {r["album_id"]: r["mean"] for r in analytics.album_stats(data)}
    assert rows == {1: 50, 2: 90}


def test_listener_requester_matrix(club):
    m = analytics.listener_requester_matrix(club)
    assert m["Alice"]["Alice"] == approx(90)
    assert m["Alice"]["Bob"] == approx(40)
    assert m["Alice"]["Carol"] == approx(70)
    assert m["Carol"]["Bob"] == approx(70)


def test_deviation_matrix(club):
    dev = analytics.deviation_matrix(club)
    m = dev["matrix"]
    assert m["Alice"]["Bob"] == approx(math.sqrt(2850))
    assert m["Bob"]["Alice"] == m["Alice"]["Bob"]
    assert m["Alice"]["Carol"] == approx(math.sqrt(200))
    assert m["Alice"]["Alice"] is None
    assert dev["overlap"]["Alice"]["Bob"] == 4
    assert dev["average"]["Alice"] == approx((math.sqrt(2850) + math.sqrt(200)) / 2)


def test_deviation_average_ignores_diagonal_and_no_overlap():
    albums = [Album(1, "A", "One"), Album(2, "A", "Two")]
    reviews = [Review(1, "X", 50), Review(1, "Y", 70), Review(2, "Z", 10)]
    dev = analytics.deviation_matrix(ClubData(albums, reviews, ["X", "Y", "Z"]))
    assert dev["matrix"]["X"]["Z"] is None  # no overlap
    assert dev["average"]["X"] == approx(20)  # only Y counts, not a fake 0
    assert dev["average"]["Z"] is None


def test_makeups_count_from_when_someone_joined():
    from sheet_parser import Album, ClubData, Review

    albums = [Album(i, f"a{i}", f"t{i}", "Z") for i in range(1, 11)]  # 10 is the upcoming pick: nobody's scored it
    scored = {
        "Old": range(1, 10),  # every heard album
        "Late": [2, 5, 6, 7, 9],  # caught up on #2, joined at #5, missed #8
        "Gone": [1, 2, 3],  # stopped after #3: still owes the rest
        "Once": [4],  # never three in a row: from their first score
    }
    reviews = [Review(aid, who, 70.0) for who, ids in scored.items() for aid in ids]
    p = analytics.listener_profiles(ClubData(albums=albums, reviews=reviews, listeners=["Old", "Late", "Gone", "Once", "Never"]))
    assert (p["Old"]["joined_album_id"], p["Old"]["makeup_album_ids"]) == (1, [])
    assert (p["Late"]["joined_album_id"], p["Late"]["makeup_album_ids"]) == (5, [8])
    assert (p["Gone"]["joined_album_id"], p["Gone"]["makeup_album_ids"]) == (1, [4, 5, 6, 7, 8, 9])
    assert (p["Once"]["joined_album_id"], p["Once"]["makeup_album_ids"]) == (4, [5, 6, 7, 8, 9])
    assert (p["Never"]["joined_album_id"], p["Never"]["makeup_album_ids"]) == (None, [])


def test_listener_profiles(club):
    p = analytics.listener_profiles(club)
    alice = p["Alice"]
    assert alice["avg_given"] == approx(60)
    assert alice["favorite_album_ids"] == [1]
    assert alice["least_favorite_album_ids"] == [4]
    assert alice["avg_received"] == approx(75)  # Bob 70 + Carol 80, own 90 excluded
    assert alice["received_by_listener"] == {"Bob": approx(70), "Carol": approx(80)}
    assert alice["requested_album_ids"] == [1]
    assert "Alice" not in alice["deviation"]
    assert p["Bob"]["favorite_album_ids"] == [3, 4]  # tie kept
    assert p["Bob"]["stdev_given"] == approx(math.sqrt(200))


def test_superlatives(club):
    s = analytics.superlatives(analytics.listener_profiles(club))
    assert s["harshest"] == {"listeners": ["Alice"], "value": approx(60)}
    assert s["most_generous"]["listeners"] == ["Bob"]
    assert s["most_consistent"]["listeners"] == ["Carol"]
    assert s["most_volatile"]["listeners"] == ["Alice"]
    assert s["most_active"] == {"listeners": ["Alice", "Bob"], "value": 4.0}


def test_superlatives_name_an_active_winner_too(club):
    s = analytics.superlatives(analytics.listener_profiles(club), inactive=["Alice"])
    assert s["harshest"]["listeners"] == ["Alice"]  # still the overall answer
    assert s["harshest"]["active"] == {"listeners": ["Carol"], "value": approx(80)}
    assert s["most_active"]["active"]["listeners"] == ["Bob"]


def test_inactive_members(club, monkeypatch):
    # Albums 1-5 in the fixture; the latest two are Alice's no-artist row
    # (everyone scored) and Bob's OK Computer (Carol left it blank).
    monkeypatch.setattr(core, "ACTIVE_WINDOW", 1)
    club.__dict__.pop("_index", None)
    assert analytics.build_payload(club)["inactive_listeners"] == ["Carol"]
    monkeypatch.setattr(core, "ACTIVE_WINDOW", 2)
    club.__dict__.pop("_index", None)
    payload = analytics.build_payload(club)
    assert payload["inactive_listeners"] == []
    assert payload["active_window"] == 2


def test_picking_counts_as_active(club, monkeypatch):
    # Nobody has scored the latest album yet, but its requester is active.
    club.reviews = [r for r in club.reviews if r.album_id != max(a.album_id for a in club.albums)]
    monkeypatch.setattr(core, "ACTIVE_WINDOW", 1)
    club.__dict__.pop("_index", None)
    assert analytics.build_payload(club)["inactive_listeners"] == ["Alice", "Carol"]


def test_requester_leaderboard_excludes_self(club):
    board = analytics.requester_leaderboard(club)
    assert [r["requester"] for r in board] == ["Carol", "Alice", "Bob"]
    by = {r["requester"]: r for r in board}
    assert by["Carol"]["avg_reception"] == approx(85)
    assert by["Alice"]["avg_reception"] == approx(75)
    assert by["Bob"]["avg_reception"] == approx(37.5)
    assert by["Bob"]["avg_score"] == approx(50)
    assert by["Bob"]["picks"] == 2
    assert by["Bob"]["best_album_ids"] == [2]
    assert by["Bob"]["worst_album_ids"] == [4]


def test_requester_with_only_self_reviews():
    albums = [Album(1, "A", "B", requester="X")]
    reviews = [Review(1, "X", 90)]
    board = analytics.requester_leaderboard(ClubData(albums, reviews, ["X"]))
    assert board == [
        {
            "requester": "X", "picks": 1, "review_count": 0, "avg_reception": None,
            "avg_score": None, "best_album_ids": [], "worst_album_ids": [],
        }
    ]


def test_decades(club):
    decades = analytics.decade_breakdown(club, analytics.album_stats(club))
    assert [d["decade"] for d in decades] == ["1960s", "1970s", "1990s"]
    assert decades[0]["album_count"] == 2 and decades[0]["mean"] == approx(80)
    # Abbey Road and Let It Bleed both average 80: a tie lists both, best and worst.
    assert decades[0]["best_album_ids"] == decades[0]["worst_album_ids"] == [1, 2]
    assert decades[1]["best_album_ids"] == [3]


def test_decade_sort_key():
    assert analytics._decade_sort_key("60s") == 1960
    assert analytics._decade_sort_key("00s") == 2000
    assert analytics._decade_sort_key("1980s") == 1980


def test_year_correlation(club):
    yc = analytics.year_correlation(analytics.album_stats(club))
    assert len(yc["points"]) == 4
    assert yc["pearson_r"] < 0  # the 1997 album scored lowest


def test_score_histogram_bands_and_perfect_scores():
    h = analytics.score_histogram([0, 4, 5, 84, 95, 99, 100])
    assert len(h) == 20 and h[0] == {"lo": 0, "hi": 4, "count": 2}
    assert h[1]["count"] == 1 and h[16] == {"lo": 80, "hi": 84, "count": 1}
    assert h[-1] == {"lo": 95, "hi": 100, "count": 3}  # 100 joins the top band
    assert sum(b["count"] for b in analytics.score_histogram([])) == 0


def test_release_years_fill_gaps():
    albums = [Album(1, "The Hollow Pines", "A", release_year=1990),
              Album(2, "Marrow Lane", "B", release_year=1993),
              Album(3, "Marrow Lane", "C", release_year=1990),
              Album(4, "Velvet Oyster", "Undated")]
    years = analytics.release_years(analytics.album_stats(ClubData(albums, [], [])))
    assert years == [{"year": 1990, "count": 2}, {"year": 1991, "count": 0},
                     {"year": 1992, "count": 0}, {"year": 1993, "count": 1}]
    assert analytics.release_years([]) == []


def test_profile_hot_takes_and_histograms(club):
    profiles = analytics.listener_profiles(club)
    alice = profiles["Alice"]
    assert len(alice["hot_takes"]) <= analytics.PROFILE_TAKES_N
    assert alice["hot_takes"][0]["album_id"] == 4 and alice["hot_takes"][0]["delta"] == -100
    assert all(t["listener"] == "Alice" for t in alice["hot_takes"])
    assert sum(b["count"] for b in alice["given_histogram"]) == alice["review_count"]
    assert sum(b["count"] for b in alice["received_histogram"]) == alice["received_count"]


def test_hot_takes(club):
    takes = analytics.hot_takes(club)
    assert takes[0] == {
        "album_id": 4, "listener": "Alice", "score": 0, "club_avg": 100, "delta": -100
    }
    assert takes[1]["listener"] == "Bob" and takes[1]["delta"] == 100


def test_hot_takes_skip_single_reviewer_albums():
    albums = [Album(1, "A", "B")]
    assert analytics.hot_takes(ClubData(albums, [Review(1, "X", 0)], ["X"])) == []


def test_reviews_for_unknown_albums_ignored():
    data = ClubData([Album(1, "A", "B")], [Review(1, "X", 50), Review(99, "X", 0)], ["X"])
    assert analytics.overview(data)["review_count"] == 1


def test_full_precision_until_payload():
    albums = [Album(1, "A", "B")]
    reviews = [Review(1, "X", 1), Review(1, "Y", 1), Review(1, "Z", 2)]
    data = ClubData(albums, reviews, ["X", "Y", "Z"])
    assert analytics.album_stats(data)[0]["mean"] == approx(4 / 3)
    assert analytics.build_payload(data)["albums"][0]["mean"] == 1.33


def test_payload_is_json_serializable_and_complete(club):
    payload = analytics.build_payload(club)
    text = json.dumps(payload, allow_nan=False)
    assert json.loads(text) == payload
    assert set(payload) >= {
        "score_scale", "listeners", "requesters", "overview", "albums", "leaderboards",
        "tracks", "profiles", "stats", "predictions",
    }
    assert payload["score_scale"] == {"min": 0, "max": 100}
    assert payload["requesters"] == ["Alice", "Bob", "Carol"]
    assert "timeline" not in payload["stats"] and "hot_takes" not in payload["stats"]
    assert sum(b["count"] for b in payload["stats"]["score_histogram"]) == len(club.reviews)


def test_empty_payload():
    payload = analytics.build_payload(ClubData())
    assert payload["overview"]["album_count"] == 0
    assert payload["stats"]["superlatives"]["harshest"]["listeners"] == []
    assert payload["inactive_listeners"] == []
    json.dumps(payload, allow_nan=False)


def test_trend_line_ends_and_log_fit():
    import analytics

    t = analytics.trend_line([1, 2, 3, 4], [10, 20, 30, 40])
    assert t == {"x": [1, 4], "y": [10.0, 40.0]}
    # Fit on log10(x), ends still in x units (a log axis draws it straight).
    t = analytics.trend_line([10, 100, 1000], [1, 2, 3], fit_xs=[1, 2, 3])
    assert t["x"] == [10, 1000] and t["y"] == [1.0, 3.0]
    assert analytics.trend_line([1, 2], [3, 4]) is None
    assert analytics.trend_line([5, 5, 5], [1, 2, 3]) is None


def test_album_pages_rank_reviews_and_guesses(club):
    guesses = [{"album_id": 1, "listener": "Bob", "predicted": 75.0}, {"album_id": 1, "listener": "Carol", "predicted": 85.0}]
    pages = analytics.album_pages(club, guesses)
    assert set(pages) == {"1", "2", "3", "4"}
    p1 = pages["1"]
    # Averages: 3 = 86.7, 1 = 2 = 80 (shared place), 4 = 50.
    assert (pages["3"]["rank"], p1["rank"], pages["2"]["rank"], pages["4"]["rank"]) == (1, 2, 2, 4)
    assert p1["ranked"] == 4
    assert [r["listener"] for r in p1["reviews"]] == ["Alice", "Carol", "Bob"]  # highest score first
    alice = p1["reviews"][0]
    assert alice["score"] == 90 and alice["usual"] == approx(60) and alice["vs_usual"] == approx(30)
    assert alice["predicted"] is None
    # Bob gave 70, Carol 80; the model guessed 75 and 85.
    assert p1["predicted_mean"] == approx(80) and p1["predicted_actual_mean"] == approx(75) and p1["predicted_count"] == 2
    assert pages["2"]["predicted_mean"] is None and pages["2"]["predicted_count"] == 0


def test_album_pages_shared_tracks_and_unscored_album():
    albums = [Album(1, "A", "B"), Album(2, "A", "Next")]
    reviews = [
        Review(1, "X", 80, "Song", "Dud"), Review(1, "Y", 70, "Song", "Dud"),
        Review(1, "Z", 60, "Other", "Dud"),
    ]
    pages = analytics.album_pages(ClubData(albums, reviews, ["X", "Y", "Z"]))
    assert pages["1"]["shared"] == [
        {"side": "favorite", "track": "Song", "listeners": ["X", "Y"]},
        {"side": "least_favorite", "track": "Dud", "listeners": ["X", "Y", "Z"]},
    ]
    assert pages["2"] == {
        "rank": None, "ranked": 1, "reviews": [], "predicted_mean": None, "predicted_actual_mean": None,
        "predicted_count": 0, "shared": [], "popularity_band": None,
    }


def test_album_pages_name_the_popularity_band():
    albums = [Album(1, "A", "B", popularity=80.0)]
    assert analytics.album_pages(ClubData(albums, [], []))["1"]["popularity_band"] == "Massive"


def test_payload_album_pages_take_the_backtest():
    albums = [Album(i, "A", f"Album {i}", requester="X" if i % 2 else "Y") for i in range(1, 8)]
    reviews = [Review(i, lst, 50 + 5 * i + (10 if lst == "X" else 0)) for i in range(1, 8) for lst in ("X", "Y")]
    payload = analytics.build_payload(ClubData(albums, reviews, ["X", "Y"]))
    assert "backtest" not in payload["predictions"]
    guessed = [r for p in payload["album_pages"].values() for r in p["reviews"] if r["predicted"] is not None]
    assert guessed  # the backtest landed on the album pages
