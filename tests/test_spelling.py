from datetime import date

import sheet_parser
import spelling
import validate

SEARCH = {
    "data": [
        {"id": 9, "title": "Something Else", "artist": {"name": "Nobody"}},
        {"id": 7, "title": "Houses of the Holy (Remaster)", "artist": {"name": "Led Zeppelin"}},
    ]
}
TRACKS = {"data": [{"title": "The Rain Song (Remaster)"}, {"title": "D'yer Mak'er"}, {"title": "The Ocean / Outro"}]}


def fake_get(url):
    if "search/album" in url:
        return SEARCH
    assert url.startswith("https://api.deezer.com/album/7/tracks")
    return TRACKS


def test_names():
    assert spelling.key("The Beatles") == spelling.key("beatles")
    assert spelling.key("Maná") == spelling.key("Mana")
    assert spelling.key("Simon & Garfunkel") == spelling.key("Simon and Garfunkel")
    assert spelling.bare("Ram (Remastered)") == "ram"
    assert spelling.bare("(pronounced 'lĕh-'nérd)") == spelling.key("pronounced lehnerd")
    assert spelling.same_name("Paul & Linda McCartney", "Paul McCartney")
    assert not spelling.same_name("Led Zepplin", "Led Zeppelin")
    assert spelling.plain_title("Eleanor Rigby (Remastered 2009)") == "Eleanor Rigby"
    assert spelling.plain_title("Revelation (Mother Earth)") == "Revelation (Mother Earth)"


def test_lookup_picks_the_album_and_its_tracks():
    got = spelling.lookup("Led Zepplin", "Houses of The Holy", fake_get)
    assert got == {"artist": "Led Zeppelin", "album": "Houses of the Holy (Remaster)",
                   "tracks": ["The Rain Song (Remaster)", "D'yer Mak'er", "The Ocean / Outro"]}
    assert spelling.lookup("Someone", "Unknown", lambda url: {"data": []}) == {"artist": None, "album": None, "tracks": []}


def test_spellings_reuse_the_cache_and_retry_misses():
    data = sheet_parser.ClubData(albums=[sheet_parser.Album(1, "Led Zepplin", "Houses of The Holy")])
    k = "led zepplin|houses of the holy"
    calls = []

    def get(url):
        calls.append(url)
        return fake_get(url)

    out = spelling.spellings(data, get_json=get, today=date(2026, 12, 5), pause=lambda s: None)
    k = next(iter(out))
    assert out[k]["artist"] == "Led Zeppelin" and out[k]["checked"] == "2026-12-05"
    calls.clear()
    assert spelling.spellings(data, cache=out, get_json=get, today=date(2027, 6, 1), pause=lambda s: None) == out
    assert calls == []
    miss = {k: {"artist": None, "album": None, "tracks": [], "checked": "2026-10-01"}}
    assert spelling.spellings(data, cache=miss, get_json=get, today=date(2026, 12, 5), pause=lambda s: None)[k]["artist"] == "Led Zeppelin"
    # Offline builds keep what's cached and look nothing up.
    assert spelling.spellings(data, cache=miss, get_json=None, today=date(2026, 12, 5)) == miss
    assert spelling.cache_from_payload({"spelling": miss}) == miss


def test_spellings_survive_a_failing_source(capsys):
    data = sheet_parser.ClubData(albums=[sheet_parser.Album(1, "A", "B")])

    def boom(url):
        raise OSError("down https://api.deezer.com")

    assert spelling.spellings(data, get_json=boom, today=date(2026, 12, 5)) == {}
    assert "deezer.com" not in capsys.readouterr().err


HEADER = "Date,Requester,Artist,Album,Release Year,Genre,Alice,Bob,Average,Median,Favorite,Alice,Bob,Worst,Alice,Bob\n"


def test_sheet_check_flags_misspellings():
    sheet = HEADER + "4/1/2024,Alice,Led Zepplin,Houses of The Holy,1973,Hard Rock,80,80,80,80,,The Rain Sung,Dyer Maker,,The Ocean,The Ocean Outro\n"
    entry = {"artist": "Led Zeppelin", "album": "Houses of the Holy (Remaster)",
             "tracks": ["The Rain Song (Remaster)", "D'yer Mak'er", "The Ocean / Outro"], "checked": "2026-12-05"}
    import lookups

    out = validate.validate(sheet, {}, date(2026, 12, 5), {lookups.album_key("Led Zepplin", "Houses of The Holy"): entry})
    got = {(i["column"], i["problem"]) for i in out["issues"]}
    assert got == {
        ("Artist", "Deezer spells it “Led Zeppelin”"),
        ("Alice", "Track looks like “The Rain Song” on Deezer"),
    }
