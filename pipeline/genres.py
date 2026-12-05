"""Album genres: MusicBrainz first, then Deezer, then iTunes.

The sheet has no genre column, so build_data.py fills each album's genres
from here. Lookups run in the GitHub Action (regular Python), never in the
Worker. To keep the Action quick and polite to the APIs, genres already in
the previous build are reused, so only new albums are looked up.

MusicBrainz genres are voted on by its users, so they're the most accurate
source, but they're fine-grained ("post-grunge", "chicago blues"). Each is
folded into one of the site's genres by GENRE_RULES, and the votes are
added up per site genre. Albums with few votes lean on the artist's genres
too. Deezer (broadest first, often just "Pop" or "Rock") and iTunes (one
genre) fill in for albums MusicBrainz doesn't know. The first genre is the
album's primary genre, used for most stats. genre_overrides.json (next to
this file) beats all of them, for albums the lookups miss or get wrong.
"""

from __future__ import annotations

import difflib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from art import FUZZY_RATIO, names_match, normalize  # noqa: E402
from sheet_parser import ClubData  # noqa: E402

OVERRIDES_PATH = Path(__file__).resolve().parent / "genre_overrides.json"
USER_AGENT = "RecordsAndRebuttals/1.0 (https://recordsandrebuttals.com)"

# iTunes (and stray Deezer) names -> the Deezer names used on the site.
ALIASES = {
    "hip-hop/rap": "Rap/Hip Hop",
    "hip hop": "Rap/Hip Hop",
    "rap": "Rap/Hip Hop",
    "r&b/soul": "R&B",
    "soul": "Soul & Funk",
    "singer/songwriter": "Singer & Songwriter",
    "electronic": "Electro",
    "latin": "Latin Music",
    "world": "World",
    "worldwide": "World",
    "cuban": "Latin Music",
    "african": "African Music",
    "indie rock/rock pop": "Indie Rock",
}

GetJson = Callable[[str], Any]


def canonical(name: str) -> str:
    name = " ".join(name.split())
    return ALIASES.get(name.lower(), name)


def album_key(artist: str, album: str) -> str:
    return f"{normalize(artist)}|{normalize(album)}"


def http_get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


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


def deezer_album(artist: str, album: str, get_json: GetJson) -> dict | None:
    """Deezer's full album record for the best search match, or None."""
    q = urlencode({"q": f"{artist} {album}", "limit": 10})
    items = (get_json(f"https://api.deezer.com/search/album?{q}") or {}).get("data") or []
    items = sorted(items, key=lambda it: candidate_rank(album, it.get("title"), it.get("record_type")))
    for item in items:
        if names_match(artist, (item.get("artist") or {}).get("name")) and names_match(
            album, item.get("title")
        ):
            return get_json(f"https://api.deezer.com/album/{item['id']}") or {}
    return None


def deezer_genres(artist: str, album: str, get_json: GetJson) -> list[str]:
    detail = deezer_album(artist, album, get_json) or {}
    names = [g.get("name") for g in (detail.get("genres") or {}).get("data") or []]
    return _dedupe(canonical(n) for n in names if n)


def itunes_genres(artist: str, album: str, get_json: GetJson) -> list[str]:
    q = urlencode({"term": f"{artist} {album}", "entity": "album", "limit": 10})
    for item in (get_json(f"https://itunes.apple.com/search?{q}") or {}).get("results") or []:
        if names_match(artist, item.get("artistName")) and names_match(
            album, item.get("collectionName")
        ):
            name = item.get("primaryGenreName")
            return [canonical(name)] if name else []
    return []



# --------------------------------------------------------------------------
# MusicBrainz
# --------------------------------------------------------------------------

MB_PAUSE = 1.1  # seconds between MusicBrainz requests (their limit is 1/s)
RETRY_WAITS = (3, 6, 12)  # MusicBrainz answers 503 when busy or rate-limiting
MB_GIVE_UP_AFTER = 3  # albums failing in a row before a run stops asking MusicBrainz
ENOUGH_VOTES = 5  # album votes needed before the artist's genres stop mattering
UMBRELLA = {"rock": 0.5, "pop": 0.5}  # catch-all tags count for less than specific ones
MIN_SHARE = 0.2  # a secondary genre needs this share of the votes to be listed
MAX_GENRES = 3

_LUCENE_SPECIAL = re.compile(r'[+\-&|!(){}\[\]^"~*?:\\/]')

# MusicBrainz genre -> site genre. Exact names first, then the first pattern
# that matches. Genres matching nothing (e.g. "spoken word") are ignored.
GENRE_EXACT = {
    "trip hop": "Electro",
    "uk garage": "Electro",
    "breaks": "Electro",
    "rhythm and blues": "R&B",
    "contemporary r&b": "R&B",
    "neo soul": "R&B",
    "new jack swing": "R&B",
    "quiet storm": "R&B",
    "doo-wop": "R&B",
    "singer-songwriter": "Singer & Songwriter",
    "blues rock": "Rock",
    "funk rock": "Rock",
    "funk metal": "Metal",
    "rap rock": "Rock",
    "rap metal": "Metal",
    "nu metal": "Metal",
    "pop rap": "Rap/Hip Hop",
    "city pop": "Pop",
    "art pop": "Pop",
    "chamber pop": "Pop",
    "baroque pop": "Pop",
    "bossa nova": "Latin Music",
    "pop punk": "Alternative",
    "dance-punk": "Alternative",
    "new wave": "Alternative",
    "disco": "Soul & Funk",
    "motown": "Soul & Funk",
    "go-go": "Soul & Funk",
    "minneapolis sound": "Soul & Funk",
    "old-time": "Folk",
    "no wave": "Alternative",
    "third wave ska": "Reggae",
    "country blues": "Blues",
    "hill country blues": "Blues",
    "boogie-woogie": "Blues",
    "boogie rock": "Rock",
    "western classical": "Classical",
    "wassoulou": "African Music",
    "jam band": "Rock",
}
GENRE_RULES = [
    (r"metal|grind|thrash|deathcore|djent|nwobhm|neue deutsche härte|'n' roll", "Metal"),
    (r"hip hop|hip-hop|\brap\b|trap|boom bap|grime|drill|g-funk|horrorcore|crunk|turntablism|dirty south|phonk|plugg|hyphy|bounce\b|chopped and screwed|houston sound|nerdcore|miami bass|mobb music|\bsnap\b", "Rap/Hip Hop"),
    (r"\br&b\b|\brnb\b", "R&B"),
    (r"folk|americana", "Folk"),
    (r"country|bluegrass|honky tonk|outlaw|western|nashville sound|bakersfield sound|red dirt|cajun|zydeco", "Country"),
    (r"latin|afro-cuban|salsa|reggaeton|bolero|cumbia|bachata|tango|son cubano|\bmpb\b|samba|merengue|en español|mariachi|ranchera|trova|nueva canción|guaracha|mambo|rumba|corrido|norteñ|regional mexicano|sertanejo|forró|pagode|\bchoro\b|chachach|danzón|guaguancó|boogaloo|dembow|perreo|vallenato|tropicália|funk carioca|baile funk|música|descarga|grupera|huapango|\bbanda\b|funk (brasileiro|mandelão|ostentação|proibidão|consciente|melody|automotivo|de bh)|mega funk|brega|arrocha|funknejo", "Latin Music"),
    (r"afro|jùjú|juju|highlife|mbalax|soukous|kwaito|amapiano|african|makossa|mbaqanga|mbube|kwela|gnawa|coupé-décalé|kuduro|benga|palm-wine|\bfuji\b|apala|isicathamiya|marrabenta|morna|chimurenga|bongo flava|griot|kizomba|semba|hiplife|gqom|ethio", "African Music"),
    (r"electro|house|techno|\bedm\b|ambient|downtempo|synth|\bidm\b|drum and bass|dubstep|trance|chill|vaporwave|jungle|footwork|glitch|indietronica|bass music|big beat|break|euro|hi-nrg|italo|future|gabber|hardstyle|\brave\b|industrial|\bebm\b|chiptune|new beat|nu disco|leftfield|^dance$|club|ghettotech|juke|bassline|2-step|wave\b", "Electro"),
    (r"punk|\bemo\b|emocore|grunge|shoegaze|gaze\b|indie|alternative|britpop|garage rock|noise|math rock|dream pop|slowcore|lo-fi|post-rock|gothic rock|madchester|no wave|surf rock|psychobilly|post-hardcore|melodic hardcore|screamo|riot grrrl|\boi\b|c86|paisley underground|dunedin sound|grebo|queercore|neo-acoustic", "Alternative"),
    (r"reggae|\bska\b|skacore|\bdub\b|dancehall|rocksteady|lovers rock|calypso|soca|\bmento\b|ragga|deejay", "Reggae"),
    (r"blues", "Blues"),
    (r"jazz|bebop|\bbop\b|swing|big band|fusion|dixieland|ragtime|free improvisation", "Jazz"),
    (r"soul|funk|boogie|gospel", "Soul & Funk"),
    (r"rock|prog|glam|psychedeli|skiffle|merseybeat|beat music|freakbeat|\bmod\b", "Rock"),
    (r"pop|bubblegum|schlager|chanson|kayō|shibuya-kei|ballad|easy listening|lounge|exotica|cabaret|\benka\b|musical|brill building|new romantic|neue deutsche welle", "Pop"),
    (r"classical|opera|orchestral|symphon|concerto|baroque|choral|\bchant|cantata|oratorio|requiem|madrigal|minimalism", "Classical"),
    (r"world|celtic|flamenco|fado|bhangra|qawwali|gamelan|klezmer|raï|dangdut|rebetiko|laiko|ghazal|filmi|polka|sevdalinka|manele|chalga|luk thung|mor lam|keroncong|throat", "World"),
]
_RULES = [(re.compile(pattern), genre) for pattern, genre in GENRE_RULES]


def site_genre(mb_name: str) -> str | None:
    """The site's genre for a MusicBrainz genre name, or None if none fits."""
    name = " ".join(mb_name.lower().split())
    if name in GENRE_EXACT:
        return GENRE_EXACT[name]
    for pattern, genre in _RULES:
        if pattern.search(name):
            return genre
    return None


def vote_shares(tags: list[dict]) -> tuple[dict[str, float], int]:
    """({site genre: share of the votes}, total votes) for MusicBrainz genres."""
    scores: dict[str, float] = defaultdict(float)
    votes = 0
    for tag in tags or []:
        count = tag.get("count") or 0
        genre = site_genre(tag.get("name") or "")
        if genre and count > 0:
            scores[genre] += count * UMBRELLA.get((tag["name"] or "").lower().strip(), 1.0)
            votes += count
    total = sum(scores.values())
    return ({g: s / total for g, s in scores.items()} if total else {}), votes


def rank_genres(album_tags: list[dict], artist_tags: list[dict] | None) -> list[str]:
    """Site genres, most votes first. The album's own votes count fully once
    it has ENOUGH_VOTES; below that the artist's genres share the weight."""
    album, votes = vote_shares(album_tags)
    artist, _ = vote_shares(artist_tags or [])
    weight = min(1.0, votes / ENOUGH_VOTES) if artist else 1.0
    combined: dict[str, float] = defaultdict(float)
    for g, share in album.items():
        combined[g] += weight * share
    for g, share in artist.items():
        combined[g] += (1 - weight) * share
    ranked = sorted(combined, key=lambda g: (-combined[g], g))
    return [g for i, g in enumerate(ranked[:MAX_GENRES]) if i == 0 or combined[g] >= MIN_SHARE]


def with_retries(get_json: GetJson, pause: Callable[[float], Any]) -> GetJson:
    """get_json that waits and retries when MusicBrainz is busy (503/429)."""

    def get(url):
        for wait in (*RETRY_WAITS, None):
            try:
                return get_json(url)
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 503) or wait is None:
                    raise
                pause(wait)
            except urllib.error.URLError:  # e.g. connection reset
                if wait is None:
                    raise
                pause(wait)

    return get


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


def musicbrainz_release_group(artist: str, album: str, get_json: GetJson) -> dict | None:
    """The best-matching release group from a MusicBrainz search, or None."""
    found = musicbrainz_release_groups(artist, album, get_json)
    return found[0] if found else None


def musicbrainz_release_groups(artist: str, album: str, get_json: GetJson) -> list[dict]:
    """Every release group in a MusicBrainz search that matches the artist and
    title, best first. Often more than one: the album, a reissue, a live
    version that kept the name."""
    words = lambda s: " ".join(_LUCENE_SPECIAL.sub(" ", s).split())  # noqa: E731
    query = f"releasegroup:({words(album)}) AND artist:({words(artist)})"
    found = get_json(
        "https://musicbrainz.org/ws/2/release-group/?"
        + urlencode({"query": query, "fmt": "json", "limit": 10})
    ) or {}
    candidates = found.get("release-groups") or []
    # Albums first, then exact titles, so "Illmatic" beats "Illmatic XX".
    candidates.sort(key=lambda rg: candidate_rank(album, rg.get("title"), rg.get("primary-type")))
    credit = lambda rg: "".join(  # noqa: E731
        (c.get("name") or "") + (c.get("joinphrase") or "") for c in rg.get("artist-credit") or []
    )
    return [rg for rg in candidates if same_artist(artist, credit(rg)) and names_match(album, rg.get("title"))]


def musicbrainz_genres(
    artist: str, album: str, get_json: GetJson, pause: Callable[[float], Any] = time.sleep
) -> list[str]:
    """Site genres from MusicBrainz votes on the album (and, when the album
    has few, on its artist). [] when MusicBrainz doesn't know the album."""
    get_json = with_retries(get_json, pause)
    rg = musicbrainz_release_group(artist, album, get_json)
    if rg is None:
        return []
    pause(MB_PAUSE)
    detail = get_json(f"https://musicbrainz.org/ws/2/release-group/{rg['id']}?inc=genres&fmt=json") or {}
    album_tags = detail.get("genres") or []
    artist_tags = None
    artist_id = ((rg.get("artist-credit") or [{}])[0].get("artist") or {}).get("id")
    if vote_shares(album_tags)[1] < ENOUGH_VOTES and artist_id:
        pause(MB_PAUSE)
        artist_tags = (get_json(f"https://musicbrainz.org/ws/2/artist/{artist_id}?inc=genres&fmt=json") or {}).get("genres")
    return rank_genres(album_tags, artist_tags)


# --------------------------------------------------------------------------
# All sources
# --------------------------------------------------------------------------

def lookup(
    artist: str, album: str, get_json: GetJson = http_get_json, pause: Callable[[float], Any] = time.sleep,
    *, musicbrainz: bool = True,
) -> tuple[list[str], str | None, bool]:
    """(genres, source, MusicBrainz failed) for one album, primary first;
    ([], None, ...) when no source knows it. The source is None when
    MusicBrainz failed or was skipped, so the album is looked up again next run."""
    sources = [("deezer", deezer_genres), ("itunes", itunes_genres)]
    mb_ok = musicbrainz
    if musicbrainz:
        try:
            found = musicbrainz_genres(artist, album, get_json, pause)
            if found:
                return found, "musicbrainz", False
        except Exception as exc:  # fall back to Deezer, and retry MusicBrainz next run
            mb_ok = False
            print(f"warning: MusicBrainz genres ({artist!r}, {album!r}): {exc}", file=sys.stderr)
    for name, source in sources:
        try:
            found = source(artist, album, get_json)
        except Exception as exc:  # one flaky source shouldn't sink the build
            print(f"warning: {source.__name__}({artist!r}, {album!r}): {exc}", file=sys.stderr)
            continue
        if found:
            return found, (name if mb_ok else None), musicbrainz and not mb_ok
    return [], None, musicbrainz and not mb_ok


def cache_from_payload(payload: dict | None) -> dict[str, tuple[list[str], str]]:
    """(genres, source) per album from a previous club-data payload.

    Only rows with a ``genres_source`` count: builds from before MusicBrainz
    have none (so every album is looked up again once), and neither do
    albums whose MusicBrainz lookup failed or that nobody knew."""
    cache: dict[str, tuple[list[str], str]] = {}
    for row in (payload or {}).get("albums") or []:
        if (
            isinstance(row, dict) and row.get("genres") and row.get("genres_source")
            and row["genres_source"] != "override" and row.get("artist") and row.get("album")
        ):
            cache[album_key(row["artist"], row["album"])] = (list(row["genres"]), row["genres_source"])
    return cache


def load_overrides(path: Path | None = None) -> dict[str, list[str]]:
    """``{"Artist - Album": "Genre" | ["Genre", ...]}`` keyed like album_key."""
    path = path or OVERRIDES_PATH
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for title, genres in raw.items():
        if title.startswith("_"):  # comments
            continue
        artist, sep, album = title.partition(" - ")
        if not sep:
            raise ValueError(f"{path.name}: {title!r} should look like 'Artist - Album'")
        genres = [genres] if isinstance(genres, str) else genres
        out[album_key(artist, album)] = [canonical(g) for g in genres]
    return out


def attach_genres(
    data: ClubData,
    *,
    cache: dict[str, tuple[list[str], str]] | None = None,
    overrides: dict[str, list[str]] | None = None,
    get_json: GetJson | None = http_get_json,
    pause: Callable[[float], Any] = time.sleep,
) -> ClubData:
    """A copy of ``data`` with every album's genres (and their source) filled in.

    Order of precedence: overrides, then the cache, then a live lookup (only
    when ``get_json`` is given). Albums nobody knows keep ``()``. If
    MusicBrainz fails for MB_GIVE_UP_AFTER albums in a row, the rest of the
    run uses Deezer/iTunes only, and those albums are retried next run.
    """
    cache = cache or {}
    overrides = overrides or {}
    albums = []
    looked_up = mb_fails = 0
    for a in data.albums:
        key = album_key(a.artist, a.album)
        if key in overrides:
            genres, source = overrides[key], "override"
        elif key in cache:
            genres, source = cache[key]
        elif get_json is not None:
            use_mb = mb_fails < MB_GIVE_UP_AFTER
            if looked_up:
                pause(MB_PAUSE if use_mb else 0.15)  # MusicBrainz allows 1 request/s
            genres, source, mb_failed = lookup(a.artist, a.album, get_json, pause, musicbrainz=use_mb)
            looked_up += 1
            if use_mb:
                mb_fails = mb_fails + 1 if mb_failed else 0
                if mb_fails == MB_GIVE_UP_AFTER:
                    print("warning: MusicBrainz keeps failing; using Deezer/iTunes genres for the rest of this run", file=sys.stderr)
        else:
            genres, source = [], None
        albums.append(replace(a, genres=tuple(genres), genres_source=source if genres else None))
    if looked_up:
        print(f"looked up genres for {looked_up} album(s)")
    return replace(data, albums=albums)


def _dedupe(names) -> list[str]:
    return list(dict.fromkeys(names))
