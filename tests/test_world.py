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
    "api.deezer.com/album/9": {"fans": 123456, "duration": 2390, "nb_tracks": 10},
}
MB_SEARCH = {"release-groups": [
    {"id": "x", "title": "Illmatic XX", "artist-credit": [{"name": "Nas"}]},
    {"id": "rg1", "title": "Illmatic", "artist-credit": [{"name": "Nas"}]},
]}
MB_DETAIL = {"rating": {"value": 4.5, "votes-count": 12}}
no_pause = lambda s: None  # noqa: E731


def test_lookup_fans_and_rating():
    api = fake_api({**DEEZER, "release-group/?": MB_SEARCH, "release-group/rg1": MB_DETAIL})
    out = world.lookup("Nas", "Illmatic", api, no_pause)
    assert out == {"fans": 123456, "duration": 2390, "track_count": 10, "community": 90.0,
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
    assert a.fans == 123456 and a.world_checked is None  # not stamped, so looked up again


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
        {"artist": "a1", "album": "b1", "fans": 5, "world_checked": "2026-06-20"},  # fresh
        {"artist": "a2", "album": "b2", "fans": 6, "world_checked": "2026-01-01"},  # stale
        {"artist": "a3", "album": "b3", "fans": 7, "world_checked": "2026-01-01"},  # stale, over the cap
    ]})
    looked = []
    monkeypatch.setattr(world, "lookup", lambda artist, album, g, p, musicbrainz: looked.append(artist) or
                        {"fans": 99, "community": None, "community_votes": 0, "complete": True, "mb_failed": False})
    out = world.attach_world(ClubData(albums=albums), cache=cache, get_json=object(), today=today, pause=no_pause)
    assert looked == ["a2", "a4"]  # one stale refresh, plus the new album
    assert [a.fans for a in out.albums] == [5, 99, 7, 99]
    assert out.albums[1].world_checked == "2026-06-30" and out.albums[2].world_checked == "2026-01-01"


def test_no_lookup_keeps_cached_values():
    cache = world.cache_from_payload({"albums": [{"artist": "a", "album": "b", "fans": 5, "community": 80, "community_votes": 9, "world_checked": "2020-01-01"}]})
    a = world.attach_world(ClubData(albums=[Album(1, "a", "b")]), cache=cache, get_json=None).albums[0]
    assert (a.fans, a.community, a.community_votes) == (5, 80, 9)


# --------------------------------------------------------------------------
# Stats
# --------------------------------------------------------------------------

def world_club():
    # Ten albums, Last.fm listeners 10^2..10^7ish. X loves popular albums, Y loves obscure ones.
    counts = [100, 500, 5_000, 20_000, 50_000, 200_000, 500_000, 1_500_000, 3_000_000, 5_000_000]
    albums = [
        Album(i + 1, f"a{i}", f"b{i}", "Z", listeners=n, community=60 + 4 * i, community_votes=10 if i else 2)
        for i, n in enumerate(counts)
    ]
    reviews = []
    for i in range(10):
        reviews += [Review(i + 1, "X", 50.0 + 5 * i), Review(i + 1, "Y", 95.0 - 5 * i), Review(i + 1, "Z", 70.0)]
    return ClubData(albums=albums, reviews=reviews, listeners=["X", "Y", "Z"])


def test_world_comparison():
    w = analytics.build_payload(world_club())["world"]
    p = w["popularity"]
    assert p["album_count"] == 10
    assert [b["album_count"] for b in p["bands"]] == [3, 2, 2, 3]
    assert p["most_popular_ids"] == [10] and p["least_popular_ids"] == [1]
    sup = w["superlatives"]
    assert sup["most_mainstream"]["listeners"] == ["X"] and sup["biggest_hipster"]["listeners"] == ["Y"]
    assert w["listeners"]["X"]["popularity_r"] > 0.9 and w["listeners"]["Y"]["popularity_r"] < -0.9
    # Z requested everything, so Z's own scores are all excluded.
    assert w["listeners"]["Z"]["popularity_n"] == 0 and w["listeners"]["Z"]["popularity_r"] is None
    c = w["community"]
    assert c["album_count"] == 9  # album 1 has only 2 votes
    ids = [d["album_id"] for d in c["we_loved_more"]] + [d["album_id"] for d in c["world_loved_more"]]
    assert len(ids) == len(set(ids)) and 1 not in ids
    assert w["requesters"] == [{"requester": "Z", "picks": 10, "median_listeners": 125_000.0, "deep_cuts": 5}]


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


@pytest.mark.parametrize("candidates, expected", [
    # (title, record type) -> the one to pick
    ([("Breakfast In America (Deluxe Edition)", "album"), ("Breakfast In America (Remastered 2026)", "album")], 1),
    ([("Paranoid", "single"), ("Paranoid (Remaster)", "album")], 1),
    ([("Illmatic XX", "Album"), ("Illmatic", "Album")], 1),
])
def test_candidate_rank_prefers_the_standard_album(candidates, expected):
    import genres
    album = candidates[expected][0].split(" (")[0].split(" XX")[0]
    best = min(range(len(candidates)), key=lambda i: genres.candidate_rank(album, *candidates[i]))
    assert best == expected


def test_no_length_from_a_deluxe_only_match():
    api = fake_api({
        "search/album": {"data": [{"id": 5, "title": "Blizzard Of Ozz (40th Anniversary Expanded Edition)", "artist": {"name": "Ozzy Osbourne"}, "record_type": "album"}]},
        "api.deezer.com/album/5": {"title": "Blizzard Of Ozz (40th Anniversary Expanded Edition)", "fans": 50000, "duration": 5570, "nb_tracks": 19},
    })
    assert world.deezer_facts("Ozzy Osbourne", "Blizzard of Ozz", api) == {"fans": 50000, "duration": None, "track_count": None}


# --------------------------------------------------------------------------
# Last.fm
# --------------------------------------------------------------------------

def lastfm(answers):
    """Fake Last.fm: ``answers`` maps an album title to a response body."""
    from urllib.parse import parse_qs, urlparse

    calls = []

    def get_json(url):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        calls.append(q)
        body = answers.get(q["album"], {"error": 6, "message": "Album not found"})
        if isinstance(body, Exception):
            raise body
        return body

    get_json.calls = calls
    return get_json


def test_lastfm_listeners():
    api = lastfm({"Illmatic": {"album": {"name": "Illmatic", "listeners": "1234567"}}})
    assert world.lastfm_listeners("Nas", "Illmatic", api, "KEY") == 1234567
    assert api.calls[0]["method"] == "album.getinfo" and api.calls[0]["api_key"] == "KEY"
    assert api.calls[0]["autocorrect"] == "1"


def test_lastfm_retries_without_bracket_notes():
    api = lastfm({"Apostrophe": {"album": {"listeners": "900"}}})
    assert world.lastfm_listeners("Frank Zappa", "Apostrophe (')", api, "KEY") == 900
    assert [c["album"] for c in api.calls] == ["Apostrophe (')", "Apostrophe"]


def test_lastfm_unknown_album_is_none():
    assert world.lastfm_listeners("Nobody", "Nothing", lastfm({}), "KEY") is None


def test_lastfm_errors_never_include_the_key():
    api = lastfm({"Illmatic": urllib.error.URLError("https://ws.audioscrobbler.com/2.0/?api_key=SECRET")})
    with pytest.raises(world.LastfmError) as err:
        world.lastfm_listeners("Nas", "Illmatic", api, "SECRET")
    assert "SECRET" not in str(err.value)
    with pytest.raises(world.LastfmError):
        world.lastfm_listeners("Nas", "Illmatic", lastfm({"Illmatic": {"error": 29, "message": "Rate limit"}}), "K")


def test_attach_listeners_caches_and_retries(capsys):
    albums = [Album(1, "Nas", "Illmatic"), Album(2, "Nobody", "Nothing"), Album(3, "Flaky", "Album")]
    api = lastfm({"Illmatic": {"album": {"listeners": "100"}}, "Album": urllib.error.URLError("down")})
    data = world.attach_listeners(ClubData(albums=albums), get_json=api, api_key="K", today=date(2026, 12, 5), pause=no_pause)
    got = {a.album_id: (a.listeners, a.listeners_checked) for a in data.albums}
    assert got == {1: (100, "2026-12-05"), 2: (None, "2026-12-05"), 3: (None, None)}
    assert "K" not in capsys.readouterr().err.replace("Flaky", "")

    # Next run: only the failed one is looked up again.
    payload = {"albums": [{"artist": a.artist, "album": a.album, "listeners": a.listeners, "listeners_checked": a.listeners_checked} for a in data.albums]}
    api2 = lastfm({"Album": {"album": {"listeners": "7"}}})
    again = world.attach_listeners(ClubData(albums=albums), cache=world.listeners_cache_from_payload(payload), get_json=api2, api_key="K", today=date(2026, 12, 6), pause=no_pause)
    assert [c["album"] for c in api2.calls] == ["Album"]
    assert [a.listeners for a in again.albums] == [100, None, 7]


def test_attach_listeners_without_a_key_keeps_the_cache():
    payload = {"albums": [{"artist": "Nas", "album": "Illmatic", "listeners": 100, "listeners_checked": "2020-01-01"}]}
    api = lastfm({})
    data = world.attach_listeners(ClubData(albums=[Album(1, "Nas", "Illmatic")]), cache=world.listeners_cache_from_payload(payload), get_json=api, api_key=None)
    assert data.albums[0].listeners == 100 and api.calls == []
