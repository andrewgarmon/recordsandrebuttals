import urllib.error
from datetime import date

import pytest

import analytics
import world
from sheet_parser import Album, ClubData, Review


def fake_api(routes):
    calls = []

    def get_json(url):
        calls.append(url)
        for key, body in routes.items():
            if key in url:
                if isinstance(body, list):  # successive answers
                    body = body.pop(0)
                if isinstance(body, Exception):
                    raise body
                return body
        return {}

    get_json.calls = calls
    return get_json


DEEZER = {
    "search/album": {"data": [{"id": 9, "title": "Illmatic", "artist": {"name": "Nas"}}]},
    "api.deezer.com/album/9": {"duration": 2390, "nb_tracks": 10},
}
MB_SEARCH = {"release-groups": [
    {"id": "x", "title": "Illmatic XX", "artist-credit": [{"name": "Nas"}]},
    {"id": "rg1", "title": "Illmatic", "artist-credit": [{"name": "Nas"}]},
]}
MB_DETAIL = {"rating": {"value": 4.5, "votes-count": 12}}
no_pause = lambda s: None  # noqa: E731


def test_lookup_length_and_rating():
    api = fake_api({**DEEZER, "release-group/?": MB_SEARCH, "release-group/rg1": MB_DETAIL})
    out = world.lookup("Nas", "Illmatic", api, no_pause)
    assert out == {"duration": 2390, "track_count": 10, "community": 90.0,
                   "community_votes": 12, "complete": True, "mb_failed": False}
    assert "releasegroup%3A%28Illmatic%29+AND+artist%3A%28Nas%29" in api.calls[2]


def test_query_strips_lucene_syntax():
    api = fake_api({})
    world.musicbrainz_rating("AC/DC", 'Back in Black: "Live"!', api, no_pause)
    assert "AC+DC" in api.calls[0] and "%22" not in api.calls[0] and "%21" not in api.calls[0]


def test_unrated_album():
    api = fake_api({"release-group/?": MB_SEARCH, "release-group/rg1": {"rating": {"value": None, "votes-count": 0}}})
    assert world.musicbrainz_rating("Nas", "Illmatic", api, no_pause) == (None, 0)


def test_retries_when_musicbrainz_is_busy():
    busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
    waits = []
    api = fake_api({"release-group/?": [busy, busy, MB_SEARCH], "release-group/rg1": MB_DETAIL})
    assert world.musicbrainz_rating("Nas", "Illmatic", api, waits.append) == (90.0, 12)
    assert waits[:2] == [3, 6]


def test_failed_lookup_is_retried_next_run():
    busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
    api = fake_api({**DEEZER, "musicbrainz": busy})
    out = world.attach_world(ClubData(albums=[Album(1, "Nas", "Illmatic")]), get_json=api, pause=no_pause)
    a = out.albums[0]
    assert a.duration == 2390 and a.world_checked is None  # not stamped, so looked up again


def test_gives_up_on_musicbrainz_after_repeated_failures():
    busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
    api = fake_api({"deezer": {"data": []}, "musicbrainz": busy})
    albums = [Album(i, f"a{i}", f"b{i}") for i in range(1, 7)]
    out = world.attach_world(ClubData(albums=albums), get_json=api, pause=no_pause)
    mb_calls = [u for u in api.calls if "musicbrainz" in u]
    assert len(mb_calls) == world.MB_GIVE_UP_AFTER * (len(world.RETRY_WAITS) + 1)
    assert all(a.world_checked is None for a in out.albums)  # all retried next run


def test_cache_reuse_refresh_and_cap(monkeypatch):
    monkeypatch.setattr(world, "MAX_REFRESHES", 1)
    today = date(2026, 6, 30)
    albums = [Album(i, f"a{i}", f"b{i}") for i in range(1, 5)]
    cache = world.cache_from_payload({"albums": [
        {"artist": "a1", "album": "b1", "duration": 5, "world_checked": "2026-06-20"},  # fresh
        {"artist": "a2", "album": "b2", "duration": 6, "world_checked": "2026-01-01"},  # stale
        {"artist": "a3", "album": "b3", "duration": 7, "world_checked": "2026-01-01"},  # stale, over the cap
    ]})
    looked = []
    monkeypatch.setattr(world, "lookup", lambda artist, album, g, p, musicbrainz: looked.append(artist) or
                        {"duration": 99, "community": None, "community_votes": 0, "complete": True, "mb_failed": False})
    out = world.attach_world(ClubData(albums=albums), cache=cache, get_json=object(), today=today, pause=no_pause)
    assert looked == ["a2", "a4"]  # one stale refresh, plus the new album
    assert [a.duration for a in out.albums] == [5, 99, 7, 99]
    assert out.albums[1].world_checked == "2026-06-30" and out.albums[2].world_checked == "2026-01-01"


def test_no_lookup_keeps_cached_values():
    cache = world.cache_from_payload({"albums": [{"artist": "a", "album": "b", "duration": 5, "community": 80, "community_votes": 9, "world_checked": "2020-01-01"}]})
    a = world.attach_world(ClubData(albums=[Album(1, "a", "b")]), cache=cache, get_json=None).albums[0]
    assert (a.duration, a.community, a.community_votes) == (5, 80, 9)


# --------------------------------------------------------------------------
# Stats
# --------------------------------------------------------------------------

def world_club():
    # Ten albums, popularity 5 to 95. X loves popular albums, Y loves obscure ones.
    albums = [
        Album(i + 1, f"a{i}", f"b{i}", "Z", popularity=5 + 10 * i, community=60 + 4 * i, community_votes=10 if i else 2)
        for i in range(10)
    ]
    reviews = []
    for i in range(10):
        reviews += [Review(i + 1, "X", 50.0 + 5 * i), Review(i + 1, "Y", 95.0 - 5 * i), Review(i + 1, "Z", 70.0)]
    return ClubData(albums=albums, reviews=reviews, listeners=["X", "Y", "Z"])


def test_world_comparison():
    w = analytics.build_payload(world_club())["world"]
    p = w["popularity"]
    assert p["album_count"] == 10
    assert [b["album_count"] for b in p["bands"]] == [2, 3, 2, 3]
    assert p["most_popular_ids"] == [10] and p["least_popular_ids"] == [1]
    sup = w["superlatives"]
    assert sup["most_mainstream"]["listeners"] == ["X"] and sup["biggest_hipster"]["listeners"] == ["Y"]
    assert w["listeners"]["X"]["popularity_r"] > 0.9 and w["listeners"]["Y"]["popularity_r"] < -0.9
    # Z requested everything; own picks count, but Z's flat 70s don't correlate.
    assert w["listeners"]["Z"]["popularity_n"] == 10 and w["listeners"]["Z"]["popularity_r"] is None
    c = w["community"]
    assert c["album_count"] == 9  # album 1 has only 2 votes
    ids = [d["album_id"] for d in c["we_loved_more"]] + [d["album_id"] for d in c["world_loved_more"]]
    assert len(ids) == len(set(ids)) and 1 not in ids
    assert w["requesters"] == [{"requester": "Z", "picks": 10, "median_popularity": 50.0, "deep_cuts": 2}]


def test_world_without_any_outside_data():
    w = analytics.build_payload(ClubData(albums=[Album(1, "a", "b")], reviews=[Review(1, "X", 50.0)], listeners=["X"]))["world"]
    assert w["popularity"]["pearson_r"] is None and w["community"]["album_count"] == 0
    assert w["superlatives"]["most_in_tune"] == {
        "listeners": [], "value": None, "active": {"listeners": [], "value": None},
    }


def test_length_breakdown():
    # 10 albums, 30..75 minutes. X prefers long albums, Y short ones.
    albums = [Album(i + 1, f"a{i}", f"b{i}", "Z", duration=(30 + 5 * i) * 60, track_count=10) for i in range(10)]
    reviews = []
    for i in range(10):
        reviews += [Review(i + 1, "X", 50.0 + 4 * i), Review(i + 1, "Y", 90.0 - 4 * i)]
    L = analytics.build_payload(ClubData(albums=albums + [Album(11, "x", "y")], reviews=reviews, listeners=["X", "Y"]))["length"]
    assert L["album_count"] == 10 and L["total_hours"] == pytest.approx(8.75)
    assert L["longest_ids"] == [10] and L["shortest_ids"] == [1]
    assert L["median_minutes"] == pytest.approx(52.5) and L["avg_tracks"] == 10
    assert [b["album_count"] for b in L["bands"]] == [1, 2, 2, 2, 3]
    assert L["superlatives"]["likes_them_long"]["listeners"] == ["X"]
    assert L["superlatives"]["likes_them_short"]["listeners"] == ["Y"]
    assert L["pearson_r"] is None or abs(L["pearson_r"]) < 1e-9  # X and Y cancel out


def test_track_length_breakdown():
    # 40 minutes each; 4..13 tracks, so tracks run 10 down to about 3 minutes.
    # X prefers long tracks, Y short ones; newer albums have shorter tracks.
    albums = [Album(i + 1, f"a{i}", f"b{i}", "Z", release_year=1970 + 5 * i, duration=40 * 60, track_count=4 + i)
              for i in range(10)]
    reviews = []
    for i in range(10):
        reviews += [Review(i + 1, "X", 90.0 - 4 * i), Review(i + 1, "Y", 50.0 + 4 * i)]
    T = analytics.build_payload(ClubData(albums=albums + [Album(11, "x", "y", duration=600)], reviews=reviews, listeners=["X", "Y"]))["track_length"]
    assert T["album_count"] == 10 and T["longest_ids"] == [1] and T["shortest_ids"] == [10]
    assert [b["album_count"] for b in T["bands"]] == [0, 3, 2, 5]  # 3.1, 3.3, 3.6 | 4.0, 4.4 | 5.0 and up
    assert T["superlatives"]["likes_them_long"]["listeners"] == ["X"]
    assert T["superlatives"]["likes_them_short"]["listeners"] == ["Y"]
    assert T["year_r"] < -0.9


@pytest.mark.parametrize("candidates, expected", [
    # (title, record type) -> the one to pick
    ([("Breakfast In America (Deluxe Edition)", "album"), ("Breakfast In America (Remastered 2026)", "album")], 1),
    ([("Paranoid", "single"), ("Paranoid (Remaster)", "album")], 1),
    ([("Illmatic XX", "Album"), ("Illmatic", "Album")], 1),
])
def test_candidate_rank_prefers_the_standard_album(candidates, expected):
    import lookups
    album = candidates[expected][0].split(" (")[0].split(" XX")[0]
    best = min(range(len(candidates)), key=lambda i: lookups.candidate_rank(album, *candidates[i]))
    assert best == expected


def test_no_length_from_a_deluxe_only_match():
    api = fake_api({
        "search/album": {"data": [{"id": 5, "title": "Blizzard Of Ozz (40th Anniversary Expanded Edition)", "artist": {"name": "Ozzy Osbourne"}, "record_type": "album"}]},
        "api.deezer.com/album/5": {"title": "Blizzard Of Ozz (40th Anniversary Expanded Edition)", "duration": 50000, "duration": 5570, "nb_tracks": 19},
    })
    assert world.deezer_facts("Ozzy Osbourne", "Blizzard of Ozz", api) == {"duration": 50000, "duration": None, "track_count": None}
