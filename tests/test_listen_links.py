from datetime import date
from types import SimpleNamespace

import listen_links
import lookups
from sheet_parser import Album, ClubData

TODAY = date(2026, 12, 6)
ORIG = "https://open.spotify.com/album/" + "A" * 22
DELUXE = "https://open.spotify.com/album/" + "B" * 22
YT = "https://music.youtube.com/playlist?list=OLAK5uy_glassharbor"
RG = "11111111-2222-3333-4444-555555555555"


def sp(url):
    return {"service": "Spotify", "url": url}


def no_pause(_):
    pass


def release(title, *links, date_="2001-01-01", status="Official"):
    return {"title": title, "status": status, "date": date_, "relations": [{"url": {"resource": link}} for link in links]}


def lb(rg=RG):
    return {"listenbrainz": {"value": 1, "checked": "2026-12-01", "release_groups": [rg]}}


def test_links_are_cleaned_and_named_by_service():
    assert listen_links.link_for(ORIG + "?si=abc") == sp(ORIG)
    assert listen_links.link_for("https://open.spotify.com/intl-de/album/" + "A" * 22) == sp(ORIG)
    assert listen_links.link_for("https://www.youtube.com/playlist?list=OLAK5uy_glassharbor&si=x") == {"service": "YouTube", "url": YT}
    assert listen_links.link_for("https://music.youtube.com/browse/MPREb_abc123") == {"service": "YouTube", "url": "https://music.youtube.com/browse/MPREb_abc123"}
    assert listen_links.link_for("https://thelanterns.bandcamp.com/album/glass-harbor") == {"service": "Bandcamp", "url": "https://thelanterns.bandcamp.com/album/glass-harbor"}
    assert listen_links.link_for("https://www.deezer.com/en/album/12345") == {"service": "Deezer", "url": "https://www.deezer.com/album/12345"}
    assert listen_links.link_for("https://music.apple.com/us/album/glass-harbor/987654") == {"service": "Apple Music", "url": "https://music.apple.com/us/album/987654"}
    assert listen_links.link_for("https://soundcloud.com/thelanterns/sets/glass-harbor") == {"service": "SoundCloud", "url": "https://soundcloud.com/thelanterns/sets/glass-harbor"}
    assert listen_links.link_for("https://listen.tidal.com/album/4242") == {"service": "Tidal", "url": "https://tidal.com/browse/album/4242"}
    assert listen_links.link_for("https://music.amazon.com/albums/B000ABCDEF") == {"service": "Amazon Music", "url": "https://music.amazon.com/albums/B000ABCDEF"}
    # Never tracks, videos, artists or anything else.
    for bad in ["https://open.spotify.com/artist/" + "A" * 22, "https://www.youtube.com/watch?v=abc",
                "https://www.youtube.com/channel/abc", "https://soundcloud.com/thelanterns/glass-harbor",
                "https://thelanterns.bandcamp.com/track/one", "javascript:alert(1)", None]:
        assert listen_links.link_for(bad) is None


def test_the_first_service_on_the_list_wins_whatever_the_release():
    # Spotify on a deluxe edition still beats YouTube on the standard one.
    releases = [release("Glass Harbor", YT), release("Glass Harbor (Deluxe Edition)", DELUXE)]
    assert listen_links.best_release_link(releases, "Glass Harbor") == sp(DELUXE)
    # No Spotify: YouTube. Neither: whichever other service is listed first.
    assert listen_links.best_release_link([release("Glass Harbor", YT)], "Glass Harbor")["service"] == "YouTube"
    other = [release("Glass Harbor", "https://listen.tidal.com/album/4242", "https://www.deezer.com/album/12345")]
    assert listen_links.best_release_link(other, "Glass Harbor")["service"] == "Deezer"
    # Reordering SERVICES is all it takes to change that.
    order = [s for s in listen_links.SERVICES if s.name == "YouTube"] + [s for s in listen_links.SERVICES if s.name != "YouTube"]
    assert listen_links.best_release_link(releases, "Glass Harbor", order) == {"service": "YouTube", "url": YT}


def test_best_release_prefers_the_standard_edition_then_earliest():
    releases = [
        release("Glass Harbor (Deluxe Edition)", DELUXE, date_="1999-01-01"),
        release("Glass Harbor", ORIG + "?si=x", date_="2005-01-01"),
        {"title": "Glass Harbor", "relations": [{"url": {"resource": "https://example.com"}}]},
    ]
    assert listen_links.best_release_link(releases, "Glass Harbor") == sp(ORIG)
    assert listen_links.best_release_link([], "Glass Harbor") is None


def test_uses_listenbrainz_release_group_and_gives_no_link_without_one():
    other = "99999999-2222-3333-4444-555555555555"
    albums = [Album(1, "The Lanterns", "Glass Harbor", popularity_sources=lb()),
              Album(2, "Velvet Static", "Low Tide", popularity_sources=lb(other))]
    calls = []

    def get_json(url):
        calls.append(url)
        # MusicBrainz has a link for the first album's releases only.
        return {"releases": [release("Glass Harbor", ORIG)] if RG in url else []}

    out = listen_links.attach_links(ClubData(albums=albums), http=SimpleNamespace(get_json=get_json), today=TODAY, pause=no_pause)
    assert [a.listen for a in out.albums] == [sp(ORIG), None]
    assert {a.listen_checked for a in out.albums} == {"2026-12-06"}
    assert all("musicbrainz.org" in u and "release-group/?" not in u for u in calls)  # no search: ListenBrainz had the group


def test_cached_links_are_reused_and_rechecked_on_schedule(monkeypatch):
    albums = [Album(1, "The Lanterns", "Glass Harbor"), Album(2, "Velvet Static", "Low Tide"),
              Album(3, "Paper Kites Club", "Signal Fire")]
    payload = {"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "listen": sp(ORIG), "listen_checked": "2026-11-01"},  # fresh
        {"artist": "Velvet Static", "album": "Low Tide", "listen": None, "listen_checked": "2026-12-05"},  # retried soon
        {"artist": "Paper Kites Club", "album": "Signal Fire", "listen": None, "listen_checked": "2026-12-01"},  # due
    ]}
    looked = []
    monkeypatch.setattr(listen_links, "from_musicbrainz", lambda left, rgs, http, pause: looked.extend(a.album_id for a in left) or {3: sp(DELUXE)})
    out = listen_links.attach_links(ClubData(albums=albums), cache=listen_links.cache_from_payload(payload),
                                    http=object(), today=TODAY, pause=no_pause)
    assert looked == [3]
    assert [a.listen for a in out.albums] == [sp(ORIG), None, sp(DELUXE)]
    assert [a.listen_checked for a in out.albums] == ["2026-11-01", "2026-12-05", "2026-12-06"]


def test_a_link_gone_from_musicbrainz_goes_but_a_failed_lookup_changes_nothing(monkeypatch):
    albums = [Album(1, "The Lanterns", "Glass Harbor"), Album(2, "Velvet Static", "Low Tide")]
    cache = listen_links.cache_from_payload({"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "listen": sp(ORIG), "listen_checked": "2026-01-01"},
        {"artist": "Velvet Static", "album": "Low Tide", "listen": sp(DELUXE), "listen_checked": "2026-01-01"}]})
    # MusicBrainz answered for album 1 (no link now); album 2's lookup failed.
    monkeypatch.setattr(listen_links, "from_musicbrainz", lambda left, rgs, http, pause: {1: None})
    out = listen_links.attach_links(ClubData(albums=albums), cache=cache, http=object(), today=TODAY).albums
    assert [(a.listen, a.listen_checked) for a in out] == [(None, "2026-12-06"), (sp(DELUXE), "2026-01-01")]


def test_spotify_links_from_before_services_are_kept_and_the_rest_looked_up_again():
    cache = listen_links.cache_from_payload({"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "spotify": ORIG, "spotify_mb_checked": "2026-12-01"},
        {"artist": "Velvet Static", "album": "Low Tide", "spotify": None, "spotify_mb_checked": "2026-12-06"},
        # Older still ("spotify_checked"): some of those came from Wikidata.
        {"artist": "Paper Kites Club", "album": "Signal Fire", "spotify": ORIG, "spotify_checked": "2026-12-06"}]})
    assert cache == {lookups.album_key("The Lanterns", "Glass Harbor"): {"listen": sp(ORIG), "listen_checked": "2026-12-01"}}


def test_a_cached_link_no_service_accepts_is_dropped():
    cache = listen_links.cache_from_payload({"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "listen": {"service": "Spotify", "url": "javascript:alert(1)"}, "listen_checked": "2026-12-01"}]})
    assert list(cache.values()) == [{"listen": None, "listen_checked": "2026-12-01"}]


def test_without_network_links_come_from_the_cache_only():
    albums = [Album(1, "The Lanterns", "Glass Harbor"), Album(2, "Velvet Static", "Low Tide")]
    cache = listen_links.cache_from_payload({"albums": [
        {"artist": "The Lanterns", "album": "Glass Harbor", "listen": sp(ORIG), "listen_checked": "2020-01-01"}]})
    out = listen_links.attach_links(ClubData(albums=albums), cache=cache, http=None, today=TODAY)
    assert [a.listen for a in out.albums] == [sp(ORIG), None]


def test_musicbrainz_searches_when_there_is_no_release_group():
    calls = []

    def get_json(url):
        calls.append(url)
        if "release-group/?" in url:
            return {"release-groups": [{"id": RG, "title": "Glass Harbor", "primary-type": "Album",
                                        "artist-credit": [{"name": "The Lanterns"}]}]}
        return {"releases": [release("Glass Harbor", ORIG)]}

    a = Album(1, "The Lanterns", "Glass Harbor")
    assert listen_links.from_musicbrainz([a], {1: None}, SimpleNamespace(get_json=get_json), no_pause) == {1: sp(ORIG)}
    assert len(calls) == 2


def test_musicbrainz_failures_are_left_out():
    def get_json(url):
        raise OSError("connection reset")

    a = Album(1, "The Lanterns", "Glass Harbor")
    assert listen_links.from_musicbrainz([a], {1: RG}, SimpleNamespace(get_json=get_json), no_pause) == {}
