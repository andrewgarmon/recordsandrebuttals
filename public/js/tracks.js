"use strict";
// Stats › Tracks (/stats/tracks).

function renderTracks() {
  // Hovering a pick count names who picked it on that list's side.
  const trackCols = (side) => [
    { key: "track", label: "Track", html: (r) => {
      const a = ALBUMS.get(r.album_id);
      return a ? `<a class="album" href="${albumHref(r.album_id)}">${cover(a, "sm")}<span class="meta"><strong>${esc(r.track)}</strong><br><small>${esc(a.album)} — ${esc(a.artist)}</small></span></a>` : `<strong>${esc(r.track)}</strong>`;
    } },
    { key: "score", label: "Score", num: true, html: (r) => `<span title="Each favorite adds where the album ranks by club average (0 to 1); each least favorite subtracts 1 minus that">${r.score > 0 ? "+" : ""}${r.score.toFixed(2)}</span>` },
    ...[["favorite_count", "Fav"], ["least_favorite_count", "Worst"]].map(([key, label]) => ({
      key, label, num: true,
      html: (r) => (key === side ? `<span title="${esc(r.listeners.join(", "))}">${r[key]}</span>` : `${r[key]}`),
    })),
  ];
  renderTable($("#fav-tracks"), trackCols("favorite_count"), DATA.tracks.favorite.slice(0, 50), { sortKey: "score" });
  renderTable($("#least-tracks"), trackCols("least_favorite_count"), DATA.tracks.least_favorite.slice(0, 50), { sortKey: "score", desc: false });
}
