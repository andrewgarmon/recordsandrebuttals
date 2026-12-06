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


def test_build_uses_the_column(monkeypatch):
    monkeypatch.setattr(genre_tree, "load_tree", lambda path=None: TREE)
    previous = {"albums": [{"artist": "Slowdive", "album": "Souvlaki", "genre_tags": {"source": "deezer", "names": ["Rock"]}}]}
    payload = build_data.build(MASTER, previous=previous, lookup=False, today=TODAY)
    by = {a["album"]: a for a in payload["albums"]}
    # Shoegaze walks up to Alternative Rock; Dream Pop isn't in this tree, so the rules make it Pop.
    assert by["Souvlaki"]["genres"] == ["Alternative Rock", "Pop"] and by["Souvlaki"]["genres_source"] == "sheet"
    assert by["Souvlaki"]["subgenres"] == ["Shoegaze", "Dream Pop"]
    assert by["Souvlaki"]["genre_tags"] == {"source": "deezer", "names": ["Rock"]}  # kept for if the cell is cleared
    assert by["Illmatic"]["genres"] == ["Hip Hop"]
    assert by["Odd Record"]["genres"] == ["Experimental"]
    assert by["Talking"]["genres"] == ["Spoken Word"]  # not in this tree: the rules place it
    assert payload["subgenre_paths"]["Shoegaze"] == ["Rock", "Alternative Rock", "Shoegaze"]
    assert "Dream Pop" not in payload["subgenre_paths"]  # not in the tree
    checks = {(i["row"], i["value"]): i["problem"] for i in payload["validation"]["issues"] if i["column"] == "Genre"}
    assert set(checks) == {(2, "Dream Pop"), (3, "Boom Bap"), (6, "Spoken Word")}
    assert "rough rules put it in Spoken Word" in checks[(6, "Spoken Word")]
    json.dumps(payload)


def test_clearing_a_cell_reverts_the_album():
    first = build_data.build(MASTER, lookup=False, today=TODAY)
    again = build_data.build(MASTER.replace('"Shoegaze, Dream Pop"', ""), previous=first, lookup=False, today=TODAY)
    souvlaki = next(a for a in again["albums"] if a["album"] == "Souvlaki")
    assert souvlaki["genres"] == [] and souvlaki["subgenres"] == []


def test_subgenres_use_the_trees_spelling_and_skip_top_levels():
    data = sheet_parser.parse_csv(MASTER.replace('"Shoegaze, Dream Pop"', '"shoe-gaze, Alternative Rock, rock"'))
    out = sheet_genres.attach_subgenres(data, TREE)
    assert out.albums[0].subgenres == ("Shoegaze",)
    assert sheet_genres.not_in_tree(("Shoegaze", "Plunderphonic Pop", "rap/hip hop"), TREE) == ["Plunderphonic Pop"]
