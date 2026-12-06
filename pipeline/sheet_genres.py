"""Album genres, from the sheet's Genre column and nowhere else.

The master tab has a **Genre** column (header "Genre", "Genres" or "RYM
Genres", anywhere in the header): each album's genres as RateYourMusic
names them, primary first, separated by commas or semicolons, e.g.
"Shoegaze, Dream Pop". Each name walks up the genre tree (genre_tree.py)
to its top levels; the first is the album's primary genre. A name the tree
doesn't list is left out, and an empty cell leaves the album with no
genre: /validate lists both (validate.py).

Stats count each album by its first listed genre's shares of the top
levels (genre_tree.Tree.weights): a Pop Rock album is half a Pop album and
half a Rock album, since Pop Rock sits under both.

The names as written, less any that are top levels themselves, are the
album's subgenres, each shown with its path up the tree on album pages.
Standard library only.
"""

from __future__ import annotations

from dataclasses import replace

from albumfacts import MAX_GENRES
from genre_tree import Tree
from sheet_parser import ClubData


def album_genres(names: tuple[str, ...], tree: Tree) -> tuple[str, ...]:
    """The top levels the names walk up to, in order, at most MAX_GENRES."""
    return tuple(dict.fromkeys(t for n in names for t in tree.tops(n)))[:MAX_GENRES]


def genre_shares(names: tuple[str, ...], tree: Tree) -> tuple[tuple[str, float], ...]:
    """The first name the tree lists, as shares of its top levels; () for none."""
    first = next((n for n in names if tree.find(n)), None)
    return tuple(tree.weights(first).items()) if first else ()


def attach_genres(data: ClubData, tree: Tree) -> ClubData:
    """Each album's genres (top levels), its primary genre's shares of them,
    and subgenres (its Genre column names, less top levels, in the tree's
    spelling) from its Genre column."""
    return replace(data, albums=[
        replace(
            a,
            genres=album_genres(a.genre_names, tree),
            genre_shares=genre_shares(a.genre_names, tree),
            subgenres=tuple(dict.fromkeys(tree.name(n) or n for n in a.genre_names if not tree.is_top(n))),
        )
        for a in data.albums
    ])


def paths(data: ClubData, tree: Tree) -> dict[str, list[str]]:
    """Where each subgenre in use sits: {"Shoegaze": ["Rock", "Alternative Rock", "Shoegaze"]}.
    Only names the tree lists; for album pages."""
    return {n: tree.path(n) for a in data.albums for n in a.subgenres if tree.find(n)}


def not_in_tree(names: tuple[str, ...], tree: Tree) -> list[str]:
    """Names the tree doesn't list: add them to genre_tree.txt under a parent."""
    return [n for n in names if not tree.find(n)]
