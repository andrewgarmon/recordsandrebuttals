from datetime import date

import build_data
import genre_tab
import genres
import sheet_parser
import validate

HEADER = "Date,Requester,Artist,Album,Release Year,Alice,Bob,Average,Median\n"
MASTER = HEADER + """\
4/24/2024,Alice,Slowdive,Souvlaki,1993,80,70,,
5/1/2024,Bob,Frank Ocean,Blonde,2016,90,90,,
5/8/2024,Alice,The Beatles,Abbey Road,1969,90,80,,
"""
TAB = """\
Artist,Album,Genres,Secondary
Slowdive,Souvlaki,"Shoegaze, Dream Pop",Ambient Pop
frank ocean,BLONDE,Alternative R&B; Art Pop,
The Beatles,Abbey Road,Spoken Word,
Nobody,Ghost Album,Rock,
Slowdive,Souvlaki,Metal,
,,,
"""
TODAY = date(2026, 12, 5)


def test_parse_reads_rows_and_skips_blank_ones():
    tab = genre_tab.parse(TAB)
    assert [r.sheet_row for r in tab.rows] == [2, 3, 4, 5, 6]
    assert tab.rows[0].names == ("Shoegaze", "Dream Pop", "Ambient Pop")


def test_a_tab_without_a_genres_column_is_no_tab():
    # Google answers a request for a missing tab with the first tab.
    assert genre_tab.parse(MASTER) is None
    assert genre_tab.parse("") is None and genre_tab.parse(None) is None


def test_names_fold_into_site_genres():
    assert genre_tab.to_site("Shoegaze") == "Alternative"
    assert genre_tab.to_site("Pop Rap") == "Rap/Hip Hop"
    assert genre_tab.to_site("rock") == "Rock"
    assert genre_tab.to_site("Hip Hop") == "Rap/Hip Hop"
    assert genre_tab.to_site("Spoken Word") is None
    row = genre_tab.Row(2, "a", "b", ("Rock", "Shoegaze", "Dream Pop", "Art Pop"))
    assert genre_tab.site_genres(row) == ["Rock", "Alternative", "Pop"]
    assert genre_tab.subgenres(row) == ["Shoegaze", "Dream Pop", "Art Pop"]


def test_overrides_first_row_wins_and_unknown_names_override_nothing():
    got = genre_tab.overrides(genre_tab.parse(TAB))
    assert got[genres.album_key("Slowdive", "Souvlaki")] == ["Alternative", "Electro"]
    assert got[genres.album_key("Frank Ocean", "Blonde")] == ["R&B", "Pop"]
    assert genres.album_key("The Beatles", "Abbey Road") not in got
    assert genre_tab.overrides(None) == {}


def test_problems():
    got = {(p["row"], p["column"], p["problem"].split(" (")[0].split(",")[0]) for p in
           genre_tab.problems(genre_tab.parse(TAB), sheet_parser.parse_csv(MASTER))}
    assert got == {
        (4, "Genres", "Not one of the site's genres or a style it knows"),
        (5, "Album", "Matches no album on the master tab"),
        (6, "Album", "Same album as row 2"),
    }


def test_build_uses_the_tab_over_lookups_and_the_file():
    previous = {"albums": [{"artist": "Slowdive", "album": "Souvlaki", "genres": ["Rock"], "genres_source": "musicbrainz"}]}
    payload = build_data.build(MASTER, previous=previous, lookup=False, genres_csv=TAB, today=TODAY)
    by = {a["album"]: a for a in payload["albums"]}
    assert by["Souvlaki"]["genres"] == ["Alternative", "Electro"]
    assert by["Souvlaki"]["genres_source"] == "override"
    assert by["Souvlaki"]["subgenres"] == ["Shoegaze", "Dream Pop", "Ambient Pop"]
    assert by["Abbey Road"]["subgenres"] == ["Spoken Word"] and by["Abbey Road"]["genres"] == []
    tabs = {t["tab"]: t for t in payload["validation"]["tabs"]}
    assert tabs["Genres"] == {"tab": "Genres", "rows": 5, "status": "checked"}
    assert sum(i["tab"] == "Genres" for i in payload["validation"]["issues"]) == 3


def test_override_does_not_stick_once_the_row_is_gone():
    first = build_data.build(MASTER, lookup=False, genres_csv=TAB, today=TODAY)
    again = build_data.build(MASTER, previous=first, lookup=False, today=TODAY)
    souvlaki = next(a for a in again["albums"] if a["album"] == "Souvlaki")
    assert souvlaki["genres"] == [] and souvlaki["subgenres"] == []


def test_no_tab_changes_nothing():
    payload = build_data.build(MASTER, lookup=False, genres_csv=MASTER, today=TODAY)
    assert all(a["subgenres"] == [] for a in payload["albums"])
    assert {"tab": "Genres", "rows": 0, "status": "not set up"} in payload["validation"]["tabs"]
    assert validate.validate(MASTER, {}, TODAY)["tabs"][-1]["status"] == "not set up"


def test_cli_flag(tmp_path):
    (tmp_path / "m.csv").write_text(MASTER)
    (tmp_path / "g.csv").write_text(TAB)
    out = tmp_path / "out.json"
    assert build_data.main(["--csv", str(tmp_path / "m.csv"), "--genres-csv", str(tmp_path / "g.csv"),
                            "--out", str(out), "--no-genre-lookup"]) == 0
    import json
    assert json.loads(out.read_text())["albums"][0]["genres"] == ["Alternative", "Electro"]


def test_fetch_genre_tab_never_prints_the_url(monkeypatch, capsys):
    def fake(doc_id, gid=None, sheet=None):
        raise OSError("boom https://docs.google.com/secret-id")

    monkeypatch.setattr(build_data, "fetch_csv", fake)
    assert build_data.fetch_genre_tab("secret-id") is None
    assert "secret-id" not in capsys.readouterr().err
