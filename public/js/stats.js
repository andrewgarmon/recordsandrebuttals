"use strict";
// Stats (/stats): the club stats and the on-this-page links.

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
