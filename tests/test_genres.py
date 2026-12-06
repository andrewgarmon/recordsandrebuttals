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


PLACE = albumfacts.make_placer(genre_tree.load_tree().places())  # the repo's tree


@pytest.mark.parametrize("name, expected", [
    # Names the tree lists walk up to their top level.
    ("heavy metal", ["Metal"]), ("thrash metal", ["Metal"]), ("nu metal", ["Metal"]),
    ("hip hop", ["Hip Hop"]), ("jazz rap", ["Hip Hop", "Jazz"]), ("trap", ["Hip Hop"]), ("trip hop", ["Electronic"]),
    ("indie rock", ["Indie Rock"]), ("slacker rock", ["Indie Rock"]), ("britpop", ["Alternative Rock"]),
    ("post-grunge", ["Alternative Rock"]), ("post-punk", ["Punk"]), ("emo", ["Punk"]), ("midwest emo", ["Punk"]),
    ("ska punk", ["Punk", "Reggae / Ska / Dancehall"]), ("ska", ["Reggae / Ska / Dancehall"]), ("uk garage", ["Dance"]), ("garage rock", ["Rock"]),
    ("jangle pop", ["Pop Rock"]), ("pop rock", ["Pop Rock"]), ("indie pop", ["Pop"]), ("synth-pop", ["Pop", "Electronic"]),
    ("indie folk", ["Folk"]), ("folk rock", ["Rock", "Folk"]), ("singer-songwriter", ["Singer-Songwriter"]),
    ("chicago blues", ["Blues"]), ("blues rock", ["Rock", "Blues"]), ("contemporary r&b", ["R&B / Soul / Funk"]),
    ("soul", ["R&B / Soul / Funk"]), ("disco", ["Dance"]), ("psychedelic rock", ["Rock", "Psychedelia"]),
    ("jùjú", ["Regional Music"]), ("afrobeat", ["Regional Music"]), ("reggaeton", ["Regional Music"]),
    ("new wave", ["Rock"]), ("Hip Hop", ["Hip Hop"]), ("R&B", ["R&B / Soul / Funk"]), ("Electro", ["Electronic"]),
    ("Alternative", ["Alternative Rock"]), ("Latin Music", ["Regional Music"]),
    ("Reggaetón", ["Regional Music"]), ("juju", ["Regional Music"]),  # accents don't count
    # Names it doesn't list place nowhere: no guessing.
    ("phonk", []), ("goregrind", []), ("lo-fi indie", []), ("demo", []),
])
def test_place(name, expected):
    assert PLACE(name) == expected


def test_without_a_tree_nothing_places():
    assert albumfacts.make_placer(None)("thrash metal") == []


def test_musicbrainz_rejects_a_shorter_namesake():
    api = fake_api({"release-group/?": {"release-groups": [
        {"id": "b", "title": "Brandy", "primary-type": "Album", "artist-credit": [{"name": "Brandy", "artist": {"id": "x"}}]},
    ]}})
    assert lookups.musicbrainz_release_group("Brandy Senki", "BRANDY SENKI", api) is None
    assert lookups.same_artist("Ms. Lauryn Hill", "Lauryn Hill") and lookups.same_artist("Wu-Tang", "Wu-Tang Clan")


def test_rank_genres_weighs_votes():
    # Jagged Little Pill: "rock" is a catch-all, so the specific tags win.
    jlp = tags(rock=14, alternative_rock=13, post_grunge=8, pop_rock=6, pop=4, singer_songwriter=2)
    assert albumfacts.rank_genres(jlp, None, PLACE)[0] == "Alternative Rock"
    # Secondary genres need MIN_SHARE of the votes.
    assert albumfacts.rank_genres(tags(soul=11, funk=4, smooth_soul=2, psychedelic_rock=1), None, PLACE) == ["R&B / Soul / Funk"]
    assert albumfacts.rank_genres([], None, PLACE) == []
    # A genre under two top levels splits its votes; names the tree doesn't list don't count.
    assert albumfacts.vote_shares(tags(ska_punk=4, phonk=9), PLACE) == ({"Punk": 0.5, "Reggae / Ska / Dancehall": 0.5}, 4)


def genre_club():
    # Rock x3 (picked by A, A, B), Rap x3 (B, C, C), Jazz x1 (C), one unknown (A).
    albums = [
        Album(1, "r1", "r1", "A", genres=("Rock",)),
        Album(2, "r2", "r2", "A", genres=("Rock", "Metal")),
        Album(3, "r3", "r3", "B", genres=("Rock",)),
        Album(4, "h1", "h1", "B", genres=("Hip Hop",)),
        Album(5, "h2", "h2", "C", genres=("Hip Hop",)),
        Album(6, "h3", "h3", "C", genres=("Hip Hop",)),
        Album(7, "j1", "j1", "C", genres=("Jazz",)),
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
    assert g["chart_genres"] == ["Hip Hop", "Rock", "Other"]  # Jazz (1 album) and Unknown fold in
    assert g["album_genre"]["7"] == "Other" and g["album_genre"]["8"] == "Other"
    assert g["unknown_count"] == 1
    assert g["superlatives"]["most_loved"]["genres"] == ["Hip Hop"]
    assert g["superlatives"]["least_loved"]["genres"] == ["Rock"]
    assert g["superlatives"]["most_picked"]["genres"] == ["Hip Hop", "Rock"]  # tie kept
    assert g["superlatives"]["most_varied_picker"] == {
        "requesters": ["B", "C"], "value": 2.0, "active": {"requesters": ["B", "C"], "value": 2.0},
    }
    assert g["by_requester"]["C"] == {"Hip Hop": 2, "Other": 1}


def test_tastes_exclude_self_scores():
    t = analytics.build_payload(genre_club())["genres"]["tastes"]
    # A's own picks (1, 2, 8) are left out: A's rock is just album 3.
    assert t["A"]["counts"]["Rock"] == 1
    assert t["A"]["avg"]["Rock"] == 90
    # ...too few rock scores to count, so rap is A's only ranked genre, and
    # one genre isn't a preference: no favorite or least favorite.
    assert t["A"]["favorite"] == [] and t["A"]["least_favorite"] == []
    # B has only two scores in each named genre once self-picks are out.
    assert t["B"]["counts"] == {"Hip Hop": 2, "Rock": 2, "Other": 2} and t["B"]["favorite"] == []
    c = t["C"]
    assert c["counts"]["Rock"] == 3 and c["counts"]["Hip Hop"] == 1  # own rap picks out
    assert c["affinity"]["Rock"] == pytest.approx(40 - c["mean"], abs=0.01)
    assert c["favorite"] == [] and c["least_favorite"] == []


def test_favorite_and_least_favorite_genre():
    # Z (picks nothing) scores three rock and three rap albums picked by Y.
    albums = [Album(i, f"a{i}", f"a{i}", "Y", genres=("Rock",) if i <= 3 else ("Pop",)) for i in range(1, 7)]
    reviews = [Review(i, "Z", 90.0 if i <= 3 else 60.0) for i in range(1, 7)]
    t = analytics.build_payload(ClubData(albums=albums, reviews=reviews, listeners=["Y", "Z"]))["genres"]["tastes"]["Z"]
    assert t["favorite"] == ["Rock"] and t["least_favorite"] == ["Pop"]
    assert t["affinity"] == {"Rock": 15.0, "Pop": -15.0}


def test_no_genres_at_all():
    g = analytics.build_payload(ClubData(albums=[Album(1, "a", "b", "A")], reviews=[], listeners=["A"]))["genres"]
    assert g["chart_genres"] == ["Other"] and g["unknown_count"] == 1
    assert g["superlatives"]["most_loved"] == {"genres": [], "value": None}
