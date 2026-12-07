from datetime import date
from types import SimpleNamespace

import listen_links
from sheet_parser import Album, ClubData

TODAY = date(2026, 12, 6)
ORIG = "https://open.spotify.com/album/" + "A" * 22
DELUXE = "https://open.spotify.com/album/" + "B" * 22
WIKI = "https://open.spotify.com/album/" + "C" * 22
RG = "11111111-2222-3333-4444-555555555555"


def no_pause(_):
    pass


def release(title, link, date_="2001-01-01", status="Official"):
    return {"title": title, "status": status, "date": date_, "relations": [{"url": {"resource": link}}]}


def lb(rg=RG):
    return {"listenbrainz": {"value": 1, "checked": "2026-12-01", "release_groups": [rg]}}


def test_spotify_url_cleans_links():
    assert listen_links.spotify_url(ORIG + "?si=abc") == ORIG
    assert listen_links.spotify_url("https://open.spotify.com/intl-de/album/" + "A" * 22) == ORIG
    assert listen_links.spotify_url("https://open.spotify.com/artist/" + "A" * 22) is None
    assert listen_links.spotify_url("javascript:alert(1)") is None


def test_best_release_prefers_the_standard_edition_then_earliest():
    releases = [
        release("Glass Harbor (Deluxe Edition)", DELUXE, "1999-01-01"),
        release("Glass Harbor", ORIG + "?si=x", "2005-01-01"),
        {"title": "Glass Harbor", "relations": [{"url": {"resource": "https://example.com"}}]},
    ]
    assert listen_links.best_release_link(releases, "Glass Harbor") == ORIG
    assert listen_links.best_release_link([], "Glass Harbor") is None


def test_uses_listenbrainz_release_group_and_falls_back_to_wikidata():
    other = "99999999-2222-3333-4444-555555555555"
    albums = [Album(1, "The Lanterns", "Glass Harbor", popularity_sources=lb()),
              Album(2, "Velvet Static", "Low Tide", popularity_sources=lb(other))]
    calls = []

    def get_json(url):
        calls.append(url)
        if "query.wikidata.org" in url:
            return {"results": {"bindings": [{"rg": {"value": other}, "sp": {"value": "C" * 22}}]}}
        # MusicBrainz has a link for the first album's releases only.
        return {"releases": [release("Glass Harbor", ORIG)] if RG in url else []}

    out = listen_links.attach_links(ClubData(albums=albums), http=SimpleNamespace(get_json=get_json), today=TODAY, pause=no_pause)
    assert [a.spotify for a in out.albums] == [ORIG, WIKI]
    assert {a.spotify_checked for a in out.albums} == {"2026-12-06"}
    assert not any("release-group/?" in u for u in calls)  # no search: ListenBrainz had the group


def test_cached_links_are_reused_and_rechecked_on_schedule():
    albums = [Album(1, "The Lanterns", "Glass Harbor"), Album(2, "Velvet Static", "Low Tide"),
              Album(3, "Paper Kites Club", "Signal Fire")]
    payload = {"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "spotify": ORIG, "spotify_checked": "2026-11-01"},  # fresh
        {"artist": "Velvet Static", "album": "Low Tide", "spotify": None, "spotify_checked": "2026-12-05"},  # retried soon
        {"artist": "Paper Kites Club", "album": "Signal Fire", "spotify": None, "spotify_checked": "2026-12-01"},  # due
    ]}
    cache = listen_links.cache_from_payload(payload)
    looked = []

    def source(left, rgs, http, pause):
        looked.extend(a.album_id for a in left)
        return {3: DELUXE}

    old = listen_links.SOURCES
    listen_links.SOURCES = [source]
    try:
        out = listen_links.attach_links(ClubData(albums=albums), cache=cache, http=object(), today=TODAY, pause=no_pause)
    finally:
        listen_links.SOURCES = old
    assert looked == [3]
    assert [a.spotify for a in out.albums] == [ORIG, None, DELUXE]
    assert [a.spotify_checked for a in out.albums] == ["2026-11-01", "2026-12-05", "2026-12-06"]


def test_a_failed_recheck_keeps_the_old_link():
    albums = [Album(1, "The Lanterns", "Glass Harbor")]
    old = listen_links.SOURCES
    listen_links.SOURCES = [lambda left, rgs, http, pause: {}]
    try:
        cache = listen_links.cache_from_payload({"albums": [
            {"artist": "The Lanterns", "album": "Glass Harbor", "spotify": ORIG, "spotify_checked": "2026-01-01"}]})
        a = listen_links.attach_links(ClubData(albums=albums), cache=cache, http=object(), today=TODAY).albums[0]
    finally:
        listen_links.SOURCES = old
    assert (a.spotify, a.spotify_checked) == (ORIG, "2026-12-06")


def test_without_network_links_come_from_the_cache_only():
    albums = [Album(1, "The Lanterns", "Glass Harbor"), Album(2, "Velvet Static", "Low Tide")]
    cache = listen_links.cache_from_payload({"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "spotify": ORIG, "spotify_checked": "2020-01-01"}]})
    out = listen_links.attach_links(ClubData(albums=albums), cache=cache, http=None, today=TODAY)
    assert [a.spotify for a in out.albums] == [ORIG, None]


def test_musicbrainz_searches_when_there_is_no_release_group():
    calls = []

    def get_json(url):
        calls.append(url)
        if "release-group/?" in url:
            return {"release-groups": [{"id": RG, "title": "Glass Harbor", "primary-type": "Album",
                                        "artist-credit": [{"name": "The Lanterns"}]}]}
        return {"releases": [release("Glass Harbor", ORIG)]}

    a = Album(1, "The Lanterns", "Glass Harbor")
    assert listen_links.from_musicbrainz([a], {1: None}, SimpleNamespace(get_json=get_json), no_pause) == {1: ORIG}
    assert len(calls) == 2


def test_links_by_hand_win_and_skip_the_lookup():
    albums = [Album(1, "The Lanterns", "Glass Harbor"), Album(2, "Velvet Static", "Low Tide")]
    cache = listen_links.cache_from_payload({"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "spotify": DELUXE, "spotify_checked": "2026-12-01"}]})
    by_hand = listen_links.load_by_hand(f"# a comment\n\nthe lanterns | GLASS HARBOR | {ORIG}?si=abc&utm_source=copy-link\n")
    looked = []

    def source(left, rgs, http, pause):
        looked.extend(a.album_id for a in left)
        return {}

    old = listen_links.SOURCES
    listen_links.SOURCES = [source]
    try:
        out = listen_links.attach_links(ClubData(albums=albums), cache=cache, http=object(), today=TODAY,
                                        pause=no_pause, by_hand=by_hand)
    finally:
        listen_links.SOURCES = old
    assert [a.spotify for a in out.albums] == [ORIG, None]
    assert looked == [2]


def test_a_bad_line_by_hand_names_the_line():
    import pytest
    with pytest.raises(ValueError, match="line 2"):
        listen_links.load_by_hand(f"The Lanterns | Glass Harbor | {ORIG}\nThe Lanterns | https://example.com\n")


def test_the_real_file_parses():
    assert all(listen_links.spotify_url(u) for u in listen_links.load_by_hand(listen_links.BY_HAND.read_text(encoding="utf-8")).values())


def test_the_build_skips_a_bad_line_by_hand(capsys):
    text = f"The Lanterns | Glass Harbor | {ORIG}\nThe Lanterns | https://example.com\n"
    assert listen_links.load_by_hand(text, strict=False) == {listen_links.lookups.album_key("The Lanterns", "Glass Harbor"): ORIG}
    assert "line 2" in capsys.readouterr().err
