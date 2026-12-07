import json
from datetime import date

import pytest

import build_data


def test_build_from_csv(tmp_path, raw_csv):
    src = tmp_path / "sheet.csv"
    src.write_text(raw_csv, encoding="utf-8")
    out = tmp_path / "club-data.json"
    assert build_data.main(["--csv", str(src), "--out", str(out), "--no-lookup"]) == 0
    payload = json.loads(out.read_text())
    assert payload["overview"]["album_count"] == 4
    assert payload["generated_at"].endswith("+00:00")


def test_refuses_to_write_empty_data(tmp_path):
    src = tmp_path / "sheet.csv"
    src.write_text("Date,Artist,Album,Alice,Average\n", encoding="utf-8")
    out = tmp_path / "club-data.json"
    assert build_data.main(["--csv", str(src), "--out", str(out), "--no-lookup"]) == 1
    assert not out.exists()


def test_rejects_non_sheet_response(tmp_path):
    # e.g. a Google sign-in page if the sheet stops being link-shared
    src = tmp_path / "sheet.csv"
    src.write_text("<html><body>Sign in</body></html>", encoding="utf-8")
    with pytest.raises(Exception):
        build_data.main(["--csv", str(src), "--out", str(tmp_path / "x.json"), "--no-lookup"])


def test_needs_a_source(monkeypatch):
    monkeypatch.delenv("SHEETS_DOC_ID", raising=False)
    with pytest.raises(SystemExit):
        build_data.main([])


def test_reuses_lookups_from_previous_build(tmp_path, raw_csv, monkeypatch):
    import genre_tree
    import lookups

    tree = genre_tree.parse_tree("Rock\n  [[Alternative Rock]]\n    [[Indie Rock]]\n  Hard Rock\n  Art Rock\n")
    monkeypatch.setattr(genre_tree, "load_tree", lambda path=None: tree)

    monkeypatch.setattr(lookups, "http_get_json", lambda url: pytest.fail(f"network call: {url}"))
    # Matches and Deezer values are reused; only the one ListenBrainz request goes out.
    posts = []
    monkeypatch.setattr(lookups, "http_post_json", lambda url, body: posts.append(body) or [
        {"release_group_mbid": "rg-1", "total_user_count": 5000}, {"release_group_mbid": "rg-4", "total_user_count": 9000},
    ])
    src = tmp_path / "sheet.csv"
    # A Genre column at the end: genres come from it alone.
    cells = ["Genre", "Rock", "Rock", "Hard Rock", "", "", "\"Alternative Rock, Art Rock\""]
    src.write_text("\n".join(f"{line},{g}" for line, g in zip(raw_csv.splitlines(), cells)) + "\n", encoding="utf-8")
    prev = tmp_path / "prev.json"
    TODAY = date.today().isoformat()

    def row(artist, album, rg, deezer):
        return {
            "artist": artist, "album": album, "duration": 10, "world_checked": TODAY,
            "listen": {"service": "Spotify", "url": f"https://open.spotify.com/album/{rg.replace('-', '').ljust(22, 'x')}"}, "listen_checked": TODAY,
            "popularity_sources": {
                "listenbrainz": {"value": None, "checked": TODAY, "release_groups": [rg]},
                "deezer": {"value": deezer, "checked": TODAY},
            },
        }

    rows = [
        row("The Beatles", "Abbey Road", "rg-1", 800_000),
        row("The Rolling Stones", "Let It Bleed", "rg-2", 600_000),
        row("Led Zeppelin", "IV", "rg-3", None),
        row("Radiohead", "OK Computer", "rg-4", 700_000),
    ]
    # Deezer spellings (for the sheet check) are reused too.
    spelled = {lookups.album_key(r["artist"], r["album"]): {"artist": r["artist"], "album": r["album"], "tracks": [], "checked": TODAY}
               for r in rows}
    prev.write_text(json.dumps({"albums": rows, "spelling": spelled}))
    out, scale_out, places_out = tmp_path / "club-data.json", tmp_path / "scale.json", tmp_path / "places.json"
    assert build_data.main(["--csv", str(src), "--out", str(out), "--scale-out", str(scale_out),
                            "--places-out", str(places_out), "--previous", str(prev)]) == 0
    payload = json.loads(out.read_text())
    assert [a["genre"] for a in payload["albums"]] == ["Rock", "Rock", "Rock", "Alternative Rock"]
    assert payload["albums"][3]["genres"] == ["Alternative Rock", "Rock"]
    assert payload["albums"][3]["subgenres"] == ["Art Rock"]
    assert payload["albums"][0]["listen"] == {"service": "Spotify", "url": "https://open.spotify.com/album/rg1xxxxxxxxxxxxxxxxxxx"}
    assert json.loads(places_out.read_text())["indierock"] == {"Indie Rock": 1.0}
    assert payload["genres"]["chart_genres"] == ["Rock", "Alternative Rock"]
    assert [a["duration"] for a in payload["albums"]] == [10, 10, 10, 10]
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
    args = ["--csv", str(src), "--out", str(out), "--previous", str(tmp_path / "nope.json"), "--no-lookup"]
    assert build_data.main(args) == 0


def test_per_run_cache_asks_once_and_never_keeps_failures():
    import lookups

    calls, answers = [], {"a": {"x": [1]}}

    def get(url):
        calls.append(url)
        if url == "bad":
            raise OSError("down")
        return answers[url]

    cached = lookups.per_run_cache(get)
    first = cached("a")
    first["x"].append(2)  # a caller changing its copy doesn't change the next one
    assert cached("a") == {"x": [1]} and calls == ["a"]
    for _ in range(2):
        with pytest.raises(OSError):
            cached("bad")
    assert calls == ["a", "bad", "bad"]
    assert lookups.per_run_cache(get)("a") and calls[-1] == "a"  # a new run starts empty


def test_build_asks_each_url_once(raw_csv, monkeypatch):
    import lookups
    import pop_deezer
    import spelling
    import world

    calls = []

    def get(url):
        calls.append(url)
        return {"data": []} if "deezer" in url else {"release-groups": []}

    monkeypatch.setattr(lookups, "http_get_json", get)
    monkeypatch.setattr(lookups, "http_post_json", lambda url, body: [])
    for module, name in ((lookups, "MB_PAUSE"), (world, "MB_PAUSE"), (pop_deezer, "PAUSE"), (spelling, "PAUSE")):
        monkeypatch.setattr(module, name, 0)
    build_data.build(raw_csv, today=date(2026, 12, 1))
    deezer = [u for u in calls if "deezer" in u]
    assert deezer and len(calls) == len(set(calls))
