"""albumfacts.lookup, the Worker's live album lookup, with a fake HTTP client."""

import asyncio

import pytest

import albumfacts
import popularity

RG_SEARCH = "https://musicbrainz.org/ws/2/release-group/?"
DEEZER_SEARCH = "https://api.deezer.com/search/album?"


def rg(id_, title, artist="Stevie Wonder", date="1976-09-28", kind="Album"):
    return {
        "id": id_, "title": title, "primary-type": kind, "first-release-date": date,
        "artist-credit": [{"name": artist, "artist": {"id": "artist-1"}}],
    }


class FakeHttp:
    """Answers by URL prefix; a value of None stands for a failed request."""

    def __init__(self, routes, listeners=()):
        self.routes, self.listeners = routes, listeners
        self.gets, self.posts = [], []

    async def get_json(self, url, headers=None):
        self.gets.append((url, headers))
        for prefix, value in self.routes.items():
            if url.startswith(prefix):
                return value(url) if callable(value) else value
        return {}

    async def post_json(self, url, body):
        self.posts.append(body)
        if self.listeners is None:
            return None
        return [{"release_group_mbid": m, "total_user_count": dict(self.listeners)[m]}
                for m in body["release_group_mbids"] if m in dict(self.listeners)]


async def no_pause(seconds):
    pass


# The club's popularity scale: three albums, one per quarter-ish.
SCALE = popularity.build_scale(
    [{"listenbrainz": 1_000, "deezer": 100_000}, {"listenbrainz": 5_000, "deezer": 400_000}, {"listenbrainz": 20_000, "deezer": 900_000}],
    {"listenbrainz": 1.0, "deezer": 1.0},
)


PLACES = {"soul": ["R&B / Soul / Funk"], "funk": ["R&B / Soul / Funk"], "r&b": ["R&B / Soul / Funk"]}  # a slice of the tree's map


def run(artist, album, http, scale=SCALE, places=PLACES):
    return asyncio.run(albumfacts.lookup(artist, album, http, no_pause, scale=scale, places=places))


def songs_routes(**over):
    routes = {
        RG_SEARCH: {"release-groups": [rg("rg-live", "Songs in the Key of Life (Live)"), rg("rg-1", "Songs in the Key of Life"), rg("rg-2", "Songs in the Key of Life", date="1977")]},
        "https://musicbrainz.org/ws/2/release-group/rg-1": {"genres": [{"name": "soul", "count": 9}, {"name": "funk", "count": 3}]},
        DEEZER_SEARCH: {"data": [{"id": 7, "title": "Songs In The Key Of Life", "artist": {"name": "Stevie Wonder"}, "record_type": "album"}]},
        "https://api.deezer.com/album/7": {"title": "Songs In The Key Of Life", "duration": 6301, "nb_tracks": 21, "release_date": "2000-01-01", "genres": {"data": [{"name": "R&B"}]},
                                           "tracks": {"data": [{"title": "Sir Duke", "rank": 600_000}, {"title": "Isn't She Lovely", "rank": 500_000}, {"title": "As", "rank": 400_000}, {"title": "Pastime Paradise", "rank": 1}]}},
    }
    routes.update(over)
    return routes


def test_lookup_combines_musicbrainz_listenbrainz_and_deezer():
    http = FakeHttp(songs_routes(), listeners={"rg-1": 400, "rg-2": 11_000})
    out = run("Stevie Wonder", "Songs in the Key of Life", http)
    assert out["found"] and out["complete"]
    assert out["album"] == "Songs in the Key of Life"
    assert out["year"] == 1976  # MusicBrainz's original release, not Deezer's reissue
    assert out["genres"] == ["R&B / Soul / Funk"] and out["unmatched_genres"] == []
    # ListenBrainz: the matching group with the most listeners. Deezer: its top three tracks.
    assert out["popularity_sources"] == {"listenbrainz": 11_000, "deezer": 500_000}
    assert out["popularity"] == pytest.approx(200 / 3)  # above two of the club's three albums on both
    assert out["seconds"] == 6301 and out["tracks"] == 21
    assert http.posts == [{"release_group_mbids": ["rg-1", "rg-2", "rg-live"]}]  # best match first, as the pipeline sends them
    mb = [h for u, h in http.gets if u.startswith("https://musicbrainz.org")]
    assert mb and all(h["User-Agent"] == albumfacts.USER_AGENT for h in mb)


def test_deezer_fills_in_when_musicbrainz_does_not_know_it():
    http = FakeHttp(songs_routes(**{RG_SEARCH: {"release-groups": []}}))
    out = run("Stevie Wonder", "Songs in the Key of Life", http)
    assert out["found"] and out["complete"]
    assert out["genres"] == ["R&B / Soul / Funk"]  # Deezer's "R&B", placed by the tree
    assert out["year"] is None  # Deezer's year is often a remaster's
    assert out["popularity_sources"] == {"deezer": 500_000}  # scored on Deezer alone
    assert out["popularity"] is not None
    assert out["seconds"] == 6301


def test_genres_are_placed_with_the_trees_map():
    places = {"soul": ["Soul Music"], "funk": ["Funk Music"]}
    out = run("Stevie Wonder", "Songs in the Key of Life", FakeHttp(songs_routes()), places=places)
    assert out["genres"] == ["Soul Music", "Funk Music"]  # MusicBrainz's votes, in the map's top levels


def test_names_the_tree_doesnt_list_are_reported_not_guessed():
    out = run("Stevie Wonder", "Songs in the Key of Life", FakeHttp(songs_routes()), places={"funk": ["Funk Music"]})
    assert out["genres"] == ["Funk Music"] and out["unmatched_genres"] == ["soul", "R&B"]
    out = run("Stevie Wonder", "Songs in the Key of Life", FakeHttp(songs_routes()), places=None)  # no map in KV yet
    assert out["genres"] == [] and out["unmatched_genres"] == ["soul", "funk", "R&B"]


def test_no_scale_means_no_popularity():
    out = run("Stevie Wonder", "Songs in the Key of Life", FakeHttp(songs_routes(), listeners={"rg-1": 11_000}), scale=None)
    assert out["popularity"] is None
    assert out["popularity_sources"]["listenbrainz"] == 11_000


def test_typos_are_fixed_with_deezers_names():
    def search(url):
        return {"release-groups": [rg("rg-1", "Crime of the Century", artist="Supertramp", date="1974")]} if "Supertramp" in url else {}

    http = FakeHttp({
        RG_SEARCH: search,
        DEEZER_SEARCH: {"data": [{"id": 9, "title": "Crime Of The Century (Remastered)", "artist": {"name": "Supertramp"}}]},
        "https://api.deezer.com/album/9": {"title": "Crime Of The Century (Remastered)", "artist": {"name": "Supertramp"}, "duration": 2655},
    }, listeners={"rg-1": 6034})
    out = run("Supertamp", "Crime of the Century", http)
    assert out["artist"] == "Supertramp" and out["album"] == "Crime of the Century"
    assert out["year"] == 1974 and out["popularity_sources"]["listenbrainz"] == 6034


def test_musicbrainz_retried_once_then_marked_incomplete():
    http = FakeHttp(songs_routes(**{RG_SEARCH: None}))
    out = run("Stevie Wonder", "Songs in the Key of Life", http)
    assert out["found"] and not out["complete"]  # Deezer still answered
    assert sum(1 for u, _ in http.gets if u.startswith(RG_SEARCH)) == 2


def test_listenbrainz_down_is_incomplete():
    out = run("Stevie Wonder", "Songs in the Key of Life", FakeHttp(songs_routes(), listeners=None))
    assert out["found"] and not out["complete"] and "listenbrainz" not in out["popularity_sources"]


def test_nobody_knows_it():
    out = run("Nobody", "Nothing", FakeHttp({RG_SEARCH: {}, DEEZER_SEARCH: {"data": []}}))
    assert out == {"found": False, "complete": True}


def test_special_edition_length_left_out():
    routes = songs_routes()
    routes["https://api.deezer.com/album/7"] = {**routes["https://api.deezer.com/album/7"], "title": "Songs In The Key Of Life (Deluxe Edition)"}
    out = run("Stevie Wonder", "Songs in the Key of Life", FakeHttp(routes, listeners={}))
    assert out["seconds"] is None
