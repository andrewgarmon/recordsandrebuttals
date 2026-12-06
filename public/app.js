"use strict";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const $ = (sel) => document.querySelector(sel);
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmt = (v, digits = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(digits));
const fmtMin = (sec) => (sec ? `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, "0")}` : "—");
const fmtInt = (v) => (v === null || v === undefined ? "—" : String(v));

const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
let DATA = null;
let ALBUMS = new Map();
let SCALE = { min: 0, max: 100 };
// Colors span the club's own spread (mean ± 2σ), not the whole 0-100 scale,
// so an 80 vs a 90 actually looks different.
let CMIN = 0, CMAX = 100, AXIS_MIN = 0;

function scoreClass(v) {
  if (v === null || v === undefined) return "";
  const t = (v - CMIN) / (CMAX - CMIN);
  return t >= 0.6 ? "score-good" : t >= 0.4 ? "score-mid" : "score-bad";
}

function artUrl(a) {
  return `/api/album-art?artist=${encodeURIComponent(a.artist)}&album=${encodeURIComponent(a.album)}`;
}

function cover(a, size = "") {
  return `<img class="cover ${size}" loading="lazy" alt="" src="${artUrl(a)}" onerror="this.onerror=null;this.src=BLANK">`;
}

const albumHref = (id) => `/album/${id}`;

function albumBlock(id, { size = "", extra = "" } = {}) {
  const a = ALBUMS.get(id);
  if (!a) return "";
  const year = a.release_year ? ` · ${a.release_year}` : "";
  const req = a.requester ? ` · picked by ${esc(a.requester)}` : "";
  return `<a class="album" href="${albumHref(id)}">${cover(a, size)}<span class="meta"><strong>${esc(a.album)}</strong><br><small>${esc(a.artist)}${year}${req}</small></span>${extra}</a>`;
}

function albumList(el, ids, valueFn) {
  el.innerHTML = ids
    .map((id) => {
      const a = ALBUMS.get(id);
      return `<li>${albumBlock(id, { size: "sm", extra: `<span class="score ${scoreClass(a.mean)}">${valueFn(a)}</span>` })}</li>`;
    })
    .join("") || "<li>No albums yet.</li>";
}

// "Active only" hides members who haven't scored or picked any recent album
// (the pipeline decides who). Album averages still count everyone.
let ACTIVE_ONLY = true;
let INACTIVE = new Set();
const shown = (name) => !ACTIVE_ONLY || !INACTIVE.has(name);
const people = (list) => list.filter(shown);
const byListener = (rows) => rows.filter((r) => shown(r.listener));
// Superlatives carry an "active" winner for when the overall one is hidden.
const sups = (s) => (ACTIVE_ONLY ? Object.fromEntries(Object.entries(s).map(([k, p]) => [k, p.active ?? p])) : s);

// Simple table with click-to-sort headers. cols: {key, label, num?, html?(row)}
function renderTable(el, cols, rows, { sortKey = null, desc = true } = {}) {
  let state = { key: sortKey, desc };
  const draw = () => {
    const sorted = [...rows];
    if (state.key) {
      sorted.sort((a, b) => {
        const x = a[state.key], y = b[state.key];
        if (x === y) return 0;
        if (x === null || x === undefined) return 1;
        if (y === null || y === undefined) return -1;
        const cmp = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
        return state.desc ? -cmp : cmp;
      });
    }
    el.innerHTML =
      `<thead><tr>${cols.map((c) => `<th data-sort="${c.key}"${c.key === state.key ? ` data-dir="${state.desc ? "desc" : "asc"}"` : ""} class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead>` +
      `<tbody>${sorted
        .map((r) => `<tr>${cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.html ? c.html(r) : c.num ? fmt(r[c.key]) : esc(r[c.key])}</td>`).join("")}</tr>`)
        .join("")}</tbody>`;
    el.querySelectorAll("th[data-sort]").forEach((th) =>
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        state = { key: k, desc: state.key === k ? !state.desc : true };
        draw();
      })
    );
  };
  draw();
}

// ---------------------------------------------------------------------------
// Charts (Plotly, themed to match light/dark)
// ---------------------------------------------------------------------------

function plotLayout(extra = {}) {
  const css = getComputedStyle(document.documentElement);
  const color = css.getPropertyValue("--pico-color").trim() || "#333";
  const grid = css.getPropertyValue("--pico-muted-border-color").trim() || "#ddd";
  return {
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color, family: "system-ui, sans-serif" },
    margin: { t: 10, r: 10, b: 50, l: 60 },
    xaxis: { gridcolor: grid, zerolinecolor: grid, ...(extra.xaxis || {}) },
    yaxis: { gridcolor: grid, zerolinecolor: grid, ...(extra.yaxis || {}) },
    ...Object.fromEntries(Object.entries(extra).filter(([k]) => k !== "xaxis" && k !== "yaxis")),
  };
}

// A trace with albumIds (one per point) opens that album's page on click.
function plot(id, traces, layout = {}) {
  if (!window.Plotly) return;
  const el = document.getElementById(id);
  Plotly.react(el, traces, plotLayout(layout), { displayModeBar: false, responsive: true });
  el.classList.toggle("clickable", traces.some((t) => t.albumIds));
  if (!el.dataset.clicks) {
    el.dataset.clicks = "1";
    el.on("plotly_click", (ev) => {
      const pt = ev.points?.[0];
      const aid = pt?.data.albumIds?.[pt.pointIndex];
      if (aid !== undefined) navigate(albumHref(aid));
    });
  }
}

// The pipeline's least-squares line ({x: [lo, hi], y: [lo, hi]}) as a
// dashed trace that sits behind the points; nothing if there isn't one.
function trendTrace(trend) {
  if (!trend) return [];
  const color = getComputedStyle(document.documentElement).getPropertyValue("--pico-muted-color").trim() || "#888";
  return [{ type: "scatter", mode: "lines", x: trend.x, y: trend.y, name: "Trend", showlegend: false, hoverinfo: "skip", line: { dash: "dash", color, width: 2 } }];
}

// An axis range that hugs the values (bar averages sit close together, so
// starting at 0, or even at the low end of the color scale, flattens them).
function tightRange(values, pad = 4) {
  const v = values.filter((x) => x !== null && x !== undefined);
  if (!v.length) return [AXIS_MIN, SCALE.max];
  const step = 5;
  return [
    Math.max(SCALE.min, Math.floor((Math.min(...v) - pad) / step) * step),
    Math.min(SCALE.max, Math.ceil((Math.max(...v) + pad) / step) * step),
  ];
}

const RYG = [[0, "#c8453b"], [0.5, "#e8c547"], [1, "#2e9d5b"]];
const GYR = [[0, "#2e9d5b"], [0.5, "#e8c547"], [1, "#c8453b"]];

function heatmap(id, rowNames, colNames, getValue, { colorscale = RYG, zmin, zmax, digits = 1 } = {}) {
  const z = rowNames.map((r) => colNames.map((c) => getValue(r, c)));
  const text = z.map((row) => row.map((v) => (v === null ? "" : Number(v).toFixed(digits))));
  plot(id, [{
    type: "heatmap", x: colNames, y: rowNames, z, text, texttemplate: "%{text}",
    colorscale, zmin, zmax, hoverongaps: false, showscale: false,
  }], { yaxis: { autorange: "reversed" }, margin: { t: 10, r: 10, b: 60, l: 90 } });
}

// ---------------------------------------------------------------------------
// Genres
// ---------------------------------------------------------------------------

// Categorical palette (validated for color-vision deficiency), light and dark
// steps of the same hues. Common genres keep a fixed hue so a genre is the
// same color on every chart; "Other" is gray.
const SERIES = {
  light: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
  dark: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
};
const GENRE_SLOT = { "Alternative Rock": 0, "Hip Hop": 1, "Rock": 2, "Pop": 3, "R&B / Soul / Funk": 4, "Metal": 5, "Indie Rock": 6, "Punk / Post-Punk / Hardcore": 7 };
// An explicit choice (the toggle, saved in localStorage) wins over the system setting.
const isDark = () => {
  const t = document.documentElement.dataset.theme;
  return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
};
let GENRE_COLORS = {};

function assignGenreColors(genres) {
  const palette = isDark() ? SERIES.dark : SERIES.light;
  const used = new Set();
  GENRE_COLORS = { Other: isDark() ? "#6b6b6b" : "#a3a3a3", Unknown: isDark() ? "#6b6b6b" : "#a3a3a3" };
  const named = genres.filter((g) => g !== "Other");
  named.forEach((g) => {
    const slot = GENRE_SLOT[g];
    if (slot !== undefined && !used.has(slot)) { GENRE_COLORS[g] = palette[slot]; used.add(slot); }
  });
  named.forEach((g) => {
    if (GENRE_COLORS[g]) return;
    const slot = palette.findIndex((_, i) => !used.has(i));
    GENRE_COLORS[g] = palette[slot] ?? GENRE_COLORS.Other;
    used.add(slot);
  });
}

function genreTag(g) {
  const bucket = DATA.genres?.chart_genres.includes(g) ? g : "Other";
  return `<span class="tag"><span class="swatch" style="background:${GENRE_COLORS[bucket] || GENRE_COLORS.Other}"></span>${esc(g)}</span>`;
}

// ---------------------------------------------------------------------------
// Pages
// ---------------------------------------------------------------------------

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function fmtDate(iso, { year = true } = {}) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!m) return iso || "";
  return `${MONTHS[+m[2] - 1]} ${+m[3]}${year ? `, ${m[1]}` : ""}`;
}
const names = (list) => (list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function renderUpNext() {
  const next = DATA.predictions?.upcoming?.at(-1);
  const a = next && ALBUMS.get(next.album_id);
  if (!a) {
    $("#up-next").innerHTML = "";
    return;
  }
  const bits = [esc(a.artist), a.release_year, a.requester ? `${esc(a.requester)}'s pick` : null, a.date ? `due ${fmtDate(a.date, { year: false })}` : null].filter(Boolean);
  const preds = byListener(next.predictions);
  let guess = "";
  if (preds.length > 1) {
    const top = preds[0], bottom = preds[preds.length - 1];
    guess = `The model has <strong>${esc(top.listener)}</strong> liking it most (<span class="${scoreClass(top.predicted)}">${fmt(top.predicted)}</span>) and <strong>${esc(bottom.listener)}</strong> least (<span class="${scoreClass(bottom.predicted)}">${fmt(bottom.predicted)}</span>). <a href="/predict">Who'll like it?</a>`;
  }
  $("#up-next").innerHTML = `
    <div class="hero">
      <a href="${albumHref(a.album_id)}">${cover(a)}</a>
      <div>
        <p class="muted eyebrow">Next up</p>
        <h2><a href="${albumHref(a.album_id)}">${esc(a.album)}</a></h2>
        <p class="muted">${bits.join(" · ")}</p>
        ${guess ? `<p>${guess}</p>` : ""}
      </div>
    </div>`;
}

function renderOverview() {
  const o = DATA.overview;
  renderUpNext();
  const dates = DATA.albums.map((a) => a.date).filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(d || "")).sort();
  const since = dates.length ? ` since ${MONTHS[+dates[0].slice(5, 7) - 1]} ${dates[0].slice(0, 4)}` : "";
  const reviewed = DATA.albums.filter((a) => a.count > 0).length;
  const perfect = o.max_score_count ? `<a href="/albums/perfect"><strong>${o.max_score_count}</strong> perfect ${SCALE.max}${o.max_score_count === 1 ? "" : "s"}</a>` : `no perfect ${SCALE.max}s`;
  const zeros = o.zero_score_count ? ` and <a href="/albums/zero"><strong>${o.zero_score_count}</strong> zero${o.zero_score_count === 1 ? "" : "s"}</a>` : "";
  $("#overview-lede").innerHTML =
    `<strong>${o.listener_count}</strong> of us have reviewed <strong>${reviewed}</strong> albums${since}, ${plural(o.review_count, "score")} in all. ` +
    `The club averages <strong class="${scoreClass(o.mean)}">${fmt(o.mean)}</strong>, with ${perfect}${zeros}.`;

  const recent = DATA.albums.filter((a) => a.count > 0).sort((x, y) => y.album_id - x.album_id).slice(0, 6);
  $("#recent").innerHTML = recent.map((a) => `
    <a class="recent-album" href="${albumHref(a.album_id)}"><figure>
      <div class="cover-wrap">${cover(a)}<span class="score-badge ${scoreClass(a.mean)}">${fmt(a.mean)}</span></div>
      <figcaption><strong>${esc(a.album)}</strong><br><small>${esc(a.artist)}</small></figcaption>
    </figure></a>`).join("");

  const showcase = (ids) =>
    ids.map((id) => albumBlock(id, { size: "big", extra: `<span class="score ${scoreClass(ALBUMS.get(id).mean)}"><strong>${fmt(ALBUMS.get(id).mean)}</strong></span>` })).join("<hr>") || "—";
  $("#top-album").innerHTML = showcase(o.top_album_ids);
  $("#bottom-album").innerHTML = showcase(o.bottom_album_ids);

  // Title the chart with what it shows: the 10-point band most scores fall in.
  const bands = {};
  o.scores.forEach((v) => { const b = Math.min(Math.floor(v / 10) * 10, SCALE.max - 10); bands[b] = (bands[b] || 0) + 1; });
  const busiest = Object.entries(bands).sort((x, y) => y[1] - x[1])[0];
  if (busiest) {
    const share = Math.round((busiest[1] / o.scores.length) * 100);
    $("#histogram-title").textContent = `${share}% of our scores land between ${busiest[0]} and ${+busiest[0] + 10}`;
  }
  const lo = o.scores.length ? Math.floor(Math.min(...o.scores) / 10) * 10 : SCALE.min;
  const binSize = (SCALE.max - SCALE.min) / 50;
  // Bars take the score color of their bin, like every other score on the site.
  const binColors = [];
  for (let x = lo; x <= SCALE.max; x += binSize) binColors.push(x + binSize / 2);
  plot("chart-histogram", [{
    type: "histogram", x: o.scores, xbins: { start: lo, end: SCALE.max + 1, size: binSize },
    marker: { color: binColors, colorscale: RYG, cmin: CMIN, cmax: CMAX },
    hovertemplate: "%{x}: %{y} scores<extra></extra>",
  }], { xaxis: { range: [lo, SCALE.max + 1] }, yaxis: { title: "Scores" }, bargap: 0.05, margin: { t: 10, r: 10, b: 30, l: 60 } });
}

function renderAlbums() {
  const lb = DATA.leaderboards;
  const range = (a) => `<small class="muted">${fmt(a.min, 0)}–${fmt(a.max, 0)}</small>`;
  const views = {
    top: { ids: lb.top, value: (a) => fmt(a.mean), caption: "Highest club averages." },
    bottom: { ids: lb.bottom, value: (a) => fmt(a.mean), caption: "Lowest club averages." },
    divisive: { ids: lb.most_divisive, value: range, caption: "Where our scores were furthest apart: lowest to highest score." },
    unanimous: { ids: lb.most_unanimous, value: range, caption: "Where we all roughly agreed: lowest to highest score." },
  };
  const buttons = [...document.querySelectorAll("#lb-switch button")];
  const showView = (key) => {
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lb === key)));
    $("#lb-caption").textContent = views[key].caption;
    albumList($("#lb-list"), views[key].ids, views[key].value);
  };
  buttons.forEach((b) => (b.onclick = () => showView(b.dataset.lb)));
  // A redraw (Active only, theme) keeps the ranking you were looking at.
  showView(buttons.find((b) => b.getAttribute("aria-pressed") === "true")?.dataset.lb || "top");

  const cols = [
    { key: "album", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
    { key: "genre", label: "Genre", html: (r) => (r.genre ? genreTag(r.genre) : "—") },
    { key: "date", label: "Date" },
    { key: "duration", label: "Length", num: true, html: (r) => fmtMin(r.duration) },
    { key: "mean", label: "Average", num: true, html: (r) => `<span class="${scoreClass(r.mean)}">${fmt(r.mean)}</span>` },
    { key: "stdev", label: "Spread", num: true, html: (r) => (r.count > 1 ? `<span title="Lowest to highest score">${fmt(r.min, 0)}–${fmt(r.max, 0)}</span>` : "—") },
    { key: "count", label: "Scores", num: true, html: (r) => fmtInt(r.count) },
  ];
  const search = $("#album-search");
  drawAlbumTable = () => {
    const q = search.value.trim().toLowerCase();
    const f = ALBUM_FILTERS[albumFilter];
    const rows = DATA.albums.filter((a) => (!f || f.test(a)) && (!q || [a.artist, a.album, a.requester, ...(a.genres || []), ...(a.subgenres || [])].some((s) => (s || "").toLowerCase().includes(q))));
    renderTable($("#album-table"), cols, rows, { sortKey: "mean" });
  };
  search.oninput = drawAlbumTable;
  drawAlbumTable();
}

// "/albums/perfect" and "/albums/zero" (linked from the Overview) narrow
// Every album to albums someone scored at the top or bottom of the scale.
// One album can hold more than one, so both counts are said.
const filterSays = (n, scores, what) =>
  `${n === 1 ? "The album" : `The <strong>${n}</strong> albums`} behind our ${scores === 1 ? `one ${what}` : `<strong>${scores}</strong> ${what}s`}.`;
const ALBUM_FILTERS = {
  perfect: { test: (a) => a.max === SCALE.max, says: (n) => filterSays(n, DATA.overview.max_score_count, `perfect ${SCALE.max}`) },
  zero: { test: (a) => a.min === SCALE.min, says: (n) => filterSays(n, DATA.overview.zero_score_count, "zero") },
};
let albumFilter = null;
let drawAlbumTable = () => {};

function setAlbumFilter(name) {
  albumFilter = ALBUM_FILTERS[name] ? name : null;
  const note = $("#album-filter");
  const f = ALBUM_FILTERS[albumFilter];
  note.hidden = !f;
  if (f) note.innerHTML = `${f.says(DATA.albums.filter(f.test).length)} <a href="/albums">Show every album</a>`;
  drawAlbumTable();
  if (f) note.closest("article").scrollIntoView({ block: "start" });
}

function renderTracks() {
  // Hovering a pick count names who picked it on that list's side.
  const trackCols = (side) => [
    { key: "track", label: "Track", html: (r) => `<strong>${esc(r.track)}</strong><br><small>${esc(ALBUMS.get(r.album_id)?.album)} — ${esc(ALBUMS.get(r.album_id)?.artist)}</small>` },
    { key: "score", label: "Score", num: true, html: (r) => `<span title="Each favorite adds where the album ranks by club average (0 to 1); each least favorite subtracts 1 minus that">${r.score > 0 ? "+" : ""}${r.score.toFixed(2)}</span>` },
    ...[["favorite_count", "Fav"], ["least_favorite_count", "Worst"]].map(([key, label]) => ({
      key, label, num: true,
      html: (r) => (key === side ? `<span title="${esc(r.listeners.join(", "))}">${r[key]}</span>` : `${r[key]}`),
    })),
  ];
  renderTable($("#fav-tracks"), trackCols("favorite_count"), DATA.tracks.favorite.slice(0, 50), { sortKey: "score" });
  renderTable($("#least-tracks"), trackCols("least_favorite_count"), DATA.tracks.least_favorite.slice(0, 50), { sortKey: "score", desc: false });
}

function profileLede(name, p) {
  const sds = Object.values(DATA.profiles).map((x) => x.stdev_given).filter((v) => v !== null).sort((a, b) => a - b);
  const mid = sds[Math.floor(sds.length / 2)];
  const steady = p.stdev_given === null || mid === undefined ? "" : p.stdev_given < mid - 1 ? ", and sticks closer to it than most" : p.stdev_given > mid + 1 ? ", but swings further from it than most" : "";
  let text = `<strong>${esc(name)}</strong> has scored <strong>${p.review_count}</strong> albums and gives <strong class="${scoreClass(p.avg_given)}">${fmt(p.avg_given)}</strong> on average${steady}.`;
  const picks = p.requested_album_ids.length;
  if (picks && p.avg_received !== null) text += ` Their ${plural(picks, "pick")} average <strong class="${scoreClass(p.avg_received)}">${fmt(p.avg_received)}</strong> from everyone else.`;
  return text;
}

// Albums the person hasn't scored since joining (the pipeline decides when
// that was), oldest first. A long list shows the first few and folds the rest.
const MAKEUPS_SHOWN = 6;
function makeupsSection(name, p) {
  if (!p.joined_album_id) return "";
  const ids = p.makeup_album_ids || [];
  const joined = ALBUMS.get(p.joined_album_id);
  const first = Math.min(...DATA.albums.filter((a) => a.count).map((a) => a.album_id));
  const since = joined && joined.album_id !== first ? ` since joining with <em>${esc(joined.album)}</em>` : "";
  if (!ids.length) return `<article><header>Makeups</header><p>None: ${esc(name)} has scored every album${since}.</p></article>`;
  const item = (id) => `<li>${albumBlock(id, { size: "sm", extra: ALBUMS.get(id)?.date ? `<small class="muted when">${fmtDate(ALBUMS.get(id).date)}</small>` : "" })}</li>`;
  const shownNow = ids.slice(0, MAKEUPS_SHOWN).map(item).join("");
  const rest = ids.slice(MAKEUPS_SHOWN);
  return `<article><header>Makeups<small>${plural(ids.length, "album")} ${esc(name)} hasn't scored${since}, oldest first.</small></header>
    <ul class="album-list makeups">${shownNow}</ul>
    ${rest.length ? `<details><summary>${rest.length} more</summary><ul class="album-list makeups">${rest.map(item).join("")}</ul></details>` : ""}</article>`;
}

function renderListenerProfile(name) {
  const p = DATA.profiles[name];
  if (!p) return;
  const albums = (ids) => ids.map((id) => albumBlock(id, { size: "sm", extra: "" })).join("") || "—";
  const others = people(DATA.listeners).filter((l) => l !== name);
  $("#listener-profile").innerHTML = `
    <p class="lede">${profileLede(name, p)}</p>
    ${makeupsSection(name, p)}
    <div class="grid">
      <article><header>Favorite album${p.favorite_album_ids.length > 1 ? "s (tied)" : ""}</header>${albums(p.favorite_album_ids)}</article>
      <article><header>Least favorite album${p.least_favorite_album_ids.length > 1 ? "s (tied)" : ""}</header>${albums(p.least_favorite_album_ids)}</article>
    </div>
    <div class="grid">
      <article><header>Scores ${esc(name)} gave, by requester</header><div id="chart-given" class="chart"></div></article>
      <article><header>Scores ${esc(name)}'s picks got, by listener</header><div id="chart-received" class="chart"></div></article>
    </div>
    <article><header>Who ${esc(name)} agrees with<small>The typical gap between their scores on albums both heard. Shorter means more alike.</small></header><div id="chart-listener-dev" class="chart"></div></article>`;
  const bar = (id, labels, values) =>
    plot(id, [{ type: "bar", x: labels, y: values, marker: { color: values.map((v) => (v === null ? "#999" : v)), colorscale: RYG, cmin: CMIN, cmax: CMAX } }], {
      yaxis: { range: tightRange(values) },
    });
  const reqs = people(DATA.requesters);
  bar("chart-given", reqs, reqs.map((r) => p.given_by_requester[r] ?? null));
  bar("chart-received", others, others.map((l) => p.received_by_listener[l] ?? null));
  const alike = others.filter((l) => p.deviation[l] !== null && p.deviation[l] !== undefined).sort((x, y) => p.deviation[x] - p.deviation[y]);
  plot("chart-listener-dev", [{ type: "bar", x: alike, y: alike.map((l) => p.deviation[l]), marker: { color: "#4c78a8" } }], { yaxis: { title: "Typical gap (points)", rangemode: "tozero" } });
}

// "/listeners/mary-jo" opens Mary Jo's profile: lowercase, dashes for spaces.
const listenerSlug = (name) => name.trim().toLowerCase().replace(/\s+/g, "-");
const listenerHref = (name) => `/listeners/${encodeURIComponent(listenerSlug(name))}`;
let profileShown = null;

function renderListeners() {
  const select = $("#listener-select");
  const L = people(DATA.listeners);
  select.innerHTML = L.map((l) => `<option>${esc(l)}</option>`).join("");
  select.onchange = () => navigate(listenerHref(select.value));
  profileShown = null; // redrawn (theme, Active only): the route draws the profile again
}

// The profile the path names, else the one already showing. Someone hidden by
// Active only still opens from a link to them.
function showListener(slug) {
  const select = $("#listener-select");
  const name = slug ? DATA.listeners.find((l) => listenerSlug(l) === slug) : null;
  if (slug && !name) history.replaceState(null, "", "/listeners");
  else if (name && location.pathname !== listenerHref(name)) history.replaceState(null, "", listenerHref(name)); // "/listeners/DREW" -> "/listeners/drew"
  const pick = name || select.value; // no name: whoever was showing (the first, at the start)
  if (!pick) return;
  if (![...select.options].some((o) => o.value === pick)) select.insertAdjacentHTML("beforeend", `<option>${esc(pick)}</option>`);
  select.value = pick;
  if (pick !== profileShown) {
    profileShown = pick;
    renderListenerProfile(pick);
  }
}

function renderGenres() {
  const G = DATA.genres;
  if (!G) {
    $("#genres").innerHTML = "<p>Genres show up after the next data refresh.</p>";
    return;
  }
  const sup = sups(G.superlatives);
  const sc = (v) => `<strong class="${scoreClass(v)}">${fmt(v)}</strong>`;
  const items = [];
  if (sup.most_picked.genres.length) items.push(`Picked most: ${bold(sup.most_picked.genres)} (${plural(sup.most_picked.value, "album")})`);
  if (sup.most_loved.genres.length) items.push(`Loved most: ${bold(sup.most_loved.genres)} (${sc(sup.most_loved.value)} on average)`);
  if (sup.least_loved.genres.length) items.push(`Loved least: ${bold(sup.least_loved.genres)} (${sc(sup.least_loved.value)})`);
  if (sup.most_divisive.genres.length) items.push(`Scores spread widest: ${bold(sup.most_divisive.genres)}`);
  const split = sup.most_split;
  if (split.genres.length)
    items.push(`Splits us into camps: ${bold(split.genres)}${split.genres.length > 1 ? "" : ` (${split.more} of us like it more than usual, ${split.less} less)`}`);
  const varied = sup.most_varied_picker;
  if (varied.requesters.length) items.push(`Picks across the most genres: ${bold(varied.requesters)} (${varied.value}${varied.requesters.length > 1 ? " each" : ""})`);
  $("#genre-lede").innerHTML = items.length ? `<ul>${items.map((i) => `<li>${i}</li>`).join("")}</ul>` : "";

  const css = getComputedStyle(document.documentElement);
  const surface = css.getPropertyValue("--pico-card-background-color").trim() || "#fff";
  const gap = { color: surface, width: 2 };
  const cg = G.chart_genres;
  const stats = Object.fromEntries(G.genres.map((g) => [g.genre, g]));
  // "Other" is one row: the pipeline's totals over the folded-in genres.
  const rowFor = (g) => (g === "Other" ? G.other : stats[g]);
  const rows = cg.map(rowFor);

  // Ranked bars, biggest at the top. Share labels sit on the bars.
  const byCount = [...rows].sort((a, b) => a.album_count - b.album_count);
  plot("chart-genre-share", [{
    type: "bar", orientation: "h", y: byCount.map((r) => r.genre), x: byCount.map((r) => r.album_count),
    text: byCount.map((r) => `${Math.round(r.share * 100)}%`), textposition: "auto",
    marker: { color: byCount.map((r) => GENRE_COLORS[r.genre]), line: gap },
    hovertemplate: "%{y}: %{x} albums (%{text})<extra></extra>",
  }], { xaxis: { title: "Albums" }, margin: { t: 10, r: 10, b: 50, l: 100 } });

  const byScore = rows.filter((r) => r.album_mean !== null).sort((a, b) => a.album_mean - b.album_mean);
  plot("chart-genre-scores", [{
    type: "bar", orientation: "h", y: byScore.map((r) => r.genre), x: byScore.map((r) => r.album_mean),
    text: byScore.map((r) => fmt(r.album_mean)), textposition: "auto",
    marker: { color: byScore.map((r) => GENRE_COLORS[r.genre]), line: gap },
    hovertemplate: "%{y}: %{x:.1f} average album score<extra></extra>",
  }], { xaxis: { title: "Average album score", range: tightRange(byScore.map((r) => r.album_mean)) }, margin: { t: 10, r: 10, b: 50, l: 100 } });

  // Taste heatmap: diverging red (below their usual) - gray - blue (above).
  const L = people(DATA.listeners);
  const T = G.tastes;
  const z = L.map((l) => cg.map((g) => T[l]?.affinity[g] ?? null));
  const lim = Math.max(5, ...z.flat().filter((v) => v !== null).map(Math.abs));
  const mid = isDark() ? "#383838" : "#efefef";
  plot("chart-genre-taste", [{
    type: "heatmap", x: cg, y: L, z, zmin: -lim, zmax: lim, showscale: false, hoverongaps: false,
    colorscale: [[0, "#ec4647"], [0.5, mid], [1, "#257de0"]],
    text: z.map((row) => row.map((v) => (v === null ? "" : `${v > 0 ? "+" : ""}${v.toFixed(1)}`))),
    texttemplate: "%{text}",
    customdata: L.map((l) => cg.map((g) => [fmt(T[l]?.avg[g]), T[l]?.counts[g] ?? 0, fmt(T[l]?.mean)])),
    hovertemplate: "%{y} on %{x}: avg %{customdata[0]} over %{customdata[1]} albums<br>(their usual: %{customdata[2]})<extra></extra>",
    xgap: 2, ygap: 2,
  }], { yaxis: { autorange: "reversed" }, xaxis: { side: "top" }, margin: { t: 40, r: 10, b: 10, l: 90 } });

  const list = (gs) => (gs.length ? gs.map(genreTag).join(" ") : "—");
  renderTable($("#genre-favs"), [
    { key: "listener", label: "Listener" },
    { key: "fav", label: "Favorite", html: (r) => `${list(r.fav)} <small>${r.favBy}</small>` },
    { key: "least", label: "Least favorite", html: (r) => `${list(r.least)} <small>${r.leastBy}</small>` },
  ], L.map((l) => {
    const t = T[l];
    const by = (gs) => (gs.length ? `${t.affinity[gs[0]] > 0 ? "+" : ""}${fmt(t.affinity[gs[0]])}` : "");
    return { listener: l, fav: t.favorite, least: t.least_favorite, favBy: by(t.favorite), leastBy: by(t.least_favorite) };
  }));

  // Stacked bars: one segment per genre, 2px surface gaps between them.
  const stacked = (id, cats, counts, xTitle, shape = (v) => v) =>
    plot(id, cg.map((g) => ({
      type: "bar", name: g, x: cats, y: cats.map((c) => shape(counts[c]?.[g] ?? 0)),
      marker: { color: GENRE_COLORS[g], line: gap },
      hovertemplate: `%{x}: %{y} ${esc(g)}<extra></extra>`,
    })), { barmode: "stack", xaxis: { title: xTitle }, yaxis: { title: "Albums" }, legend: { orientation: "h", y: -0.25 }, margin: { t: 10, r: 10, b: 90, l: 50 } });
  // Slivers under one album (a quarter-Pop pick) are left out, so a bar can fall short of the person's picks.
  stacked("chart-genre-requesters", people(DATA.requesters), G.by_requester, "", (v) => (v < 1 ? 0 : v));
  stacked("chart-genre-decades", Object.keys(G.by_decade), G.by_decade, "");

  const pickers = people(DATA.requesters).filter((r) => G.variety[r]).sort((a, b) => G.variety[a] - G.variety[b] || b.localeCompare(a));
  plot("chart-genre-variety", [{
    type: "bar", orientation: "h", y: pickers, x: pickers.map((r) => G.variety[r]),
    text: pickers.map((r) => G.variety[r]), textposition: "auto",
    marker: { color: "#257de0", line: gap },
    hovertemplate: "%{y}: %{x} genres<extra></extra>",
  }], { xaxis: { title: "Genres", dtick: 1 }, margin: { t: 10, r: 10, b: 50, l: 100 } });

  const titles = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  renderTable($("#genre-table"), [
    { key: "genre", label: "Genre", html: (r) => genreTag(r.genre) },
    { key: "album_count", label: "Albums", num: true, html: (r) => fmtInt(r.album_count) },
    { key: "album_mean", label: "Average", num: true, html: (r) => `<span class="${scoreClass(r.album_mean)}">${fmt(r.album_mean)}</span>` },
    { key: "avg_album_stdev", label: "Spread", num: true, html: (r) => `<span title="How far apart our scores usually are on albums in this genre">${fmt(r.avg_album_stdev)}</span>` },
    { key: "split", label: "More / less", num: true, html: (r) => (r.camp ? `<span title="Listeners who score it above / below their usual">${r.camp.more} / ${r.camp.less}</span>` : "—") },
    { key: "best", label: "Best", html: (r) => titles(r.best_album_ids) },
    { key: "worst", label: "Worst", html: (r) => titles(r.worst_album_ids) },
  ], G.genres.map((g) => {
    const camp = g.camps && (ACTIVE_ONLY ? g.camps.active : g.camps);
    return { ...g, camp, split: camp ? Math.min(camp.more, camp.less) : null };
  }), { sortKey: "album_count" });

  const other = G.genres.filter((g) => !cg.includes(g.genre)).map((g) => g.genre);
  $("#genre-note").textContent =
    "Genres are RateYourMusic's, from the sheet, grouped into the club's top-level genres." +
    " Each album counts by its main genre, split evenly where a genre has two parents: a Pop Rock album is half Pop, half Rock." +
    (other.length ? ` Other = ${other.join(", ")}.` : "");
}

function fmtFans(n) {
  if (n === null || n === undefined) return "—";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${Math.round(n / 1e3)}k`;
  return String(n);
}

// Log axis labelled only at powers of ten (10, 100, 1k, ...).
// Popularity is a 0-100 rank among our picks, built from several sources
// (DATA.popularity_sources). These name a score and its raw numbers.
const popScore = (v) => (v === null || v === undefined ? "—" : String(Math.round(v)));
function popRaw(sources) {
  return (DATA.popularity_sources || [])
    .filter((s) => sources?.[s.name] !== null && sources?.[s.name] !== undefined)
    .map((s) => `${fmtFans(Math.round(sources[s.name]))} ${s.label}`)
    .join(" · ");
}
const albumPopRaw = (a) => popRaw(Object.fromEntries(Object.entries(a.popularity_sources || {}).map(([k, s]) => [k, s?.value])));

// Plain-English reading of a correlation coefficient.
// A correlation as words: lean(0.52, "likes popular albums more", "likes obscure albums more")
// gives "likes popular albums more (a strong pattern)". DESIGN.md: no r on the page.
function lean(r, pos, neg) {
  if (r === null || r === undefined) return "not enough data yet";
  const a = Math.abs(r);
  if (a < 0.1) return "no real pattern";
  return `${r > 0 ? pos : neg} (${a < 0.3 ? "a weak" : a < 0.5 ? "a clear" : "a strong"} pattern)`;
}
const bold = (list) => names(list.map((x) => `<strong>${esc(x)}</strong>`));

function describeR(r) {
  if (r === null || r === undefined) return "not enough data";
  const a = Math.abs(r);
  const strength = a < 0.1 ? "no real link" : a < 0.3 ? "a weak" : a < 0.5 ? "a moderate" : "a strong";
  if (a < 0.1) return strength;
  return `${strength} ${r > 0 ? "positive" : "negative"} link`;
}

function renderWorld() {
  const W = DATA.world;
  if (!W) {
    $("#world").innerHTML = "<p>This page fills in after the next data refresh.</p>";
    return;
  }
  const P = W.popularity, C = W.community, sup = sups(W.superlatives);
  const albumName = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  const who = (x, k = "listeners") => (x[k].length ? x[k].map(esc).join(", ") : "—");

  const popWord = P.pearson_r === null ? "" : Math.abs(P.pearson_r) < 0.1
    ? "How popular an album is says almost nothing about how we'll score it."
    : P.pearson_r > 0 ? "We tend to score popular albums a little higher." : "We tend to score obscure albums higher. Hipsters.";
  const follow = (r) => (r < 0.1 ? "have little to do with" : r < 0.3 ? "loosely follow" : r < 0.5 ? "follow" : "closely follow");
  const commWord = C.pearson_r === null ? "" : ` Our scores ${follow(C.pearson_r)} MusicBrainz raters', and we score ${fmt(Math.abs(C.avg_gap))} points ${C.avg_gap < 0 ? "lower" : "higher"} than them on average.`;
  $("#world-summary").textContent = popWord + commWord;

  const gem = P.hidden_gem_ids[0], flop = P.overhyped_ids[0];
  const whoB = (x, k = "listeners") => bold(x[k] || []);
  const facts = [];
  if (sup.biggest_hipster.listeners.length && sup.most_mainstream.listeners.length)
    facts.push(`${whoB(sup.most_mainstream)} likes popular albums most, and ${whoB(sup.biggest_hipster)} goes for the obscure ones.`);
  if (sup.most_in_tune.listeners.length && sup.most_contrarian.listeners.length)
    facts.push(`${whoB(sup.most_in_tune)} agrees with MusicBrainz raters most; ${whoB(sup.most_contrarian)} least.`);
  if (sup.deepest_digger.requesters.length)
    facts.push(`${whoB(sup.deepest_digger, "requesters")} digs deepest: their typical pick has a popularity of <strong>${popScore(sup.deepest_digger.value)}</strong>.`);
  if (gem) facts.push(`Hidden gem: <strong>${albumName(P.hidden_gem_ids)}</strong>, <span class="${scoreClass(ALBUMS.get(gem).mean)}">${fmt(ALBUMS.get(gem).mean)}</span> from us with a popularity of just ${popScore(ALBUMS.get(gem).popularity)}.`);
  if (flop) facts.push(`Overhyped: <strong>${albumName(P.overhyped_ids)}</strong>, <span class="${scoreClass(ALBUMS.get(flop).mean)}">${fmt(ALBUMS.get(flop).mean)}</span> from us despite a popularity of ${popScore(ALBUMS.get(flop).popularity)}.`);
  $("#world-facts").innerHTML = facts.join(" ");

  // Scatter: popularity vs club score, colored by genre.
  const withPop = DATA.albums.filter((a) => a.popularity !== null && a.mean !== null);
  const genreOf = (a) => DATA.genres?.album_genre[a.album_id] || "Other";
  const genresShown = DATA.genres ? DATA.genres.chart_genres : ["Other"];
  const ring = { color: getComputedStyle(document.documentElement).getPropertyValue("--pico-card-background-color").trim() || "#fff", width: 2 };
  $("#world-pop-r").textContent = P.pearson_r === null ? "" : `Across the club, ${lean(P.pearson_r, "popular albums score higher", "obscure albums score higher")}.`;
  plot("chart-world-pop", trendTrace(P.trend).concat(genresShown.map((g) => {
    const pts = withPop.filter((a) => genreOf(a) === g);
    return {
      type: "scatter", mode: "markers", name: g,
      x: pts.map((a) => a.popularity), y: pts.map((a) => a.mean), albumIds: pts.map((a) => a.album_id),
      text: pts.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
      customdata: pts.map(albumPopRaw),
      hovertemplate: "%{text}<br>Popularity %{x:.0f} · %{y:.1f} from us<br>%{customdata}<extra></extra>",
      marker: { size: 10, color: GENRE_COLORS[g] || "#999", line: ring },
    };
  })), { xaxis: { title: "Popularity among our picks", range: [0, 100] }, yaxis: { title: "Club average" }, legend: { orientation: "h", y: -0.2 }, margin: { t: 10, r: 10, b: 90, l: 60 } });

  const bands = P.bands.filter((b) => b.album_count);
  const range = (b, i) => {
    const next = P.bands[P.bands.indexOf(b) + 1];
    return next ? `popularity ${b.min}–${next.min}` : `popularity ${b.min}+`;
  };
  plot("chart-world-bands", [{
    type: "bar", x: bands.map((b) => b.label), y: bands.map((b) => b.album_mean),
    text: bands.map((b) => plural(b.album_count, "album")), textposition: "auto",
    customdata: bands.map(range),
    hovertemplate: "%{x} (%{customdata})<br>%{y:.1f} average · %{text}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { yaxis: { title: "Average album score", range: tightRange(bands.map((b) => b.album_mean)) } });

  const reqs = W.requesters.filter((r) => r.median_popularity !== null && shown(r.requester));
  plot("chart-world-pickers", [{
    type: "bar", orientation: "h", y: reqs.map((r) => r.requester), x: reqs.map((r) => r.median_popularity),
    text: reqs.map((r) => popScore(r.median_popularity)), textposition: "auto",
    customdata: reqs.map((r) => `${r.deep_cuts} of ${r.picks} picks are deep cuts`),
    hovertemplate: "%{y}: typical pick has popularity %{text}<br>%{customdata}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { xaxis: { title: "Popularity of their typical pick", range: [0, 100] }, yaxis: { autorange: "reversed" }, margin: { t: 10, r: 10, b: 50, l: 80 } });

  // Scatter: community rating vs club score, with a dashed "agree" line.
  const rated = DATA.albums.filter((a) => a.community !== null && a.community_votes >= C.min_votes && a.mean !== null);
  $("#world-comm-r").textContent = `Albums above the dotted line, we liked more than they did. ${C.album_count} albums with ${C.min_votes}+ votes.`;
  const lo = Math.min(...rated.map((a) => Math.min(a.mean, a.community)), 100), hi = Math.max(...rated.map((a) => Math.max(a.mean, a.community)), 0);
  plot("chart-world-comm", [
    { type: "scatter", mode: "lines", x: [lo, hi], y: [lo, hi], line: { dash: "dot", color: "#9c9c9c", width: 2 }, hoverinfo: "skip", name: "Same score" },
    ...trendTrace(C.trend),
    {
      type: "scatter", mode: "markers", name: "Albums",
      x: rated.map((a) => a.community), y: rated.map((a) => a.mean), albumIds: rated.map((a) => a.album_id),
      text: rated.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
      customdata: rated.map((a) => a.community_votes),
      hovertemplate: "%{text}<br>MusicBrainz %{x:.0f} (%{customdata} votes) · us %{y:.1f}<extra></extra>",
      marker: { size: 10, color: "#257de0", line: ring },
    },
  ], { showlegend: false, xaxis: { title: "MusicBrainz community rating (stars × 20)" }, yaxis: { title: "Club average" } });

  const gapCols = [
    { key: "album", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
    { key: "club", label: "Us", num: true },
    { key: "community", label: "MusicBrainz", num: true, html: (r) => `${fmt(r.community, 0)} <small>(${r.votes})</small>` },
    { key: "delta", label: "Gap", num: true, html: (r) => `<span class="${r.delta < 0 ? "score-bad" : "score-good"}">${r.delta > 0 ? "+" : ""}${fmt(r.delta)}</span>` },
  ];
  renderTable($("#world-we-loved"), gapCols, C.we_loved_more);
  renderTable($("#world-they-loved"), gapCols, C.world_loved_more);

  renderTable($("#world-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "popularity_r", label: "Popularity", html: (r) => esc(lean(r.popularity_r, "likes popular albums more", "likes obscure albums more")) },
    { key: "community_r", label: "MusicBrainz raters", html: (r) => esc(lean(r.community_r, "agrees with them", "disagrees with them")) },
  ], people(DATA.listeners).map((l) => ({ listener: l, ...W.listeners[l] })), { sortKey: "popularity_r" });

  $("#world-note").textContent =
    `Popularity ranks each album among our picks from 0 to 100, averaging its rank in ${names((DATA.popularity_sources || []).map((s) => s.label))}: 50 is a typical pick for us, and each band holds about a quarter of our albums (${P.album_count} albums found). ` +
    `Community ratings are MusicBrainz user star ratings × 20, counted only with ${C.min_votes}+ votes. ` +
    `"Gap" is how far our score sits from theirs beyond the usual ${fmt(Math.abs(C.avg_gap))}-point difference. ` +
    "Critic sites like Metacritic don't offer data we can use.";
}

function renderLength() {
  const L = DATA.length;
  const box = $("#length-lede").closest("article");
  if (!L || !L.album_count) {
    box.hidden = true;
    return;
  }
  const sup = sups(L.superlatives);
  const who = (x) => (x.listeners.length ? x.listeners.map(esc).join(", ") : "—");
  const named = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  const len = (ids) => (ids.length ? fmtMin(ALBUMS.get(ids[0]).duration) : "");
  $("#length-r").textContent = L.pearson_r === null ? "" : `Across the club, ${lean(L.pearson_r, "longer albums score higher", "shorter albums score higher")}.`;
  const longest = L.longest_ids[0], shortest = L.shortest_ids[0];
  let text = `We've listened to <strong>${fmt(L.total_hours, 0)} hours</strong> of music across ${L.album_count} albums, ${fmt(L.median_minutes, 0)} minutes for a typical one.`;
  if (longest && shortest) text += ` The longest was <strong>${named(L.longest_ids)}</strong> (${len(L.longest_ids)}); the shortest, <strong>${named(L.shortest_ids)}</strong> (${len(L.shortest_ids)}).`;
  if (sup.likes_them_long.listeners.length) text += ` ${bold(sup.likes_them_long.listeners)} likes them long`;
  if (sup.likes_them_short.listeners.length) text += `${sup.likes_them_long.listeners.length ? "; " : " "}${bold(sup.likes_them_short.listeners)} prefers them short`;
  if (sup.likes_them_long.listeners.length || sup.likes_them_short.listeners.length) text += ".";
  $("#length-lede").innerHTML = text;

  const pts = DATA.albums.filter((a) => a.duration && a.mean !== null);
  const ring = { color: getComputedStyle(document.documentElement).getPropertyValue("--pico-card-background-color").trim() || "#fff", width: 2 };
  plot("chart-length-scatter", [...trendTrace(L.trend), {
    type: "scatter", mode: "markers",
    x: pts.map((a) => a.duration / 60), y: pts.map((a) => a.mean), albumIds: pts.map((a) => a.album_id),
    text: pts.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
    customdata: pts.map((a) => `${fmtMin(a.duration)} · ${a.track_count ?? "?"} tracks`),
    hovertemplate: "%{text}<br>%{customdata} · %{y:.1f} from us<extra></extra>",
    marker: { size: 9, color: "#257de0", line: ring },
  }], { showlegend: false, xaxis: { title: "Running time (minutes)" }, yaxis: { title: "Club average" } });

  const bands = L.bands.filter((b) => b.album_count);
  plot("chart-length-bands", [{
    type: "bar", x: bands.map((b) => b.label), y: bands.map((b) => b.album_mean),
    text: bands.map((b) => plural(b.album_count, "album")), textposition: "auto",
    hovertemplate: "%{x}: %{y:.1f} average · %{text}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { yaxis: { title: "Average album score", range: tightRange(bands.map((b) => b.album_mean)) } });

  renderTable($("#length-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "r", label: "Score vs. length", html: (r) => esc(lean(r.r, "likes them longer", "likes them shorter")) },
    { key: "n", label: "Albums", num: true, html: (r) => fmtInt(r.n) },
  ], people(DATA.listeners).map((l) => ({ listener: l, ...L.listeners[l] })), { sortKey: "r" });
}

// Average track length: each album's running time over its track count.
function renderTrackLength() {
  const T = DATA.track_length;
  const box = $("#track-lede").closest("article");
  if (!T || !T.album_count) {
    box.hidden = true;
    return;
  }
  const perTrack = (a) => a.duration / a.track_count;
  const sup = sups(T.superlatives);
  const named = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  const len = (ids) => fmtMin(perTrack(ALBUMS.get(ids[0])));
  $("#track-r").textContent = T.pearson_r === null ? "" : `Across the club, ${lean(T.pearson_r, "albums with longer tracks score higher", "albums with shorter tracks score higher")}.`;
  let text = `A typical album's tracks run <strong>${fmtMin(T.median_minutes * 60)}</strong> each.`;
  if (T.longest_ids.length && T.shortest_ids.length)
    text += ` The longest are on <strong>${named(T.longest_ids)}</strong> (${len(T.longest_ids)} a track); the shortest, on <strong>${named(T.shortest_ids)}</strong> (${len(T.shortest_ids)}).`;
  const long = sup.likes_them_long.listeners, short = sup.likes_them_short.listeners;
  if (long.length) text += ` ${bold(long)} likes long tracks`;
  if (short.length) text += `${long.length ? "; " : " "}${bold(short)} prefer${short.length > 1 ? "" : "s"} short ones`;
  if (long.length || short.length) text += ".";
  if (T.year_r !== null && Math.abs(T.year_r) >= 0.1)
    text += ` Newer albums ${lean(T.year_r, "have longer tracks", "have shorter tracks")}.`;
  $("#track-lede").innerHTML = text;

  const pts = DATA.albums.filter((a) => a.duration && a.track_count && a.mean !== null);
  const ring = { color: getComputedStyle(document.documentElement).getPropertyValue("--pico-card-background-color").trim() || "#fff", width: 2 };
  plot("chart-track-scatter", [...trendTrace(T.trend), {
    type: "scatter", mode: "markers",
    x: pts.map((a) => perTrack(a) / 60), y: pts.map((a) => a.mean), albumIds: pts.map((a) => a.album_id),
    text: pts.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
    customdata: pts.map((a) => `${fmtMin(perTrack(a))} a track · ${a.track_count} tracks`),
    hovertemplate: "%{text}<br>%{customdata} · %{y:.1f} from us<extra></extra>",
    marker: { size: 9, color: "#257de0", line: ring },
  }], { showlegend: false, xaxis: { title: "Average track length (minutes)" }, yaxis: { title: "Club average" } });

  const bands = T.bands.filter((b) => b.album_count);
  plot("chart-track-bands", [{
    type: "bar", x: bands.map((b) => b.label), y: bands.map((b) => b.album_mean),
    text: bands.map((b) => plural(b.album_count, "album")), textposition: "auto",
    hovertemplate: "%{x}: %{y:.1f} average · %{text}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { yaxis: { title: "Average album score", range: tightRange(bands.map((b) => b.album_mean)) } });

  renderTable($("#track-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "r", label: "Score vs. track length", html: (r) => esc(lean(r.r, "likes longer tracks", "likes shorter tracks")) },
    { key: "n", label: "Albums", num: true, html: (r) => fmtInt(r.n) },
  ], people(DATA.listeners).map((l) => ({ listener: l, ...T.listeners[l] })), { sortKey: "r" });
}

// "On this page" links to each article with a data-toc label. Buttons that
// scroll, not #links, so the address stays the page's.
function renderToc(nav, page) {
  const articles = [...page.querySelectorAll("article[data-toc]")];
  nav.innerHTML = `<ul>${articles.map((_, i) => `<li><button type="button" data-i="${i}">${esc(articles[i].dataset.toc)}</button></li>`).join("")}</ul>`;
  const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  nav.querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => articles[+b.dataset.i].scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" })));
}

function renderStats() {
  const s = DATA.stats;
  const sup = sups(s.superlatives);
  const whoS = (x) => bold(x.listeners);
  const sc = (v) => `<strong class="${scoreClass(v)}">${fmt(v)}</strong>`;
  const lines = [];
  if (sup.harshest.listeners.length && sup.most_generous.listeners.length)
    lines.push(`${whoS(sup.harshest)} is the harshest critic (${sc(sup.harshest.value)} on average) and ${whoS(sup.most_generous)} the most generous (${sc(sup.most_generous.value)}).`);
  if (sup.most_consistent.listeners.length && sup.most_volatile.listeners.length)
    lines.push(`${whoS(sup.most_consistent)} is the most predictable scorer; ${whoS(sup.most_volatile)} is all over the place.`);
  if (sup.most_active.listeners.length) lines.push(`${whoS(sup.most_active)} has scored the most albums (${fmtInt(sup.most_active.value)}).`);
  $("#stats-lede").innerHTML = lines.join(" ");
  renderToc($("#stats-toc"), $("#stats"));

  const L = people(DATA.listeners);
  heatmap("chart-matrix", L, people(DATA.requesters), (l, r) => DATA.listener_requester[l]?.[r] ?? null, { zmin: CMIN, zmax: CMAX });
  const dev = DATA.deviation;
  heatmap("chart-deviation", [...L, "average"], L, (a, b) => (a === "average" ? dev.average[b] : dev.matrix[a]?.[b]) ?? null, { colorscale: GYR });

  const titles = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  renderTable($("#requester-table"), [
    { key: "requester", label: "Requester" },
    { key: "picks", label: "Picks", num: true, html: (r) => fmtInt(r.picks) },
    { key: "avg_reception", label: "From others", num: true, html: (r) => `<span class="${scoreClass(r.avg_reception)}">${fmt(r.avg_reception)}</span>` },
    { key: "best", label: "Best received", html: (r) => titles(r.best_album_ids) },
    { key: "worst", label: "Worst received", html: (r) => titles(r.worst_album_ids) },
  ], s.requesters.filter((r) => shown(r.requester)), { sortKey: "avg_reception" });

  plot("chart-decades", [{
    type: "bar", x: s.decades.map((d) => d.decade), y: s.decades.map((d) => d.mean),
    text: s.decades.map((d) => plural(d.album_count, "album")), textposition: "auto",
    marker: { color: s.decades.map((d) => d.mean), colorscale: RYG, cmin: CMIN, cmax: CMAX },
  }], { yaxis: { title: "Avg score", range: tightRange(s.decades.map((d) => d.mean)) } });
  // Best and worst of each decade; the chart already says how each decade averages.
  const scored = (ids) => (ids.length ? ALBUMS.get(ids[0]).mean : null);
  const albumsCell = (ids) => ids.map((id) => {
    const a = ALBUMS.get(id);
    return `<a href="${albumHref(id)}">${esc(a.album)}</a> <strong class="${scoreClass(a.mean)}">${fmt(a.mean)}</strong><br><small class="muted">${esc(a.artist)}</small>`;
  }).join("<br>") || "—";
  renderTable($("#decade-table"), [
    { key: "decade", label: "Decade" },
    { key: "best_score", label: "Best", html: (r) => albumsCell(r.best_album_ids) },
    // A decade with one album (or one tie) has no separate worst.
    { key: "worst_score", label: "Worst", html: (r) => (r.album_count > 1 && r.best_score !== r.worst_score ? albumsCell(r.worst_album_ids) : "—") },
  ], s.decades.map((d) => ({ ...d, best_score: scored(d.best_album_ids), worst_score: scored(d.worst_album_ids) })));

  const yc = s.year_correlation;
  $("#pearson").textContent = yc.pearson_r === null ? "" : `Across the club, ${lean(yc.pearson_r, "newer albums score higher", "older albums score higher")}.`;
  plot("chart-years", [...trendTrace(yc.trend), {
    type: "scatter", mode: "markers",
    x: yc.points.map((p) => p.release_year), y: yc.points.map((p) => p.mean), albumIds: yc.points.map((p) => p.album_id),
    text: yc.points.map((p) => `${ALBUMS.get(p.album_id)?.album} — ${ALBUMS.get(p.album_id)?.artist}`),
    hovertemplate: "%{text}<br>%{x}: %{y:.1f}<extra></extra>",
    marker: { size: 10, color: yc.points.map((p) => p.mean), colorscale: RYG, cmin: CMIN, cmax: CMAX },
  }], { showlegend: false, xaxis: { title: "Release year" }, yaxis: { title: "Avg score" } });

  const tl = s.timeline;
  plot("chart-timeline", [
    { type: "scatter", mode: "lines", x: tl.map((t) => t.date), y: tl.map((t) => t.cumulative), line: { color: "#4c78a8" }, hoverinfo: "skip" },
    {
      type: "scatter", mode: "markers", x: tl.map((t) => t.date), y: tl.map((t) => t.cumulative), albumIds: tl.map((t) => t.album_id),
      text: tl.map((t) => `${ALBUMS.get(t.album_id)?.album} — ${fmt(t.mean)}`), hovertemplate: "%{x}<br>%{text}<extra></extra>",
      marker: { size: 9, color: tl.map((t) => t.mean), colorscale: RYG, cmin: CMIN, cmax: CMAX },
    },
  ], { showlegend: false, yaxis: { title: "Albums reviewed" } });

  renderTable($("#hot-takes"), [
    { key: "listener", label: "Listener" },
    { key: "album", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
    { key: "score", label: "Score", num: true },
    { key: "club_avg", label: "Everyone else", num: true },
    { key: "delta", label: "Difference", num: true, html: (r) => `<span class="${r.delta < 0 ? "score-bad" : "score-good"}">${r.delta > 0 ? "+" : ""}${fmt(r.delta)}</span>` },
  ], byListener(s.hot_takes));
  renderLength();
  renderTrackLength();
}

// ---------------------------------------------------------------------------
// Predict ("Who'll like it?")
// ---------------------------------------------------------------------------

const signed = (v, digits = 1) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(digits)}`;

function levelText(factor, levels) {
  if (factor === "requester") return `${levels[0]}'s picks`;
  if (factor === "own") return "own pick";
  if (factor === "age") return `${levels[0]} years old`;
  if (factor === "trend") return "lately";
  if (factor === "anchor") return "toward the club's usual";
  return levels.join(" / ");
}

function whyText(reasons) {
  const shown = reasons.filter((r) => Math.abs(r.effect) >= 0.5).slice(0, 3);
  if (!shown.length) return `<span class="why">about their usual</span>`;
  return `<span class="why">${shown
    .map((r) => `<span class="${r.effect > 0 ? "up" : "down"}">${signed(r.effect)}</span> ${esc(levelText(r.factor, r.levels))}`)
    .join(" · ")}</span>`;
}

// Same arithmetic as predict.features and predict.Model.predict in the
// pipeline. ``inputs``: {genre: [..], requester, popularity, age, trend}.
function predictFeatures(inputs, listener) {
  const P = DATA.predictions, sc = P.model.scales, out = [];
  const genres = inputs.genre || [];
  genres.forEach((g) => out.push(["genre", g, 1 / genres.length]));
  if (inputs.requester && inputs.requester === listener) out.push(["own", P.own_pick, 1]);
  else if (inputs.requester) out.push(["requester", inputs.requester, 1]);
  for (const f of ["popularity", "age", "trend"]) {
    const x = inputs[f];
    if (x !== null && x !== undefined) out.push([f, f, (x - sc[f][0]) / sc[f][1]]);
  }
  return out;
}

function predictScore(listener, inputs) {
  const m = DATA.predictions.model;
  const start = m.club_mean + (m.anchors[listener] ?? 0);
  const parts = {};
  for (const [f, level, x] of predictFeatures(inputs, listener)) {
    parts[f] = (parts[f] ?? 0) + x * ((m.club[f]?.[level] ?? 0) + (m.personal[listener]?.[f]?.[level] ?? 0));
  }
  const total = start + Object.values(parts).reduce((a, b) => a + b, 0);
  parts.anchor = start - (m.listener_means[listener] ?? m.club_mean);
  return { predicted: Math.max(SCALE.min, Math.min(SCALE.max, total)), parts };
}

// The popularity band a 0-100 score falls in, and each band's middle score.
function popBands() {
  const b = DATA.predictions.popularity_bands;
  return b.map(([low, label], i) => ({ label, low, mid: (low + (b[i + 1]?.[0] ?? 100)) / 2 }));
}
const popBandOf = (v) => popBands().filter((b) => v >= b.low).at(-1);

// A score with a bar in its score color, scaled over the club's usual range.
function scoreBar(v) {
  const pct = Math.max(0, Math.min(100, ((v - AXIS_MIN) / (SCALE.max - AXIS_MIN)) * 100));
  return `<span class="bar-cell ${scoreClass(v)}"><span class="bar-track"><span class="bar-fill" style="width:${pct.toFixed(1)}%"></span></span><strong>${fmt(v)}</strong></span>`;
}

function predictionCols() {
  return [
    { key: "listener", label: "Listener" },
    { key: "predicted", label: "Predicted", num: true, html: (r) => scoreBar(r.predicted) },
    { key: "average", label: "Their usual", num: true },
    { key: "why", label: "Why", html: (r) => whyText(r.reasons) },
  ];
}

// Redraws the "Try an album" table from the form; set by renderPredictForm.
let predictDraw = () => {};

// Builds the "Try an album" form, with every field blank. The album is
// scored as the next pick, picked this year.
function renderPredictForm(P) {
  const opts = (values, blank) =>
    `<option value="">${blank}</option>` + values.map((v) => `<option>${esc(v)}</option>`).join("");
  const thisYear = new Date().getFullYear();
  $("#predict-form").innerHTML = [
    `<label>Requester<select id="pf-requester">${opts(people(DATA.requesters), "Nobody in particular")}</select></label>`,
    `<label>Genre<select id="pf-genre1">${opts(P.levels.genre, "Unknown")}</select></label>`,
    `<label>Second genre<select id="pf-genre2">${opts(P.levels.genre, "None")}</select></label>`,
    `<label>Released<input id="pf-year" type="number" min="1900" max="${thisYear}" step="1" placeholder="Year" inputmode="numeric"></label>`,
    `<label>Popularity<select id="pf-popularity"><option value="">Unknown</option>${popBands().map((b) => `<option value="${b.mid}">${esc(b.label)}</option>`).join("")}</select></label>`,
  ].join("");
  const val = (id) => $(`#${id}`)?.value || "";
  predictDraw = () => {
    const year = parseInt(val("pf-year"), 10);
    const pop = val("pf-popularity");
    const inputs = {
      requester: val("pf-requester") || null,
      genre: [...new Set([val("pf-genre1"), val("pf-genre2")].filter(Boolean))],
      popularity: pop ? Number(pop) : null,
      age: year >= 1900 && year <= thisYear ? thisYear - year : null,
      trend: P.next_trend,
    };
    const preds = people(P.listeners).map((l) => {
      const { predicted, parts } = predictScore(l, inputs);
      const own = inputs.requester === l;
      const levels = {
        genre: inputs.genre,
        requester: inputs.requester && !own ? [inputs.requester] : [],
        own: own ? [P.own_pick] : [],
        popularity: inputs.popularity !== null ? [popBandOf(inputs.popularity).label] : [],
        age: inputs.age !== null ? [String(inputs.age)] : [],
      };
      const reasons = Object.keys(parts)
        .filter((f) => levels[f] === undefined || levels[f].length)
        .map((f) => ({ factor: f, levels: levels[f] || [], effect: parts[f] }))
        .sort((a, b) => Math.abs(b.effect) - Math.abs(a.effect));
      return { listener: l, predicted, average: P.model.listener_means[l], reasons };
    });
    renderTable($("#predict-try"), predictionCols(), preds, { sortKey: "predicted" });
  };
  $("#predict-form").querySelectorAll("select, input").forEach((s) => s.addEventListener("input", predictDraw));
  predictDraw();
}

// Sets the form from an album's details ({genre: [...], year, popularity},
// as the pipeline publishes them for upcoming albums and the lookup box
// finds them) and a requester. A genre the club has never scored is left
// out; of the rest, the first two are used.
function fillPredictForm(details, requester) {
  const set = (id, value) => {
    const el = $(`#${id}`);
    if (!el) return;
    el.value = value ?? "";
    if (el.value !== String(value ?? "")) el.value = "";
  };
  const d = details || {};
  const known = new Set(DATA.predictions?.levels.genre || []);
  const genres = (d.genre || []).filter((g) => known.has(g));
  set("pf-requester", requester);
  set("pf-genre1", genres[0]);
  set("pf-genre2", genres[1]);
  set("pf-year", d.year);
  // A known score is kept exactly (as an extra choice, "Massive (79)"), not
  // rounded to its band's middle, so the guesses match the pipeline's.
  const pop = $("#pf-popularity");
  if (pop) {
    pop.querySelector("option[data-exact]")?.remove();
    if (d.popularity !== null && d.popularity !== undefined) {
      const v = Math.round(d.popularity);
      pop.insertAdjacentHTML("beforeend", `<option data-exact value="${d.popularity}">${esc(popBandOf(d.popularity).label)} (${v})</option>`);
      pop.value = String(d.popularity);
    } else pop.value = "";
  }
  predictDraw();
}

const lookupDetails = (res) => ({ genre: res.genres, year: res.year, popularity: res.popularity });

// The last album found with the lookup box, so a redraw (say, flipping
// "Active only") keeps it in the form instead of going back to the next pick.
let lastLookup = null;

// The "Look it up" box: asks the Worker about any album and fills the form.
function setupPredictLookup() {
  const form = $("#predict-lookup");
  const note = $("#predict-lookup-note");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const artist = form.artist.value.trim();
    const album = form.album.value.trim();
    if (!artist || !album) return;
    const button = form.querySelector("button");
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    note.textContent = "Looking it up…";
    try {
      const resp = await fetch(`/api/album-lookup?${new URLSearchParams({ artist, album })}`);
      const res = await resp.json();
      if (resp.status === 404 && res.found === false) {
        note.textContent = "Couldn't find that one. Check the spelling, or set the details below.";
        return;
      }
      if (!resp.ok) throw new Error(res.error || resp.statusText);
      lastLookup = res;
      fillPredictForm(lookupDetails(res), $("#pf-requester")?.value);
      note.innerHTML = lookupSentence(res);
    } catch (err) {
      note.textContent = "The lookup didn't work just now. Try again in a minute, or set the details below.";
    } finally {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    }
  };
}

function lookupSentence(res) {
  const facts = [];
  if (res.genres.length) facts.push(esc(res.genres.slice(0, 2).join(" and ")));
  if (res.popularity !== null) facts.push(`popularity ${popScore(res.popularity)}`);
  if (res.seconds) facts.push(`${Math.round(res.seconds / 60)} minutes`);
  const year = res.year ? ` (${res.year})` : "";
  let s = `Found <strong>${esc(res.album)}</strong> by ${esc(res.artist)}${year}${facts.length ? `: ${facts.join(", ")}` : ""}.`;
  if (!res.genres.length && res.unmatched_genres?.length) {
    s += ` None of its genres online (${esc(res.unmatched_genres.slice(0, 4).join(", "))}) match the club's genre list, so genre is left out of this prediction.`;
  }
  if (!res.complete) s += " Some details didn't come through; looking it up again in a few minutes may fill them in.";
  return s;
}

function renderPredict() {
  const P = DATA.predictions;
  if (!P) {
    $("#predict-upcoming").innerHTML = "<p>Predictions arrive with the next data refresh.</p>";
    return;
  }
  $("#predict-upcoming").innerHTML = P.upcoming.length
    ? P.upcoming.map((u, i) => `
      <article>
        <header>Who'll like it?</header>
        ${albumBlock(u.album_id, { size: "big" })}
        <div class="table-wrap"><table id="predict-table-${i}" class="striped"></table></div>
      </article>`).join("")
    : `<article><header>Who'll like it?</header><p>Add the next pick to the sheet, with no scores yet, and the predictions show up here. Meanwhile, try one below.</p></article>`;
  P.upcoming.forEach((u, i) => renderTable($(`#predict-table-${i}`), predictionCols(), byListener(u.predictions), { sortKey: "predicted" }));
  renderPredictForm(P);
  setupPredictLookup();
  const next = P.upcoming[P.upcoming.length - 1];
  if (lastLookup) fillPredictForm(lookupDetails(lastLookup), next?.requester);
  else if (next) fillPredictForm(next.details, next.requester);
  else $("#predict-try-box").open = true;

  const a = P.accuracy;
  const pct = (v) => (v === null ? "—" : `${Math.round(v * 100)}%`);
  $("#predict-accuracy").innerHTML = a.count
    ? `Predicting each past album with its scores hidden, the guesses were off by <strong>${fmt(a.model_mae)}</strong> points on average. ` +
      `Just guessing each person's usual score would be off by <strong>${fmt(a.baseline_mae)}</strong>. ` +
      `<strong>${pct(a.within_10)}</strong> of guesses landed within 10 points.`
    : "Not enough scores yet to check the guesses.";
  renderTable($("#predict-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "model_mae", label: "Typical miss", num: true },
    { key: "baseline_mae", label: "Guessing their usual", num: true },
    { key: "within_10", label: "Within 10", num: true, html: (r) => pct(r.within_10) },
    { key: "count", label: "Scores", num: true, html: (r) => fmtInt(r.count) },
  ], people(P.listeners).map((l) => ({ listener: l, ...a.listeners[l] })), { sortKey: "model_mae", desc: false });

  const pastCols = [
    { key: "listener", label: "Listener" },
    { key: "album", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
    { key: "baseline", label: "Their usual", num: true },
    { key: "predicted", label: "Guessed", num: true, html: (r) => `<span class="${scoreClass(r.predicted)}">${fmt(r.predicted)}</span>` },
    { key: "score", label: "Gave", num: true, html: (r) => `<span class="${scoreClass(r.score)}">${fmt(r.score)}</span>` },
  ];
  renderTable($("#predict-surprises"), pastCols, byListener(P.surprises));
  // Older payloads have no closest calls; hide the section until the next refresh.
  const closestBox = $("#predict-closest").closest("article");
  closestBox.hidden = !P.closest?.length;
  if (P.closest?.length) {
    $("#predict-closest-note").textContent = `Scores the model called best, among those at least ${P.closest_min_swing} points from the person's usual.`;
    renderTable($("#predict-closest"), pastCols, byListener(P.closest));
  }

  $("#predict-note").textContent =
    `Each guess starts from the listener's usual score, pulled a little toward the club's (an unusually high or low average is partly luck of the draw), ` +
    `then adjusts for the album: its genre, whose pick it is (people score their own picks higher), how popular it is, how old the record was when picked, and how our scores have drifted lately. ` +
    `Each adjustment combines the whole club's taste with the listener's own, leaning on the club's where they've heard few albums like it, and recent albums count more than old ones. ` +
    `Decade, length and outside ratings were tested and left out: they didn't improve guesses. Listeners with fewer than 5 scores aren't predicted.`;
}

// ---------------------------------------------------------------------------
// One album (#album/<id>)
// ---------------------------------------------------------------------------

const ordinal = (n) => {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
};
const signedScore = (v) => `<span class="${v < 0 ? "score-bad" : "score-good"}">${signed(v)}</span>`;
const quoted = (t) => `“${esc(t)}”`;

function listenLinks(a) {
  const q = encodeURIComponent(`${a.artist} ${a.album}`);
  return `Listen on <a href="https://open.spotify.com/search/${q}" target="_blank" rel="noopener">Spotify</a> or <a href="https://www.deezer.com/search/${q}" target="_blank" rel="noopener">Deezer</a>`;
}

function albumLede(a, P) {
  const rs = P.reviews;
  if (!rs.length) {
    const upcoming = DATA.predictions?.upcoming?.some((u) => u.album_id === a.album_id);
    return `Nobody has scored it yet.${upcoming ? " Here's who the model thinks will like it." : ""}`;
  }
  const place = P.rank === 1 ? `our favorite of all <strong>${P.ranked}</strong> albums`
    : P.rank === P.ranked ? `our least favorite of all <strong>${P.ranked}</strong> albums`
    : `our <strong>${ordinal(P.rank)}</strong> favorite of ${P.ranked}`;
  let s = `We gave it <strong class="${scoreClass(a.mean)}">${fmt(a.mean)}</strong>, ${place}.`;
  if (rs.length > 1) {
    const hi = rs[0].score, lo = rs[rs.length - 1].score;
    const who = (v) => bold(rs.filter((r) => r.score === v).map((r) => r.listener));
    s += hi - lo <= 10
      ? ` We mostly agreed: every score landed between <strong>${fmt(lo, 0)}</strong> and <strong>${fmt(hi, 0)}</strong>.`
      : ` ${who(hi)} liked it most (<span class="${scoreClass(hi)}">${fmt(hi, 0)}</span>), ${who(lo)} least (<span class="${scoreClass(lo)}">${fmt(lo, 0)}</span>).`;
  }
  const fav = P.shared.find((t) => t.side === "favorite");
  const least = P.shared.find((t) => t.side === "least_favorite");
  if (fav) s += ` <strong>${fav.listeners.length}</strong> of us named ${quoted(fav.track)} the best track.`;
  if (least) s += ` ${quoted(least.track)} was the low point for <strong>${least.listeners.length}</strong>.`;
  if (P.predicted_count >= 2) {
    const guess = `<strong class="${scoreClass(P.predicted_mean)}">${fmt(P.predicted_mean)}</strong>`;
    s += P.predicted_count === rs.length
      ? ` Blind to these scores, the model guessed ${guess} on average.`
      : ` Blind to these scores, the model guessed ${guess} on average for the ${P.predicted_count} of us it predicts; they gave <strong class="${scoreClass(P.predicted_actual_mean)}">${fmt(P.predicted_actual_mean)}</strong>.`;
  }
  return s;
}

function albumAbout(a, P) {
  const bits = [];
  // Subgenres from the sheet's Genre column; hovering one shows where it sits (genre_tree.txt).
  const sub = (n) => {
    const path = DATA.subgenre_paths?.[n];
    return path?.length > 1 ? `<span title="${esc(path.join(" › "))}">${esc(n)}</span>` : esc(n);
  };
  if (a.genres?.length) bits.push(`${a.genres.map(genreTag).join(" ")}${a.subgenres?.length ? ` <span class="muted">${a.subgenres.map(sub).join(", ")}.</span>` : ""}`);
  if (a.duration) bits.push(`<strong>${Math.round(a.duration / 60)}</strong> minutes${a.track_count ? ` over ${plural(a.track_count, "track")}` : ""}.`);
  if (a.popularity !== null && a.popularity !== undefined) {
    const raw = albumPopRaw(a);
    bits.push(`Popularity <strong>${popScore(a.popularity)}</strong> of 100 among our picks (${esc(P.popularity_band.toLowerCase())})${raw ? `: ${raw}` : ""}.`);
  }
  if (a.community !== null && a.community !== undefined) {
    bits.push(`MusicBrainz users rate it <strong>${fmt(a.community, 0)}</strong> (${plural(a.community_votes, "vote")}).`);
  }
  return bits.length ? bits.join(" ") : "Nothing found about it outside the sheet yet.";
}

function renderAlbum(id) {
  const a = ALBUMS.get(id);
  const P = DATA.album_pages?.[id];
  const parts = ["#album-scores-box", "#album-predict-box", "#album-about", "#album-nav"];
  if (!a || !P) {
    $("#album-hero").innerHTML = "";
    $("#album-lede").innerHTML = a ? "This album's page arrives with the next data refresh." : "There's no album here. <a href=\"#albums\">See them all.</a>";
    parts.forEach((sel) => ($(sel).closest("article, nav").hidden = true));
    return;
  }
  parts.forEach((sel) => ($(sel).closest("article, nav").hidden = false));
  document.title = `${a.album} · Records & Rebuttals`;

  const bits = [esc(a.artist), a.release_year, a.requester ? `${esc(a.requester)}'s pick` : null, a.date ? fmtDate(a.date) : null].filter(Boolean);
  $("#album-hero").innerHTML = `
    <div class="hero">
      ${cover(a)}
      <div>
        <h2>${esc(a.album)}</h2>
        <p class="muted">${bits.join(" · ")}</p>
        <p>${listenLinks(a)}.</p>
      </div>
    </div>`;
  $("#album-lede").innerHTML = albumLede(a, P);

  const scored = P.reviews.length > 0;
  $("#album-scores-box").hidden = !scored;
  if (scored) {
    const track = (t) => (t ? esc(t) : "—");
    const cols = [
      { key: "listener", label: "Listener" },
      { key: "score", label: "Score", num: true, html: (r) => scoreBar(r.score) },
      { key: "vs_usual", label: "Vs. usual", num: true, html: (r) => signedScore(r.vs_usual) },
      { key: "predicted", label: "Guessed", num: true, html: (r) => (r.predicted === null ? "—" : `<span class="${scoreClass(r.predicted)}">${fmt(r.predicted)}</span>`) },
      { key: "favorite_track", label: "Best track", html: (r) => track(r.favorite_track) },
      { key: "least_favorite_track", label: "Worst track", html: (r) => track(r.least_favorite_track) },
    ];
    renderTable($("#album-scores"), cols, P.reviews, { sortKey: "score" });
  }
  // Not scored yet: the model's guesses, as on the Predict page.
  const upcoming = DATA.predictions?.upcoming?.find((u) => u.album_id === id);
  $("#album-predict-box").hidden = scored || !upcoming;
  if (!scored && upcoming) renderTable($("#album-predict"), predictionCols(), byListener(upcoming.predictions), { sortKey: "predicted" });

  $("#album-about").innerHTML = albumAbout(a, P);

  const i = DATA.albums.findIndex((x) => x.album_id === id);
  const prev = DATA.albums[i - 1], next = DATA.albums[i + 1];
  const link = (x, label) => (x ? `<a href="${albumHref(x.album_id)}"><small class="muted">${label}</small><br>${esc(x.album)}</a>` : "<span></span>");
  $("#album-nav").innerHTML = link(prev, "← Previous pick") + link(next, "Next pick →");
}

// ---------------------------------------------------------------------------
// Revisits: each anniversary's copy of the sheet vs. the first scores
// ---------------------------------------------------------------------------

const GREW_N = 5;

function revisitLede(S) {
  if (!S.changed) return `At the <strong>${S.label}</strong> anniversary we looked back at <strong>${S.album_count}</strong> albums and nobody changed a score.`;
  const way = S.mean_change > 0 ? "up" : "down";
  let s = `At the <strong>${S.label}</strong> anniversary we looked back at <strong>${S.album_count}</strong> albums and changed <strong>${S.changed}</strong> of ${S.compared} scores: ` +
    `<strong>${S.raised}</strong> went up, <strong>${S.lowered}</strong> down. A changed score moved <strong>${fmt(Math.abs(S.mean_change))}</strong> points ${way} on average.`;
  if (S.toward_room !== null) s += ` <strong>${Math.round(S.toward_room * 100)}%</strong> of changes moved toward what everyone else gave first.`;
  if (S.own_change !== null && S.others_change !== null && Math.abs(S.own_change - S.others_change) >= 0.5) {
    s += S.own_change < S.others_change
      ? ` We were tougher on our own picks (${signedScore(S.own_change)}) than on everyone else's (${signedScore(S.others_change)}).`
      : ` We warmed to our own picks (${signedScore(S.own_change)}) more than everyone else's (${signedScore(S.others_change)}).`;
  }
  if (S.this_year_change !== null && S.earlier_change !== null) {
    s += ` Albums from the year just ended moved ${signedScore(S.this_year_change)} on average, older ones ${signedScore(S.earlier_change)}.`;
  }
  return s;
}

function renderRevisits() {
  const snaps = DATA.revisits?.snapshots || [];
  $("#rv-body").hidden = !snaps.length;
  if (!snaps.length) {
    $("#rv-lede").textContent = "No anniversary copies of the sheet yet.";
    return;
  }
  const sw = $("#rv-switch");
  const prev = sw.querySelector('[aria-pressed="true"]')?.dataset.i; // kept across a redraw
  sw.hidden = snaps.length < 2;
  sw.innerHTML = snaps.map((S, i) => `<button type="button" data-i="${i}">${esc(S.label)}</button>`).join("");
  const buttons = [...sw.querySelectorAll("button")];
  const draw = (i) => {
    const S = snaps[i];
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.i === i)));
    $("#rv-lede").innerHTML = revisitLede(S);

    const moved = (r) => `<span class="score ${r.change < 0 ? "score-bad" : "score-good"}"><small class="muted">${fmt(r.first)} → ${fmt(r.revisit)}</small> ${signed(r.change)}</span>`;
    const grew = S.albums.filter((r) => r.change > 0).slice(0, GREW_N);
    const soured = S.albums.filter((r) => r.change < 0).reverse().slice(0, GREW_N);
    const list = (el, rows, none) => (el.innerHTML = rows.map((r) => `<li>${albumBlock(r.album_id, { size: "sm", extra: moved(r) })}</li>`).join("") || `<li class="muted">${none}</li>`);
    list($("#rv-grew"), grew, "Nothing went up.");
    list($("#rv-soured"), soured, "Nothing went down.");

    const albumCell = (id, artist = true) => { const a = ALBUMS.get(id); return a ? `<a href="${albumHref(id)}">${esc(a.album)}</a>${artist ? ` <small class="muted">${esc(a.artist)}</small>` : ""}` : "—"; };
    const from = (r) => `<span class="nowrap"><span class="${scoreClass(r.first)}">${fmt(r.first, 0)}</span> → <span class="${scoreClass(r.revisit)}">${fmt(r.revisit, 0)}</span></span>`;
    renderTable($("#rv-listeners"), [
      { key: "listener", label: "Listener" },
      { key: "share", label: "Changed", num: true, html: (r) => `${r.changed} of ${r.compared}` },
      { key: "net_change", label: "Overall change", num: true, html: (r) => signedScore(r.net_change) },
      { key: "biggest", label: "Biggest rethink", html: (r) => (r.biggest ? `${albumCell(r.biggest.album_id, false)} ${from(r.biggest)}` : "—") },
    ], byListener(S.listeners), { sortKey: "share" });

    renderTable($("#rv-biggest"), [
      { key: "listener", label: "Listener" },
      { key: "album_id", label: "Album", html: (r) => albumCell(r.album_id) },
      { key: "first", label: "Score", num: true, html: from },
      { key: "change", label: "Change", num: true, html: (r) => signedScore(r.change) },
    ], byListener(S.biggest));

    const rankMove = (r) => { const d = r.first_rank - r.revisit_rank; return d ? `<span class="${d < 0 ? "score-bad" : "score-good"}">${signed(d, 0)}</span>` : "—"; };
    renderTable($("#rv-albums"), [
      { key: "album_id", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
      { key: "first", label: "First", num: true, html: (r) => `<span class="${scoreClass(r.first)}">${fmt(r.first)}</span>` },
      { key: "revisit", label: "Now", num: true, html: (r) => `<span class="${scoreClass(r.revisit)}">${fmt(r.revisit)}</span>` },
      { key: "revisit_rank", label: "Place", num: true, html: (r) => `${ordinal(r.revisit_rank)}` },
      { key: "moved", label: "Places moved", num: true, html: rankMove },
    ], S.albums.map((r) => ({ ...r, moved: r.first_rank - r.revisit_rank })), { sortKey: "revisit", desc: true });

    $("#rv-note").textContent =
      `Compared with the first scores on the master tab, which never change. "${S.tab}" is the copy made at the ${fmtDate(S.end)} anniversary; ` +
      `a score nobody touched counts as unchanged. Club averages here include the new scores; everywhere else on the site uses the first ones.` +
      (S.unmatched ? ` ${plural(S.unmatched, "row")} in the copy couldn't be matched to an album.` : "");
  };
  buttons.forEach((b) => (b.onclick = () => draw(+b.dataset.i)));
  draw(prev !== undefined && +prev < snaps.length ? +prev : snaps.length - 1);
}

// ---------------------------------------------------------------------------
// Routing and boot
// ---------------------------------------------------------------------------

const PAGES = ["overview", "albums", "tracks", "predict", "listeners", "genres", "world", "stats", "revisits"];
const rendered = new Set();
const RENDER = { overview: renderOverview, albums: renderAlbums, tracks: renderTracks, predict: renderPredict, listeners: renderListeners, genres: renderGenres, world: renderWorld, stats: renderStats, revisits: renderRevisits };

// Pages are paths: "/albums" is a page; "/album/12" is album 12's page
// (under the Albums tab); "/" is the Overview. Cloudflare serves index.html
// for any of them (wrangler.jsonc: not_found_handling).
const STATS_PAGES = ["genres", "tracks", "world", "revisits"];
const pageHref = (page) => (page === "overview" ? "/" : STATS_PAGES.includes(page) ? `/stats/${page}` : `/${page}`);

function route() {
  const path = location.pathname.replace(/^\/+|\/+$/g, "");
  const m = /^album\/(\d+)$/.exec(path);
  if (m) return { key: path, page: "album", tab: "albums", draw: () => renderAlbum(+m[1]) };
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
  if (m[1] === "album") return /^\d+$/.test(m[2] || "");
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
  if (location.pathname !== "/" || !/^#(album\/\d+|albums(\/\w+)?|[a-z]+)$/.test(location.hash)) return false;
  const old = location.hash.slice(1);
  history.replaceState(null, "", old === "overview" ? "/" : `/${old}`);
  return true;
}
movePastHash();

// Coming back to a page returns to where you were on it.
const scrollAt = {};
let current = null;

function show() {
  const r = route();
  [...PAGES, "album"].forEach((p) => ($(`#${p}`).hidden = p !== r.page));
  const mark = (links, href) => links.forEach((a) => {
    if (a.getAttribute("href") === href) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  mark(document.querySelectorAll("#tabs a"), pageHref(r.tab));
  $("#stats-nav").hidden = r.tab !== "stats";
  mark(document.querySelectorAll("#stats-nav a"), pageHref(r.page));
  if (r.page !== "album") document.title = "Records & Rebuttals";
  if (DATA && !rendered.has(r.key)) {
    rendered.add(r.key);
    r.draw();
  }
  if (DATA) {
    window.scrollTo(0, scrollAt[r.key] ?? 0);
    current = r.key;
    r.after?.();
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
    INACTIVE = new Set(DATA.inactive_listeners || []);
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
  // The header is sticky on desktop; things that stick or scroll below it read its height.
  const header = $("body > header");
  new ResizeObserver(() => document.documentElement.style.setProperty("--header-h", `${header.offsetHeight}px`)).observe(header);
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", updateThemeButton);
window.addEventListener("popstate", show);
window.addEventListener("hashchange", () => movePastHash() && show());
window.addEventListener("DOMContentLoaded", boot);
