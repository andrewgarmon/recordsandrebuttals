from dataclasses import replace
from datetime import date

import sheet_parser
import year_review

HEADER = "Date,Requester,Artist,Album,Release Year,Alice,Bob,Carol,Average,Median,Genre\n"

# Fictional bands. The club starts in April 2024; the last row is the upcoming pick, unscored.
SHEET = HEADER + """\
4/24/2024,Alice,Moss Parade,One,1970,80,70,60,,,Rock
11/1/2024,Bob,Moss Parade,Two,1980,90,90,100,,,Rock
1/8/2025,Carol,Tin Choir,Three,1990,50,70,90,,,Jazz
6/30/2025,Alice,Velvet Static,Four,2000,80,80,20,,,Rock
12/31/2025,Bob,Low Harbor,Five,2010,70,75,80,,,Pop
2/1/2026,Carol,Glass Orchard,Six,2020,,,,,,
"""


def data():
    d = sheet_parser.parse_csv(SHEET)
    # Lengths come from Deezer in a real build; One is an hour, Two half an hour.
    lengths = {1: 3600, 2: 1800}
    return replace(d, albums=[replace(a, duration=lengths.get(a.album_id), genres=(a.genre_names[:1])) for a in d.albums])


def test_years_are_calendar_years_of_heard_albums():
    # 2026 has only the unscored upcoming pick, so it isn't a year yet.
    assert year_review.years(data()) == [2024, 2025]


def test_a_year_counts_its_albums_hours_and_genres():
    y = year_review.review(data(), 2024, date(2026, 12, 7))
    assert (y["album_count"], y["review_count"], y["artist_count"]) == (2, 6, 1)
    assert (y["seconds"], y["timed_count"]) == (5400, 2)
    assert y["genre_count"] == 1 and y["top_genres"] == [{"genre": "Rock", "album_count": 2}]
    assert (y["oldest_release"], y["newest_release"]) == (1970, 1980)
    assert y["first_date"] == "2024-04-24" and not y["so_far"]
    assert y["perfect_count"] == 1
    assert y["best"][0] == 2 and y["worst"][0] == 1


def test_a_year_lists_its_own_takes_and_pickers():
    y = year_review.review(data(), 2025, date(2026, 12, 7))
    assert y["album_count"] == 3 and y["timed_count"] == 0
    # Carol's 20 on Four is the year's hottest take, against 80 from everyone else.
    assert (y["hot_takes"][0]["listener"], y["hot_takes"][0]["album_id"], y["hot_takes"][0]["delta"]) == ("Carol", 4, -60)
    assert y["most_divisive"][0] == 4
    # Only the year's picks count: Bob's Five, not his 2024 pick.
    bob = next(r for r in y["pickers"] if r["requester"] == "Bob")
    assert bob["picks"] == 1 and bob["avg_reception"] == 75


def test_the_current_year_is_so_far():
    reviews = year_review.year_reviews(data(), date(2025, 12, 31))
    assert [(y["year"], y["so_far"]) for y in reviews] == [(2025, True), (2024, False)]
