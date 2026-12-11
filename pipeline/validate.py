"""Sheet checks: typos and slips worth fixing in the club sheet.

Reads the raw CSV of the master tab and of each anniversary copy and lists
anything that looks wrong, with the tab, the sheet row and what to look at.
Nothing here changes the stats; the site shows the list at /validate (not
linked from anywhere). Standard library only.

Each issue is either "fix" (certainly wrong: a score that isn't a number or
is off the scale, a missing or unreadable date) or "check" (only unusual: a
date out of order, a big change in a copy). A score is never questioned
for being low or high: that's an opinion. Albums MusicBrainz has no
Spotify link for are listed too, to add there; the site shows no link
for them until then.
"""

from __future__ import annotations

import csv
import io
import statistics
from datetime import date, timedelta
from typing import Any

import lookups
import genre_tree
import sheet_genres
import revisits
import sheet_parser
import spelling
from sheet_parser import AVERAGE_COLUMN, SheetFormatError, _Layout, _normalize_header, _parse_date, _parse_score

MASTER = "master tab"
SCORE_MIN, SCORE_MAX = 0, 100
AVERAGE_SLACK = 0.6  # the sheet's Average column may round
BIG_CHANGE = 40  # a revisit that moves this far may be a typo
FUTURE_DAYS = 60  # the upcoming pick is dated ahead; much further is a typo
OLDEST_RELEASE = 1900
GROUP_REQUESTERS = {"group"}  # picks made by everyone together
# Albums that aren't on Spotify at all, so a missing Spotify link isn't flagged (artist, album).
NOT_ON_SPOTIFY = {lookups.album_key("Rhyme Asylum", "State of Lunacy")}


class _Row:
    """One album row of a tab, with its place in the sheet."""

    def __init__(self, sheet_row: int, cells: list[str], layout: _Layout, average: int):
        self.sheet_row = sheet_row
        self.cells = cells
        self.layout = layout
        self.average = cells[average]

    def meta(self, name: str) -> str:
        i = self.layout.meta.get(name)
        return self.cells[i] if i is not None and i < len(self.cells) else ""

    @property
    def name(self) -> str:
        return f"{self.meta('Artist')} – {self.meta('Album')}".strip(" –")


def _album_rows(text: str) -> tuple[_Layout, list[_Row], list[_Row]]:
    """The tab's layout, its album rows (artist and title both filled, as the
    parser counts them) and rows with only one of the two."""
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        raise SheetFormatError("empty tab")
    header = _normalize_header(rows[0])
    layout = _Layout.from_header(header)
    albums, half = [], []
    for i, raw in enumerate(rows[1:], start=2):
        cells = [c.strip() for c in raw] + [""] * (len(header) - len(raw))
        row = _Row(i, cells, layout, header.index(AVERAGE_COLUMN))
        artist, title = row.meta("Artist"), row.meta("Album")
        if artist and title:
            albums.append(row)
        elif artist or title:
            half.append(row)
    return layout, albums, half


# What an issue is about; /validate lists them in this order, one section each.
CATEGORIES = ("typos", "tracks", "scores", "genres", "links", "other")


def _issue(tab: str, row: _Row | None, kind: str, column: str, problem: str, value: str = "",
           category: str = "other") -> dict[str, Any]:
    assert category in CATEGORIES, category
    return {
        "category": category,
        "tab": tab,
        "row": row.sheet_row if row else None,
        "album": row.name if row else "",
        "column": column,
        "kind": kind,
        "problem": problem,
        "value": value,
    }


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def validate(master_csv: str, copies: dict[str, str] | None = None, today: date | None = None,
             spellings: dict[str, dict[str, Any]] | None = None,
             tree: genre_tree.Tree | None = None,
             listen: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every issue found, master tab first, then each copy in year order.

    ``spellings`` is Deezer's spelling of each album (``spelling.spellings``),
    for catching misspelled artists, titles and track picks. ``tree`` is the
    genre tree (the repo's when not given), for checking the Genre column.
    ``listen`` is each album's listen link ({"service", "url"}, or None:
    MusicBrainz has no link from any service), by ``lookups.album_key``;
    albums not in it haven't been looked up yet.
    """
    today = today or date.today()
    issues: list[dict[str, Any]] = []
    tabs: list[dict[str, Any]] = []
    layout, rows, half = _album_rows(master_csv)
    issues += _check_master(layout, rows, half, today)
    issues += _check_spelling(layout, rows, spellings or {})
    issues += _check_genres(layout, rows, tree if tree is not None else genre_tree.load_tree())
    issues += _check_listen(rows, listen or {})
    tabs.append({"tab": MASTER, "rows": len(rows), "status": "checked"})

    master = sheet_parser.parse_csv(master_csv)
    for year in revisits.club_years(master, today):
        text = (copies or {}).get(year.tab)
        if text is None:
            tabs.append({"tab": year.tab, "rows": 0, "status": "not found"})
            continue
        try:
            found = _check_copy(year, text, master, rows)
        except SheetFormatError as exc:
            issues.append(_issue(year.tab, None, "fix", "", f"Couldn't read this tab: {exc}"))
            tabs.append({"tab": year.tab, "rows": 0, "status": "unreadable"})
            continue
        issues += found["issues"]
        tabs.append({"tab": year.tab, "rows": found["rows"], "status": found["status"]})
    return {"issues": issues, "tabs": tabs}


def _check_genres(layout: _Layout, rows: list[_Row], tree: genre_tree.Tree) -> list[dict[str, Any]]:
    """Albums with no genre, and Genre column names the genre tree doesn't
    list. Genres come only from that column, so both leave something out."""
    if "Genre" not in layout.meta:
        return [_issue(MASTER, None, "fix", "Genre", "No Genre column, so no album has a genre: add one (header \"Genre\")", category="genres")]
    out = []
    for row in rows:
        names = sheet_parser.split_genres(row.meta("Genre"))
        if not names:
            out.append(_issue(MASTER, row, "fix", "Genre", "No genre, so the album is left out of genre stats and predictions", category="genres"))
        for name in sheet_genres.not_in_tree(names, tree):
            out.append(_issue(MASTER, row, "fix", "Genre",
                              "Not in the genre tree, so it's left out",
                              name, category="genres"))
    return out


def _check_listen(rows: list[_Row], listen: dict[str, Any]) -> list[dict[str, Any]]:
    """Albums MusicBrainz has no Spotify link for, even where the site falls
    back to another service, unless they're known not to be on Spotify."""
    out = []
    for row in rows:
        key = lookups.album_key(row.meta("Artist"), row.meta("Album"))
        if key not in listen or key in NOT_ON_SPOTIFY:
            continue
        link = listen[key]
        if not link:
            out.append(_issue(MASTER, row, "check", "", "No Spotify link on MusicBrainz, and no other streaming link, so the site shows none: add it there",
                              category="links"))
        elif link.get("service") != "Spotify":
            out.append(_issue(MASTER, row, "check", "", f"No Spotify link on MusicBrainz, so the site links {link.get('service')} instead: add it there",
                              category="links"))
    return out


def _check_master(layout: _Layout, rows: list[_Row], half: list[_Row], today: date) -> list[dict[str, Any]]:
    out = []
    for r in half:
        missing = "Artist" if not r.meta("Artist") else "Album"
        out.append(_issue(MASTER, r, "fix", missing, f"No {missing.lower()}, so this row is left out of the stats"))

    # Dates: missing, unreadable, too far ahead, or out of order with both neighbors.
    dates: list[date | None] = []
    for r in rows:
        raw = r.meta("Date")
        iso = _parse_date(raw) if raw else None
        d = None
        if not raw:
            out.append(_issue(MASTER, r, "fix", "Date", "No date"))
        else:
            try:
                d = date.fromisoformat(iso)
            except (TypeError, ValueError):
                out.append(_issue(MASTER, r, "fix", "Date", "Not a date the site can read", raw))
        if d and d > today + timedelta(days=FUTURE_DAYS):
            out.append(_issue(MASTER, r, "check", "Date", "More than two months away", raw))
        dates.append(d)
    flagged: set[int] = set()  # a stray date isn't a neighbor to compare against
    for i, r in enumerate(rows):
        d = dates[i]
        prev = next((x for j, x in reversed(list(enumerate(dates[:i]))) if x and j not in flagged), None)
        nxt = next((x for x in dates[i + 1:] if x), None)
        if d is None:
            continue
        if prev and nxt and prev <= nxt and not prev <= d <= nxt:
            flagged.add(i)
            out.append(_issue(MASTER, r, "check", "Date", f"Out of order: the rows around it are {prev.isoformat()} and {nxt.isoformat()}", r.meta("Date")))
        elif prev and not nxt and d < prev:
            out.append(_issue(MASTER, r, "check", "Date", f"Earlier than the row before it ({prev.isoformat()})", r.meta("Date")))

    # Requesters: blank, or a near-miss of someone's name.
    names = list(layout.listeners)
    for r in rows:
        req = r.meta("Requester")
        if not req:
            out.append(_issue(MASTER, r, "check", "Requester", "No requester"))
        elif req not in names and req.casefold() not in GROUP_REQUESTERS:
            close = [n for n in names if req.casefold() == n.casefold() or _edit_distance(req.casefold(), n.casefold()) <= 2]
            if close:
                out.append(_issue(MASTER, r, "check", "Requester", f"Looks like {close[0]}", req, category="typos"))

    # Release years.
    for r, d in zip(rows, dates):
        raw = r.meta("Release Year")
        if not raw:
            out.append(_issue(MASTER, r, "check", "Release Year", "No release year"))
            continue
        try:
            year = int(float(raw))
        except ValueError:
            out.append(_issue(MASTER, r, "fix", "Release Year", "Not a year", raw))
            continue
        if year < OLDEST_RELEASE:
            out.append(_issue(MASTER, r, "fix", "Release Year", "Too early to be right", raw))
        elif d and year > d.year:
            out.append(_issue(MASTER, r, "fix", "Release Year", "After the date we heard it", raw))

    # Duplicate albums.
    seen: dict[tuple[str, str], _Row] = {}
    for r in rows:
        key = (revisits._norm(r.meta("Artist")), revisits._norm(r.meta("Album")))
        if key in seen:
            out.append(_issue(MASTER, r, "check", "Album", f"Same album as row {seen[key].sheet_row}"))
        else:
            seen[key] = r

    # Scores: not a number, off the scale, a track pick with no score, a score with no track picks.
    for r in rows:
        given = []
        for name, (si, fi, li) in layout.listeners.items():
            raw = r.cells[si]
            s = _parse_score(raw)
            if raw and s is None:
                out.append(_issue(MASTER, r, "fix", name, "Score isn't a number", raw, category="scores"))
                continue
            if s is None:
                picks = [r.cells[i] for i in (fi, li) if i is not None and r.cells[i]]
                if picks:
                    out.append(_issue(MASTER, r, "check", name, "Track picked but no score", picks[0], category="scores"))
                continue
            if not SCORE_MIN <= s <= SCORE_MAX:
                out.append(_issue(MASTER, r, "fix", name, f"Off the {SCORE_MIN}–{SCORE_MAX} scale", raw, category="scores"))
                continue
            given.append(s)
            for i, which in ((fi, "favorite"), (li, "least favorite")):
                if which == "least favorite" and s == SCORE_MAX:
                    continue  # a perfect score has no least favorite
                if i is not None and not r.cells[i]:
                    out.append(_issue(MASTER, r, "check", name, f"Scored but no {which} track", category="tracks"))
        avg = _parse_score(r.average)
        if avg is not None and given and abs(avg - statistics.fmean(given)) > AVERAGE_SLACK:
            out.append(_issue(MASTER, r, "check", AVERAGE_COLUMN, f"Says {r.average}, but the scores average {statistics.fmean(given):.1f}", r.average, category="scores"))
    return out


def _check_spelling(layout: _Layout, rows: list[_Row], spellings: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Names that are close to Deezer's but not the same: likely typos.

    Capitals, punctuation, accents and bracketed notes ("(Remastered)") don't
    count, and neither does a shorter credit ("Paul McCartney" for "Paul &
    Linda McCartney") or a track named by part of its title.
    """
    out = []
    for r in rows:
        found = spellings.get(lookups.album_key(r.meta("Artist"), r.meta("Album")))
        if not found or not found.get("artist"):
            continue
        if not spelling.same_name(r.meta("Artist"), found["artist"]):
            out.append(_issue(MASTER, r, "check", "Artist", f"Deezer spells it “{found['artist']}”", r.meta("Artist"), category="typos"))
        if not spelling.same_name(r.meta("Album"), found["album"]):
            out.append(_issue(MASTER, r, "check", "Album", f"Deezer spells it “{spelling.plain_title(found['album'])}”", r.meta("Album"), category="typos"))
        tracks = found.get("tracks") or []
        if not tracks:
            continue
        for name, (_, fi, li) in layout.listeners.items():
            for i in (fi, li):
                pick = r.cells[i] if i is not None else ""
                if not pick:
                    continue
                p = spelling.bare(pick)
                # The real name, or part of it ("Can It Be All So Simple" for "... / Intermission").
                if any(p in spelling.bare(t) or spelling.bare(t) in p for t in tracks):
                    continue
                score, best = max((spelling.similarity(p, spelling.bare(t)), t) for t in tracks)
                if score >= spelling.TRACK_LIKELY:
                    out.append(_issue(MASTER, r, "check", name, f"Track looks like “{spelling.plain_title(best)}” on Deezer", pick, category="typos"))
    return out


def _check_copy(year: revisits.ClubYear, text: str, master: sheet_parser.ClubData, master_rows: list[_Row]) -> dict[str, Any]:
    tab = year.tab
    layout, rows, _ = _album_rows(text)
    snap = sheet_parser.parse_csv(text)
    problem = revisits.check(snap, year)
    if problem:
        return {"rows": len(rows), "status": "skipped",
                "issues": [_issue(tab, None, "fix", "", f"Not used for revisits: {problem}. Is this the copy made at the {year.end.isoformat()} anniversary?")]}
    out = []
    for a in revisits.late_albums(snap, year):
        out.append(_issue(tab, rows[a.album_id - 1], "check", "Date", "Dated after the anniversary this copy was made at", a.date or ""))
    ids = revisits.match(master, snap)
    first = {(rv.album_id, rv.listener): rv.score for rv in master.reviews}
    for a in snap.albums:
        r = rows[a.album_id - 1]
        if a.album_id not in ids:
            out.append(_issue(tab, r, "check", "Album", "Matches no album on the master tab, so its scores aren't counted"))
            continue
        mid = ids[a.album_id]
        for name, (si, _, _) in layout.listeners.items():
            raw = r.cells[si]
            s = _parse_score(raw)
            was = first.get((mid, name))
            if raw and s is None:
                out.append(_issue(tab, r, "fix", name, "Score isn't a number", raw, category="scores"))
            elif s is not None and not SCORE_MIN <= s <= SCORE_MAX:
                out.append(_issue(tab, r, "fix", name, f"Off the {SCORE_MIN}–{SCORE_MAX} scale", raw, category="scores"))
            elif s is not None and was is None:
                out.append(_issue(tab, r, "check", name, "Scored here but not on the master tab, where first scores go", raw, category="scores"))
            # A blank where the master has a score is a first score given after the copy was made: fine.
            elif s is not None and abs(s - was) >= BIG_CHANGE:
                out.append(_issue(tab, r, "check", name, f"Changed from {was:g} to {s:g}: a typo?", raw, category="scores"))
    return {"rows": len(rows), "status": "checked", "issues": out}
