"""Revisits: how scores change when the club looks back.

Every anniversary the club copies its master tab to a new tab named for the
club year that just ended ("Albums 24-25"), and members overwrite any score
they now feel differently about. The master tab keeps everyone's first
score for good; each copy is a snapshot of what we thought at that
anniversary.

This module only compares. It is handed the master :class:`ClubData` and
the parsed snapshots (fetching lives in ``build_data``), matches each
snapshot's albums to the master's, and reports what changed. Standard
library only.

A club year starts on the date of the club's first album: with a first album
on 2024-04-24, "24-25" runs to 2025-04-24.
"""

from __future__ import annotations

import statistics
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sheet_parser import Album, ClubData

TAB_NAME = "Albums {start:02d}-{end:02d}"  # a snapshot's tab, by the club year's two-digit years
GRACE_DAYS = 60  # a copy may be made a little after the anniversary, with an album or two of the new year in it
LATE_MAX = 3  # a few rows dated later still pass (a typo, a row added to the copy); more means it isn't this year's copy
TOP_CHANGES = 15  # biggest single rethinks listed


@dataclass(frozen=True)
class ClubYear:
    start: date
    end: date

    @property
    def tab(self) -> str:
        return TAB_NAME.format(start=self.start.year % 100, end=self.end.year % 100)

    @property
    def label(self) -> str:
        return f"{self.start.year}–{str(self.end.year)[-2:]}"


@dataclass(frozen=True)
class Snapshot:
    year: ClubYear
    data: ClubData


def _iso(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # Feb 29
        return d.replace(year=d.year + n, day=28)


def club_years(master: ClubData, today: date) -> list[ClubYear]:
    """Every club year that has ended by ``today``, oldest first."""
    dates = [d for d in (_iso(a.date) for a in master.albums) if d]
    if not dates:
        return []
    first = min(dates)
    years = []
    n = 0
    while _add_years(first, n + 1) <= today:
        years.append(ClubYear(_add_years(first, n), _add_years(first, n + 1)))
        n += 1
    return years


def check(snapshot: ClubData, year: ClubYear) -> str | None:
    """Why a fetched tab can't be this year's snapshot, or None if it looks right.

    A copy made at an anniversary can't hold many albums from long after it.
    This also catches a missing tab that came back as some other tab.
    """
    if not snapshot.albums:
        return "no albums"
    late = late_albums(snapshot, year)
    if len(late) > LATE_MAX:
        return f"{len(late)} albums dated after {(year.end + timedelta(days=GRACE_DAYS)).isoformat()}"
    return None


def late_albums(snapshot: ClubData, year: ClubYear) -> list[Album]:
    """Rows in a copy dated well after its anniversary."""
    cutoff = year.end + timedelta(days=GRACE_DAYS)
    return [a for a in snapshot.albums if (_iso(a.date) or date.min) > cutoff]


def _norm(s: str) -> str:
    """Letters and digits only, any case, no accents: "(Pronounced 'Lĕh-'nérd)" and "pronounced lehnerd" agree."""
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s.casefold() if c.isalnum() and not unicodedata.combining(c))


def match(master: ClubData, snapshot: ClubData) -> dict[int, int]:
    """Snapshot album id -> master album id.

    A copy keeps the master's row order, so the n-th album lines up with the
    n-th, as long as the artist or the title still agrees (a typo fixed on
    one side shouldn't lose the row). Rows that don't line up are matched by
    artist and title together.
    """
    by_key: dict[tuple[str, str], list[int]] = defaultdict(list)
    for a in master.albums:
        by_key[(_norm(a.artist), _norm(a.album))].append(a.album_id)
    out: dict[int, int] = {}
    used: set[int] = set()
    for i, s in enumerate(snapshot.albums):
        m = master.albums[i] if i < len(master.albums) else None
        if m and (_norm(m.artist) == _norm(s.artist) or _norm(m.album) == _norm(s.album)) and m.album_id not in used:
            out[s.album_id] = m.album_id
            used.add(m.album_id)
            continue
        for aid in by_key.get((_norm(s.artist), _norm(s.album)), []):
            if aid not in used:
                out[s.album_id] = aid
                used.add(aid)
                break
    return out


def revisits(master: ClubData, snapshots: list[Snapshot]) -> dict[str, Any]:
    """What changed at each anniversary, oldest first. Each is measured
    against the first scores in the master tab."""
    return {"snapshots": [_compare(master, s) for s in sorted(snapshots, key=lambda s: s.year.start)]}


def _mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


def _ranks(means: dict[int, float]) -> dict[int, int]:
    """1 is the best; ties share a place."""
    ordered = sorted(means.values(), reverse=True)
    return {aid: ordered.index(m) + 1 for aid, m in means.items()}


def _compare(master: ClubData, snap: Snapshot) -> dict[str, Any]:
    albums: dict[int, Album] = {a.album_id: a for a in master.albums}
    first: dict[int, dict[str, float]] = defaultdict(dict)
    for r in master.reviews:
        if r.album_id in albums:
            first[r.album_id][r.listener] = r.score
    ids = match(master, snap.data)
    later: dict[int, dict[str, float]] = defaultdict(dict)
    for r in snap.data.reviews:
        if r.album_id in ids:
            later[ids[r.album_id]][r.listener] = r.score

    # Every first score the snapshot also has, and what it became.
    pairs = []
    for aid in sorted(set(ids.values())):
        for listener, was in sorted(first[aid].items()):
            now = later[aid].get(listener)
            if now is None:
                continue
            others = [s for l, s in first[aid].items() if l != listener]
            pairs.append(
                {
                    "album_id": aid,
                    "listener": listener,
                    "first": was,
                    "revisit": now,
                    "change": now - was,
                    "room": _mean(others),
                    "own": albums[aid].requester == listener,
                }
            )
    changed = [p for p in pairs if p["change"]]
    toward = [p for p in changed if p["room"] is not None and abs(p["revisit"] - p["room"]) < abs(p["first"] - p["room"])]
    with_room = [p for p in changed if p["room"] is not None]

    # Albums: the club average then and now (a score nobody revisited stays as it was).
    compared = sorted({p["album_id"] for p in pairs})
    then = {aid: statistics.fmean(first[aid].values()) for aid in compared}
    now_scores = {aid: {**first[aid], **{l: s for l, s in later[aid].items() if l in first[aid]}} for aid in compared}
    now = {aid: statistics.fmean(v.values()) for aid, v in now_scores.items()}
    rank_then, rank_now = _ranks(then), _ranks(now)
    album_rows = sorted(
        (
            {
                "album_id": aid,
                "first": then[aid],
                "revisit": now[aid],
                "change": now[aid] - then[aid],
                "first_rank": rank_then[aid],
                "revisit_rank": rank_now[aid],
                "changed": sum(1 for p in changed if p["album_id"] == aid),
                "year": "this" if (_iso(albums[aid].date) or date.min) >= snap.year.start else "earlier",
            }
            for aid in compared
        ),
        key=lambda r: (-r["change"], r["album_id"]),
    )

    return {
        "tab": snap.year.tab,
        "label": snap.year.label,
        "start": snap.year.start.isoformat(),
        "end": snap.year.end.isoformat(),
        "album_count": len(compared),
        "unmatched": len(snap.data.albums) - len(ids),
        "compared": len(pairs),
        "changed": len(changed),
        "raised": sum(1 for p in changed if p["change"] > 0),
        "lowered": sum(1 for p in changed if p["change"] < 0),
        "mean_change": _mean([p["change"] for p in changed]),  # among the scores that moved
        "net_change": _mean([p["change"] for p in pairs]),  # across every score, moved or not
        "toward_room": len(toward) / len(with_room) if with_room else None,
        "own_change": _mean([p["change"] for p in pairs if p["own"]]),
        "others_change": _mean([p["change"] for p in pairs if not p["own"]]),
        # Albums heard during the year that just ended vs. ones from earlier years.
        "this_year_change": _mean([p["change"] for p in pairs if (_iso(albums[p["album_id"]].date) or date.min) >= snap.year.start]),
        "earlier_change": _mean([p["change"] for p in pairs if (_iso(albums[p["album_id"]].date) or date.min) < snap.year.start]),
        "albums": album_rows,
        "listeners": _listeners(pairs),
        "biggest": [
            {k: p[k] for k in ("album_id", "listener", "first", "revisit", "change")}
            for p in sorted(changed, key=lambda p: (-abs(p["change"]), p["album_id"], p["listener"]))[:TOP_CHANGES]
        ],
    }


def _listeners(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each member's rethinks, most changed (as a share of their scores) first."""
    mine: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pairs:
        mine[p["listener"]].append(p)
    rows = []
    for name, ps in mine.items():
        moved = [p for p in ps if p["change"]]
        big = max(moved, key=lambda p: (abs(p["change"]), -p["album_id"]), default=None)
        rows.append(
            {
                "listener": name,
                "compared": len(ps),
                "changed": len(moved),
                "share": len(moved) / len(ps),
                "raised": sum(1 for p in moved if p["change"] > 0),
                "lowered": sum(1 for p in moved if p["change"] < 0),
                "mean_change": _mean([p["change"] for p in moved]),
                "net_change": _mean([p["change"] for p in ps]),
                "biggest": None if big is None else {k: big[k] for k in ("album_id", "first", "revisit", "change")},
            }
        )
    return sorted(rows, key=lambda r: (-r["share"], -r["changed"], r["listener"]))
