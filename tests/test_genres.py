import pytest

import albumfacts
import analytics
import genre_tree
import lookups
from sheet_parser import Album, ClubData, Review


def fake_api(routes):
    """get_json stand-in: the first route whose key is in the URL wins."""

    def get_json(url):
        for key, body in routes.items():
            if key in url:
                return body
        return {}

    return get_json


def tags(**counts):
    return [{"name": name.replace("_", " "), "count": n} for name, n in counts.items()]


# A small tree of its own, so these don't change as genre_tree.txt does.
TREE = genre_tree.parse_tree("""\
Rock
  [[Alternative Rock]] | Alternative
    [[Indie Rock]]
      Slacker Rock
  [[Pop Rock]]
    Jangle Pop
  Psychedelic Rock
Pop
  @Pop Rock
Punk
  Punk Rock
    Ska Punk
Metal
  Heavy Metal
Hip Hop | Rap
  Jazz Rap
Jazz
  @Jazz Rap
R&B / Soul / Funk | R&B
  Soul
Psychedelia
  @Psychedelic Rock
Regional Music
  Hispanic Music
    Reggaeton
  African
    Jùjú
  Caribbean Music
    [[Reggae / Ska / Dancehall]]
      Ska
        @Ska Punk
""")
PLACE = albumfacts.make_placer(TREE.places())


@pytest.mark.parametrize("name, expected", [
    # Names the tree lists walk up to their top level.
    ("heavy metal", ["Metal"]), ("hip hop", ["Hip Hop"]), ("Rap", ["Hip Hop"]), ("R&B", ["R&B / Soul / Funk"]),
    ("indie rock", ["Indie Rock"]), ("slacker rock", ["Indie Rock"]), ("Alternative", ["Alternative Rock"]),
    ("jazz rap", ["Hip Hop", "Jazz"]), ("psychedelic rock", ["Rock", "Psychedelia"]),  # two parents
    ("ska punk", ["Punk", "Reggae / Ska / Dancehall"]), ("ska", ["Reggae / Ska / Dancehall"]),
    ("jangle pop", ["Pop Rock"]), ("pop rock", ["Pop Rock"]), ("soul", ["R&B / Soul / Funk"]),
    ("Reggaetón", ["Regional Music"]), ("juju", ["Regional Music"]),  # accents don't count
    # Names it doesn't list place nowhere: no guessing.
    ("phonk", []), ("goregrind", []), ("lo-fi indie", []), ("demo", []),
])
def test_place(name, expected):
    assert list(PLACE(name)) == expected


def test_every_genre_in_the_repo_tree_places():
    tree = genre_tree.load_tree()
    assert tree.genres and all(tree.tops(g.name) for g in tree.genres.values())


def test_an_older_map_of_plain_lists_shares_evenly():
    # The Worker's KV holds a list map until the next refresh writes shares.
    assert albumfacts.make_placer({"skapunk": ["Punk", "Reggae"]})("Ska Punk") == {"Punk": 0.5, "Reggae": 0.5}


def test_without_a_tree_nothing_places():
    assert albumfacts.make_placer(None)("thrash metal") == {}


def test_musicbrainz_rejects_a_shorter_namesake():
    api = fake_api({"release-group/?": {"release-groups": [
        {"id": "b", "title": "Brandy", "primary-type": "Album", "artist-credit": [{"name": "Brandy", "artist": {"id": "x"}}]},
    ]}})
    assert lookups.musicbrainz_release_group("Brandy Senki", "BRANDY SENKI", api) is None
    assert lookups.same_artist("Ms. Lauryn Hill", "Lauryn Hill") and lookups.same_artist("Wu-Tang", "Wu-Tang Clan")


def test_rank_genres_weighs_votes():
    # Jagged Little Pill: "rock" is a catch-all, so the specific tags win.
    jlp = tags(rock=14, alternative_rock=13, indie_rock=4, pop_rock=6, pop=4)
    assert albumfacts.rank_genres(jlp, None, PLACE)[0] == "Alternative Rock"
    # Secondary genres need MIN_SHARE of the votes.
    assert albumfacts.rank_genres(tags(soul=11, rap=2, psychedelic_rock=1), None, PLACE) == ["R&B / Soul / Funk"]
    assert albumfacts.rank_genres([], None, PLACE) == []
    # A genre under two top levels splits its votes; names the tree doesn't list don't count.
    assert albumfacts.vote_shares(tags(ska_punk=4, phonk=9), PLACE) == ({"Punk": 0.5, "Reggae / Ska / Dancehall": 0.5}, 4)


def one(genre):
    """An album wholly in one top level."""
    return {"genres": (genre,), "genre_shares": ((genre, 1.0),)}


def genre_club():
    # Rock x3 (picked by A, A, B), Rap x3 (B, C, C), Jazz x1 (C), one unknown (A).
    albums = [
        Album(1, "r1", "r1", "A", **one("Rock")),
        Album(2, "r2", "r2", "A", genres=("Rock", "Metal"), genre_shares=(("Rock", 1.0),)),
        Album(3, "r3", "r3", "B", **one("Rock")),
        Album(4, "h1", "h1", "B", **one("Hip Hop")),
        Album(5, "h2", "h2", "C", **one("Hip Hop")),
        Album(6, "h3", "h3", "C", **one("Hip Hop")),
        Album(7, "j1", "j1", "C", **one("Jazz")),
        Album(8, "u1", "u1", "A"),
    ]
    # A loves rock, hates rap. B and C the reverse. Everyone gives 50 to the rest.
    scores = {
        "A": {1: 90, 2: 90, 3: 90, 4: 20, 5: 20, 6: 20, 7: 50, 8: 50},
        "B": {1: 30, 2: 30, 3: 30, 4: 80, 5: 80, 6: 80, 7: 50, 8: 50},
        "C": {1: 30, 2: 40, 3: 50, 4: 90, 5: 90, 6: 90, 7: 50, 8: 50},
    }
    reviews = [Review(aid, l, float(s)) for l, row in scores.items() for aid, s in row.items()]
    return ClubData(albums=albums, reviews=reviews, listeners=["A", "B", "C"])


def test_genre_breakdown():
    g = analytics.build_payload(genre_club())["genres"]
    by = {x["genre"]: x for x in g["genres"]}
    assert [x["genre"] for x in g["genres"]] == ["Hip Hop", "Rock", "Jazz", "Unknown"]
    assert by["Rock"]["album_count"] == 3 and by["Rock"]["requesters"] == {"A": 2, "B": 1}
    assert by["Rock"]["mean"] == pytest.approx(53.33, abs=0.01)
    assert by["Hip Hop"]["mean"] == pytest.approx(63.33, abs=0.01)
    assert g["chart_genres"] == ["Hip Hop", "Rock", "Jazz", "Other"]  # one Jazz album is enough; Unknown folds in
    assert g["album_genre"]["7"] == "Jazz" and g["album_genre"]["8"] == "Other"
    assert g["unknown_count"] == 1
    assert g["superlatives"]["most_loved"]["genres"] == ["Hip Hop"]
    assert g["superlatives"]["least_loved"]["genres"] == ["Jazz"]  # one album is enough to rank
    assert g["superlatives"]["most_picked"]["genres"] == ["Hip Hop", "Rock"]  # tie kept
    assert g["superlatives"]["most_varied_picker"] == {
        "requesters": ["B", "C"], "value": 2.0, "active": {"requesters": ["B", "C"], "value": 2.0},
    }
    assert g["by_requester"]["C"] == {"Hip Hop": 2, "Jazz": 1}


def test_tastes_count_own_picks():
    g = analytics.build_payload(genre_club())["genres"]
    t = g["tastes"]
    assert g["min_reviews"] == 3  # the listener page fades genres under it
    # A's own picks (1, 2, 8) count: A's rock is albums 1-3, against all eight scores.
    assert t["A"]["counts"] == {"Hip Hop": 3, "Rock": 3, "Jazz": 1, "Other": 1}
    assert t["A"]["avg"]["Rock"] == 90 and t["A"]["mean"] == pytest.approx(53.75)
    assert t["A"]["favorite"] == ["Rock"] and t["A"]["least_favorite"] == ["Hip Hop"]
    c = t["C"]
    assert c["counts"]["Hip Hop"] == 3  # C's own rap picks (5, 6) included
    assert c["affinity"]["Rock"] == pytest.approx(40 - c["mean"], abs=0.01)
    assert c["favorite"] == ["Hip Hop"] and c["least_favorite"] == ["Rock"]


def test_favorite_and_least_favorite_genre():
    # Z (picks nothing) scores three rock and three rap albums picked by Y.
    albums = [Album(i, f"a{i}", f"a{i}", "Y", **one("Rock" if i <= 3 else "Pop")) for i in range(1, 7)]
    reviews = [Review(i, "Z", 90.0 if i <= 3 else 60.0) for i in range(1, 7)]
    t = analytics.build_payload(ClubData(albums=albums, reviews=reviews, listeners=["Y", "Z"]))["genres"]["tastes"]["Z"]
    assert t["favorite"] == ["Rock"] and t["least_favorite"] == ["Pop"]
    assert t["affinity"] == {"Rock": 15.0, "Pop": -15.0}


def test_a_fusion_counts_half_to_each_top_level():
    # Three Pop Rock albums (half Pop, half Rock) and three Pop albums.
    pr = {"genres": ("Pop", "Rock"), "genre_shares": (("Pop", 0.5), ("Rock", 0.5))}
    albums = [Album(i, f"a{i}", f"a{i}", "Y", **(pr if i <= 3 else one("Pop"))) for i in range(1, 7)]
    reviews = [Review(i, "Z", 90.0 if i <= 3 else 60.0) for i in range(1, 7)]
    g = analytics.build_payload(ClubData(albums=albums, reviews=reviews, listeners=["Y", "Z"]))["genres"]
    by = {x["genre"]: x for x in g["genres"]}
    assert by["Pop"]["album_count"] == 4.5 and by["Rock"]["album_count"] == 1.5
    assert by["Pop"]["album_mean"] == pytest.approx((1.5 * 90 + 3 * 60) / 4.5)  # each album weighed by its share
    assert by["Rock"]["album_mean"] == 90 and by["Pop"]["requesters"] == {"Y": 4.5}
    assert g["chart_genres"] == ["Pop", "Rock"]  # 1.5 Rock albums are enough for a chart genre
    assert g["other"] is None
    assert g["album_shares"]["1"] == {"Pop": 0.5, "Rock": 0.5} and g["album_genre"]["1"] == "Pop"  # first on a tie
    assert g["by_requester"]["Y"] == {"Pop": 4.5, "Rock": 1.5}
    assert g["tastes"]["Z"]["counts"] == {"Pop": 4.5, "Rock": 1.5}


def test_camps_count_who_likes_a_genre_more_or_less_than_usual():
    # Y picks three Rock and three Pop albums. W and X like Rock more than
    # their usual and Pop less; Z the reverse. Rock and Pop split 2-1 each.
    albums = [Album(i, f"a{i}", f"a{i}", "Y", **one("Rock" if i <= 3 else "Pop")) for i in range(1, 7)]
    likes = {"W": (90, 60), "X": (80, 70), "Z": (50, 95)}
    reviews = [Review(i, l, float(rock if i <= 3 else pop)) for l, (rock, pop) in likes.items() for i in range(1, 7)]
    g = analytics.build_payload(ClubData(albums=albums, reviews=reviews, listeners=["W", "X", "Y", "Z"]))["genres"]
    by = {x["genre"]: x for x in g["genres"]}
    assert {k: by["Rock"]["camps"][k] for k in ("more", "less")} == {"more": 2, "less": 1}
    assert {k: by["Pop"]["camps"][k] for k in ("more", "less")} == {"more": 1, "less": 2}
    # An even 2-1 split both ways: the tie goes to the genre whose leanings sit
    # furthest apart. Pop's run from -15 (W) to +22.5 (Z), Rock's from -22.5 to +15: a tie too.
    split = g["superlatives"]["most_split"]
    assert split["genres"] == ["Pop", "Rock"] and (split["more"], split["less"]) == (1, 2)
    assert g["variety"] == {"Y": 2.0}


def test_no_genres_at_all():
    g = analytics.build_payload(ClubData(albums=[Album(1, "a", "b", "A")], reviews=[], listeners=["A"]))["genres"]
    assert g["chart_genres"] == ["Other"] and g["unknown_count"] == 1
    assert g["superlatives"]["most_loved"] == {"genres": [], "value": None}


def test_one_score_is_enough_for_a_favorite_genre():
    # Z scores one Rock album high and three Pop albums lower: Rock is still the favorite.
    albums = [Album(i, f"a{i}", f"a{i}", "Y", **one("Rock" if i == 1 else "Pop")) for i in range(1, 5)]
    reviews = [Review(1, "Z", 95.0)] + [Review(i, "Z", 60.0) for i in range(2, 5)]
    t = analytics.build_payload(ClubData(albums=albums, reviews=reviews, listeners=["Y", "Z"]))["genres"]["tastes"]["Z"]
    assert t["favorite"] == ["Rock"] and t["least_favorite"] == ["Pop"]


def test_predicted_favorite_allows_for_genres_with_few_albums(monkeypatch):
    # Z scores one Metal album 90, ten Rock albums 89 and ten Pop albums 60.
    # On averages alone Metal wins; blended with 3 albums at Z's usual, Rock does.
    import genre_stats
    monkeypatch.setattr(genre_stats, "prior_albums", lambda groups: 3.0)
    kinds = ["Metal"] + ["Rock"] * 10 + ["Pop"] * 10
    albums = [Album(i, f"a{i}", f"a{i}", "Y", **one(g)) for i, g in enumerate(kinds, 1)]
    reviews = [Review(i, "Z", {"Metal": 90.0, "Rock": 89.0, "Pop": 60.0}[g]) for i, g in enumerate(kinds, 1)]
    g = analytics.build_payload(ClubData(albums=albums, reviews=reviews, listeners=["Y", "Z"]))["genres"]
    t = g["tastes"]["Z"]
    usual = (90 + 890 + 600) / 21
    assert t["favorite"] == ["Metal"] and t["predicted_favorite"] == ["Rock"]
    assert t["predicted_least_favorite"] == ["Pop"]
    assert t["predicted"]["Metal"] == pytest.approx((90 + 3 * usual) / 4, abs=0.01)  # the usual is rounded
    assert t["predicted"]["Rock"] == pytest.approx((890 + 3 * usual) / 13, abs=0.01)
    assert g["prior_albums"] == 3.0


def test_prior_albums_is_noise_over_real_spread():
    import genre_stats
    # Every score matches its genre average: no noise, so no phantom albums.
    assert genre_stats.prior_albums([([(80.0, 1), (80.0, 1)], 5.0), ([(70.0, 1), (70.0, 1)], -5.0)]) == 0
    # Scores 10 apart around averages that sit right at the usual: all noise, no real spread.
    assert genre_stats.prior_albums([([(70.0, 1), (90.0, 1)], 0.0), ([(70.0, 1), (90.0, 1)], 0.0)]) is None
    # Noise 200 per score (two at ±10, one degree of freedom); leans of ±20 over
    # 2 albums each: real spread 400 - 200 / 2 = 300, so 200 / 300 phantom albums.
    assert genre_stats.prior_albums([([(60.0, 1), (80.0, 1)], 20.0), ([(60.0, 1), (80.0, 1)], -20.0)]) == pytest.approx(2 / 3)
    assert genre_stats.prior_albums([]) is None
