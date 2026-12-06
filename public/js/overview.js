"use strict";
// Overview (/): up next and the club at a glance.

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
