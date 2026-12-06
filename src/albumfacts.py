"""Album facts shared by the Worker and the pipeline: genres, year,
popularity and length.

The pipeline (pipeline/world.py and friends) looks albums up in bulk in the
GitHub Action. The Worker's /api/album-lookup looks one up live, for the
Predict page's "Try a different album" box, with :func:`lookup`. Both use
the matching here, and genres are placed with the same genre tree as the
sheet's Genre column, so an album looked up live lands in the club's genres. Plain Python, tested without the runtime.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import unicodedata
from collections import defaultdict
from typing import Any, Awaitable, Callable
from urllib.parse import urlencode

import popularity
from art import FUZZY_RATIO, USER_AGENT, names_match, normalize
from popularity import POPULARITY_BANDS  # noqa: F401  (re-exported for the pipeline)

# (shortest running time in minutes, label)
LENGTH_BANDS = (
    (0, "Under 35 min"),
    (35, "35–45 min"),
    (45, "45–55 min"),
    (55, "55–65 min"),
    (65, "Over 65 min"),
)
GENRES_PER_ALBUM = 2  # genres the Predict model looks at


def band(value: float, bands: tuple[tuple[float, str], ...]) -> str:
    """The label of the last band whose lower bound ``value`` reaches."""
    return [label for low, label in bands if value >= low][-1]


# --------------------------------------------------------------------------
# Matching and genres
# --------------------------------------------------------------------------

def genre_key(name: str) -> str:
    """How genre names are matched: case, accents, spaces and hyphens don't
    count, so "Synth-Pop", "synthpop" and "synth pop" are one genre, and
    "Reggaetón" is "Reggaeton"."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", (name or "").casefold()) if not unicodedata.combining(c))
    return re.sub(r"[\s\-‐‑–_]+", "", plain)


_BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_SPECIAL_EDITION = re.compile(r"deluxe|expanded|anniversary|live|super|bonus|edition|collector", re.I)


def is_special_edition(title: str | None) -> bool:
    """True for "(Deluxe Edition)", "(Live)", "(50th Anniversary ...)" and the like."""
    return bool(_SPECIAL_EDITION.search(" ".join(_BRACKETS.findall(title or ""))))


def candidate_rank(album: str, title: str | None, kind: str | None) -> tuple[bool, bool, bool, bool]:
    """Sort key for search results (lower is better): albums before singles
    and EPs, then the same title once "(Remaster)"-style notes are dropped,
    then standard editions before deluxe/live ones, then an exact title."""
    title = title or ""
    base = _BRACKETS.sub("", title)
    return (
        (kind or "album").lower() != "album",
        normalize(base) != normalize(_BRACKETS.sub("", album)),
        is_special_edition(title),
        normalize(title) != normalize(album),
    )


ENOUGH_VOTES = 5  # album votes needed before the artist's genres stop mattering
UMBRELLA = {"rock": 0.5, "pop": 0.5, "electronic": 0.5}  # catch-all tags count for less than specific ones
MIN_SHARE = 0.2  # a secondary genre needs this share of the votes to be listed
MAX_GENRES = 3


_LUCENE_SPECIAL = re.compile(r'[+\-&|!(){}\[\]^"~*?:\\/]')


# Genres are placed by the genre tree (pipeline/genre_tree.txt): its
# places() map gives every name it lists the top levels it walks up to, with
# each one's share (a fusion like Pop Rock is half Pop, half Rock). The
# pipeline builds that map and the Worker reads it from KV. A name the tree
# doesn't list places nowhere: there's no guessing, so add it to the tree to
# have it count.
Placer = Callable[[str], dict]


def make_placer(places: dict[str, dict[str, float] | list[str]] | None) -> Placer:
    """name -> {top level: share} from the genre tree's places() map; {} for
    a name the tree doesn't list (and for every name without a map). A plain
    list of top levels (an older map) shares evenly."""
    places = places or {}

    def place(name: str) -> dict[str, float]:
        tops = places.get(genre_key(name)) or {}
        return dict(tops) if isinstance(tops, dict) else {t: 1 / len(tops) for t in tops}
    return place


_NOWHERE = make_placer(None)


def vote_shares(tags: list[dict], place: Placer | None = None) -> tuple[dict[str, float], int]:
    """({top level: share of the votes}, total votes) for MusicBrainz genres.
    A fusion splits its votes between its top levels, by their shares."""
    place = place or _NOWHERE
    scores: dict[str, float] = defaultdict(float)
    votes = 0
    for tag in tags or []:
        count = tag.get("count") or 0
        name = tag.get("name") or ""
        tops = place(name)
        if tops and count > 0:
            weight = count * UMBRELLA.get(name.lower().strip(), 1.0)
            for top, share in tops.items():
                scores[top] += weight * share
            votes += count
    total = sum(scores.values())
    return ({g: s / total for g, s in scores.items()} if total else {}), votes


def rank_genres(album_tags: list[dict], artist_tags: list[dict] | None, place: Placer | None = None) -> list[str]:
    """Top levels, most votes first. The album's own votes count fully once
    it has ENOUGH_VOTES; below that the artist's genres share the weight."""
    album, votes = vote_shares(album_tags, place)
    artist, _ = vote_shares(artist_tags or [], place)
    weight = min(1.0, votes / ENOUGH_VOTES) if artist else 1.0
    combined: dict[str, float] = defaultdict(float)
    for g, share in album.items():
        combined[g] += weight * share
    for g, share in artist.items():
        combined[g] += (1 - weight) * share
    ranked = sorted(combined, key=lambda g: (-combined[g], g))
    return [g for i, g in enumerate(ranked[:MAX_GENRES]) if i == 0 or combined[g] >= MIN_SHARE]


def place_names(names: list[str], place: Placer | None = None) -> list[str]:
    """Top levels for names in order (Deezer's, iTunes', or typed by hand), at most MAX_GENRES."""
    place = place or _NOWHERE
    return list(dict.fromkeys(top for n in names for top in place(n)))[:MAX_GENRES]


def same_artist(wanted: str, found: str | None) -> bool:
    """names_match, except that a found name that's just part of ours must
    also be spelled almost the same: "Brandy" isn't "Brandy Senki", but
    "Lauryn Hill" is "Ms. Lauryn Hill"."""
    if not names_match(wanted, found):
        return False
    a, b = normalize(wanted), normalize(found or "")
    if b != a and b in a:
        return difflib.SequenceMatcher(None, a, b).ratio() >= FUZZY_RATIO
    return True

# --------------------------------------------------------------------------
# Search results
# --------------------------------------------------------------------------

MUSICBRAINZ = "https://musicbrainz.org/ws/2"
LISTENBRAINZ_URL = "https://api.listenbrainz.org/1/popularity/release-group"


def release_group_search_url(artist: str, album: str) -> str:
    words = lambda s: " ".join(_LUCENE_SPECIAL.sub(" ", s).split())  # noqa: E731
    query = f"releasegroup:({words(album)}) AND artist:({words(artist)})"
    return f"{MUSICBRAINZ}/release-group/?" + urlencode({"query": query, "fmt": "json", "limit": 10})


def matching_release_groups(found: dict | None, artist: str, album: str) -> list[dict]:
    """The release groups in a MusicBrainz search result that match the
    artist and title, best first. Often more than one: the album, a reissue,
    a live version that kept the name."""
    candidates = list((found or {}).get("release-groups") or [])
    # Albums first, then exact titles, so "Illmatic" beats "Illmatic XX".
    candidates.sort(key=lambda rg: candidate_rank(album, rg.get("title"), rg.get("primary-type")))
    return [rg for rg in candidates if same_artist(artist, artist_credit(rg)) and names_match(album, rg.get("title"))]


def artist_credit(rg: dict) -> str:
    return "".join((c.get("name") or "") + (c.get("joinphrase") or "") for c in rg.get("artist-credit") or [])


def deezer_search_url(artist: str, album: str) -> str:
    return "https://api.deezer.com/search/album?" + urlencode({"q": f"{artist} {album}", "limit": 10})


DEEZER_EDITIONS = 4  # matching editions whose tracks count toward Deezer popularity
DEEZER_TOP_TRACKS = 3


def matching_deezer_albums(found: dict | None, artist: str, album: str) -> list[dict]:
    """Every matching album in a Deezer search result (editions, reissues), best first."""
    items = sorted((found or {}).get("data") or [], key=lambda it: candidate_rank(album, it.get("title"), it.get("record_type")))
    return [
        item for item in items
        if names_match(artist, (item.get("artist") or {}).get("name")) and names_match(album, item.get("title"))
    ]


def matching_deezer_album(found: dict | None, artist: str, album: str) -> dict | None:
    """The best matching album in a Deezer search result, or None."""
    found_all = matching_deezer_albums(found, artist, album)
    return found_all[0] if found_all else None


def deezer_track_score(details: list[dict]) -> float | None:
    """Deezer popularity: the mean "rank" (Deezer's stream-based track
    popularity) of the album's DEEZER_TOP_TRACKS most popular songs. Each
    song counts at its best edition, since a label's re-upload or a
    remaster can hold most of the plays."""
    best: dict[str, int] = {}
    for detail in details:
        for track in ((detail or {}).get("tracks") or {}).get("data") or []:
            rank = track.get("rank")
            if isinstance(rank, (int, float)) and rank > 0:
                key = normalize(_BRACKETS.sub("", track.get("title") or ""))
                best[key] = max(best.get(key, 0), int(rank))
    top = sorted(best.values(), reverse=True)[:DEEZER_TOP_TRACKS]
    return sum(top) / len(top) if top else None


def deezer_length(detail: dict, album: str) -> tuple[int | None, int | None]:
    """(running time in seconds, track count) from a Deezer album record.
    None when the match is a deluxe/anniversary/live edition (and the
    album asked for isn't), whose bonus tracks would overstate it."""
    if is_special_edition(detail.get("title")) and not is_special_edition(album):
        return None, None
    num = lambda k: int(detail[k]) if isinstance(detail.get(k), (int, float)) and detail[k] > 0 else None  # noqa: E731
    return num("duration"), num("nb_tracks")


def listener_counts(rows: Any) -> dict[str, int]:
    """{release-group id: total_user_count} from a ListenBrainz popularity reply."""
    out: dict[str, int] = {}
    for row in rows if isinstance(rows, list) else []:
        count = row.get("total_user_count") if isinstance(row, dict) else None
        if isinstance(count, int) and row.get("release_group_mbid"):
            out[row["release_group_mbid"]] = count
    return out


def _year(date_text: Any) -> int | None:
    m = re.match(r"(\d{4})", str(date_text or ""))
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------
# Live lookup (the Worker)
# --------------------------------------------------------------------------

MB_PAUSE = 1.1  # seconds between MusicBrainz requests (their limit is 1/s)
MB_HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}
MB_RETRY_WAIT = 2.5  # MusicBrainz answers 503 when busy; one retry after this long


async def _mb_get(http, pause, url: str) -> Any:
    found = await http.get_json(url, headers=MB_HEADERS)
    if found is None:
        await pause(MB_RETRY_WAIT)
        found = await http.get_json(url, headers=MB_HEADERS)
    return found


async def _musicbrainz(artist: str, album: str, http, pause) -> dict[str, Any] | None:
    """Genres, year and ListenBrainz listeners via MusicBrainz, {} when it
    doesn't know the album, None when MusicBrainz didn't answer."""
    found = await _mb_get(http, pause, release_group_search_url(artist, album))
    if found is None:
        return None
    rgs = matching_release_groups(found, artist, album)
    if not rgs:
        return {}
    best = rgs[0]
    out: dict[str, Any] = {"artist": artist_credit(best), "album": best.get("title"), "year": _year(best.get("first-release-date"))}

    # Popularity: the matching release group with the most listeners, as the
    # pipeline does (a reissue's group can hold most of the listens).
    lb = await http.post_json(LISTENBRAINZ_URL, {"release_group_mbids": [rg["id"] for rg in rgs if rg.get("id")]})
    counts = listener_counts(lb)
    out["listeners"] = max(counts.values()) if counts else None
    out["listenbrainz_ok"] = lb is not None

    await pause(MB_PAUSE)
    detail = await _mb_get(http, pause, f"{MUSICBRAINZ}/release-group/{best['id']}?inc=genres&fmt=json")
    album_tags = (detail or {}).get("genres") or []
    artist_tags = None
    artist_id = ((best.get("artist-credit") or [{}])[0].get("artist") or {}).get("id")
    if vote_shares(album_tags)[1] < ENOUGH_VOTES and artist_id:
        await pause(MB_PAUSE)
        artist_tags = ((await _mb_get(http, pause, f"{MUSICBRAINZ}/artist/{artist_id}?inc=genres&fmt=json")) or {}).get("genres")
    out["tags"] = (album_tags, artist_tags)  # raw; lookup places them
    out["genres_ok"] = detail is not None
    return out


async def _deezer(artist: str, album: str, http) -> dict[str, Any] | None:
    """Length and genres from Deezer; {} when it doesn't know the album,
    None when Deezer didn't answer. Not its year: that's often a remaster's."""
    found = await http.get_json(deezer_search_url(artist, album))
    if found is None:
        return None
    editions = matching_deezer_albums(found, artist, album)[:DEEZER_EDITIONS]
    if not editions:
        return {}
    item = editions[0]
    details = await asyncio.gather(*(http.get_json(f"https://api.deezer.com/album/{e['id']}") for e in editions))
    detail = details[0]
    if detail is None:
        return None
    seconds, tracks = deezer_length(detail, album)
    names = [g.get("name") for g in (detail.get("genres") or {}).get("data") or []]
    return {
        "artist": (detail.get("artist") or item.get("artist") or {}).get("name"),
        "album": detail.get("title") or item.get("title"),
        "seconds": seconds,
        "tracks": tracks,
        "genres": list(dict.fromkeys(n for n in names if n)),  # as Deezer names them; lookup places them
        "deezer_score": deezer_track_score([d for d in details if d]),
    }


async def lookup(
    artist: str, album: str, http, pause: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    scale: popularity.Scale | None = None, places: dict[str, dict[str, float] | list[str]] | None = None,
) -> dict[str, Any]:
    """Everything the Predict form needs about any album.

    ``http`` has async ``get_json(url, headers=None)`` and ``post_json(url,
    body)``, each returning None on any failure. ``scale`` is the club's
    popularity scale (from the pipeline, via KV); without it there's no
    popularity score. ``places`` is the genre tree's map (from the pipeline,
    via KV) that puts genres in the club's top levels. ``found`` is False when no source knows the album;
    ``complete`` is False when a source didn't answer, so the answer
    shouldn't be cached for long."""
    mb, dz = await asyncio.gather(_musicbrainz(artist, album, http, pause), _deezer(artist, album, http))
    if mb == {} and dz and dz.get("artist") and dz.get("album"):
        # Deezer's search forgives typos ("Supertamp") and MusicBrainz's
        # doesn't, so ask MusicBrainz again with the names Deezer found.
        fixed = (dz["artist"], _BRACKETS.sub("", dz["album"]).strip())
        if (normalize(fixed[0]), normalize(fixed[1])) != (normalize(artist), normalize(album)):
            await pause(MB_PAUSE)
            mb = await _musicbrainz(*fixed, http, pause)
    complete = mb is not None and dz is not None and mb.get("listenbrainz_ok", True) and mb.get("genres_ok", True)
    mb, dz = mb or {}, dz or {}
    if not mb and not dz:
        return {"found": False, "complete": complete}
    # MusicBrainz's votes are the better genres, and only it has the
    # original release year.
    # Only names the genre tree lists count; the rest are reported back so
    # the page can say why an album has no genre.
    place = make_placer(places)
    genres = (rank_genres(*mb["tags"], place) if mb.get("tags") else []) or place_names(dz.get("genres") or [], place)
    raw = [t.get("name") for tags in mb.get("tags") or () for t in tags or []] + list(dz.get("genres") or [])
    unmatched = list(dict.fromkeys(n for n in raw if n and not place(n)))
    year = mb.get("year")
    # Raw values by source name; the scale says which count and how much.
    sources = {"listenbrainz": mb.get("listeners"), "deezer": dz.get("deezer_score")}
    pop = popularity.score(sources, scale)
    return {
        "found": True,
        "complete": complete,
        "artist": mb.get("artist") or dz.get("artist") or artist,
        "album": mb.get("album") or dz.get("album") or album,
        "year": year,
        "genres": genres,
        "unmatched_genres": unmatched,  # names MusicBrainz or Deezer gave that the tree doesn't list
        "popularity": pop,
        "popularity_sources": {k: v for k, v in sources.items() if v is not None},
        "seconds": dz.get("seconds"),
        "tracks": dz.get("tracks"),
    }
