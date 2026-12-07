from pytest import approx

import genre_pages
import genre_tree
from analytics import album_stats
from sheet_genres import attach_genres
from sheet_parser import Album, ClubData, Review

TREE = genre_tree.parse_tree("""\
Rock
  [[Alternative Rock]]
    Shoegaze
    Britpop
  Pop Rock
Pop
  @Pop Rock
  Dream Pop
R&B / Soul / Funk
""")


def club():
    # Fictional bands. X picks 1 and 4; Y picks the rest.
    albums = [
        Album(1, "Paper Lantern Club", "Low Tide", "X", genre_names=("Shoegaze", "Dream Pop")),
        Album(2, "The Velvet Moths", "Glass", "Y", genre_names=("Britpop",)),
        Album(3, "Cinder Choir", "Ash", "Y", genre_names=("Pop Rock",)),
        Album(4, "Moonlit Static", "Haze", "X", genre_names=("Shoegaze",)),
        Album(5, "Upcoming Band", "Not Yet", "Y", genre_names=("Polka", "Shoegaze")),  # unscored
    ]
    scores = {1: {"X": 90, "Y": 60, "Z": 80}, 2: {"X": 70, "Y": 80, "Z": 70}, 3: {"X": 60, "Z": 90}, 4: {"Y": 70, "Z": 85}}
    reviews = [Review(a, l, s) for a, by in scores.items() for l, s in by.items()]
    return attach_genres(ClubData(albums, reviews, ["X", "Y", "Z"]), TREE)


def pages():
    data = club()
    return genre_pages.genre_pages(data, TREE, album_stats(data))


def test_an_album_counts_on_every_genre_it_names_and_everything_above():
    p = pages()
    assert set(p) == {"rock", "alternative-rock", "shoegaze", "britpop", "pop-rock", "pop", "dream-pop"}
    assert p["shoegaze"]["album_ids"] == [1, 4]  # the unscored album doesn't count
    assert p["dream-pop"]["album_ids"] == [1]  # a second-listed genre counts too
    assert p["rock"]["album_ids"] == [1, 2, 3, 4]
    assert p["pop"]["album_ids"] == [1, 3]  # through Dream Pop and Pop Rock's second parent


def test_tree_neighbors_are_only_genres_with_pages():
    p = pages()
    assert p["rock"]["parents"] == [] and p["rock"]["children"] == ["Alternative Rock", "Pop Rock"]
    assert p["alternative-rock"]["children"] == ["Shoegaze", "Britpop"]  # most albums first
    assert p["pop-rock"]["parents"] == ["Rock", "Pop"]
    assert p["shoegaze"]["path"] == ["Rock", "Alternative Rock", "Shoegaze"]


def test_best_worst_first_latest():
    s = pages()["shoegaze"]
    assert s["best"] == [4] and s["worst"] == [1]  # 77.5 vs 76.7
    assert (s["first"], s["latest"]) == (1, 4)
    assert s["mean"] == approx((230 / 3 + 155 / 2) / 2)


def test_leans_count_own_picks():
    t = pages()["shoegaze"]["tastes"]
    # X picked both Shoegaze albums and scored one (90); X's usual is 90, 70, 60.
    assert t["X"] == {"avg": 90, "n": 1, "lean": approx(90 - 220 / 3)}
    # Y scored Shoegaze 60 and 70 against a usual of 60, 80, 70 (own picks included).
    assert t["Y"] == {"avg": 65, "n": 2, "lean": approx(-5)}
    # Z picked nothing: usual is the mean of all four.
    assert t["Z"]["avg"] == approx(82.5) and t["Z"]["lean"] == approx(82.5 - 81.25)


def test_slugs():
    assert genre_pages.genre_slug("R&B / Soul / Funk") == "r-and-b-soul-funk"
    assert genre_pages.genre_slug("Música Popular Brasileira") == "musica-popular-brasileira"
