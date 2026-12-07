"use strict";
// Shared helpers: formatting, score colors, album links, tables, the Active only filter, popularity and correlation wording.

const $ = (sel) => document.querySelector(sel);
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmt = (v, digits = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(digits));
const fmtMin = (sec) => (sec ? `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, "0")}` : "—");
const fmtInt = (v) => (v === null || v === undefined ? "—" : String(v));

const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
let DATA = null;
let ALBUMS = new Map();
let ALBUM_SLUGS = new Map(); // slug -> album_id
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

// Album pages are named by title ("/album/the-new-abnormal"); payloads from
// before slugs fall back to the number.
const albumHref = (id) => `/album/${ALBUMS.get(id)?.slug ?? id}`;

// badge: a score shown as a chip on the cover, in its score color.
function albumBlock(id, { size = "", extra = "", badge = null } = {}) {
  const a = ALBUMS.get(id);
  if (!a) return "";
  const year = a.release_year ? ` · ${a.release_year}` : "";
  const req = a.requester ? ` · picked by ${esc(a.requester)}` : "";
  const art = badge === null || badge === undefined ? cover(a, size)
    : `<span class="cover-wrap">${cover(a, size)}<span class="score-badge ${scoreClass(badge)}">${fmt(badge, 0)}</span></span>`;
  return `<a class="album" href="${albumHref(id)}">${art}<span class="meta"><strong>${esc(a.album)}</strong><br><small>${esc(a.artist)}${year}${req}</small></span>${extra}</a>`;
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

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function fmtDate(iso, { year = true } = {}) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!m) return iso || "";
  return `${MONTHS[+m[2] - 1]} ${+m[3]}${year ? `, ${m[1]}` : ""}`;
}
const names = (list) => (list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function fmtCount(n) {
  if (n === null || n === undefined) return "—";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${Math.round(n / 1e3)}k`;
  return String(n);
}

// Popularity is a 0-100 rank among our picks, built from several sources
// (DATA.popularity_sources). These name a score and its raw numbers.
const popScore = (v) => (v === null || v === undefined ? "—" : String(Math.round(v)));
function popRaw(sources) {
  return (DATA.popularity_sources || [])
    .filter((s) => sources?.[s.name] !== null && sources?.[s.name] !== undefined)
    .map((s) => `${fmtCount(Math.round(sources[s.name]))} ${s.label}`)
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

const signed = (v, digits = 1) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(digits)}`;

// A score with a bar in its score color, scaled over the club's usual range.
function scoreBar(v) {
  const pct = Math.max(0, Math.min(100, ((v - AXIS_MIN) / (SCALE.max - AXIS_MIN)) * 100));
  return `<span class="bar-cell ${scoreClass(v)}"><span class="bar-track"><span class="bar-fill" style="width:${pct.toFixed(1)}%"></span></span><strong>${fmt(v)}</strong></span>`;
}

const ordinal = (n) => {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
};
const signedScore = (v) => `<span class="${v < 0 ? "score-bad" : "score-good"}">${signed(v)}</span>`;
const quoted = (t) => `“${esc(t)}”`;
