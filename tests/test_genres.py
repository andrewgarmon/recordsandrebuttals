import json
import urllib.error

import pytest

import analytics
import genre_tree
import genres
from sheet_parser import Album, ClubData, Review


def fake_api(routes):
    """get_json stand-in: the first route whose key is in the URL wins."""
    calls = []

    def get_json(url):
        calls.append(url)
        for key, body in routes.items():
            if key in url:
                if isinstance(body, Exception):
                    raise body
                return body
        return {}

    get_json.calls = calls
    return get_json


no_pause = lambda s: None  # noqa: E731
busy = urllib.error.HTTPError("u", 503, "busy", {}, None)

DEEZER_SEARCH = {"data": [
    {"id": 1, "title": "Something Else", "artist": {"name": "Nobody"}},
    {"id": 42, "title": "Paranoid (Remastered)", "artist": {"name": "Black Sabbath"}},
]}
DEEZER_ALBUM = {"genres": {"data": [{"name": "Rock"}, {"name": "Hard Rock"}]}}
MB_SEARCH = {"release-groups": [
    {"id": "single", "title": "Paranoid", "primary-type": "Single", "artist-credit": [{"name": "Black Sabbath", "artist": {"id": "bs"}}]},
    {"id": "rg1", "title": "Paranoid", "primary-type": "Album", "artist-credit": [{"name": "Black Sabbath", "artist": {"id": "bs"}}]},
]}
MB_ARTIST = {"genres": [{"name": "heavy metal", "count": 40}, {"name": "hard rock", "count": 20}, {"name": "doom metal", "count": 10}]}


def tags(**counts):
    return [{"name": name.replace("_", " "), "count": n} for name, n in counts.items()]


PLACE = genres.make_placer(genre_tree.load_tree().places())  # the repo's tree


def test_lookup_prefers_musicbrainz():
    api = fake_api({
        "release-group/?": MB_SEARCH,
        "release-group/rg1": {"genres": tags(heavy_metal=6, rock=3, hard_rock=2)},
        "deezer": RuntimeError("shouldn't be asked"),
    })
    found, final = genres.lookup("Black Sabbath", "Paranoid", api, no_pause)
    assert final and found == {"source": "musicbrainz", "album": [["heavy metal", 6], ["rock", 3], ["hard rock", 2]], "artist": None}
    assert genres.place_tags(found, PLACE) == ["Metal", "Rock"]
    assert not any("/artist/" in u for u in api.calls)  # enough album votes: artist not needed


def test_thin_album_votes_lean_on_the_artist():
    api = fake_api({
        "release-group/?": MB_SEARCH,
        "release-group/rg1": {"genres": tags(rock=1)},
        "musicbrainz.org/ws/2/artist/bs": MB_ARTIST,
    })
    found, _ = genres.lookup("Black Sabbath", "Paranoid", api, no_pause)
    assert found["artist"][0] == ["heavy metal", 40]
    assert genres.place_tags(found, PLACE)[0] == "Metal"


def test_album_without_votes_uses_the_artist():
    api = fake_api({"release-group/?": MB_SEARCH, "release-group/rg1": {}, "artist/bs": MB_ARTIST})
    found, _ = genres.lookup("Black Sabbath", "Paranoid", api, no_pause)
    assert genres.place_tags(found, PLACE) == ["Metal", "Rock"]


def test_deezer_when_musicbrainz_doesnt_know_the_album():
    api = fake_api({"release-group/?": {"release-groups": []}, "search/album": DEEZER_SEARCH, "album/42": DEEZER_ALBUM})
    found, final = genres.lookup("Black Sabbath", "Paranoid", api, no_pause)
    assert final and found == {"source": "deezer", "names": ["Rock", "Hard Rock"]}
    assert genres.place_tags(found, PLACE) == ["Rock"]  # Hard Rock walks up to Rock


def test_falls_back_to_itunes_and_its_names_are_placed():
    api = fake_api({
        "deezer": {"data": []},
        "itunes": {"results": [{"artistName": "Nas", "collectionName": "Illmatic", "primaryGenreName": "Hip-Hop/Rap"}]},
    })
    found, _ = genres.lookup("Nas", "Illmatic", api, no_pause)
    assert found == {"source": "itunes", "names": ["Hip-Hop/Rap"]}
    assert genres.place_tags(found, PLACE) == ["Hip Hop"]  # a spelling the tree lists


def test_a_failing_source_is_skipped():
    api = fake_api({
        "deezer": RuntimeError("down"),
        "itunes": {"results": [{"artistName": "Nas", "collectionName": "Illmatic", "primaryGenreName": "Hip-Hop/Rap"}]},
    })
    assert genres.lookup("Nas", "Illmatic", api, no_pause)[0]["source"] == "itunes"


def test_musicbrainz_failure_falls_back_but_is_not_final():
    api = fake_api({"musicbrainz": busy, "search/album": DEEZER_SEARCH, "album/42": DEEZER_ALBUM})
    waits = []
    found, final = genres.lookup("Black Sabbath", "Paranoid", api, waits.append)
    assert found["source"] == "deezer" and not final
    assert waits == list(genres.RETRY_WAITS)  # retried while busy before giving up


def test_unknown_album_has_no_genres():
    assert genres.lookup("Nobody", "Nothing", fake_api({}), no_pause) == (None, True)


@pytest.mark.parametrize("name, expected", [
    # Names the tree lists walk up to their top level.
    ("heavy metal", ["Metal"]), ("thrash metal", ["Metal"]), ("nu metal", ["Metal"]),
    ("hip hop", ["Hip Hop"]), ("jazz rap", ["Hip Hop", "Jazz"]), ("trap", ["Hip Hop"]), ("trip hop", ["Electronic"]),
    ("indie rock", ["Indie Rock"]), ("slacker rock", ["Indie Rock"]), ("britpop", ["Alternative Rock"]),
    ("post-grunge", ["Alternative Rock"]), ("post-punk", ["Punk"]), ("emo", ["Punk"]), ("midwest emo", ["Punk"]),
    ("ska punk", ["Punk", "Reggae"]), ("ska", ["Reggae"]), ("uk garage", ["Dance"]), ("garage rock", ["Rock"]),
    ("jangle pop", ["Rock", "Pop"]), ("indie pop", ["Pop"]), ("synth-pop", ["Pop", "Electronic"]),
    ("indie folk", ["Folk"]), ("folk rock", ["Rock", "Folk"]), ("singer-songwriter", ["Singer-Songwriter"]),
    ("chicago blues", ["Blues"]), ("blues rock", ["Rock", "Blues"]), ("contemporary r&b", ["R&B / Soul / Funk"]),
    ("soul", ["R&B / Soul / Funk"]), ("disco", ["Dance"]), ("psychedelic rock", ["Rock", "Psychedelia"]),
    ("jùjú", ["Regional Music"]), ("afrobeat", ["Regional Music"]), ("reggaeton", ["Regional Music"]),
    ("new wave", ["Rock"]), ("Hip Hop", ["Hip Hop"]), ("R&B", ["R&B / Soul / Funk"]), ("Electro", ["Electronic"]),
    ("Alternative", ["Alternative Rock"]), ("Latin Music", ["Regional Music"]),
    # Names it doesn't list go through the rough rules first.
    ("phonk", ["Hip Hop"]), ("dubstep", ["Dance"]), ("corrido tumbado", ["Regional Music"]), ("makossa", ["Regional Music"]),
    ("goregrind", ["Metal"]), ("romantic classical", ["Classical"]), ("calypso", ["Reggae"]), ("lo-fi indie", ["Indie Rock"]),
    ("dark wave", ["Electronic"]), ("piosenka aktorska", []), ("demo", []),
])
def test_place(name, expected):
    assert PLACE(name) == expected


def test_rules_give_names_the_tree_lists():
    tree = genre_tree.load_tree()
    assert all(tree.find(genre) for _, genre in genres.GENRE_RULES)


def test_without_a_tree_the_rules_stand():
    rules_only = genres.make_placer(None)
    assert rules_only("thrash metal") == ["Metal"] and rules_only("garage band") == []


def test_musicbrainz_rejects_a_shorter_namesake():
    api = fake_api({"release-group/?": {"release-groups": [
        {"id": "b", "title": "Brandy", "primary-type": "Album", "artist-credit": [{"name": "Brandy", "artist": {"id": "x"}}]},
    ]}})
    assert genres.musicbrainz_release_group("Brandy Senki", "BRANDY SENKI", api) is None
    assert genres.same_artist("Ms. Lauryn Hill", "Lauryn Hill") and genres.same_artist("Wu-Tang", "Wu-Tang Clan")


def test_rank_genres_weighs_votes():
    # Jagged Little Pill: "rock" is a catch-all, so the specific tags win.
    jlp = tags(rock=14, alternative_rock=13, post_grunge=8, pop_rock=6, pop=4, singer_songwriter=2)
    assert genres.rank_genres(jlp, None, PLACE)[0] == "Alternative Rock"
    # Secondary genres need MIN_SHARE of the votes.
    assert genres.rank_genres(tags(soul=11, funk=4, smooth_soul=2, psychedelic_rock=1), None, PLACE) == ["R&B / Soul / Funk"]
    assert genres.rank_genres([], None, PLACE) == []
    # A genre under two top levels splits its votes.
    assert genres.vote_shares(tags(ska_punk=4), PLACE)[0] == {"Punk": 0.5, "Reggae": 0.5}


def test_sheet_beats_overrides_beat_cache_beat_lookup(tmp_path):
    path = tmp_path / "o.json"
    path.write_text(json.dumps({"_comment": "x", "the beatles - ABBEY ROAD!": "Pop", "Nas - Illmatic": "Jazz"}))
    data = ClubData(albums=[
        Album(1, "The Beatles", "Abbey Road"), Album(2, "Nas", "Illmatic", genre_names=("Boom Bap",)),
        Album(3, "Wu-Tang", "36 Chambers"), Album(4, "New", "Album"),
    ])
    api = fake_api({"search/album": {"data": [{"id": 7, "title": "Album", "artist": {"name": "New"}}]},
                    "album/7": {"genres": {"data": [{"name": "Jazz"}]}}})
    out = genres.attach_genres(
        data,
        overrides=genres.load_overrides(path),
        cache=genres.cache_from_payload({"albums": [
            {"artist": "The Beatles", "album": "Abbey Road", "genre_tags": {"source": "deezer", "names": ["Rock"]}},
            {"artist": "wu-tang", "album": "36 chambers", "genre_tags": {"source": "musicbrainz", "album": [["hip hop", 9]], "artist": None}},
        ]}),
        get_json=api, pause=no_pause, place=PLACE,
    )
    assert [a.genres for a in out.albums] == [("Pop",), ("Hip Hop",), ("Hip Hop",), ("Jazz",)]
    assert [a.genres_source for a in out.albums] == ["override", "sheet", "musicbrainz", "deezer"]
    assert out.albums[0].genre_tags == {"source": "deezer", "names": ["Rock"]}  # kept for when the override goes
    assert out.albums[3].genre_tags == {"source": "deezer", "names": ["Jazz"]}
    assert all("Abbey" not in u and "Illmatic" not in u and "Chambers" not in u for u in api.calls)  # only the new album


def test_unplaceable_sheet_names_fall_through():
    data = ClubData(albums=[Album(1, "Wu-Tang", "36 Chambers", genre_names=("Plunderphonics",))])
    cache = {genres.album_key("Wu-Tang", "36 Chambers"): {"source": "deezer", "names": ["Hip Hop"]}}
    out = genres.attach_genres(data, cache=cache, get_json=None, place=PLACE)
    assert out.albums[0].genres == ("Hip Hop",) and out.albums[0].genres_source == "deezer"


def test_cache_skips_rows_to_look_up_again():
    cache = genres.cache_from_payload({"albums": [
        {"artist": "a", "album": "old build", "genres": ["Pop"], "genres_source": "musicbrainz"},  # no raw genres kept
        {"artist": "a", "album": "mb failed", "genres": ["Pop"], "genre_tags": None},
        {"artist": "a", "album": "kept", "genres": ["Pop"], "genre_tags": {"source": "deezer", "names": ["Pop"]}},
    ]})
    assert list(cache) == [genres.album_key("a", "kept")]


def test_gives_up_on_musicbrainz_after_repeated_failures():
    api = fake_api({"musicbrainz": busy, "search/album": DEEZER_SEARCH, "album/42": DEEZER_ALBUM})
    albums = [Album(i, "Black Sabbath", "Paranoid") for i in range(1, 7)]
    out = genres.attach_genres(ClubData(albums=albums), get_json=api, pause=no_pause, place=PLACE)
    mb_calls = [u for u in api.calls if "musicbrainz" in u]
    assert len(mb_calls) == genres.MB_GIVE_UP_AFTER * (len(genres.RETRY_WAITS) + 1)
    assert all(a.genres == ("Rock",) and a.genres_source == "deezer" and a.genre_tags is None for a in out.albums)


def test_no_lookup_leaves_unknown_albums_empty():
    out = genres.attach_genres(ClubData(albums=[Album(1, "A", "B")]), get_json=None)
    assert out.albums[0].genres == ()


def test_bad_override_key(tmp_path):
    path = tmp_path / "o.json"
    path.write_text(json.dumps({"No separator here": "Rock"}))
    with pytest.raises(ValueError):
        genres.load_overrides(path)


def test_repo_overrides_file_loads_and_places():
    found = genres.load_overrides()
    assert found and all(genres.place_names(names, PLACE) for names in found.values())


# --------------------------------------------------------------------------
# Stats
# --------------------------------------------------------------------------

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
