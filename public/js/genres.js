"use strict";
// Stats › Genres (/stats/genres).

function renderGenres() {
  const G = DATA.genres;
  if (!G) {
    $("#genres").innerHTML = "<p>Genres show up after the next data refresh.</p>";
    return;
  }
  const sup = sups(G.superlatives);
  const sc = (v) => `<strong class="${scoreClass(v)}">${fmt(v)}</strong>`;
  const items = [];
  if (sup.most_picked.genres.length) items.push(`Picked most: ${boldGenres(sup.most_picked.genres)} (${plural(sup.most_picked.value, "album")})`);
  if (sup.most_loved.genres.length) items.push(`Loved most: ${boldGenres(sup.most_loved.genres)} (${sc(sup.most_loved.value)} on average)`);
  if (sup.least_loved.genres.length) items.push(`Loved least: ${boldGenres(sup.least_loved.genres)} (${sc(sup.least_loved.value)})`);
  if (sup.most_divisive.genres.length) items.push(`Scores spread widest: ${boldGenres(sup.most_divisive.genres)}`);
  const split = sup.most_split;
  if (split.genres.length)
    items.push(`Splits us into camps: ${boldGenres(split.genres)}${split.genres.length > 1 ? "" : ` (${split.more} of us like it more than usual, ${split.less} less)`}`);
  const varied = sup.most_varied_picker;
  if (varied.requesters.length) items.push(`Picks across the most genres: ${bold(varied.requesters)} (${varied.value}${varied.requesters.length > 1 ? " each" : ""})`);
  $("#genre-lede").innerHTML = items.length ? `<ul>${items.map((i) => `<li>${i}</li>`).join("")}</ul>` : "";

  const gap = { color: cardSurface(), width: 2 };
  const cg = G.chart_genres;
  const stats = Object.fromEntries(G.genres.map((g) => [g.genre, g]));
  // "Other" is one row: the pipeline's totals over the folded-in genres.
  const rowFor = (g) => (g === "Other" ? G.other : stats[g]);
  const rows = cg.map(rowFor);

  // Ranked bars, biggest at the top. Share labels sit on the bars.
  const byCount = [...rows].sort((a, b) => a.album_count - b.album_count);
  plot("chart-genre-share", [{
    type: "bar", orientation: "h", genreAxis: "y", y: byCount.map((r) => r.genre), x: byCount.map((r) => r.album_count),
    text: byCount.map((r) => `${Math.round(r.share * 100)}%`), textposition: "auto",
    marker: { color: byCount.map((r) => GENRE_COLORS[r.genre]), line: gap },
    hovertemplate: "%{y}: %{x} albums (%{text})<extra></extra>",
  }], { xaxis: { title: "Albums" }, margin: { t: 10, r: 10, b: 50, l: 100 } });

  const byScore = rows.filter((r) => r.album_mean !== null).sort((a, b) => a.album_mean - b.album_mean);
  plot("chart-genre-scores", [{
    type: "bar", orientation: "h", genreAxis: "y", y: byScore.map((r) => r.genre), x: byScore.map((r) => r.album_mean),
    text: byScore.map((r) => fmt(r.album_mean)), textposition: "auto",
    marker: { color: byScore.map((r) => GENRE_COLORS[r.genre]), line: gap },
    hovertemplate: "%{y}: %{x:.1f} average album score<extra></extra>",
  }], { xaxis: { title: "Average album score", range: tightRange(byScore.map((r) => r.album_mean)) }, margin: { t: 10, r: 10, b: 50, l: 100 } });

  // Taste heatmap: diverging red (below their usual) - gray - green (above), the score colors.
  const L = people(DATA.listeners);
  const T = G.tastes;
  const z = L.map((l) => cg.map((g) => T[l]?.affinity[g] ?? null));
  const lim = Math.max(5, ...z.flat().filter((v) => v !== null).map(Math.abs));
  const mid = isDark() ? "#383838" : "#efefef";
  plot("chart-genre-taste", [{
    type: "heatmap", genreAxis: "x", x: cg, y: L, z, zmin: -lim, zmax: lim, showscale: false, hoverongaps: false,
    colorscale: [[0, RYG[0][1]], [0.5, mid], [1, RYG[2][1]]],
    text: z.map((row) => row.map((v) => (v === null ? "" : `${v > 0 ? "+" : ""}${v.toFixed(1)}`))),
    texttemplate: "%{text}",
    customdata: L.map((l) => cg.map((g) => [fmt(T[l]?.avg[g]), T[l]?.counts[g] ?? 0, fmt(T[l]?.mean)])),
    hovertemplate: "%{y} on %{x}: avg %{customdata[0]} over %{customdata[1]} albums<br>(their usual: %{customdata[2]})<extra></extra>",
    xgap: 2, ygap: 2,
  }], { yaxis: { autorange: "reversed" }, xaxis: { side: "top" }, margin: { t: 40, r: 10, b: 10, l: 90 } });

  const list = (gs) => (gs.length ? gs.map(genreTag).join(" ") : "—");
  // Our prediction, which allows for genres with few albums, when it differs.
  const predicted = (gs, pred) => (pred.length && pred.join() !== gs.join() ? `<br><small class="muted">predicted: ${pred.map(esc).join(", ")}</small>` : "");
  renderTable($("#genre-favs"), [
    { key: "listener", label: "Listener" },
    { key: "fav", label: "Favorite", html: (r) => `${list(r.fav)} <small>${r.favBy}</small>${predicted(r.fav, r.predFav)}` },
    { key: "least", label: "Least favorite", html: (r) => `${list(r.least)} <small>${r.leastBy}</small>${predicted(r.least, r.predLeast)}` },
  ], L.map((l) => {
    const t = T[l];
    const by = (gs) => (gs.length ? `${t.affinity[gs[0]] > 0 ? "+" : ""}${fmt(t.affinity[gs[0]])}` : "");
    return { listener: l, fav: t.favorite, least: t.least_favorite, favBy: by(t.favorite), leastBy: by(t.least_favorite),
      predFav: t.predicted_favorite || [], predLeast: t.predicted_least_favorite || [] };
  }));

  // Stacked bars: one segment per genre, 2px surface gaps between them.
  const stacked = (id, cats, counts, xTitle, shape = (v) => v) =>
    plot(id, cg.map((g) => ({
      type: "bar", name: g, genre: g, x: cats, y: cats.map((c) => shape(counts[c]?.[g] ?? 0)),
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

  $("#genre-index").innerHTML = genreIndex();
  $("#genre-index-box").hidden = !DATA.genre_pages;

  const other = G.genres.filter((g) => !cg.includes(g.genre)).map((g) => g.genre);
  $("#genre-note").textContent =
    "Genres are RateYourMusic's, from the sheet, grouped into the club's top-level genres." +
    " Each album counts by its main genre, split evenly where a genre has two parents: a Pop Rock album is half Pop, half Rock." +
    (other.length ? ` Other = ${other.join(", ")}.` : "");
}
