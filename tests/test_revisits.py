import json
from datetime import date

import pytest

import build_data
import revisits
import sheet_parser

HEADER = "Date,Requester,Artist,Album,Release Year,Alice,Bob,Carol,Average,Median\n"

# Club year one starts 2024-04-24; the copy "Albums 24-25" was made at the anniversary.
MASTER = HEADER + """\
4/24/2024,Alice,Artist A,One,1970,80,70,60,,
5/1/2024,Bob,Artist B,Two,1980,90,90,90,,
5/8/2024,Carol,Artist C,Three,1990,50,70,90,,
4/30/2025,Alice,Artist D,Four,2000,80,80,80,,
12/1/2025,Bob,Artist E,Five,2010,70,75,80,,
"""

# Alice warms to One (80 -> 90) and her own pick; Carol cools on Three toward
# the room (90 -> 70); Bob fixed a typo in the title of Two.
COPY_24_25 = HEADER + """\
4/24/2024,Alice,Artist A,One,1970,90,70,60,,
5/1/2024,Bob,Artist B,Too,1980,90,90,90,,
5/8/2024,Carol,Artist C,Three,1990,50,70,70,,
"""


@pytest.fixture
def master():
    return sheet_parser.parse_csv(MASTER)


def snap(text, year):
    return revisits.Snapshot(year, sheet_parser.parse_csv(text))


def test_club_years_start_on_the_first_album(master):
    years = revisits.club_years(master, date(2026, 12, 5))
    assert [(y.tab, y.label) for y in years] == [("Albums 24-25", "2024–25"), ("Albums 25-26", "2025–26")]
    assert years[0].start == date(2024, 4, 24) and years[0].end == date(2025, 4, 24)
    # A year that hasn't ended has no copy yet.
    assert revisits.club_years(master, date(2025, 4, 23)) == []


def test_check_rejects_a_tab_from_later(master):
    year = revisits.club_years(master, date(2026, 12, 5))[0]
    assert revisits.check(sheet_parser.parse_csv(COPY_24_25), year) is None
    # The master itself (or any tab served in place of a missing one) holds albums from long after.
    later = MASTER + "".join(f"11/{d}/2026,Carol,Artist F,Six {d},2020,70,70,70,,\n" for d in range(1, 4))
    assert "4 albums dated after 2025-06-23" == revisits.check(sheet_parser.parse_csv(later), year)
    assert revisits.check(sheet_parser.ClubData(), year) == "no albums"
    # One stray late row (a typo, a row added to the copy) doesn't sink the year.
    stray = COPY_24_25 + "1/1/2026,Bob,Artist X,Stray,2001,70,70,70,,\n"
    assert revisits.check(sheet_parser.parse_csv(stray), year) is None


def test_match_by_row_then_by_name(master):
    shuffled = HEADER + "5/8/2024,Carol,Artist C,Three,1990,1,1,1,,\n4/24/2024,Alice,Artist A,One,1970,1,1,1,,\n"
    assert revisits.match(master, sheet_parser.parse_csv(COPY_24_25)) == {1: 1, 2: 2, 3: 3}
    assert revisits.match(master, sheet_parser.parse_csv(shuffled)) == {1: 3, 2: 1}


def test_compare(master):
    year = revisits.club_years(master, date(2026, 12, 5))[0]
    out = revisits.revisits(master, [snap(COPY_24_25, year)])["snapshots"]
    assert len(out) == 1
    s = out[0]
    assert s["tab"] == "Albums 24-25" and s["album_count"] == 3 and s["unmatched"] == 0
    assert (s["compared"], s["changed"], s["raised"], s["lowered"]) == (9, 2, 1, 1)
    assert s["mean_change"] == pytest.approx(-5)
    assert s["net_change"] == pytest.approx(-10 / 9)
    # Carol moved toward the room (60); Alice moved away from it (65).
    assert s["toward_room"] == pytest.approx(0.5)
    assert s["own_change"] == pytest.approx((10 - 20) / 3)
    one = next(a for a in s["albums"] if a["album_id"] == 1)
    assert one["first"] == pytest.approx(70) and one["revisit"] == pytest.approx(220 / 3)
    assert s["albums"][0]["album_id"] == 1 and s["albums"][-1]["album_id"] == 3
    assert s["biggest"][0] == {"album_id": 3, "listener": "Carol", "first": 90, "revisit": 70, "change": -20}
    alice = next(r for r in s["listeners"] if r["listener"] == "Alice")
    assert (alice["compared"], alice["changed"], alice["biggest"]["album_id"]) == (3, 1, 1)
    bob = next(r for r in s["listeners"] if r["listener"] == "Bob")
    assert bob["changed"] == 0 and bob["biggest"] is None and bob["mean_change"] is None
    assert json.dumps(s)


def test_later_copy_counts_earlier_years_separately(master):
    years = revisits.club_years(master, date(2026, 12, 5))
    copy = MASTER.replace("4/30/2025,Alice,Artist D,Four,2000,80,80,80", "4/30/2025,Alice,Artist D,Four,2000,80,80,60")
    copy = copy.replace("4/24/2024,Alice,Artist A,One,1970,80", "4/24/2024,Alice,Artist A,One,1970,95")
    copy = "".join(copy.splitlines(keepends=True)[:-1])  # Five came after the copy
    s = revisits.revisits(master, [snap(copy, years[1])])["snapshots"][0]
    assert s["this_year_change"] == pytest.approx(-20 / 3)
    assert s["earlier_change"] == pytest.approx(15 / 9)
    assert {a["album_id"]: a["year"] for a in s["albums"]}[4] == "this"


def test_build_adds_revisits(master):
    wrong_tab = MASTER + "".join(f"11/{d}/2026,Carol,Artist F,Six {d},2020,70,70,70,,\n" for d in range(1, 5))
    payload = build_data.build(MASTER, lookup=False, snapshots={"Albums 24-25": COPY_24_25, "Albums 25-26": wrong_tab},
                               today=date(2026, 12, 5))
    tabs = [s["tab"] for s in payload["revisits"]["snapshots"]]
    # The 25-26 "copy" holds an album from November 2026, so it can't be that year's copy.
    assert tabs == ["Albums 24-25"]


def test_build_without_copies():
    payload = build_data.build(MASTER, lookup=False, today=date(2026, 12, 5))
    assert payload["revisits"] == {"snapshots": []}


def test_cli_snapshot_flag(tmp_path):
    (tmp_path / "m.csv").write_text(MASTER)
    (tmp_path / "c.csv").write_text(COPY_24_25)
    out = tmp_path / "out.json"
    assert build_data.main(["--csv", str(tmp_path / "m.csv"), "--snapshot", f"Albums 24-25={tmp_path / 'c.csv'}",
                            "--out", str(out), "--no-lookup"]) == 0
    assert json.loads(out.read_text())["revisits"]["snapshots"][0]["changed"] == 2


def test_fetch_snapshots_skips_missing_tabs_without_the_url(monkeypatch, capsys):
    def fake(doc_id, gid=None, sheet=None):
        if sheet == "Albums 25-26":
            raise OSError("boom https://docs.google.com/secret-id")
        return COPY_24_25

    monkeypatch.setattr(build_data, "fetch_csv", fake)
    got = build_data.fetch_snapshots("secret-id", MASTER, date(2026, 12, 5))
    assert list(got) == ["Albums 24-25"]
    assert "secret-id" not in capsys.readouterr().err


def test_build_names_unmatched_rows(capsys):
    extra = COPY_24_25 + "6/1/2024,Alice,Nobody,Ghost Row,1999,70,70,70,,\n"
    build_data.build(MASTER, lookup=False, snapshots={"Albums 24-25": extra}, today=date(2026, 12, 5))
    assert "row 4 (Nobody - Ghost Row)" in capsys.readouterr().err


def test_match_ignores_punctuation_and_case():
    master = sheet_parser.parse_csv(HEADER + "9/1/2024,Bob,Lynyrd Skynyrd,(pronounced 'lĕh-'nérd 'skin-'nérd),1973,80,80,80,,\n")
    copy = sheet_parser.parse_csv(HEADER + "9/1/2024,Bob,Lynard Skynard,Pronounced 'Lĕh-'nérd 'Skin-'nérd,1973,80,80,80,,\n")
    assert revisits.match(master, copy) == {1: 1}


def test_match_ignores_accents():
    master = sheet_parser.parse_csv(HEADER + "9/1/2024,Bob,Björk,Homogénic,1997,80,80,80,,\n")
    copy = sheet_parser.parse_csv(HEADER + "9/1/2024,Bob,Bjork,Homogenic,1997,80,80,80,,\n")
    assert revisits.match(master, copy) == {1: 1}
