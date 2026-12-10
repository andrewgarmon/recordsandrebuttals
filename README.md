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

## Discord → Claude

Anyone in the club's Discord can talk to Claude about the site with
`/claude <message>`: ask whether something's possible, float an idea, or ask
for a change. It's a conversation in a thread, like Claude Code. When Claude
changes something, it builds on a branch, the thread gets a preview link, and
one click ships it. No server runs anywhere: a Cloudflare Worker
answers Discord, and GitHub Actions does the rest.

```
Discord ──/claude, buttons, forms──► discord-bot/ (Cloudflare Worker)
   ▲                                   │ checks Discord's signature and the server ID,
   │                                   │ answers within 3 s, then in the background:
   │                                   ├─► GitHub issue (one per thread: every message in
   │                                   │   the conversation, as comments; hidden state
   │                                   │   block links thread ⇄ issue ⇄ branch ⇄ PR)
   │                                   ├─► repository_dispatch ─► discord-claude.yml
   │                                   │     job claude  (read-only token, no Discord token):
   │                                   │       Claude edits files, runs pytest ─► git bundle
   │                                   │     job publish (PAT): drops changes to protected
   │                                   │       paths, pushes discord/issue-N, opens the PR
   │                                   └─► "Ship it": squash-merges the PR itself (no Claude run)
   │
   │   push ─► CI (GitHub Actions) + Workers Builds (Cloudflare preview deploy)
   │                 │ workflow_run          │ check_run
   │                 └──────► discord-gate.yml ◄┘  (whichever finishes last)
   │                            all passed: preview URL from the Workers Builds check
   │                            one failed: Claude gets one fix run per round
   └──── bot token, Discord REST API ◄── posts from publish / gate / failures
```

| File | Job |
| --- | --- |
| `discord-bot/src/index.js` | The Worker: Ed25519 signature check, server check, `/claude`, the Reply form, Ship it. |
| `discord-bot/src/shared.js` | What the Worker and the workflows share: the issue's state block, button IDs, `PROTECTED_PATHS`. |
| `discord-bot/register-commands.mjs` | Registers `/claude` in the server. |
| `discord-bot/protect-main.sh` | Creates the ruleset that makes `main` require passing checks. |
| `.github/workflows/discord-claude.yml` | One Claude run per message (`/claude` or Reply) or build fix. |
| `.github/workflows/discord-gate.yml` | Posts the preview and buttons once a branch's checks finish. |
| `.github/discord/` | The scripts those workflows run (`context.mjs` builds Claude's prompt from the issue; `publish.mjs`, `gate.mjs`, `notify-failure.mjs` talk to Discord). |

How a thread goes: the bot opens a thread and Claude replies there. It
answers, asks, or makes the change, whatever the message calls for, with
the whole thread in front of it. Every Claude message has a **Reply** button,
which opens a form; that's how people keep talking (the bot can't read plain
thread messages without a server that's always connected). Each reply is
a new Claude run, so answers take a minute or two. When Claude changes
something, the change is pushed to the thread's branch and, once its checks
pass, the thread gets the preview link and **Looks good, ship it**. Ship it
stays on offer while people keep talking, until Claude changes something
again. It merges the exact commit that was previewed, and only if every check
passed. If a check fails, Claude gets one try to fix it; if that fails too,
the thread is told. Errors anywhere are posted to the thread.

### Keeping it contained

Anyone in the server can start a run, so:

- Claude only gets this repo, read-only. Its tools are file reads and edits,
  `python -m pytest`, and read-only `git`; no web access. Its job holds only the
  Anthropic credential and a read-only `GITHUB_TOKEN`, with secret scrubbing
  on for anything it runs. The PAT and the Discord token are only in later
  jobs, on other machines.
- Discord text reaches Claude only as quoted data in its prompt. Comments on
  the issue by anyone but the bot are ignored (the repo is public).
- A change that touches `.github/`, `discord-bot/`, `scripts/`, `CLAUDE.md`,
  `wrangler.jsonc`, `pyproject.toml` or `uv.lock`, or adds a symlink, is thrown
  away whole. The build files are on the list because Cloudflare runs them
  for every branch push.
- Bot messages never ping anyone (`allowed_mentions` is empty).
- `main` needs passing checks to change (`discord-bot/protect-main.sh`).
- Requests are public: each one is an issue on this public repo, with the
  requester's Discord display name.

### Setup checklist

1. **Discord app.** [discord.com/developers](https://discord.com/developers/applications)
   → New Application. Note the **Application ID** and **Public Key**
   (General Information). Bot → Reset Token, and note the **bot token**. Your
   server's ID: Discord settings → Advanced → Developer Mode, then right-click
   the server → Copy Server ID.
2. **Invite the bot** with this link (your Application ID in it):
   `https://discord.com/oauth2/authorize?client_id=APP_ID&scope=bot+applications.commands&permissions=309237713920`
   (view channels, send messages, read history, create public threads, send
   messages in threads).
3. **GitHub token for the bot.** github.com → Settings → Developer settings →
   Fine-grained tokens: only this repository; **Contents**, **Issues** and
   **Pull requests**: read and write. It expires; put a reminder in.
4. **Deploy the Worker** from `discord-bot/`:
   ```
   npx wrangler@4 secret put DISCORD_PUBLIC_KEY
   npx wrangler@4 secret put DISCORD_APPLICATION_ID
   npx wrangler@4 secret put DISCORD_GUILD_ID
   npx wrangler@4 secret put DISCORD_BOT_TOKEN
   npx wrangler@4 secret put GITHUB_TOKEN        # the fine-grained token
   npx wrangler@4 deploy
   ```
   (If `secret put` says the Worker doesn't exist yet, deploy first.)
5. **Interactions URL.** Discord app → General Information → Interactions
   Endpoint URL: `https://recordsandrebuttals-discord.andrew-garmon.workers.dev`.
   Discord checks it when you save, so this only saves once the Worker answers.
6. **Register `/claude`:**
   `DISCORD_APPLICATION_ID=… DISCORD_GUILD_ID=… DISCORD_BOT_TOKEN=… node discord-bot/register-commands.mjs`
7. **GitHub Actions secrets** (Settings → Secrets and variables → Actions):
   `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`, uses your Pro/Max plan)
   or `ANTHROPIC_API_KEY` (used only when the first is unset); `DISCORD_BOT_TOKEN`;
   `BOT_GITHUB_PAT` (the same fine-grained token). Optional variable
   `WORKERS_SUBDOMAIN` if yours isn't `andrew-garmon`.
8. **Label:** create an issue label named `discord` (Issues → Labels).
9. **Protect main:** `sh discord-bot/protect-main.sh` (needs `gh` logged in as
   an admin). The Discord workflows read its list of checks; without it they
   wait for the checks in `DEFAULT_REQUIRED` (`.github/discord/lib.mjs`).
10. Try `/claude could the footer say hi?` in the server.

Changes to `discord-bot/` reach Discord only when you run `npx wrangler@4 deploy`
there again. Changes to `.github/` apply once merged to `main`.

### Undoing a change that shipped

- **Fast:** Cloudflare dashboard → Workers & Pages → recordsandrebuttals →
  Deployments → pick the deploy before it → Rollback. Live in seconds. It
  lasts until the next push to `main` deploys again.
- **For good:** open the merged PR on GitHub (its issue links to it) → **Revert**
  → merge the PR GitHub makes once its checks pass. Or ask in Discord:
  `/claude undo the change from #<issue number>`, then ship it like any other.

## Working locally

```
pip install pytest && pytest                                  # all tests, no Workers runtime needed
python pipeline/build_data.py --doc-id SHEET_ID               # build club-data.json from the live sheet (with lookups)
python scripts/preview.py club-data.json                      # site at http://127.0.0.1:8000 from that build
python scripts/preview.py sheet.csv                           # ...or straight from a CSV export (no lookups)
npm install --no-save playwright && npx playwright install chromium
node tests/smoke/smoke.mjs                                    # open every page against a sample sheet; fails on errors
```
