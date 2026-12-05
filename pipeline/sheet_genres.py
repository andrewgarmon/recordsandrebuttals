"""Genres from the sheet's Genre column, placed by the genre tree.

The master tab may have a **Genre** column (header "Genre", "Genres" or "RYM
Genres", anywhere in the header): each album's genres as RateYourMusic
names them, primary first, separated by commas or semicolons, e.g.
"Shoegaze, Dream Pop". These beat every other genre source, the lookups and
genre_overrides.json included. An empty cell leaves the album to them.

Each name is folded into one of the site's broad genres (``site_genre``),
using ``genre_tree.txt`` (next to this file) for names the MusicBrainz
rules can't place, and the names as written are kept as the album's
subgenres, each with its path up the tree for album pages. Standard
library only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import genres
from albumfacts import ALIASES, GENRE_EXACT, GENRE_RULES, MAX_GENRES, canonical, site_genre as rule_genre
from sheet_parser import ClubData

TREE_PATH = Path(__file__).resolve().parent / "genre_tree.txt"
SITE_GENRES = frozenset(
    [g for _, g in GENRE_RULES] + list(GENRE_EXACT.values()) + list(ALIASES.values()) + ["Singer & Songwriter"]
)
_BY_FOLDED = {g.casefold(): g for g in SITE_GENRES}
_LINE = re.compile(r"^(?P<indent>\s*)(?P<name>[^=#]+?)\s*(?:=\s*(?P<pin>[^#]+?))?\s*(?:#.*)?$")


def _fold(name: str) -> str:
    return " ".join(name.split()).casefold()


@dataclass(frozen=True)
class Tree:
    """Each genre's parent and pin, keyed by its folded name."""

    names: dict[str, str] = field(default_factory=dict)  # folded -> as written
    parent: dict[str, str] = field(default_factory=dict)  # folded -> folded parent
    pin: dict[str, str] = field(default_factory=dict)  # folded -> site genre

    def path(self, name: str) -> list[str]:
        """Root first, ending at ``name``: ["Rock", "Alternative Rock", "Shoegaze"]."""
        out, k, seen = [], _fold(name), set()
        while k and k not in seen:
            seen.add(k)
            out.append(self.names.get(k, name if k == _fold(name) else k))
            k = self.parent.get(k)
        return out[::-1]


class TreeError(ValueError):
    pass


def parse_tree(text: str) -> Tree:
    """Read the indented outline (see genre_tree.txt)."""
    tree = Tree()
    stack: list[tuple[int, str]] = []  # (indent, folded name) of the current branch
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line.replace("\t", "  "))
        if not m:
            raise TreeError(f"genre_tree.txt line {n}: can't read {line!r}")
        indent, name, pin = len(m["indent"]), " ".join(m["name"].split()), m["pin"]
        key = _fold(name)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if key in tree.names:
            raise TreeError(f"genre_tree.txt line {n}: {name!r} is listed twice")
        tree.names[key] = name
        if stack:
            tree.parent[key] = stack[-1][1]
        if pin:
            site = _named_site(pin)
            if site is None:
                raise TreeError(f"genre_tree.txt line {n}: {pin.strip()!r} isn't one of the site's genres")
            tree.pin[key] = site
        stack.append((indent, key))
    return tree


def load_tree(path: Path | None = None) -> Tree:
    path = path or TREE_PATH
    return parse_tree(path.read_text(encoding="utf-8")) if path.exists() else Tree()


def _named_site(name: str) -> str | None:
    """The site genre ``name`` simply names, in any case ("rock", "Hip Hop"), or None."""
    return _BY_FOLDED.get(canonical(" ".join(name.split())).casefold())


def site_genre(name: str, tree: Tree) -> str | None:
    """The site genre for a name from the Genre column, or None if nothing places it."""
    k, seen = _fold(name), set()
    current = name
    while k not in seen:
        seen.add(k)
        found = tree.pin.get(k) or _named_site(current) or rule_genre(current)
        if found:
            return found
        if k not in tree.parent:
            return None
        k = tree.parent[k]
        current = tree.names[k]
    return None


def is_site_genre(name: str) -> bool:
    return _named_site(name) is not None


def site_genres(names: tuple[str, ...], tree: Tree) -> list[str]:
    return list(dict.fromkeys(g for g in (site_genre(n, tree) for n in names) if g))[:MAX_GENRES]


def overrides(data: ClubData, tree: Tree) -> dict[str, list[str]]:
    """Site genres per album key (``genres.album_key``), for ``genres.attach_genres``.
    Albums whose names place nowhere aren't overridden (the lookup decides)."""
    out = {}
    for a in data.albums:
        found = site_genres(a.genre_names, tree)
        if found:
            out[genres.album_key(a.artist, a.album)] = found
    return out


def attach_subgenres(data: ClubData) -> ClubData:
    """Each album's subgenres: its Genre column names, less plain site genres."""
    return replace(data, albums=[
        replace(a, subgenres=tuple(n for n in a.genre_names if not is_site_genre(n))) for a in data.albums
    ])


def paths(data: ClubData, tree: Tree) -> dict[str, list[str]]:
    """Where each subgenre in use sits: {"Shoegaze": ["Rock", "Alternative Rock", "Shoegaze"]}.
    Only names the tree lists; for album pages."""
    return {n: tree.path(n) for a in data.albums for n in a.subgenres if _fold(n) in tree.names}


def unplaced(names: tuple[str, ...], tree: Tree) -> list[str]:
    """Names that place in no site genre: add them to genre_tree.txt under a parent."""
    return [n for n in names if site_genre(n, tree) is None]
