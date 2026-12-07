"""Cloudflare Worker entrypoint.

Routes:
  GET /api/club-data                       stats JSON from KV (edge-cached 5 min)
  GET /api/album-art?artist=...&album=...  cover image (R2 if bound, else edge cache)
  GET /api/album-lookup?artist=...&album=... genre, decade, popularity, length of any
                                           album, for the Predict page (edge-cached)
  GET /album/<slug>                        index.html with the album's link-preview tags
  everything else                          static files from ./public

The stats are built off-Worker by pipeline/build_data.py (a scheduled
GitHub Action) and stored in the CLUB_DATA KV namespace, so serving them
costs almost no CPU. art.py is plain Python, tested without the runtime.
"""

import asyncio
import json
from urllib.parse import parse_qs, quote, urlparse

from js import caches
from workers import Response, WorkerEntrypoint, fetch

import albumfacts
import art
import share

CLUB_DATA_TTL = 300  # 5 minutes
CLUB_DATA_KEY = "club-data"
# Written by the refresh after club-data: the build's generated_at. The edge
# cache is keyed on it, so a new build is served as soon as KV has it rather
# than when the cached copy expires.
CLUB_DATA_VERSION_KEY = "club-data-version"
POPULARITY_SCALE_KEY = "popularity-scale"  # written next to club-data by the refresh Action
GENRE_PLACES_KEY = "genre-places"  # the genre tree's map, from the same Action
SHARE_CARDS_KEY = "share-cards"  # each album's link-preview card, from the same Action
ART_TTL = 7 * 24 * 3600  # 7 days (edge cache, when R2 isn't bound)
ART_MISS_TTL = 24 * 3600  # remember "no cover found" for a day
R2_ART_CACHE_CONTROL = "public, max-age=31536000, immutable"
LOOKUP_TTL = 7 * 24 * 3600  # an album's facts barely change
LOOKUP_MISS_TTL = 24 * 3600  # "nobody knows that album"
LOOKUP_RETRY_TTL = 300  # a source didn't answer: try again soon
LOOKUP_MAX_CHARS = 200
# Part of each lookup's edge-cache key: bump it when the answer's shape or
# meaning changes, so week-old cached answers aren't served.
LOOKUP_CACHE_VERSION = 4


def _env(env, name, default=None):
    """Read an optional var/secret; missing bindings raise or come back undefined."""
    try:
        value = getattr(env, name)
    except Exception:  # noqa: BLE001
        return default
    if value is None or str(value) in ("", "undefined"):
        return default
    return value


class WorkersHttp:
    """art.HttpClient backed by workers.fetch."""

    async def get_json(self, url, headers=None):
        try:
            resp = await fetch(url, headers=headers or {})
            if not resp.ok:
                return None
            return json.loads(await resp.text())
        except Exception:  # noqa: BLE001
            return None

    async def get_bytes(self, url, headers=None):
        try:
            resp = await fetch(url, headers=headers or {})
            if not resp.ok:
                return None
            content_type = resp.headers.get("content-type") or "application/octet-stream"
            return await resp.bytes(), content_type.split(";")[0].strip()
        except Exception:  # noqa: BLE001
            return None

    async def post_json(self, url, body):
        try:
            resp = await fetch(
                url, method="POST", body=json.dumps(body),
                headers={"content-type": "application/json", "user-agent": art.USER_AGENT},
            )
            if not resp.ok:
                return None
            return json.loads(await resp.text())
        except Exception:  # noqa: BLE001
            return None


class R2ArtCache:
    """art.ArtCache backed by an R2 bucket binding."""

    def __init__(self, bucket):
        self.bucket = bucket

    async def get(self, key):
        obj = await self.bucket.get(key)
        if obj is None or str(obj) == "undefined":
            return None
        content_type = "image/jpeg"
        meta = getattr(obj, "httpMetadata", None)
        if meta is not None and getattr(meta, "contentType", None):
            content_type = meta.contentType
        buf = await obj.arrayBuffer()
        # The runtime may hand back a JS ArrayBuffer proxy or, as it does in
        # production, a Python memoryview already.
        if hasattr(buf, "to_py"):
            buf = buf.to_py()
        return bytes(buf), content_type

    async def put(self, key, body, content_type):
        from js import Object
        from pyodide.ffi import to_js

        opts = to_js({"httpMetadata": {"contentType": content_type}}, dict_converter=Object.fromEntries)
        await self.bucket.put(key, to_js(body), opts)  # bytes -> Uint8Array


def _log_art(artist, album, cover, errors):
    """One line per cover lookup, for the Worker's logs (observability is on)."""
    print(json.dumps({
        "event": "album-art",
        "key": art.cache_key(artist, album),
        "source": cover.source if cover else None,
        "errors": [f"{where}: {err}"[:300] for where, err in errors],
    }))


def _json_response(data, status=200, max_age=0):
    headers = {"content-type": "application/json; charset=utf-8"}
    headers["cache-control"] = f"public, max-age={max_age}" if max_age else "no-store"
    return Response(json.dumps(data, allow_nan=False), status=status, headers=headers)


async def _cached(cache_key, build):
    """Serve from caches.default, or build a Response and store a copy."""
    cache = caches.default
    hit = await cache.match(cache_key)
    if hit is not None and str(hit) != "undefined":
        return Response(hit)
    resp = await build()
    if resp.status in (200, 404):
        await cache.put(cache_key, resp.js_object.clone())
    return resp


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        url = urlparse(request.url)
        if url.path == "/api/club-data":
            return await self.club_data(request)
        if url.path == "/api/album-art":
            return await self.album_art(request, url)
        if url.path == "/api/album-lookup":
            return await self.album_lookup(url)
        if url.path.startswith("/api/"):
            return _json_response({"error": "not found"}, status=404)
        if url.path.startswith("/album/"):
            return await self.album_page(request, url)
        return await self.env.ASSETS.fetch(request)

    # -- /album/<slug> -----------------------------------------------------

    async def album_page(self, request, url):
        """The page as usual (index.html), with the album in its preview tags.
        No card (KV unbound, an unknown album, a build from before cards):
        the plain page, which still works once its JavaScript runs."""
        page = await self.env.ASSETS.fetch(request)
        if page.status != 200:
            return page
        card = share.find_card(await self._kv_json(SHARE_CARDS_KEY), url.path[len("/album/"):].strip("/"))
        if card is None:
            return page
        html = share.album_page(await page.text(), card, f"{url.scheme}://{url.netloc}", url.path)
        return Response(html, headers={
            "content-type": "text/html; charset=utf-8",
            "cache-control": "public, max-age=0, must-revalidate",  # as the asset itself is served
        })

    # -- /api/club-data ----------------------------------------------------

    async def club_data(self, request):
        url = urlparse(request.url)
        kv = _env(self.env, "CLUB_DATA")
        version = None
        if kv is not None:
            v = await kv.get(CLUB_DATA_VERSION_KEY)
            if v is not None and str(v) not in ("", "undefined"):
                version = str(v)
        cache_key = f"{url.scheme}://{url.netloc}/api/club-data"
        if version:
            cache_key += f"?v={quote(version, safe='')}"
        cache = caches.default
        hit = await cache.match(cache_key)
        if hit is not None and str(hit) != "undefined":
            return Response(hit)
        resp, body = await self._build_club_data()
        # KV may hand out the new version before the new data reaches this
        # place: then serve what's there, but don't file it under the new version.
        if resp.status in (200, 404) and (version is None or version in body):
            await cache.put(cache_key, resp.js_object.clone())
        return resp

    async def _build_club_data(self):
        kv = _env(self.env, "CLUB_DATA")
        if kv is None:
            return _json_response({"error": "CLUB_DATA KV namespace is not bound"}, status=500), ""
        body = await kv.get(CLUB_DATA_KEY)
        if body is None or str(body) in ("", "undefined"):
            return _json_response(
                {"error": "No club data yet. Run the 'Refresh club data' GitHub Action."},
                status=503,
            ), ""
        # Pass the stored JSON straight through: parsing it would only cost CPU.
        body = str(body)
        return Response(
            body,
            headers={
                "content-type": "application/json; charset=utf-8",
                "cache-control": f"public, max-age={CLUB_DATA_TTL}",
            },
        ), body

    # -- /api/album-lookup -------------------------------------------------

    async def album_lookup(self, url):
        params = parse_qs(url.query)
        artist = (params.get("artist") or [""])[0].strip()
        album = (params.get("album") or [""])[0].strip()
        if not artist or not album:
            return _json_response({"error": "artist and album are required"}, status=400)
        if len(artist) > LOOKUP_MAX_CHARS or len(album) > LOOKUP_MAX_CHARS:
            return _json_response({"error": "artist or album is too long"}, status=400)
        key = f"{url.scheme}://{url.netloc}/api/album-lookup/v{LOOKUP_CACHE_VERSION}/{art.cache_key(artist, album)}"

        async def build():
            scale = await self._kv_json(POPULARITY_SCALE_KEY)
            places = await self._kv_json(GENRE_PLACES_KEY)
            info = await albumfacts.lookup(artist, album, WorkersHttp(), asyncio.sleep, scale=scale, places=places)
            if not info["complete"]:
                ttl = LOOKUP_RETRY_TTL
            else:
                ttl = LOOKUP_TTL if info["found"] else LOOKUP_MISS_TTL
            return _json_response(info, status=200 if info["found"] else 404, max_age=ttl)

        return await _cached(key, build)

    async def _kv_json(self, key):
        """A small JSON value the refresh Action keeps in KV, or None. Without
        the popularity scale, looked-up albums get no popularity score;
        without the genre places, their genres aren't placed under a top level;
        without the share cards, album links preview as the plain site."""
        kv = _env(self.env, "CLUB_DATA")
        if kv is None:
            return None
        try:
            body = await kv.get(key)
            if body is None or str(body) in ("", "undefined"):
                return None
            return json.loads(str(body))
        except Exception:  # noqa: BLE001
            return None

    # -- /api/album-art ----------------------------------------------------

    async def album_art(self, request, url):
        params = parse_qs(url.query)
        artist = (params.get("artist") or [""])[0].strip()
        album = (params.get("album") or [""])[0].strip()
        if not artist or not album:
            return _json_response({"error": "artist and album are required"}, status=400)
        if len(artist) > LOOKUP_MAX_CHARS or len(album) > LOOKUP_MAX_CHARS:
            return _json_response({"error": "artist or album is too long"}, status=400)

        http = WorkersHttp()
        resolver = art.ArtResolver(
            art.default_providers(http, _env(self.env, "LAST_FM_API_KEY")), http
        )
        bucket = _env(self.env, "COVER_ART_BUCKET")
        if bucket is not None:
            cover = await art.get_cover(artist, album, resolver, R2ArtCache(bucket))
            _log_art(artist, album, cover, resolver.errors)
            # Cache errors also go in a header, readable with curl -I without
            # dashboard access. Not provider errors: those can carry request
            # URLs with API keys in them.
            cache_errors = [f"{where}: {err}" for where, err in resolver.errors if where.startswith("cache.")]
            extra = {"x-art-cache-error": " | ".join(cache_errors)[:500]} if cache_errors else None
            return self._art_response(cover, R2_ART_CACHE_CONTROL, extra)

        key = f"{url.scheme}://{url.netloc}/api/album-art/{art.cache_key(artist, album)}"

        async def build():
            cover = await art.get_cover(artist, album, resolver)
            _log_art(artist, album, cover, resolver.errors)
            return self._art_response(cover, f"public, max-age={ART_TTL}")

        return await _cached(key, build)

    @staticmethod
    def _art_response(cover, cache_control, extra_headers=None):
        if cover is None:
            return Response(
                "no cover found",
                status=404,
                headers={"cache-control": f"public, max-age={ART_MISS_TTL}", **(extra_headers or {})},
            )
        return Response(
            cover.body,
            headers={
                "content-type": cover.content_type,
                "cache-control": cache_control,
                "x-art-source": cover.source,
                **(extra_headers or {}),
            },
        )
