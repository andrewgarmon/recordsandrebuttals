"""One page per genre we've done (/genre/<slug>): its albums, where it sits
in the genre tree, and how much each of us likes it.

An album belongs to a genre when any name in its Genre column is that genre
or sits anywhere under it (through every parent), so the Rock page counts
Shoegaze albums and an album listed "Dream Pop, Shoegaze" is on both
pages. That differs from Stats › Genres, which counts each album once, by
its first genre, split between top levels: here an album counts whole on
every page it belongs to. Only scored albums count.

Each listener's lean is their average score on the genre's albums minus
their usual (their average over everything), both leaving out their own
picks, like the other taste stats. Standard library only.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from core import _argbest, _index, mean
from genre_tree import Tree
from sheet_parser import ClubData


def genre_slug(name: str) -> str:
    """"R&B / Soul / Funk" -> "r-and-b-soul-funk"; accents fold to ASCII."""
    ascii_ = unicodedata.normalize("NFKD", name.replace("&", " and ")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")


def genre_pages(data: ClubData, tree: Tree, albums: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{slug: page} for every genre at least one scored album belongs to.

    ``albums`` are the payload's album rows (for each album's mean). A page
    holds the genre's ``name``, its ``path`` down the tree by first parents,
    its ``parents`` and ``children`` (only those with pages, children by
    album count), its scored ``album_ids`` in pick order, the club's
    ``mean`` of their averages, the ``best``/``worst`` album ids (all tied),
    ``first`` and ``latest``, and ``tastes``: {listener: {avg, n, lean}}
    for everyone with a score on it that isn't their own pick.
    """
    idx = _index(data)
    means = {r["album_id"]: r["mean"] for r in albums if r["mean"] is not None}
    members: dict[str, list[int]] = {}
    for a in data.albums:
        if a.album_id not in means:
            continue
        for g in dict.fromkeys(g for n in a.genre_names for g in tree.ancestors(n)):
            members.setdefault(g, []).append(a.album_id)

    usual = {lst: mean([r.score for r in idx.by_listener[lst] if not idx.is_self(r)]) for lst in idx.listeners}
    slugs: dict[str, str] = {}
    for g in sorted(members, key=lambda g: (-len(members[g]), g)):
        base = genre_slug(g) or "genre"
        slug, n = base, 2
        while slug in slugs.values():
            slug, n = f"{base}-{n}", n + 1
        slugs[g] = slug

    pages: dict[str, dict[str, Any]] = {}
    for g, ids in members.items():
        ids = sorted(ids)
        album_set = set(ids)
        tastes = {}
        for lst in idx.listeners:
            scores = [r.score for r in idx.by_listener[lst] if r.album_id in album_set and not idx.is_self(r)]
            if scores and usual[lst] is not None:
                avg = mean(scores)
                tastes[lst] = {"avg": avg, "n": len(scores), "lean": avg - usual[lst]}
        by_mean = {str(i): means[i] for i in ids}
        children = [c for c in members if g in tree.parents(c)]
        pages[slugs[g]] = {
            "name": g,
            "slug": slugs[g],
            "path": tree.path(g),
            "parents": [p for p in tree.parents(g) if p in members],
            "children": sorted(children, key=lambda c: (-len(members[c]), c)),
            "album_ids": ids,
            "mean": mean([means[i] for i in ids]),
            "best": [int(i) for i in _argbest(by_mean, highest=True)],
            "worst": [int(i) for i in _argbest(by_mean, highest=False)],
            "first": ids[0],
            "latest": ids[-1],
            "tastes": tastes,
        }
    return pages

