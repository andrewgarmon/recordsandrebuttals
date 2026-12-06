import json
from datetime import date

import pytest

import build_data


def test_build_from_csv(tmp_path, raw_csv):
    src = tmp_path / "sheet.csv"
    src.write_text(raw_csv, encoding="utf-8")
    out = tmp_path / "club-data.json"
    assert build_data.main(["--csv", str(src), "--out", str(out), "--no-genre-lookup"]) == 0
    payload = json.loads(out.read_text())
    assert payload["overview"]["album_count"] == 4
    assert payload["generated_at"].endswith("+00:00")


def test_refuses_to_write_empty_data(tmp_path):
    src = tmp_path / "sheet.csv"
    src.write_text("Date,Artist,Album,Alice,Average\n", encoding="utf-8")
    out = tmp_path / "club-data.json"
    assert build_data.main(["--csv", str(src), "--out", str(out), "--no-genre-lookup"]) == 1
    assert not out.exists()


def test_rejects_non_sheet_response(tmp_path):
    # e.g. a Google sign-in page if the sheet stops being link-shared
    src = tmp_path / "sheet.csv"
    src.write_text("<html><body>Sign in</body></html>", encoding="utf-8")
    with pytest.raises(Exception):
        build_data.main(["--csv", str(src), "--out", str(tmp_path / "x.json"), "--no-genre-lookup"])


def test_needs_a_source(monkeypatch):
    monkeypatch.delenv("SHEETS_DOC_ID", raising=False)
    with pytest.raises(SystemExit):
        build_data.main([])


def test_reuses_lookups_from_previous_build(tmp_path, raw_csv, monkeypatch):
    import genres

    monkeypatch.setattr(genres, "http_get_json", lambda url: pytest.fail(f"network call: {url}"))
    monkeypatch.setattr(genres, "OVERRIDES_PATH", tmp_path / "none.json")
    # Matches and Deezer values are reused; only the one ListenBrainz request goes out.
    posts = []
    monkeypatch.setattr(genres, "http_post_json", lambda url, body: posts.append(body) or [
        {"release_group_mbid": "rg-1", "total_user_count": 5000}, {"release_group_mbid": "rg-4", "total_user_count": 9000},
    ])
    src = tmp_path / "sheet.csv"
    src.write_text(raw_csv, encoding="utf-8")
    prev = tmp_path / "prev.json"
    TODAY = date.today().isoformat()

    def row(artist, album, genre, rg, deezer):
        return {
            "artist": artist, "album": album, "genre_tags": {"source": "deezer", "names": genre}, "fans": 10, "world_checked": TODAY,
            "popularity_sources": {
                "listenbrainz": {"value": None, "checked": TODAY, "release_groups": [rg]},
                "deezer": {"value": deezer, "checked": TODAY},
            },
        }

    rows = [
        row("The Beatles", "Abbey Road", ["Rock"], "rg-1", 800_000),
        row("The Rolling Stones", "Let It Bleed", ["Rock"], "rg-2", 600_000),
        row("Led Zeppelin", "IV", ["Rock", "Hard Rock"], "rg-3", None),
        # ListenBrainz in the old top-level fields (before popularity had
        # sources): its match carries over.
        {"artist": "Radiohead", "album": "OK Computer", "fans": 10,
         "genre_tags": {"source": "musicbrainz", "album": [["alternative rock", 9], ["art rock", 6]], "artist": None},
         "world_checked": TODAY, "listeners": 1, "listeners_checked": TODAY, "release_groups": ["rg-4"],
         "popularity_sources": {"deezer": {"value": 700_000, "checked": TODAY}}},
    ]
    # Deezer spellings (for the sheet check) are reused too.
    spelled = {genres.album_key(r["artist"], r["album"]): {"artist": r["artist"], "album": r["album"], "tracks": [], "checked": TODAY}
               for r in rows}
    prev.write_text(json.dumps({"albums": rows, "spelling": spelled}))
    out, scale_out, places_out = tmp_path / "club-data.json", tmp_path / "scale.json", tmp_path / "places.json"
    assert build_data.main(["--csv", str(src), "--out", str(out), "--scale-out", str(scale_out),
                            "--places-out", str(places_out), "--previous", str(prev)]) == 0
    payload = json.loads(out.read_text())
    # Placed afresh from the raw genres kept in the last build: no lookups.
    assert [a["genre"] for a in payload["albums"]] == ["Rock", "Rock", "Rock", "Alternative Rock"]
    assert payload["albums"][3]["genres"] == ["Alternative Rock", "Rock"]
    assert payload["albums"][3]["genre_tags"]["album"][0] == ["alternative rock", 9]  # kept for the next build
    assert json.loads(places_out.read_text())["indierock"] == ["Indie Rock"]
    assert payload["genres"]["chart_genres"] == ["Rock", "Other"]
    assert [a["fans"] for a in payload["albums"]] == [10, 10, 10, 10]
    assert posts == [{"release_group_mbids": ["rg-1", "rg-2", "rg-3", "rg-4"]}]
    lb = [a["popularity_sources"]["listenbrainz"]["value"] for a in payload["albums"]]
    assert lb == [5000, None, None, 9000]
    pops = [a["popularity"] for a in payload["albums"]]
    assert pops[2] is None and pops[0] > pops[1]  # Led Zeppelin IV: no source knows it
    assert [s["name"] for s in payload["popularity_sources"]] == ["listenbrainz", "deezer"]
    assert json.loads(scale_out.read_text()) == payload["popularity_scale"]
    assert payload["popularity_scale"]["sources"] == {"listenbrainz": [5000, 9000], "deezer": [600_000, 700_000, 800_000]}


def test_missing_previous_build_is_fine(tmp_path, raw_csv):
    src = tmp_path / "sheet.csv"
    src.write_text(raw_csv, encoding="utf-8")
    out = tmp_path / "club-data.json"
    args = ["--csv", str(src), "--out", str(out), "--previous", str(tmp_path / "nope.json"), "--no-genre-lookup"]
    assert build_data.main(args) == 0
