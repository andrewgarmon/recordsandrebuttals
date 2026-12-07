"""Build the site's club-data JSON from the Google Sheet.

Runs on regular Python (in a GitHub Action, or locally). The Worker then
serves the result from KV, so no stats are computed per request.

    python pipeline/build_data.py --doc-id SHEET_ID --out club-data.json
    python pipeline/build_data.py --csv sheet.csv --out club-data.json

SHEETS_DOC_ID / SHEETS_GID environment variables work in place of the flags.

Album genres come only from the sheet's Genre column, placed by the genre
tree (pipeline/sheet_genres.py, genre_tree.txt); popularity, length and
community ratings from Deezer/MusicBrainz (pipeline/world.py). Pass the
last build with --previous to reuse what it looked up, or --no-lookup to
skip the network.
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
import genre_pages  # noqa: E402
import genre_tree  # noqa: E402
import listen_links  # noqa: E402
import lookups  # noqa: E402
import pop_sources  # noqa: E402
import revisits  # noqa: E402
import share_cards  # noqa: E402
import sheet_genres  # noqa: E402
import spelling  # noqa: E402
import validate  # noqa: E402
import sheet_parser  # noqa: E402
import world  # noqa: E402
import year_review  # noqa: E402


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
        print(f"note: not reusing lookups from {path}: {exc}", file=sys.stderr)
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
          snapshots: dict[str, str] | None = None, today: date | None = None) -> dict:
    master = sheet_parser.parse_csv(csv_text)
    today = today or datetime.now(timezone.utc).date()
    tree = genre_tree.load_tree()
    data = sheet_genres.attach_genres(master, tree)  # the sheet's Genre column, and nothing else
    # One cache for this build, so steps that search for the same new album share the answer.
    get_json = lookups.per_run_cache(lookups.http_get_json) if lookup else None
    data = world.attach_world(data, cache=world.cache_from_payload(previous), get_json=get_json)
    data, scale = pop_sources.attach(data, previous, http=pop_sources.default_http(get_json) if lookup else None)
    # After popularity: it reuses the release group ListenBrainz matched.
    data = listen_links.attach_links(data, cache=listen_links.cache_from_payload(previous),
                                     http=pop_sources.default_http(get_json) if lookup else None, today=today)
    payload = analytics.build_payload(data)
    payload["year_review"] = analytics.round_floats(year_review.year_reviews(data, today))  # Stats › Year in review
    payload["revisits"] = revisits.revisits(master, parse_snapshots(master, snapshots or {}, today))
    # Deezer's spelling of each album, for the sheet check (kept so later builds only look up new albums).
    payload["spelling"] = spelling.spellings(
        master, cache=spelling.cache_from_payload(previous),
        get_json=get_json, today=today,
    )
    payload["subgenre_paths"] = sheet_genres.paths(data, tree)  # where each subgenre sits, for album pages
    payload["genre_pages"] = analytics.round_floats(genre_pages.genre_pages(data, tree, payload["albums"]))  # /genre/<slug>
    listen = {lookups.album_key(a.artist, a.album): a.listen for a in data.albums if a.listen_checked}
    payload["validation"] = validate.validate(csv_text, snapshots or {}, today, payload["spelling"], tree, listen)  # shown at /validate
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
    parser.add_argument("--places-out", type=Path, help="also write the genre tree's placements here (for the Worker's KV)")
    parser.add_argument("--cards-out", type=Path, help="also write each album's link-preview card here (for the Worker's KV)")
    parser.add_argument("--previous", type=Path, help="last build, to reuse its lookups")
    parser.add_argument("--snapshot", action="append", default=[], metavar="TAB=CSV",
                        help="a local CSV of an anniversary copy, e.g. 'Albums 24-25=old.csv' (with --csv)")
    parser.add_argument("--no-lookup", dest="no_lookup", action="store_true",
                        help="don't call MusicBrainz, Deezer or ListenBrainz")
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
    elif args.doc_id:
        text = fetch_csv(args.doc_id, args.gid)
        snapshots = fetch_snapshots(args.doc_id, text, today)
    else:
        parser.error("pass --csv or --doc-id (or set SHEETS_DOC_ID)")

    payload = build(text, previous=load_previous(args.previous), lookup=not args.no_lookup,
                    snapshots=snapshots, today=today)
    if not payload["albums"]:
        print("error: the sheet produced no albums; not writing output", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(payload, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    if args.scale_out:
        args.scale_out.write_text(json.dumps(payload["popularity_scale"], allow_nan=False, separators=(",", ":")), encoding="utf-8")
    if args.places_out:
        # The genre tree's placements, so the Worker's live lookups land in the same top levels.
        places = genre_tree.load_tree().places()
        args.places_out.write_text(json.dumps(places, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if args.cards_out:
        args.cards_out.write_text(json.dumps(share_cards.share_cards(payload), ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    ov = payload["overview"]
    print(f"wrote {args.out}: {ov['album_count']} albums, {ov['review_count']} reviews, "
          f"{ov['listener_count']} listeners")
    issues = payload["validation"]["issues"]
    print(f"sheet check: {sum(i['kind'] == 'fix' for i in issues)} to fix, {sum(i['kind'] == 'check' for i in issues)} to check (see /validate)")
    no_genre = sum(not a["genres"] for a in payload["albums"])
    print(f"genres: {len(payload['albums']) - no_genre} albums from the sheet's Genre column, {no_genre} with none")
    for snap in payload["revisits"]["snapshots"]:
        print(f"revisits from {snap['tab']!r}: {snap['album_count']} albums, "
              f"{snap['changed']} of {snap['compared']} scores changed, {snap['unmatched']} rows unmatched")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
