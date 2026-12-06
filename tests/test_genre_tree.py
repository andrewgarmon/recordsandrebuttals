import json

import pytest

import genre_tree

TREE = genre_tree.parse_tree("""\
# A comment, and blank lines, are skipped.

Rock
  [[Alternative Rock]] | Alternative | Alt-Rock
    [[Indie Rock]]
      Slacker Rock
    Britpop
  Pop Rock
    Jangle Pop
Pop
  Pop Rock
Punk
  Punk Rock
    Ska Punk
Reggae
  Ska
    Ska Punk
""")


def test_walks_up_to_the_first_top_level():
    assert TREE.tops("Slacker Rock") == ["Indie Rock"]
    assert TREE.tops("Britpop") == ["Alternative Rock"]
    assert TREE.tops("Indie Rock") == ["Indie Rock"]
    assert TREE.tops("Rock") == ["Rock"]  # a root is a top level, brackets or not
    assert TREE.tops("Polka") == []


def test_two_parents_give_two_top_levels():
    assert TREE.tops("Ska Punk") == ["Punk", "Reggae"]
    assert TREE.tops("Jangle Pop") == ["Rock", "Pop"]


def test_spellings_and_case_spaces_hyphens_match():
    assert TREE.tops("alternative") == ["Alternative Rock"]
    assert TREE.tops("ALT ROCK") == ["Alternative Rock"]
    assert TREE.tops("slacker-rock") == ["Indie Rock"]
    assert TREE.name("britpop") == "Britpop"


def test_unbracketing_folds_into_the_parent():
    tree = genre_tree.parse_tree("Rock\n  [[Alternative Rock]]\n    Indie Rock\n      Slacker Rock\n")
    assert tree.tops("Slacker Rock") == ["Alternative Rock"]
    tree = genre_tree.parse_tree("Rock\n  Alternative Rock\n    Indie Rock\n      Slacker Rock\n")
    assert tree.tops("Slacker Rock") == ["Rock"]


def test_top_levels_paths_and_places():
    assert TREE.top_levels() == ["Rock", "Alternative Rock", "Indie Rock", "Pop", "Punk", "Reggae"]
    assert TREE.path("Slacker Rock") == ["Rock", "Alternative Rock", "Indie Rock", "Slacker Rock"]
    places = TREE.places()
    assert places["altrock"] == ["Alternative Rock"] and places["skapunk"] == ["Punk", "Reggae"]
    json.dumps(places)


@pytest.mark.parametrize("text, problem", [
    ("Rock\n  [[Indie Rock\n", "can't read"),
    ("Rock | \n", "can't read"),
    ("Rock\nPop | Rock\n", "another genre's name or spelling"),
    ("Pop | Rock\nRock\n", "another genre's spelling"),
])
def test_bad_trees(text, problem):
    with pytest.raises(genre_tree.TreeError, match=problem):
        genre_tree.parse_tree(text)


def test_repo_tree():
    tree = genre_tree.load_tree()
    assert {"Rock", "Alternative Rock", "Indie Rock", "Punk", "Hip Hop", "Metal", "Pop", "R&B / Soul / Funk"} <= set(tree.top_levels())
    assert tree.tops("Shoegaze") == ["Alternative Rock"]
    assert tree.tops("Post-Punk Revival") == ["Indie Rock", "Punk"]
    assert tree.tops("Boom Bap") == ["Hip Hop"]
