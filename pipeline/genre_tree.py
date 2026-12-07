"""The genre tree (genre_tree.txt, next to this file) and its top levels.

The tree is an indented outline of genre names, shaped like RateYourMusic's.
``[[Name]]`` marks a top level, and a genre with no parent is one too. Any
genre name is placed by walking up the tree to the first top level, so the
tree and the choice of top levels change without touching any code. See the
comment at the top of genre_tree.txt for the format.

``places()`` turns the tree into a flat {genre key: {top level: share}} map. The
pipeline places every album's genres with it, and the Worker gets the same
map from KV for albums looked up live, so both always agree. Standard
library only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from albumfacts import genre_key

TREE_PATH = Path(__file__).resolve().parent / "genre_tree.txt"
_TOP = re.compile(r"^\[\[(.+)\]\]$")


class TreeError(ValueError):
    pass


@dataclass
class _Genre:
    name: str  # as first written
    parents: list[str] = field(default_factory=list)  # keys, in the order listed
    top: bool = False


@dataclass
class Tree:
    genres: dict[str, _Genre] = field(default_factory=dict)  # key -> genre
    keys: dict[str, str] = field(default_factory=dict)  # any spelling's key -> genre key

    def find(self, name: str) -> str | None:
        """The genre key for a name or any of its spellings, or None."""
        return self.keys.get(genre_key(name))

    def name(self, name: str) -> str | None:
        """The tree's own spelling of a name ("synth-pop" -> "Synthpop"), or None."""
        k = self.find(name)
        return self.genres[k].name if k else None

    def is_top(self, name: str) -> bool:
        k = self.find(name)
        return bool(k) and self._is_top(k)

    def _is_top(self, k: str) -> bool:
        g = self.genres[k]
        return g.top or not g.parents

    def tops(self, name: str) -> list[str]:
        """The top levels a name walks up to, first parent first; [] if the tree
        doesn't list it. Two parents can lead to two top levels."""
        k = self.find(name)
        return self._tops(k, set()) if k else []

    def _tops(self, k: str, seen: set[str]) -> list[str]:
        if self._is_top(k):
            return [self.genres[k].name]
        seen = seen | {k}
        out: list[str] = []
        for p in self.genres[k].parents:
            if p not in seen:
                out += [t for t in self._tops(p, seen) if t not in out]
        return out

    def weights(self, name: str) -> dict[str, float]:
        """{top level: share} for a name, summing to 1: a genre with two
        parents gives each half, all the way up ("Britpop" -> Alternative Rock
        1/2, Pop 1/4, Rock 1/4). In tops() order; {} if the tree doesn't list it."""
        k = self.find(name)
        return self._weights(k, set()) if k else {}

    def _weights(self, k: str, seen: set[str]) -> dict[str, float]:
        if self._is_top(k):
            return {self.genres[k].name: 1.0}
        seen = seen | {k}
        parents = [p for p in self.genres[k].parents if p not in seen]
        out: dict[str, float] = {}
        for p in parents:
            for top, w in self._weights(p, seen).items():
                out[top] = out.get(top, 0.0) + w / len(parents)
        return out

    def top_levels(self) -> list[str]:
        return [g.name for k, g in self.genres.items() if self._is_top(k)]

    def path(self, name: str) -> list[str]:
        """Root first, by first parents: ["Rock", "Alternative Rock", "Shoegaze"]."""
        k, out, seen = self.find(name), [], set()
        while k and k not in seen:
            seen.add(k)
            out.append(self.genres[k].name)
            k = (self.genres[k].parents or [None])[0]
        return out[::-1]

    def ancestors(self, name: str) -> list[str]:
        """The genre and every genre above it, through every parent, nearest
        first: ["Shoegaze", "Alternative Rock", "Rock"]. [] if the tree doesn't list it."""
        k = self.find(name)
        out, todo = [], [k] if k else []
        while todo:
            k = todo.pop(0)
            if k not in out:
                out.append(k)
                todo += self.genres[k].parents
        return [self.genres[k].name for k in out]

    def parents(self, name: str) -> list[str]:
        """The genres a name sits directly under, first-listed first."""
        k = self.find(name)
        return [self.genres[p].name for p in self.genres[k].parents] if k else []

    def places(self) -> dict[str, dict[str, float]]:
        """{key of every name and spelling: {top level: share}}, for albumfacts.make_placer."""
        return {key: self._weights(k, set()) for key, k in self.keys.items()}


def parse_tree(text: str) -> Tree:
    """The tree in genre_tree.txt's format; TreeError says what's wrong and where.

    Each genre is defined on one line. ``@Name`` under another genre is a
    pointer: Name also sits there (a second parent), and nothing else may go
    on that line or under it.
    """
    tree = Tree()
    stack: list[tuple[int, str | None]] = []  # (indent, key) of the current branch; None for a pointer
    pointers: list[tuple[int, str, str]] = []  # (line, name, parent key), resolved once every genre is read
    defined_at: dict[str, int] = {}
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        line = line.replace("\t", "  ")
        indent = len(line) - len(line.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1] if stack else None
        if stack and parent is None:
            raise TreeError(f"genre_tree.txt line {n}: nothing can go under an @ pointer; put {line.strip()!r} under the genre's own line")
        text_ = line.strip()
        if text_.startswith("@"):
            name = " ".join(text_[1:].split())
            if not name or "|" in name or "[[" in name or "]]" in name:
                raise TreeError(f"genre_tree.txt line {n}: an @ pointer is just a name, e.g. \"@Pop Rock\"; got {text_!r}")
            if parent is None:
                raise TreeError(f"genre_tree.txt line {n}: {text_!r} needs to sit under a genre")
            pointers.append((n, name, parent))
            stack.append((indent, None))
            continue
        first, *others = [part.strip() for part in text_.split("|")]
        m = _TOP.match(first)
        name = " ".join((m[1] if m else first).split())
        if not name or "[[" in name or "]]" in name or not all(others):
            raise TreeError(f"genre_tree.txt line {n}: can't read {text_!r}")
        key = genre_key(name)
        if key in defined_at:
            raise TreeError(f"genre_tree.txt line {n}: {name!r} is already on line {defined_at[key]}; "
                            f"write \"@{tree.genres[key].name}\" here to give it another parent")
        if key in tree.keys:
            raise TreeError(f"genre_tree.txt line {n}: {name!r} is already another genre's spelling")
        defined_at[key] = n
        genre = tree.genres[key] = _Genre(name, top=bool(m))
        tree.keys[key] = key
        for other in others:
            okey = genre_key(other)
            if tree.keys.get(okey, key) != key:
                raise TreeError(f"genre_tree.txt line {n}: {other!r} is already another genre's name or spelling")
            tree.keys[okey] = key
        if parent is not None:
            genre.parents.append(parent)
        stack.append((indent, key))
    for n, name, parent in pointers:
        key = tree.find(name)
        if key is None:
            raise TreeError(f"genre_tree.txt line {n}: \"@{name}\" points at a genre that isn't defined anywhere")
        if key == parent:
            raise TreeError(f"genre_tree.txt line {n}: \"@{name}\" sits under itself")
        if parent not in tree.genres[key].parents:
            tree.genres[key].parents.append(parent)
    return tree


def load_tree(path: Path | None = None) -> Tree:
    path = path or TREE_PATH
    return parse_tree(path.read_text(encoding="utf-8")) if path.exists() else Tree()
