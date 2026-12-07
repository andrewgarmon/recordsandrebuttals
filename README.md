# Records & Rebuttals

Record club stats at [recordsandrebuttals.com](https://recordsandrebuttals.com):
a Cloudflare Python Worker plus a static frontend. It replaces the
Streamlit app in [`andrewgarmon/record_club`](https://github.com/andrewgarmon/record_club).

## How it fits together

```
Google Sheet + MusicBrainz/Deezer/iTunes lookups ──► pipeline/ (GitHub Action, every 30 min) ──► Workers KV ──► GET /api/club-data
Deezer → iTunes → Last.fm → MusicBrainz ──► src/art.py ──► GET /api/album-art?artist=…&album=…
MusicBrainz + ListenBrainz + Deezer ──► src/albumfacts.py ──► GET /api/album-lookup?artist=…&album=…
public/ (HTML + vanilla JS + Pico CSS + Plotly) ◄── everything else
```

The stats are built on regular Python in GitHub Actions, not in the Worker.
Under Cloudflare's WebAssembly Python they take about 18 ms of CPU, which
is over the free plan's 10 ms per request. The Worker only hands out the
stored JSON.

| File | Job |
| --- | --- |
| `pipeline/sheet_parser.py` | All the sheet's quirks: blank date header, score block plus Favorite/Worst blocks that repeat listener names, `Decade` after the track blocks, stray whitespace, blank rows, integer `album_id`s. |
| `pipeline/analytics.py` | Every stat on the site, in one payload, including each album's own page (`album_pages`: every score and track pick, plus the backtest guess for it). Standard library only. |
| `pipeline/core.py` | What the stats modules share: the score scale, `mean`/`median`/`stdev`/`pearson`, tie-keeping picks, and the index of albums and reviews. |
| `pipeline/genre_stats.py` | Stats › Genres: each genre's albums and scores, listener tastes, camps, picker variety and the genre superlatives. |
| `pipeline/genre_pages.py` | A page per genre we've done (/genre/&lt;slug&gt;): where it sits in the tree, the subgenres we've done, how much each listener likes it, and its best, worst, first and latest albums. An album counts toward every genre it lists and everything above them, whole on each. |
| `pipeline/predict.py` | The "Predict" page: one ridge regression for the club (genre, subgenre, requester, own pick, popularity, record age, trend) with a personal adjustment per listener, recent albums weighted more and big misses down-weighted (a robust, Huber fit); backtests itself by hiding one album at a time. |
| `pipeline/lookups.py` | Shared MusicBrainz and Deezer helpers (search matching, retries when MusicBrainz is busy, and a per-build cache so no URL is asked twice in one run) for length, ratings, popularity and spelling checks. |
| `pipeline/sheet_genres.py` | Album genres, from the **Genre** column on the master tab (header "Genre", anywhere) and nowhere else: each album's RateYourMusic genres, primary first, comma-separated. The tree places each name (Shoegaze → Alternative Rock), and the names show on the album page as subgenres. Stats and predictions count each album by its first genre, split evenly at each fork: a Pop Rock album is half Pop, half Rock. /validate lists albums with no genre and names the tree doesn't list; both are left out. |
| `pipeline/genre_tree.txt` | The genre tree, shaped like RYM's: an indented outline where `[[Name]]` marks a top level (a genre with no parent is one too) and `@Name` gives a genre a second parent. Names are RYM's. Every genre name walks up to its first top level, so editing this file re-sorts every album on the next refresh. Read by `pipeline/genre_tree.py`; the Worker gets the same placements from the `genre-places` KV key. |
| `pipeline/world.py` | Album length and track count (Deezer; Stats divides them for average track length) and community ratings (MusicBrainz stars × 20) for Stats › World. Reused between runs, re-checked monthly (25 albums per run at most). Albums whose lookup failed are retried on the next run. |
| `pipeline/pop_sources.py` | Which popularity sources count and how much. Each source is its own module (`pop_listenbrainz.py`, `pop_deezer.py`) with its own lookups and cache; add, drop or reweight one here. |
| `src/popularity.py` | Turns the sources into one 0–100 score: each album's rank among our picks in each source, averaged, then ranked again, so the four bands are quarters. The pipeline writes the scale to KV (`popularity-scale`) so the Worker scores looked-up albums the same way. |
| `pipeline/revisits.py` | The "Revisits" page. Each anniversary the master tab is copied to a tab named for the club year that ended ("Albums 24-25", starting from the first album's date) and members overwrite scores they've changed their minds on; this compares each copy with the first scores, which stay on the master tab for good. |
| `pipeline/listen_links.py` | Each album's own Spotify page for the "Listen on Spotify" links: from the Spotify links on its MusicBrainz releases (standard edition first), and nowhere else. Albums MusicBrainz has no link for show no link, and are tried again every 3 days, so a link added on MusicBrainz (by hand or with Harmony) shows up within days of the edit being accepted; found links are re-checked every 90 days. 150 albums per run at most, so the first run after it lands fills them all. |
| `pipeline/spelling.py` | How Deezer spells each album's artist, title and tracks (two requests per album, kept between builds), so the sheet check can spot typos. |
| `pipeline/validate.py` | Sheet checks: misspelled artists, titles and track picks (against Deezer), scores that aren't numbers or are off the scale, missing or out-of-order dates, near-miss requester names, duplicate albums, a broken Average, and odd changes in the anniversary copies. Listed at `/validate` (`public/js/validate.js`), the last tab in the menu. |
| `pipeline/build_data.py` | Fetches the sheet (and any anniversary copies, by tab name), adds the lookups, and writes `club-data.json`. |
| `.github/workflows/refresh-data.yml` | Runs the build and writes the result to KV: every 30 min, whenever the sheet changes (`sheet/`), after pipeline changes on `main`, or on demand. |
| `sheet/` | The Apps Script bound to the sheet: starts the refresh on every change. Pushed by hand with clasp; setup in `sheet/README.md`. |
| `src/art.py` | Album covers from a chain of providers (fuzzy name matching), cached in the R2 bucket `record-club-art`. |
| `src/albumfacts.py` | Rules shared by the pipeline and the Worker: matching search results, length bands. Also the live lookup behind the Predict page's "Look it up" box (cached a week per album): its genres come from MusicBrainz and Deezer, and only names the genre tree lists count; if none do, the page says so and the prediction leaves genre out. |
| `src/entry.py` | The Worker: routing, edge cache, KV read. |
| `public/` | The site. No build step. |

Scores are on a 0–100 scale (`SCORE_MAX` in `pipeline/core.py`).

## Deploying

Cloudflare Workers Builds deploys on every push. `main` goes to production;
other branches get preview URLs. In the Worker's Settings → Builds:

- **Deploy command:** `sh scripts/cf-build.sh deploy`
- **Non-production branch deploy command:** `sh scripts/cf-build.sh preview`

The script deploys through `pywrangler`, which bundles the `workers` Python SDK
with the Worker. Plain `npx wrangler deploy` doesn't, and the Worker then fails
at startup with `No module named 'workers'`.

### One-time setup

1. **KV namespace:** in Cloudflare go to Storage & Databases → KV → Create, and
   put its ID in `wrangler.jsonc` under `kv_namespaces`.
2. **API token:** My Profile → API Tokens → Create Token → Custom token with
   the permission *Account · Workers KV Storage · Edit*.
3. **GitHub secrets** (repo Settings → Secrets and variables → Actions):
   `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` (shown on the Workers
   overview page), `SHEETS_DOC_ID`, and optionally `SHEETS_GID`.
4. Run **Actions → Refresh club data → Run workflow** once to fill KV.
5. Optional: a `LAST_FM_API_KEY` Worker secret adds Last.fm as a cover
   source.
6. **R2 bucket** `record-club-art` (R2 Object Storage → Create bucket) for the
   cover cache. Without it, remove `r2_buckets` from `wrangler.jsonc` and covers
   fall back to the edge cache.

### Refresh when the sheet changes

GitHub runs scheduled workflows late or not at all on quiet repositories,
so the 30-minute schedule is only a backup. The Apps Script in `sheet/`
starts the refresh from the sheet itself whenever it changes. Setup, updates
and troubleshooting are in `sheet/README.md`.

The sheet must stay viewable by anyone with the link. If it isn't, the
Action fails and the site keeps serving the last good data.

## Working locally

```
pip install pytest && pytest                                  # all tests, no Workers runtime needed
python pipeline/build_data.py --doc-id SHEET_ID               # build club-data.json from the live sheet (with lookups)
python scripts/preview.py club-data.json                      # site at http://127.0.0.1:8000 from that build
python scripts/preview.py sheet.csv                           # ...or straight from a CSV export (no lookups)
npm install --no-save playwright && npx playwright install chromium
node tests/smoke/smoke.mjs                                    # open every page against a sample sheet; fails on errors
```
