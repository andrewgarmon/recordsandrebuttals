import json
from datetime import date

import pytest

import build_data
import genre_tree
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
TREE = genre_tree.parse_tree("""\
# comment
Rock
  [[Alternative Rock]]
    Shoegaze
Experimental
  Plunderphonics
Hip Hop | Rap/Hip Hop
  East Coast Hip Hop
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


def test_build_uses_the_column_and_nothing_else(monkeypatch):
    monkeypatch.setattr(genre_tree, "load_tree", lambda path=None: TREE)
    payload = build_data.build(MASTER, lookup=False, today=TODAY)
    by = {a["album"]: a for a in payload["albums"]}
    # Shoegaze walks up to Alternative Rock; Dream Pop isn't in this tree, so it's left out.
    assert by["Souvlaki"]["genres"] == ["Alternative Rock"]
    assert by["Souvlaki"]["subgenres"] == ["Shoegaze", "Dream Pop"]
    assert by["Illmatic"]["genres"] == ["Hip Hop"]
    assert by["Odd Record"]["genres"] == ["Experimental"]
    assert by["Abbey Road"]["genres"] == [] and by["Talking"]["genres"] == []  # empty cell; not in the tree
    assert "genres_source" not in by["Souvlaki"] and "genre_tags" not in by["Souvlaki"]
    assert payload["subgenre_paths"]["Shoegaze"] == ["Rock", "Alternative Rock", "Shoegaze"]
    assert "Dream Pop" not in payload["subgenre_paths"]  # not in the tree
    issues = {(i["row"], i["value"]): i for i in payload["validation"]["issues"] if i["column"] == "Genre"}
    assert set(issues) == {(2, "Dream Pop"), (3, "Boom Bap"), (4, ""), (6, "Spoken Word")}
    assert all(i["kind"] == "fix" for i in issues.values())
    assert issues[(4, "")]["problem"].startswith("No genre")
    assert "Not in pipeline/genre_tree.txt" in issues[(6, "Spoken Word")]["problem"]
    json.dumps(payload)


def test_at_most_three_genres_primary_first():
    tree = genre_tree.parse_tree("A\n  a1\nB\nC\nD\n")
    assert sheet_genres.album_genres(("a1", "B", "A", "C", "D"), tree) == ("A", "B", "C")


def test_subgenres_use_the_trees_spelling_and_skip_top_levels():
    data = sheet_parser.parse_csv(MASTER.replace('"Shoegaze, Dream Pop"', '"shoe-gaze, Alternative Rock, rock"'))
    out = sheet_genres.attach_genres(data, TREE)
    assert out.albums[0].subgenres == ("Shoegaze",)
    assert out.albums[0].genres == ("Alternative Rock", "Rock")
    assert sheet_genres.not_in_tree(("Shoegaze", "Plunderphonic Pop", "rap/hip hop"), TREE) == ["Plunderphonic Pop"]
