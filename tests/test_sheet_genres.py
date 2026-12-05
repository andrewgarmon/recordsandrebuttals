import json
from datetime import date

import pytest

import build_data
import genres
import sheet_genres
import sheet_parser

TODAY = date(2026, 12, 5)
# The Genre column can sit anywhere, even among the metadata before the scores.
MASTER = """\
Date,Requester,Artist,Album,Release Year,Genre,Alice,Bob,Average,Median
4/24/2024,Alice,Slowdive,Souvlaki,1993,"Shoegaze, Dream Pop",80,70,,
5/1/2024,Bob,Nas,Illmatic,1994,East Coast Hip Hop; Boom Bap,90,90,,
5/8/2024,Alice,The Beatles,Abbey Road,1969,,90,80,,
5/15/2024,Bob,Somebody,Odd Record,2001,Plunderphonics,70,70,,
5/22/2024,Alice,Anyone,Talking,2001,Spoken Word,70,70,,
"""
TREE = sheet_genres.parse_tree("""\
# comment
Rock
  Alternative Rock
    Shoegaze
Experimental = Alternative
  Plunderphonics
Hip Hop
  East Coast Hip Hop   # a regional scene
""")


def test_column_is_metadata_not_a_listener():
    data = sheet_parser.parse_csv(MASTER)
    assert data.listeners == ["Alice", "Bob"]
    assert data.albums[0].genre_names == ("Shoegaze", "Dream Pop")
    assert data.albums[1].genre_names == ("East Coast Hip Hop", "Boom Bap")
    assert data.albums[2].genre_names == ()


def test_column_among_the_scores():
    moved = MASTER.replace("Release Year,Genre,Alice,Bob,", "Release Year,Alice,Bob,Genre,").replace(
        '1993,"Shoegaze, Dream Pop",80,70,', '1993,80,70,"Shoegaze, Dream Pop",')
    data = sheet_parser.parse_csv(moved)
    assert data.listeners == ["Alice", "Bob"]
    assert data.albums[0].genre_names == ("Shoegaze", "Dream Pop")
    assert [r.score for r in data.reviews if r.album_id == 1] == [80, 70]


def test_other_header_spellings():
    data = sheet_parser.parse_csv(MASTER.replace(",Genre,", ",RYM genres,"))
    assert data.albums[0].genre_names == ("Shoegaze", "Dream Pop")


def test_placing_names():
    assert sheet_genres.site_genre("Shoegaze", TREE) == "Alternative"  # the rules
    assert sheet_genres.site_genre("hip hop", TREE) == "Rap/Hip Hop"  # a site genre's own name
    assert sheet_genres.site_genre("Plunderphonics", TREE) == "Alternative"  # its parent's pin
    assert sheet_genres.site_genre("Plunderphonics", sheet_genres.Tree()) is None
    assert sheet_genres.site_genre("Spoken Word", TREE) is None
    assert TREE.path("Shoegaze") == ["Rock", "Alternative Rock", "Shoegaze"]


def test_bad_trees():
    with pytest.raises(sheet_genres.TreeError, match="isn't one of the site's genres"):
        sheet_genres.parse_tree("Odd = Polka Fusion")
    with pytest.raises(sheet_genres.TreeError, match="listed twice"):
        sheet_genres.parse_tree("Rock\n  Pop\nPop")


def test_repo_tree_loads():
    tree = sheet_genres.load_tree()
    assert sheet_genres.site_genre("Regional Music", tree) == "World"


def test_build_uses_the_column(monkeypatch):
    monkeypatch.setattr(sheet_genres, "load_tree", lambda path=None: TREE)
    previous = {"albums": [{"artist": "Slowdive", "album": "Souvlaki", "genres": ["Rock"], "genres_source": "musicbrainz"}]}
    payload = build_data.build(MASTER, previous=previous, lookup=False, today=TODAY)
    by = {a["album"]: a for a in payload["albums"]}
    assert by["Souvlaki"]["genres"] == ["Alternative"] and by["Souvlaki"]["genres_source"] == "override"
    assert by["Souvlaki"]["subgenres"] == ["Shoegaze", "Dream Pop"]
    assert by["Illmatic"]["genres"] == ["Rap/Hip Hop"]
    assert by["Odd Record"]["genres"] == ["Alternative"]
    assert by["Talking"]["genres"] == [] and by["Talking"]["subgenres"] == ["Spoken Word"]  # unplaced: lookup decides
    assert payload["subgenre_paths"]["Shoegaze"] == ["Rock", "Alternative Rock", "Shoegaze"]
    assert "Dream Pop" not in payload["subgenre_paths"]  # not in the tree
    checks = [i for i in payload["validation"]["issues"] if i["column"] == "Genre"]
    assert [(i["row"], i["value"]) for i in checks] == [(6, "Spoken Word")]
    json.dumps(payload)


def test_clearing_a_cell_reverts_the_album():
    first = build_data.build(MASTER, lookup=False, today=TODAY)
    again = build_data.build(MASTER.replace('"Shoegaze, Dream Pop"', ""), previous=first, lookup=False, today=TODAY)
    souvlaki = next(a for a in again["albums"] if a["album"] == "Souvlaki")
    assert souvlaki["genres"] == [] and souvlaki["subgenres"] == []


def test_overrides_key_matches_the_lookup_key():
    data = sheet_parser.parse_csv(MASTER)
    assert genres.album_key("Slowdive", "Souvlaki") in sheet_genres.overrides(data, TREE)
