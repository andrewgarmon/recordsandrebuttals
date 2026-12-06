"""The sheet's Genre column: subgenres and the names the tree doesn't know.

The master tab may have a **Genre** column (header "Genre", "Genres" or "RYM
Genres", anywhere in the header): each album's genres as RateYourMusic
names them, primary first, separated by commas or semicolons, e.g.
"Shoegaze, Dream Pop". genres.attach_genres places them with the genre tree
(genre_tree.py) and they beat every other genre source; an empty cell
leaves the album to the others.

The names as written, less any that are top levels themselves, are the
album's subgenres, each shown with its path up the tree on album pages.
Standard library only.
"""

from __future__ import annotations

from dataclasses import replace

from genre_tree import Tree
from sheet_parser import ClubData


def attach_subgenres(data: ClubData, tree: Tree) -> ClubData:
    """Each album's subgenres: its Genre column names, less top levels, in
    the tree's spelling where it lists them."""
    return replace(data, albums=[
        replace(a, subgenres=tuple(dict.fromkeys(tree.name(n) or n for n in a.genre_names if not tree.is_top(n))))
        for a in data.albums
    ])


def paths(data: ClubData, tree: Tree) -> dict[str, list[str]]:
    """Where each subgenre in use sits: {"Shoegaze": ["Rock", "Alternative Rock", "Shoegaze"]}.
    Only names the tree lists; for album pages."""
    return {n: tree.path(n) for a in data.albums for n in a.subgenres if tree.find(n)}


def not_in_tree(names: tuple[str, ...], tree: Tree) -> list[str]:
    """Names the tree doesn't list: add them to genre_tree.txt under a parent."""
    return [n for n in names if not tree.find(n)]
