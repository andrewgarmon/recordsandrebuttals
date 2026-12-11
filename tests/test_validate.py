from datetime import date

import build_data
import validate

TODAY = date(2026, 12, 5)
HEADER = "Date,Requester,Artist,Album,Release Year,Genre,Alice,Bob,Carol,Average,Median,Favorite,Alice,Bob,Carol\n"


def sheet(*rows, genre="Rock"):
    """The rows under HEADER, each given ``genre`` in the Genre column (after Release Year)."""
    return HEADER + "".join(",".join(r.split(",")[:5] + [genre] + r.split(",")[5:]) + "\n" for r in rows)


GOOD = [f"{m}/1/2024,Alice,Artist {m},Album {m},1990,80,80,80,80,80,,Song,Song,Song" for m in range(4, 10)]


def problems(result, tab="master tab", category=None):
    """(row, column, problem) of each issue; missing track picks only when asked for."""
    return {(i["row"], i["column"], i["problem"].split(":")[0].split(" (")[0]) for i in result["issues"]
            if i["tab"] == tab and (i["category"] == category if category else i["category"] != "tracks")}


def test_clean_sheet_has_no_issues():
    out = validate.validate(sheet(*GOOD), {}, TODAY)
    assert out["issues"] == []
    assert validate.validate(sheet(*GOOD, genre=""), {}, TODAY)["issues"][0]["category"] == "genres"
    assert out["tabs"][0] == {"tab": "master tab", "rows": 6, "status": "checked"}


def test_master_checks():
    rows = GOOD + [
        "10/1/2024,Alise,Artist X,Album X,1990,8O,80,80,80,80,,,,",  # 8: requester typo, score not a number
        "7/3/2025,Bob,Artist Y,Album Y,2030,80,180,80,,,,,,",  # 9: out of order, released later, off the scale
        "10/15/2024,,Artist Z,Album Z,,80,,8,,,,,Song,",  # 10: no requester or year, track with no score (a low 8 is fine)
        "10/22/2024,Carol,Artist 4,Album 4,1990,80,80,80,70,,,,,",  # 11: duplicate of row 2, average off
        "10/29/2024,Carol,,No Artist,1990,80,80,80,,,,,,",  # 12: no artist
        "bad date,Carol,Artist W,Album W,1990,80,80,80,,,,,,",  # 13: unreadable date
        "1/1/2029,Carol,Artist V,Album V,1990,,,,,,,,,",  # 14: years away
    ]
    got = problems(validate.validate(sheet(*rows), {}, TODAY))
    assert got == {
        (8, "Requester", "Looks like Alice"),
        (8, "Alice", "Score isn't a number"),
        (9, "Date", "Out of order"),
        (9, "Release Year", "After the date we heard it"),
        (9, "Bob", "Off the 0–100 scale"),
        (10, "Requester", "No requester"),
        (10, "Release Year", "No release year"),
        (10, "Bob", "Track picked but no score"),
        (11, "Album", "Same album as row 2"),
        (11, "Average", "Says 70, but the scores average 80.0"),
        (12, "Artist", "No artist, so this row is left out of the stats"),
        (13, "Date", "Not a date the site can read"),
        (14, "Date", "More than two months away"),
    }


def test_duplicates_ignore_accents():
    rows = GOOD + ["10/1/2024,Bob,Artíst 4,Álbum 4,1990,80,80,80,80,80,,Song,Song,Song"]
    assert (8, "Album", "Same album as row 2") in problems(validate.validate(sheet(*rows), {}, TODAY))


def test_group_picks_are_fine():
    out = validate.validate(sheet(*GOOD, "10/1/2024,GROUP,Artist G,Album G,1990,80,80,80,80,80,,Song,Song,Song"), {}, TODAY)
    assert out["issues"] == []


def test_copy_checks():
    master = sheet(*GOOD, "4/30/2025,Bob,Artist L,Album L,1990,80,80,,80,80,,,,")
    copy = sheet(
        "4/1/2024,Alice,Artist 4,Album 4,1990,80,30,80,,,,,,",  # Bob 80 -> 30
        "5/1/2024,Alice,Artist 5,Album 5,1990,80,x,,,,,,,",  # Bob not a number; Carol scored on the master after the copy (fine)
        "6/1/2024,Alice,Artist 6,Album 6,1990,80,80,80,,,,,,",
        "7/1/2024,Alice,Someone,Else,1990,80,80,80,,,,,,",  # matches nothing
        "8/1/2025,Alice,Artist 8,Album 8,1990,80,80,80,,,,,,",  # dated after the anniversary
        "9/1/2024,Alice,Artist 9,Album 9,1990,80,80,80,,,,,,",
        "4/30/2025,Bob,Artist L,Album L,1990,80,80,75,,,,,,",  # Carol scored only in the copy
    )
    out = validate.validate(master, {"Albums 24-25": copy}, TODAY)
    assert problems(out, "Albums 24-25") == {
        (2, "Bob", "Changed from 80 to 30"),
        (3, "Bob", "Score isn't a number"),
        (5, "Album", "Matches no album on the master tab, so its scores aren't counted"),
        (6, "Date", "Dated after the anniversary this copy was made at"),
        (8, "Carol", "Scored here but not on the master tab, where first scores go"),
    }
    assert [t["status"] for t in out["tabs"]] == ["checked", "checked", "not found"]


def test_wrong_tab_is_reported():
    master = sheet(*GOOD, "4/30/2025,Bob,Artist L,Album L,1990,80,80,80,80,80,,,,")
    late = sheet(*[f"11/{d}/2026,Bob,A{d},B{d},1990,80,80,80,,,,,," for d in range(1, 6)])
    out = validate.validate(master, {"Albums 24-25": late}, TODAY)
    assert out["tabs"][1]["status"] == "skipped"
    assert any("Not used for revisits" in i["problem"] for i in out["issues"])


def test_unreadable_copy():
    out = validate.validate(sheet(*GOOD), {"Albums 24-25": "nothing,here\n1,2\n"}, date(2025, 6, 1))
    assert out["tabs"][1]["status"] == "unreadable"


def test_payload_carries_validation(raw_csv):
    payload = build_data.build(raw_csv, lookup=False, today=TODAY)
    assert payload["validation"]["tabs"][0]["tab"] == "master tab"


def test_a_stray_date_flags_only_its_own_row():
    rows = GOOD + ["7/3/2025,Bob,Artist Y,Album Y,1990,80,80,80,80,80,,,,", "10/15/2024,Bob,Artist Z,Album Z,1990,80,80,80,80,80,,,,"]
    got = problems(validate.validate(sheet(*rows), {}, TODAY))
    assert got == {(8, "Date", "Out of order")}


def test_genre_checks():
    rows = GOOD[:2]
    assert problems(validate.validate(sheet(*rows, genre='"Indie Rock, Bogus Core"'), {}, TODAY)) == {
        (2, "Genre", "Not in the genre tree, so it's left out"),
        (3, "Genre", "Not in the genre tree, so it's left out"),
    }
    assert problems(validate.validate(sheet(*rows, genre=""), {}, TODAY)) == {
        (2, "Genre", "No genre, so the album is left out of genre stats and predictions"),
        (3, "Genre", "No genre, so the album is left out of genre stats and predictions"),
    }
    no_column = HEADER.replace("Genre,", "") + "".join(r + "\n" for r in rows)
    assert problems(validate.validate(no_column, {}, TODAY)) == {(None, "Genre", "No Genre column, so no album has a genre")}


def test_scores_need_their_track_picks():
    rows = [GOOD[0], "5/1/2024,Bob,Artist B,Album B,1990,80,,80,80,80,,Song,,", "6/1/2024,Bob,Artist C,Album C,1990,,,,,,,,,"]
    out = validate.validate(sheet(*rows), {}, TODAY)
    # Carol scored without a favorite; Bob left no score, so nothing's owed; the empty row is the upcoming pick.
    assert problems(out, category="tracks") == {(3, "Carol", "Scored but no favorite track")}
    assert {i["category"] for i in out["issues"]} == {"tracks"}


def test_a_perfect_score_needs_no_least_favorite():
    header = HEADER.rstrip("\n") + ",Worst,Alice,Bob,Carol\n"
    row = "4/1/2024,Alice,Artist A,Album A,1990,Rock,100,90,80,90,90,,Song,Song,Song,,,,"
    out = validate.validate(header + row + "\n", {}, TODAY)
    # Alice gave 100, so her blank least favorite is fine; Bob and Carol owe one.
    assert problems(out, category="tracks") == {(2, "Bob", "Scored but no least favorite track"), (2, "Carol", "Scored but no least favorite track")}


def test_albums_without_a_spotify_link_are_listed(monkeypatch):
    import lookups

    links = {lookups.album_key("Artist 4", "Album 4"): None,  # MusicBrainz has no link from any service
             lookups.album_key("Artist 5", "Album 5"): {"service": "YouTube", "url": "https://music.youtube.com/playlist?list=x"},
             lookups.album_key("Artist 3", "Album 3"): {"service": "Spotify", "url": "https://open.spotify.com/album/" + "A" * 22}}
    # Artist 6 isn't in it: not looked up yet, so not listed.
    out = validate.validate(sheet(*GOOD), {}, TODAY, listen=links)
    found = [(i["album"], i["problem"]) for i in out["issues"] if i["category"] == "links"]
    assert [a for a, _ in found] == ["Artist 4 – Album 4", "Artist 5 – Album 5"]
    assert "YouTube instead" in found[1][1]
    # An album known not to be on Spotify isn't listed.
    monkeypatch.setattr(validate, "NOT_ON_SPOTIFY", {lookups.album_key("Artist 5", "Album 5")})
    out = validate.validate(sheet(*GOOD), {}, TODAY, listen=links)
    assert [i["album"] for i in out["issues"] if i["category"] == "links"] == ["Artist 4 – Album 4"]
    assert validate.validate(sheet(*GOOD), {}, TODAY)["issues"] == []
