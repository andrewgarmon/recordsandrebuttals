"""Popularity: the score (src/popularity.py), the registry and each source."""

import urllib.error
from datetime import date
from types import SimpleNamespace

import pytest

import pop_deezer
import pop_listenbrainz
import pop_sources
import popularity
from sheet_parser import Album, ClubData

no_pause = lambda s: None  # noqa: E731
TODAY = date(2026, 12, 5)


def fake_api(routes):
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


def lb(counts, fail=False):
    """Fake ListenBrainz popularity endpoint: ``counts`` maps release-group id to listeners."""
    posts = []

    def post_json(url, body):
        posts.append(body["release_group_mbids"])
        if fail:
            raise urllib.error.URLError("down")
        return [{"release_group_mbid": m, "total_user_count": counts[m]} for m in body["release_group_mbids"] if m in counts]

    post_json.posts = posts
    return post_json


def http(get_json=None, post_json=None):
    return SimpleNamespace(get_json=get_json or fake_api({}), post_json=post_json or lb({}))


def rgs(*pairs):
    return {"release-groups": [{"id": i, "title": t, "primary-type": "Album", "artist-credit": [{"name": "Nas"}]} for i, t in pairs]}


# -- the score ----------------------------------------------------------------

def test_percentile_counts_ties_half():
    assert popularity.percentile(5, [1, 5, 9]) == pytest.approx(50)
    assert popularity.percentile(0, [1, 5, 9]) == 0
    assert popularity.percentile(10, [1, 5, 9]) == 100


def test_score_combines_sources_by_rank():
    # Two sources on very different scales. Average ranks: 27, 69, 73, and
    # 12.5 for the album only source b knows.
    raws = [{"a": 10, "b": 100}, {"a": 20, "b": 300}, {"a": 30, "b": 200}, {"a": None, "b": 50}]
    scale = popularity.build_scale(raws, {"a": 1.0, "b": 1.0})
    scores = [popularity.score(r, scale) for r in raws]
    assert scores == [37.5, 62.5, 87.5, 12.5]  # ranked again, so they spread over 0-100
    assert popularity.score({"a": None, "b": None}, scale) is None
    assert popularity.score({"a": 10}, None) is None


def test_zero_weight_drops_a_source():
    raws = [{"a": 1, "b": 3}, {"a": 2, "b": 2}, {"a": 3, "b": 1}]
    scale = popularity.build_scale(raws, {"a": 1.0, "b": 0.0})
    assert [popularity.score(r, scale) for r in raws] == sorted(popularity.score(r, scale) for r in raws)


def test_bands_split_into_quarters():
    assert [popularity.band(v) for v in (0, 24.9, 25, 50, 75)] == ["Deep cuts", "Deep cuts", "Under the radar", "Well known", "Massive"]


# -- the registry -------------------------------------------------------------

def test_attach_scores_albums_from_every_source(monkeypatch):
    def source(name, values):
        return SimpleNamespace(
            NAME=name, LABEL=name,
            update=lambda albums, previous, **kw: {a.album_id: {"value": values.get(a.album_id)} for a in albums},
        )

    monkeypatch.setattr(pop_sources, "SOURCES", [(source("x", {1: 1, 2: 2, 3: 3}), 1.0), (source("y", {1: 10, 3: 30}), 1.0)])
    albums = [Album(i, "A", f"B{i}") for i in (1, 2, 3)]
    data, scale = pop_sources.attach(ClubData(albums=albums), today=TODAY, pause=no_pause)
    pops = [a.popularity for a in data.albums]
    assert pops[2] > pops[1] > pops[0]
    assert data.albums[0].popularity_sources == {"x": {"value": 1}, "y": {"value": 10}}
    assert scale["weights"] == {"x": 1.0, "y": 1.0} and scale["sources"]["y"] == [10, 30]
    assert pop_sources.describe() == [{"name": "x", "label": "x", "weight": 1.0}, {"name": "y", "label": "y", "weight": 1.0}]


def test_attach_reads_each_sources_previous_state(monkeypatch):
    seen = {}

    def update(albums, previous, **kw):
        seen.update(previous)
        return previous

    monkeypatch.setattr(pop_sources, "SOURCES", [(SimpleNamespace(NAME="x", LABEL="x", update=update), 1.0)])
    previous = {"albums": [{"artist": "Nas", "album": "Illmatic", "popularity_sources": {"x": {"value": 7}}}]}
    data, _ = pop_sources.attach(ClubData(albums=[Album(1, "Nas", "Illmatic")]), previous, http=None)
    assert seen == {1: {"value": 7}} and data.albums[0].popularity_sources == {"x": {"value": 7}}


def test_attach_reads_listenbrainz_rows_from_before_sources():
    row = {"artist": "Nas", "album": "Illmatic", "listeners": 100, "listeners_checked": "2026-12-01", "release_groups": ["rg1"]}
    data, _ = pop_sources.attach(ClubData(albums=[Album(1, "Nas", "Illmatic")]), {"albums": [row]}, http=None)
    assert data.albums[0].popularity_sources["listenbrainz"] == {"value": 100, "checked": "2026-12-01", "release_groups": ["rg1"]}
    # Last.fm-era rows (no release groups) don't count: those albums get matched again.
    assert pop_listenbrainz.legacy_state({"listeners": None, "listeners_checked": "2026-12-01"}) is None


# -- ListenBrainz -------------------------------------------------------------

def lb_update(albums, previous=None, *, get_json=None, post_json=None, today=TODAY, no_http=False):
    return pop_listenbrainz.update(albums, previous or {}, http=None if no_http else http(get_json, post_json), today=today, pause=no_pause)


def test_listenbrainz_batches_and_skips_unknown(monkeypatch):
    monkeypatch.setattr(pop_listenbrainz, "LISTENBRAINZ_BATCH", 2)
    api = lb({"a": 5, "c": 7})
    assert pop_listenbrainz.listenbrainz_listeners(["a", "b", "c"], api) == {"a": 5, "c": 7}
    assert api.posts == [["a", "b"], ["c"]]


def test_listenbrainz_keeps_the_most_listened_match():
    # MusicBrainz has the album and a same-named live record; the real one has the listeners.
    api = lb({"rg-live": 28, "rg-album": 11_000})
    states = lb_update([Album(1, "Nas", "Illmatic")], get_json=fake_api({"Illmatic": rgs(("rg-live", "Illmatic"), ("rg-album", "Illmatic"))}), post_json=api)
    assert states[1]["value"] == 11_000 and states[1]["checked"] == "2026-12-05"
    assert set(states[1]["release_groups"]) == {"rg-live", "rg-album"}
    assert len(api.posts) == 1


def test_listenbrainz_caches_matches_and_refreshes_counts():
    albums = [Album(1, "Nas", "Illmatic"), Album(2, "Nas", "Nothing"), Album(3, "Nas", "Flaky")]
    mb = fake_api({"Illmatic": rgs(("rg1", "Illmatic")), "Nothing": {"release-groups": []}, "Flaky": urllib.error.URLError("down")})
    states = lb_update(albums, get_json=mb, post_json=lb({"rg1": 100}))
    assert states == {
        1: {"value": 100, "checked": "2026-12-05", "release_groups": ["rg1"]},
        2: {"value": None, "checked": "2026-12-05", "release_groups": []},
    }
    # Next run: only the failed album goes to MusicBrainz; every count is fetched fresh.
    mb2, api2 = fake_api({"Flaky": rgs(("rg3", "Flaky"))}), lb({"rg1": 150, "rg3": 9})
    again = lb_update(albums, states, get_json=mb2, post_json=api2, today=date(2026, 12, 6))
    assert len(mb2.calls) == 1 and "Flaky" in mb2.calls[0]
    assert api2.posts == [["rg1", "rg3"]]
    assert [again[i]["value"] for i in (1, 2, 3)] == [150, None, 9]


def test_listenbrainz_retries_unmatched_after_a_while():
    previous = {1: {"value": None, "checked": "2026-01-01", "release_groups": []}}
    mb = fake_api({"Nothing": {"release-groups": []}})
    lb_update([Album(1, "Nas", "Nothing")], previous, get_json=mb, today=date(2026, 1, 10))
    assert mb.calls == []  # checked recently
    lb_update([Album(1, "Nas", "Nothing")], previous, get_json=mb, today=date(2026, 3, 1))
    assert len(mb.calls) == 1


def test_listenbrainz_down_keeps_previous_counts():
    previous = {1: {"value": 100, "checked": "2026-12-01", "release_groups": ["rg1"]}}
    assert lb_update([Album(1, "Nas", "Illmatic")], previous, post_json=lb({}, fail=True))[1]["value"] == 100


def test_listenbrainz_without_lookups_keeps_state():
    previous = {1: {"value": 100, "checked": "2020-01-01", "release_groups": ["rg1"]}}
    assert lb_update([Album(1, "Nas", "Illmatic")], previous, no_http=True) == previous


def test_listenbrainz_matches_are_capped_per_run(monkeypatch):
    monkeypatch.setattr(pop_listenbrainz, "MAX_MATCHES", 2)
    mb = fake_api({"Album": rgs(("rg", "Album"))})
    states = lb_update([Album(i, "Nas", f"Album {i}") for i in range(1, 5)], get_json=mb)
    assert len(mb.calls) == 2 and sorted(states) == [1, 2]


# -- Deezer -------------------------------------------------------------------

DEEZER = {
    "search/album": {"data": [
        {"id": 1, "title": "Circles", "artist": {"name": "Mac Miller"}, "record_type": "album"},
        {"id": 2, "title": "Circles (Deluxe)", "artist": {"name": "Mac Miller"}, "record_type": "album"},
        {"id": 3, "title": "Swimming", "artist": {"name": "Mac Miller"}, "record_type": "album"},
    ]},
    "api.deezer.com/album/1": {"tracks": {"data": [{"title": "Good News", "rank": 600_000}, {"title": "Blue World", "rank": 500_000}, {"title": "Hand Me Downs", "rank": 100_000}, {"title": "Once a Day", "rank": 90_000}]}},
    # The deluxe edition's copy of Blue World has more plays; it counts at its best.
    "api.deezer.com/album/2": {"tracks": {"data": [{"title": "Blue World (Remastered)", "rank": 700_000}, {"title": "Right", "rank": 200_000}]}},
}


def test_deezer_score_takes_each_song_at_its_best_edition():
    get = fake_api(DEEZER)
    assert pop_deezer.deezer_score("Mac Miller", "Circles", get, no_pause) == pytest.approx((700_000 + 600_000 + 200_000) / 3)
    assert not any("album/3" in u for u in get.calls)  # Swimming isn't an edition of Circles


def dz_update(albums, previous=None, *, get_json=None, today=TODAY, no_http=False):
    return pop_deezer.update(albums, previous or {}, http=None if no_http else http(get_json), today=today, pause=no_pause)


def test_deezer_reuses_fresh_values_and_refreshes_stale_ones():
    get = fake_api(DEEZER)
    fresh = {1: {"value": 5.0, "checked": "2026-12-01"}}
    assert dz_update([Album(1, "Mac Miller", "Circles")], fresh, get_json=get) == fresh and get.calls == []
    stale = {1: {"value": 5.0, "checked": "2026-01-01"}}
    assert dz_update([Album(1, "Mac Miller", "Circles")], stale, get_json=get)[1]["value"] == pytest.approx(500_000)


def test_deezer_failure_keeps_the_old_value():
    previous = {1: {"value": 5.0, "checked": "2026-01-01"}}
    got = dz_update([Album(1, "Mac Miller", "Circles")], previous, get_json=fake_api({"search": urllib.error.URLError("down")}))
    assert got == previous
    assert dz_update([Album(2, "X", "Y")], get_json=fake_api({"search": urllib.error.URLError("down")})) == {}


def test_deezer_unknown_album_is_remembered_as_none():
    assert dz_update([Album(1, "Nobody", "Nothing")], get_json=fake_api({})) == {1: {"value": None, "checked": "2026-12-05"}}


def test_deezer_lookups_are_capped(monkeypatch):
    monkeypatch.setattr(pop_deezer, "MAX_LOOKUPS", 2)
    states = dz_update([Album(i, "A", f"B{i}") for i in range(5)], get_json=fake_api({}))
    assert sorted(states) == [0, 1]
