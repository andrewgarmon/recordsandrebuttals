"use strict";
// Albums (/albums): rankings, filters and the full table.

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
