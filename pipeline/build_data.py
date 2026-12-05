"""Build the site's club-data JSON from the Google Sheet.

Runs on regular Python (in a GitHub Action, or locally). The Worker then
serves the result from KV, so no stats are computed per request.

    python pipeline/build_data.py --doc-id SHEET_ID --out club-data.json
    python pipeline/build_data.py --csv sheet.csv --out club-data.json

SHEETS_DOC_ID / SHEETS_GID environment variables work in place of the flags.

Album genres come from MusicBrainz, then Deezer/iTunes (pipeline/genres.py), and popularity
and community ratings from Deezer/MusicBrainz (pipeline/world.py). Pass the
last build with --previous to reuse what it looked up, or --no-genre-lookup
to skip the network (genre overrides still apply).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))  # albumfacts, art

import analytics  # noqa: E402
import genre_tab  # noqa: E402
import genres  # noqa: E402
import pop_sources  # noqa: E402
import revisits  # noqa: E402
import spelling  # noqa: E402
import validate  # noqa: E402
import sheet_parser  # noqa: E402
import world  # noqa: E402


def fetch_csv(doc_id: str, gid: str | None = None, sheet: str | None = None) -> str:
    url = sheet_parser.sheet_csv_url(doc_id, gid=gid, **({"sheet": sheet} if sheet else {}))
    req = urllib.request.Request(url, headers={"User-Agent": "RecordsAndRebuttals/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8")


def load_previous(path: Path | None) -> dict | None:
    """The previous payload, or None if it's missing or unreadable."""
    if not path:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"note: not reusing genres from {path}: {exc}", file=sys.stderr)
        return None


def fetch_snapshots(doc_id: str, csv_text: str, today: date) -> dict[str, str]:
    """The CSV of each anniversary copy of the master tab that exists, by tab name.

    A tab that can't be fetched is skipped with a note (never the URL: it
    carries the sheet's id).
    """
    out = {}
    for year in revisits.club_years(sheet_parser.parse_csv(csv_text), today):
        try:
            out[year.tab] = fetch_csv(doc_id, sheet=year.tab)
        except Exception as exc:  # noqa: BLE001 - a missing copy must not stop the build
            print(f"note: no revisits from {year.tab!r}: {type(exc).__name__} {getattr(exc, 'code', '')}".rstrip(), file=sys.stderr)
    return out


def fetch_genre_tab(doc_id: str) -> str | None:
    """The Genres tab's CSV, or None if it can't be fetched (never the URL in the note).

    A sheet without the tab comes back as its first tab; genre_tab.parse
    tells the two apart.
    """
    try:
        return fetch_csv(doc_id, sheet=genre_tab.TAB)
    except Exception as exc:  # noqa: BLE001 - the tab is optional
        print(f"note: no {genre_tab.TAB!r} tab: {type(exc).__name__} {getattr(exc, 'code', '')}".rstrip(), file=sys.stderr)
        return None


def parse_snapshots(master: sheet_parser.ClubData, csvs: dict[str, str], today: date) -> list[revisits.Snapshot]:
    """Parse and sanity-check each copy; one that doesn't look like its year's copy is skipped."""
    snaps = []
    for year in revisits.club_years(master, today):
        text = csvs.get(year.tab)
        if text is None:
            continue
        try:
            data = sheet_parser.parse_csv(text)
        except sheet_parser.SheetFormatError as exc:
            print(f"note: no revisits from {year.tab!r}: {exc}", file=sys.stderr)
            continue
        problem = revisits.check(data, year)
        if problem:
            print(f"note: no revisits from {year.tab!r}: {problem}", file=sys.stderr)
            continue
        late = revisits.late_albums(data, year)
        if late:
            print(f"note: {year.tab!r} has {len(late)} rows dated after its anniversary: "
                  + ", ".join(f"row {a.album_id} ({a.date})" for a in late), file=sys.stderr)
        matched = revisits.match(master, data)
        lost = [a for a in data.albums if a.album_id not in matched]
        if lost:
            print(f"note: {year.tab!r} rows with no matching album on the master tab (their scores aren't counted): "
                  + ", ".join(f"row {a.album_id} ({a.artist} - {a.album})" for a in lost), file=sys.stderr)
        snaps.append(revisits.Snapshot(year, data))
    return snaps


def build(csv_text: str, *, previous: dict | None = None, lookup: bool = True,
          snapshots: dict[str, str] | None = None, genres_csv: str | None = None,
          today: date | None = None) -> dict:
    master = sheet_parser.parse_csv(csv_text)
    today = today or datetime.now(timezone.utc).date()
    tab = genre_tab.parse(genres_csv)  # None when the sheet has no Genres tab
    data = genres.attach_genres(
        master,
        cache=genres.cache_from_payload(previous),
        overrides={**genres.load_overrides(), **genre_tab.overrides(tab)},  # the tab beats the file
        get_json=genres.http_get_json if lookup else None,
    )
    data = genre_tab.attach_subgenres(data, tab)
    data = world.attach_world(
        data,
        cache=world.cache_from_payload(previous),
        get_json=genres.http_get_json if lookup else None,
    )
    data, scale = pop_sources.attach(data, previous, http=pop_sources.default_http() if lookup else None)
    payload = analytics.build_payload(data)
    payload["revisits"] = revisits.revisits(master, parse_snapshots(master, snapshots or {}, today))
    # Deezer's spelling of each album, for the sheet check (kept so later builds only look up new albums).
    payload["spelling"] = spelling.spellings(
        master, cache=spelling.cache_from_payload(previous),
        get_json=genres.http_get_json if lookup else None, today=today,
    )
    payload["validation"] = validate.validate(  # shown at /validate
        csv_text, snapshots or {}, today, payload["spelling"], genres_tab=tab,
    )
    # Which sources make up popularity, and the scale the Worker scores
    # looked-up albums against (also written to its own KV key; see main).
    payload["popularity_sources"] = pop_sources.describe()
    payload["popularity_scale"] = scale
    payload["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build club-data JSON from the sheet.")
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--csv", type=Path, help="read a local CSV export instead of fetching")
    src.add_argument("--doc-id", default=os.environ.get("SHEETS_DOC_ID"))
    parser.add_argument("--gid", default=os.environ.get("SHEETS_GID") or None)
    parser.add_argument("--out", type=Path, default=Path("club-data.json"))
    parser.add_argument("--scale-out", type=Path, help="also write the popularity scale here (for the Worker's KV)")
    parser.add_argument("--previous", type=Path, help="last build, to reuse its lookups")
    parser.add_argument("--snapshot", action="append", default=[], metavar="TAB=CSV",
                        help="a local CSV of an anniversary copy, e.g. 'Albums 24-25=old.csv' (with --csv)")
    parser.add_argument("--genres-csv", type=Path, help="a local CSV of the Genres tab (with --csv)")
    parser.add_argument("--no-genre-lookup", action="store_true", help="don't call MusicBrainz/Deezer/iTunes")
    args = parser.parse_args(argv)

    today = datetime.now(timezone.utc).date()
    if args.csv:
        text = args.csv.read_text(encoding="utf-8")
        snapshots = {}
        for item in args.snapshot:
            tab, sep, path = item.partition("=")
            if not sep:
                parser.error(f"--snapshot wants TAB=CSV, got {item!r}")
            snapshots[tab] = Path(path).read_text(encoding="utf-8")
        genres_csv = args.genres_csv.read_text(encoding="utf-8") if args.genres_csv else None
    elif args.doc_id:
        text = fetch_csv(args.doc_id, args.gid)
        snapshots = fetch_snapshots(args.doc_id, text, today)
        genres_csv = fetch_genre_tab(args.doc_id)
    else:
        parser.error("pass --csv or --doc-id (or set SHEETS_DOC_ID)")

    payload = build(text, previous=load_previous(args.previous), lookup=not args.no_genre_lookup,
                    snapshots=snapshots, genres_csv=genres_csv, today=today)
    if not payload["albums"]:
        print("error: the sheet produced no albums; not writing output", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(payload, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    if args.scale_out:
        args.scale_out.write_text(json.dumps(payload["popularity_scale"], allow_nan=False, separators=(",", ":")), encoding="utf-8")
    ov = payload["overview"]
    print(f"wrote {args.out}: {ov['album_count']} albums, {ov['review_count']} reviews, "
          f"{ov['listener_count']} listeners")
    issues = payload["validation"]["issues"]
    print(f"sheet check: {sum(i['kind'] == 'fix' for i in issues)} to fix, {sum(i['kind'] == 'check' for i in issues)} to check (see /validate)")
    overridden = sum(a["genres_source"] == "override" for a in payload["albums"])
    print(f"genre overrides: {overridden} album(s)" + ("" if genres_csv and genre_tab.parse(genres_csv) else f" (no {genre_tab.TAB!r} tab)"))
    for snap in payload["revisits"]["snapshots"]:
        print(f"revisits from {snap['tab']!r}: {snap['album_count']} albums, "
              f"{snap['changed']} of {snap['compared']} scores changed, {snap['unmatched']} rows unmatched")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
