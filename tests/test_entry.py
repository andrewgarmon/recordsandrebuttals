"""Routing tests for entry.py with stand-ins for the Workers runtime.

The real `js` and `workers` modules only exist inside Cloudflare's Pyodide
runtime, so these fakes cover just what entry.py touches. They check our
routing, caching and error handling, not Cloudflare's APIs.
"""

import asyncio
import json
import sys
import types

import pytest



class FakeResponse:
    def __init__(self, body=None, status=None, status_text="", headers=None):
        if isinstance(body, FakeResponse):  # Response(js_response)
            body, status, headers = body.body, body.status, body.headers
        self.body = body
        self.status = status or 200
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.ok = 200 <= self.status < 300

    @property
    def js_object(self):
        return self

    def clone(self):
        return FakeResponse(self.body, self.status, headers=self.headers)

    async def text(self):
        return self.body if isinstance(self.body, str) else self.body.decode()

    async def bytes(self):
        return self.body if isinstance(self.body, bytes) else self.body.encode()


class FakeCache:
    def __init__(self):
        self.store = {}

    async def match(self, key):
        return self.store.get(key)

    async def put(self, key, resp):
        self.store[key] = resp


class FakeAssets:
    async def fetch(self, request):
        return FakeResponse("static:" + request.url)


class FakeRequest:
    def __init__(self, url):
        self.url = url


class FakeKV:
    def __init__(self, data=None):
        self.data = data or {}
        self.gets = 0

    async def get(self, key):
        self.gets += 1
        return self.data.get(key)


class Env:
    def __init__(self, **kw):
        self.ASSETS = FakeAssets()
        for k, v in kw.items():
            setattr(self, k, v)


@pytest.fixture
def entry(monkeypatch):
    cache = FakeCache()
    routes = {}
    calls = []

    async def fake_fetch(url, **kwargs):
        calls.append(url)
        for prefix, resp in routes.items():
            if url.startswith(prefix):
                return resp
        return FakeResponse("nope", status=404)

    class WorkerEntrypoint:
        def __init__(self, ctx, env):
            self.ctx, self.env = ctx, env

    js = types.ModuleType("js")
    js.caches = types.SimpleNamespace(default=cache)
    workers = types.ModuleType("workers")
    workers.Response = FakeResponse
    workers.WorkerEntrypoint = WorkerEntrypoint
    workers.fetch = fake_fetch
    monkeypatch.setitem(sys.modules, "js", js)
    monkeypatch.setitem(sys.modules, "workers", workers)
    sys.modules.pop("entry", None)
    import entry as module

    module._test = types.SimpleNamespace(cache=cache, routes=routes, calls=calls)
    yield module
    sys.modules.pop("entry", None)


def call(entry, url, **env):
    worker = entry.Default(None, Env(**env))
    return asyncio.run(worker.fetch(FakeRequest(url)))


def test_static_falls_through_to_assets(entry):
    resp = call(entry, "https://x.test/index.html")
    assert resp.body == "static:https://x.test/index.html"


def test_unknown_api_route_404(entry):
    assert call(entry, "https://x.test/api/nope").status == 404


def test_club_data_requires_kv_binding(entry):
    resp = call(entry, "https://x.test/api/club-data")
    assert resp.status == 500
    assert "CLUB_DATA" in json.loads(resp.body)["error"]
    assert entry._test.cache.store == {}  # errors are not cached


def test_club_data_empty_kv_is_503_and_not_cached(entry):
    resp = call(entry, "https://x.test/api/club-data", CLUB_DATA=FakeKV())
    assert resp.status == 503
    assert entry._test.cache.store == {}


def test_club_data_passes_kv_json_through_and_caches(entry):
    kv = FakeKV({"club-data": '{"overview": {"album_count": 4}}'})
    resp = call(entry, "https://x.test/api/club-data?bust=1", CLUB_DATA=kv)
    assert resp.status == 200
    assert json.loads(resp.body) == {"overview": {"album_count": 4}}
    assert resp.headers["content-type"].startswith("application/json")
    assert resp.headers["cache-control"] == "public, max-age=300"
    # Second request comes from the edge cache (query string ignored), not KV:
    # only the small version key is read again.
    again = call(entry, "https://x.test/api/club-data", CLUB_DATA=kv)
    assert again.body == resp.body
    assert kv.gets == 3  # version, data, version
    assert entry._test.calls == []  # no outbound fetches


def test_club_data_new_version_skips_the_cached_copy(entry):
    kv = FakeKV({"club-data": '{"generated_at": "v1"}', "club-data-version": "v1"})
    assert json.loads(call(entry, "https://x.test/api/club-data", CLUB_DATA=kv).body) == {"generated_at": "v1"}
    assert list(entry._test.cache.store) == ["https://x.test/api/club-data?v=v1"]
    kv.data.update({"club-data": '{"generated_at": "v2"}', "club-data-version": "v2"})
    assert json.loads(call(entry, "https://x.test/api/club-data", CLUB_DATA=kv).body) == {"generated_at": "v2"}


def test_club_data_not_cached_under_a_version_it_doesnt_carry(entry):
    # KV handed out the new version before the new data: serve it, don't file it.
    kv = FakeKV({"club-data": '{"generated_at": "v1"}', "club-data-version": "v2"})
    assert call(entry, "https://x.test/api/club-data", CLUB_DATA=kv).status == 200
    assert entry._test.cache.store == {}


def test_album_art_requires_params(entry):
    assert call(entry, "https://x.test/api/album-art?artist=A").status == 400
    long = "x" * 201
    assert call(entry, f"https://x.test/api/album-art?artist={long}&album=B").status == 400


def test_album_art_proxies_image_and_caches(entry):
    entry._test.routes["https://api.deezer.com/"] = FakeResponse(json.dumps({"data": [
        {"title": "OK Computer", "artist": {"name": "Radiohead"}, "cover_xl": "https://img.test/ok.jpg"}
    ]}))
    entry._test.routes["https://img.test/ok.jpg"] = FakeResponse(
        b"JPEGDATA", headers={"content-type": "image/jpeg"}
    )
    url = "https://x.test/api/album-art?artist=Radiohead&album=OK%20Computer"
    resp = call(entry, url)
    assert resp.status == 200 and resp.body == b"JPEGDATA"
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.headers["x-art-source"] == "deezer"
    assert "https://x.test/api/album-art/radiohead__ok-computer" in entry._test.cache.store
    n = len(entry._test.calls)
    call(entry, url)
    assert len(entry._test.calls) == n


def test_album_art_miss_is_404_and_cached(entry):
    resp = call(entry, "https://x.test/api/album-art?artist=Nobody&album=Nothing")
    assert resp.status == 404
    assert resp.headers["cache-control"] == "public, max-age=86400"
    assert len(entry._test.cache.store) == 1


def test_album_art_reports_r2_cache_errors(entry, capsys):
    class BrokenBucket:
        async def get(self, key):
            raise RuntimeError("get broke")

        async def put(self, key, body, opts):
            raise RuntimeError("put broke")

    entry._test.routes["https://api.deezer.com/"] = FakeResponse(json.dumps({"data": [
        {"title": "OK Computer", "artist": {"name": "Radiohead"}, "cover_xl": "https://img.test/ok.jpg"}
    ]}))
    entry._test.routes["https://img.test/ok.jpg"] = FakeResponse(
        b"JPEGDATA", headers={"content-type": "image/jpeg"}
    )
    resp = call(
        entry, "https://x.test/api/album-art?artist=Radiohead&album=OK%20Computer",
        COVER_ART_BUCKET=BrokenBucket(),
    )
    assert resp.status == 200 and resp.body == b"JPEGDATA"  # a broken cache doesn't break art
    err = resp.headers["x-art-cache-error"]
    assert "cache.get" in err and "get broke" in err
    log = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert log["key"] == "radiohead__ok-computer" and log["source"] == "deezer"
    assert any("put" in e for e in log["errors"])


def test_r2_art_cache_reads_memoryview_and_js_buffers(entry):
    class JsBuffer:
        def __init__(self, data):
            self.data = data

        def to_py(self):
            return memoryview(self.data)

    def bucket_returning(buf):
        class Obj:
            httpMetadata = types.SimpleNamespace(contentType="image/png")

            async def arrayBuffer(self):
                return buf

        class Bucket:
            async def get(self, key):
                return Obj()

        return entry.R2ArtCache(Bucket())

    for buf in (memoryview(b"PNGDATA"), JsBuffer(b"PNGDATA")):
        assert asyncio.run(bucket_returning(buf).get("k")) == (b"PNGDATA", "image/png")


# -- /api/album-lookup ------------------------------------------------------

def test_album_lookup_requires_params(entry):
    assert call(entry, "https://x.test/api/album-lookup?artist=A").status == 400
    long = "x" * 201
    assert call(entry, f"https://x.test/api/album-lookup?artist={long}&album=B").status == 400


def lookup_routes(entry):
    entry._test.routes["https://musicbrainz.org/ws/2/release-group/?"] = FakeResponse(json.dumps({"release-groups": [
        {"id": "rg-1", "title": "OK Computer", "primary-type": "Album", "first-release-date": "1997-05-21",
         "artist-credit": [{"name": "Radiohead", "artist": {"id": "a-1"}}]},
    ]}))
    entry._test.routes["https://musicbrainz.org/ws/2/release-group/rg-1"] = FakeResponse(json.dumps(
        {"genres": [{"name": "alternative rock", "count": 12}]}
    ))
    entry._test.routes["https://api.listenbrainz.org/"] = FakeResponse(json.dumps(
        [{"release_group_mbid": "rg-1", "total_user_count": 20000}]
    ))
    entry._test.routes["https://api.deezer.com/search/"] = FakeResponse(json.dumps({"data": [
        {"id": 5, "title": "OK Computer", "artist": {"name": "Radiohead"}}
    ]}))
    entry._test.routes["https://api.deezer.com/album/5"] = FakeResponse(json.dumps({"title": "OK Computer", "duration": 3219}))


def test_album_lookup_returns_details_and_caches(entry, monkeypatch):
    async def no_sleep(s):
        pass

    monkeypatch.setattr(entry.asyncio, "sleep", no_sleep)
    lookup_routes(entry)
    url = "https://x.test/api/album-lookup?artist=Radiohead&album=OK%20Computer"
    scale = {"weights": {"listenbrainz": 1.0}, "sources": {"listenbrainz": [100, 1000, 5000]}, "combined": [16.0, 50.0, 83.0]}
    places = {"alternativerock": ["Alt"]}  # the genre tree's map, from KV
    kv = FakeKV({"popularity-scale": json.dumps(scale), "genre-places": json.dumps(places)})
    resp = call(entry, url, CLUB_DATA=kv)
    assert resp.status == 200
    body = json.loads(resp.body)
    # 20,000 listeners tops the club's scale.
    assert body["genres"] == ["Alt"] and body["year"] == 1997
    assert body["popularity"] == 100
    assert resp.headers["cache-control"] == f"public, max-age={entry.LOOKUP_TTL}"
    assert f"https://x.test/api/album-lookup/v{entry.LOOKUP_CACHE_VERSION}/radiohead__ok-computer" in entry._test.cache.store
    n = len(entry._test.calls)
    call(entry, url)
    assert len(entry._test.calls) == n


def test_album_lookup_miss_is_404(entry, monkeypatch):
    async def no_sleep(s):
        pass

    monkeypatch.setattr(entry.asyncio, "sleep", no_sleep)
    entry._test.routes["https://musicbrainz.org/"] = FakeResponse("{}")
    entry._test.routes["https://api.deezer.com/"] = FakeResponse('{"data": []}')
    resp = call(entry, "https://x.test/api/album-lookup?artist=Nobody&album=Nothing")
    assert resp.status == 404 and json.loads(resp.body)["found"] is False
    assert resp.headers["cache-control"] == f"public, max-age={entry.LOOKUP_MISS_TTL}"


def test_album_lookup_retries_soon_when_a_source_is_down(entry, monkeypatch):
    async def no_sleep(s):
        pass

    monkeypatch.setattr(entry.asyncio, "sleep", no_sleep)
    lookup_routes(entry)
    entry._test.routes["https://api.listenbrainz.org/"] = FakeResponse("down", status=503)
    resp = call(entry, "https://x.test/api/album-lookup?artist=Radiohead&album=OK%20Computer")
    assert resp.status == 200
    assert resp.headers["cache-control"] == f"public, max-age={entry.LOOKUP_RETRY_TTL}"
    assert json.loads(resp.body)["popularity"] is None  # no scale in KV


CARDS_JSON = json.dumps({"glass-harbor": {"id": 7, "artist": "The Lanterns", "album": "Glass Harbor",
                                          "requester": "Alice", "mean": 80.0, "count": 3}})


class IndexAssets:
    async def fetch(self, request):
        return FakeResponse("<html><head><title>Records &amp; Rebuttals</title></head><body></body></html>",
                            headers={"content-type": "text/html"})


def test_album_page_gets_its_preview_tags(entry):
    worker = entry.Default(None, Env(CLUB_DATA=FakeKV({"share-cards": CARDS_JSON})))
    worker.env.ASSETS = IndexAssets()
    resp = asyncio.run(worker.fetch(FakeRequest("https://x.test/album/glass-harbor")))
    assert resp.status == 200 and resp.headers["content-type"].startswith("text/html")
    assert '<meta property="og:title" content="Glass Harbor by The Lanterns">' in resp.body
    assert "https://x.test/api/album-art?artist=The%20Lanterns" in resp.body


def test_album_page_without_a_card_is_the_plain_page(entry):
    for env in ({}, {"CLUB_DATA": FakeKV()}, {"CLUB_DATA": FakeKV({"share-cards": CARDS_JSON})}):
        resp = call(entry, "https://x.test/album/unknown-album", **env)
        assert resp.body == "static:https://x.test/album/unknown-album"
