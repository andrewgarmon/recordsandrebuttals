"use strict";
// Routing and boot. Loads last: every page's render function is defined by now.

const PAGES = ["overview", "albums", "tracks", "predict", "listeners", "genres", "world", "stats", "year", "revisits", "validate"];
// What each page's container shows now (a route key). Album and genre pages
// share one container across addresses, so a seen address may need redrawing.
const rendered = new Map();
const RENDER = { overview: renderOverview, albums: renderAlbums, tracks: renderTracks, predict: renderPredict, listeners: renderListeners, genres: renderGenres, world: renderWorld, stats: renderStats, year: renderYear, revisits: renderRevisits, validate: renderValidate };

// Pages are paths: "/albums" is a page; "/album/the-new-abnormal" is that album's page
// (under the Albums tab); "/" is the Overview. Cloudflare serves index.html
// for any of them (wrangler.jsonc: not_found_handling).
const STATS_PAGES = ["year", "genres", "tracks", "world", "revisits"];
const pageHref = (page) => (page === "overview" ? "/" : STATS_PAGES.includes(page) ? `/stats/${page}` : `/${page}`);

function route() {
  const path = location.pathname.replace(/^\/+|\/+$/g, "");
  const m = /^album\/([a-z0-9-]+)$/.exec(path);
  if (m) {
    // The old address by number ("/album/12") moves to the album's name.
    const id = ALBUM_SLUGS.get(m[1]) ?? (/^\d+$/.test(m[1]) ? +m[1] : null);
    if (DATA && id !== null && `/${path}` !== albumHref(id)) history.replaceState(null, "", albumHref(id));
    const a = ALBUMS.get(id);
    return { key: location.pathname, page: "album", tab: "albums", title: a && `${a.album} · Records & Rebuttals`, draw: () => renderAlbum(id) };
  }
  // A genre's page ("/genre/shoegaze") sits under Stats › Genres.
  const g = /^genre\/([a-z0-9-]+)$/.exec(path);
  if (g) {
    const G = DATA?.genre_pages?.[g[1]];
    return { key: location.pathname, page: "genre", tab: "stats", nav: "genres", title: G && `${G.name} · Records & Rebuttals`, draw: () => renderGenre(g[1]) };
  }
  const who = /^listeners\/([^/]+)$/.exec(path);
  if (path === "listeners" || who) {
    const slug = who ? listenerSlug(decodeURIComponent(who[1])) : null;
    return { key: "listeners", page: "listeners", tab: "listeners", draw: renderListeners, after: () => showListener(slug) };
  }
  const f = /^albums(?:\/(\w+))?$/.exec(path);
  if (f) return { key: "albums", page: "albums", tab: "albums", draw: renderAlbums, after: () => setAlbumFilter(f[1] || null) };
  // Stats holds the club stats ("/stats") and the pages in STATS_PAGES
  // ("/stats/genres"). Their old addresses ("/genres") move under it.
  const s = /^stats(?:\/(\w+))?$/.exec(path);
  if (s || STATS_PAGES.includes(path)) {
    const page = s ? (STATS_PAGES.includes(s[1]) ? s[1] : "stats") : path;
    if (`/${path}` !== pageHref(page)) history.replaceState(null, "", pageHref(page));
    return { key: page, page, tab: "stats", draw: RENDER[page] };
  }
  const page = PAGES.includes(path) ? path : "overview";
  return { key: page, page, tab: page, draw: RENDER[page] };
}

// Same-page links change the address without a reload.
function isAppPath(path) {
  const m = /^\/(?:([a-z]+)(?:\/([^/]+))?)?\/?$/.exec(path);
  if (!m) return false;
  if (!m[1]) return true;
  if (m[1] === "album" || m[1] === "genre") return /^[a-z0-9-]+$/.test(m[2] || "");
  if (m[1] === "albums") return !m[2] || /^\w+$/.test(m[2]);
  if (m[1] === "listeners") return true;
  if (m[1] === "stats") return !m[2] || STATS_PAGES.includes(m[2]);
  return PAGES.includes(m[1]) && !m[2];
}

function navigate(href) {
  if (current) scrollAt[current] = window.scrollY;
  history.pushState(null, "", href);
  show();
}

document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[href]");
  if (!a || ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || a.target) return;
  const url = new URL(a.href, location.href);
  if (url.origin !== location.origin || !isAppPath(url.pathname) || url.hash) return;
  ev.preventDefault();
  if (url.pathname + url.search !== location.pathname + location.search) navigate(url.pathname + url.search);
});

// Links from before paths ("/#genres", "/#album/12") move to the path.
function movePastHash() {
  if (location.pathname !== "/" || !/^#(album\/[a-z0-9-]+|albums(\/\w+)?|[a-z]+)$/.test(location.hash)) return false;
  const old = location.hash.slice(1);
  history.replaceState(null, "", old === "overview" ? "/" : `/${old}`);
  return true;
}
movePastHash();

// Coming back to a page returns to where you were on it.
const scrollAt = {};
let current = null;
let shownPath = null; // the path show() last drew, to tell page changes from in-page jumps

function show() {
  const r = route();
  shownPath = location.pathname;
  [...PAGES, "album", "genre"].forEach((p) => ($(`#${p}`).hidden = p !== r.page));
  const mark = (links, href) => links.forEach((a) => {
    if (a.getAttribute("href") === href) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  mark(document.querySelectorAll("#tabs a"), pageHref(r.tab));
  $("#stats-nav").hidden = r.tab !== "stats";
  mark(document.querySelectorAll("#stats-nav a"), pageHref(r.nav || r.page));
  document.title = r.title || (r.page === "validate" ? "Sheet check · Records & Rebuttals" : "Records & Rebuttals");
  if (DATA && rendered.get(r.page) !== r.key) {
    rendered.set(r.page, r.key);
    r.draw();
  }
  if (DATA) {
    // A link to a spot on the page ("/validate#check-typos") opens at that spot.
    const spot = location.hash.length > 1 && document.getElementById(location.hash.slice(1));
    if (spot && !spot.closest("[hidden]")) spot.scrollIntoView();
    else window.scrollTo(0, scrollAt[r.key] ?? 0);
    current = r.key;
    r.after?.();
    drawPendingCharts();
  }
}

async function boot() {
  const status = $("#status");
  try {
    // "no-cache": always check with the server, so a browser never sits on
    // old data after a refresh (Cloudflare tells browsers to keep it 4 hours).
    const resp = await fetch("/api/club-data", { cache: "no-cache" });
    const body = await resp.json();
    if (!resp.ok) throw new Error(body.error || `HTTP ${resp.status}`);
    DATA = body;
    SCALE = DATA.score_scale || SCALE;
    ALBUMS = new Map(DATA.albums.map((a) => [a.album_id, a]));
    ALBUM_SLUGS = new Map(DATA.albums.filter((a) => a.slug).map((a) => [a.slug, a.album_id]));
    INACTIVE = new Set(DATA.inactive_listeners || []);
    GENRE_SLUGS = new Map(Object.entries(DATA.genre_pages || {}).map(([slug, g]) => [g.name, slug]));
    setupActiveToggle();
    $('#stats-nav a[href="/stats/revisits"]').parentElement.hidden = !DATA.revisits?.snapshots?.length;
    // Older payloads (before genres) still render; Stats › Genres says so.
    DATA.genres = DATA.genres || null;
    if (DATA.genres) assignGenreColors(DATA.genres.chart_genres);
    const { mean, stdev } = DATA.overview;
    if (mean !== null && stdev) {
      CMIN = Math.max(SCALE.min, mean - 2 * stdev);
      CMAX = Math.min(SCALE.max, mean + 2 * stdev);
      AXIS_MIN = Math.max(SCALE.min, Math.floor((CMIN - 10) / 10) * 10);
    }
    status.remove();
    const when = DATA.generated_at ? new Date(DATA.generated_at) : null;
    $("#footer").textContent = when
      ? `Updated ${when.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} from the club sheet.`
      : "";
    show();
  } catch (err) {
    // Also thrown by a page that fails to draw, after the status line is gone.
    console.error(err);
    status.removeAttribute("aria-busy");
    status.textContent = `Couldn't load club data: ${err.message}`;
  }
}

const ICON_SUN = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>`;
const ICON_MOON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>`;

function updateThemeButton() {
  const btn = $("#theme-toggle");
  const dark = isDark();
  btn.innerHTML = dark ? ICON_SUN : ICON_MOON;
  btn.title = btn.ariaLabel = dark ? "Switch to light mode" : "Switch to dark mode";
}

function toggleTheme() {
  const next = isDark() ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch (e) { /* private mode: just this visit */ }
  updateThemeButton();
  // Charts and genre colors read the theme when drawn, so redraw.
  if (DATA?.genres) assignGenreColors(DATA.genres.chart_genres);
  rendered.clear();
  show();
}

// Shown only when someone is actually inactive. The choice is saved like the theme.
function setupActiveToggle() {
  const box = $("#active-toggle");
  try { ACTIVE_ONLY = localStorage.getItem("activeOnly") !== "false"; } catch (e) { /* private mode */ }
  box.checked = ACTIVE_ONLY;
  box.closest("label").hidden = !INACTIVE.size;
  box.closest("label").title = `Hide ${names([...INACTIVE])}: no scores or picks in the last ${DATA.active_window} albums. Album averages still count everyone.`;
  box.onchange = () => {
    ACTIVE_ONLY = box.checked;
    try { localStorage.setItem("activeOnly", String(ACTIVE_ONLY)); } catch (e) { /* private mode: just this visit */ }
    rendered.clear();
    show();
  };
}

window.addEventListener("DOMContentLoaded", () => {
  updateThemeButton();
  $("#theme-toggle").addEventListener("click", toggleTheme);
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", updateThemeButton);
// A jump within the page ("Jump to typos") also fires popstate, before or after
// the browser scrolls depending on the browser: leave those to the browser.
window.addEventListener("popstate", () => location.pathname !== shownPath && show());
window.addEventListener("hashchange", () => movePastHash() && show());
window.addEventListener("DOMContentLoaded", boot);
