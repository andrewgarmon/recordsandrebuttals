"""Genre overrides from a "Genres" tab in the sheet (RateYourMusic-style).

An optional tab in the club's sheet, one row per album the club wants to set
the genres for by hand, e.g. pasted from RateYourMusic:

    Artist      | Album      | Genres                 | Secondary
    Slowdive    | Souvlaki   | Shoegaze, Dream Pop    | Ambient Pop
    Frank Ocean | Blonde     | Alternative R&B        | Art Pop, Ambient Pop

Only Artist, Album and Genres are needed (Secondary is optional). Names are
separated by commas or semicolons, primary first. Each is folded into one of
the site's genres the way MusicBrainz genres are (Shoegaze -> Alternative,
Pop Rap -> Rap/Hip Hop), and a site genre's own name ("Rock") works as is.
The names as written are kept as the album's subgenres.

These rows beat every other genre source, genre_overrides.json included.
No tab, no change: a sheet without it builds exactly as before. Fetching
the tab lives in build_data; this module only reads its text. Standard
library only.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, replace
from typing import Any

import genres
from albumfacts import ALIASES, GENRE_EXACT, GENRE_RULES, MAX_GENRES, canonical, site_genre
from sheet_parser import ClubData

TAB = "Genres"
SITE_GENRES = frozenset(
    [g for _, g in GENRE_RULES] + list(GENRE_EXACT.values()) + list(ALIASES.values()) + ["Singer & Songwriter"]
)
_SPLIT = re.compile(r"\s*[,;]\s*")


@dataclass(frozen=True)
class Row:
    sheet_row: int
    artist: str
    album: str
    names: tuple[str, ...]  # as written, primary genres first, then secondary

    @property
    def title(self) -> str:
        return f"{self.artist} – {self.album}".strip(" –")


@dataclass(frozen=True)
class GenreTab:
    rows: tuple[Row, ...]


def _column(header: list[str], *names: str) -> int | None:
    folded = [h.strip().casefold() for h in header]
    for n in names:
        if n in folded:
            return folded.index(n)
    return None


def parse(text: str | None) -> GenreTab | None:
    """The tab's rows, or None if ``text`` isn't a genres tab.

    Google serves the first tab when asked for one that doesn't exist, so a
    tab without a Genres column (the master tab, say) counts as no tab.
    """
    if not text:
        return None
    lines = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    if not lines:
        return None
    header = lines[0]
    artist, album = _column(header, "artist"), _column(header, "album")
    primary = _column(header, "genres", "genre", "primary genres", "primary genre", "primary")
    secondary = _column(header, "secondary", "secondary genres", "secondary genre")
    if artist is None or album is None or primary is None:
        return None
    rows = []
    for i, raw in enumerate(lines[1:], start=2):
        cell = lambda j: raw[j].strip() if j is not None and j < len(raw) else ""  # noqa: E731
        if not (cell(artist) or cell(album) or cell(primary) or cell(secondary)):
            continue
        names = [n for n in _SPLIT.split(cell(primary)) + _SPLIT.split(cell(secondary)) if n]
        rows.append(Row(i, cell(artist), cell(album), tuple(dict.fromkeys(" ".join(n.split()) for n in names))))
    return GenreTab(tuple(rows))


_BY_FOLDED = {g.casefold(): g for g in SITE_GENRES}


def _named_site(name: str) -> str | None:
    """The site genre ``name`` simply names, in any case ("rock", "Hip Hop"), or None."""
    return _BY_FOLDED.get(canonical(name).casefold())


def to_site(name: str) -> str | None:
    """The site genre for a name from the tab, or None if none fits."""
    return _named_site(name) or site_genre(name)


def site_genres(row: Row) -> list[str]:
    return list(dict.fromkeys(g for g in (to_site(n) for n in row.names) if g))[:MAX_GENRES]


def subgenres(row: Row) -> list[str]:
    """The names as written, less the ones that are just a site genre."""
    return [n for n in row.names if _named_site(n) is None]


_key = genres.album_key


def overrides(tab: GenreTab | None) -> dict[str, list[str]]:
    """Site genres per album key (``genres.album_key``), for ``genres.attach_genres``.

    A row whose names fold into no site genre overrides nothing (the lookup
    still decides), though its names still show as subgenres. The first row
    for an album wins.
    """
    out: dict[str, list[str]] = {}
    for row in tab.rows if tab else ():
        found = site_genres(row)
        if found and row.artist and row.album:
            out.setdefault(_key(row.artist, row.album), found)
    return out


def attach_subgenres(data: ClubData, tab: GenreTab | None) -> ClubData:
    """A copy of ``data`` with each album's subgenres from the tab."""
    if not tab:
        return data
    subs: dict[str, tuple[str, ...]] = {}
    for row in tab.rows:
        if row.artist and row.album:
            subs.setdefault(_key(row.artist, row.album), tuple(subgenres(row)))
    return replace(data, albums=[replace(a, subgenres=subs.get(_key(a.artist, a.album), ())) for a in data.albums])


def problems(tab: GenreTab, data: ClubData) -> list[dict[str, Any]]:
    """What looks wrong in the tab: ``{row, album, column, problem, value}`` each."""
    known = {_key(a.artist, a.album) for a in data.albums}
    seen: dict[str, int] = {}
    out = []

    def add(row: Row, column: str, problem: str, value: str = "") -> None:
        out.append({"row": row.sheet_row, "album": row.title, "column": column, "problem": problem, "value": value})

    for row in tab.rows:
        if not (row.artist and row.album):
            add(row, "Artist" if not row.artist else "Album", "Needs both an artist and an album")
            continue
        key = _key(row.artist, row.album)
        if key not in known:
            add(row, "Album", "Matches no album on the master tab (spell it as the master does)")
        if key in seen:
            add(row, "Album", f"Same album as row {seen[key]}, which is the one used")
        seen.setdefault(key, row.sheet_row)
        if not row.names:
            add(row, "Genres", "No genres given")
            continue
        for name in row.names:
            if to_site(name) is None:
                add(row, "Genres", "Not one of the site's genres or a style it knows, so it only shows as a subgenre", name)
    return out
