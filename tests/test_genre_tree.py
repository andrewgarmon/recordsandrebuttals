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
  @Pop Rock
Punk
  Punk Rock
    Ska Punk
Reggae
  Ska
    @ska punk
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


def test_a_pointer_can_come_before_the_definition_and_uses_any_spelling():
    tree = genre_tree.parse_tree("Pop\n  @poprock\nRock\n  [[Pop Rock]] | Pop/Rock\n    Jangle Pop\n")
    assert tree.tops("Jangle Pop") == ["Pop Rock"]
    # Its own line's parent comes first, then the pointers'.
    assert [tree.genres[p].name for p in tree.genres[tree.find("Pop Rock")].parents] == ["Rock", "Pop"]
    assert tree.path("Jangle Pop") == ["Rock", "Pop Rock", "Jangle Pop"]  # through its own line


def test_weights_split_evenly_at_each_fork():
    tree = genre_tree.parse_tree("Rock\n  [[Alternative Rock]]\n    Britpop\n  Pop Rock\n    @Britpop\nPop\n  @Pop Rock\n")
    assert tree.weights("Pop Rock") == {"Rock": 0.5, "Pop": 0.5}
    assert tree.weights("Britpop") == {"Alternative Rock": 0.5, "Rock": 0.25, "Pop": 0.25}
    assert tree.weights("Rock") == {"Rock": 1.0} and tree.weights("Polka") == {}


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
    assert places["altrock"] == {"Alternative Rock": 1.0} and places["skapunk"] == {"Punk": 0.5, "Reggae": 0.5}
    json.dumps(places)


@pytest.mark.parametrize("text, problem", [
    ("Rock\n  [[Indie Rock\n", "can't read"),
    ("Rock | \n", "can't read"),
    ("Rock\nPop | Rock\n", "another genre's name or spelling"),
    ("Pop | Rock\nRock\n", "another genre's spelling"),
    # Each genre is written once; a second parent is an @ pointer.
    ("Rock\n  Pop Rock\nPop\n  Pop Rock\n", 'already on line 2; write "@Pop Rock"'),
    ("Rock\n  @Polka\n", "isn't defined anywhere"),
    ("@Rock\n", "needs to sit under a genre"),
    ("Rock\nPop\n  @Rock | Rok\n", "an @ pointer is just a name"),
    ("Rock\n  @[[Pop]]\nPop\n", "an @ pointer is just a name"),
    ("Rock\nPop\n  @Rock\n    Jangle Pop\n", "nothing can go under an @ pointer"),
    ("Rock\n  @Rock\n", "sits under itself"),
])
def test_bad_trees(text, problem):
    with pytest.raises(genre_tree.TreeError, match=problem):
        genre_tree.parse_tree(text)


def test_repo_tree():
    tree = genre_tree.load_tree()
    assert {"Rock", "Alternative Rock", "Indie Rock", "Punk / Post-Punk / Hardcore", "Hip Hop", "Metal", "Pop", "R&B / Soul / Funk"} <= set(tree.top_levels())
    assert tree.tops("Slacker Rock") == ["Indie Rock"]
    assert tree.weights("Pop Rock") == {"Pop": 0.5, "Rock": 0.5}


def test_ancestors_follow_every_parent_nearest_first():
    assert TREE.ancestors("Slacker Rock") == ["Slacker Rock", "Indie Rock", "Alternative Rock", "Rock"]
    assert TREE.ancestors("jangle pop") == ["Jangle Pop", "Pop Rock", "Rock", "Pop"]
    assert TREE.ancestors("Ska Punk") == ["Ska Punk", "Punk Rock", "Ska", "Punk", "Reggae"]
    assert TREE.ancestors("Polka") == []
    assert TREE.parents("Pop Rock") == ["Rock", "Pop"] and TREE.parents("Rock") == [] and TREE.parents("Polka") == []
