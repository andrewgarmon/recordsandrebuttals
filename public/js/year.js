"use strict";
// Stats › Year in review (/stats/year): one calendar year, looked back on.

function yearLede(Y, first) {
  const hours = Math.round(Y.seconds / 3600);
  const month = new Date(`${Y.first_date}T12:00`).toLocaleString("en", { month: "long" });
  const when = Y.so_far ? `So far in <strong>${Y.year}</strong> we've heard`
    : first && month !== "January" ? `In <strong>${Y.year}</strong>, from the club's start in ${month}, we heard`
    : `In <strong>${Y.year}</strong> we heard`;
  let s = `${when} <strong>${plural(Y.album_count, "album")}</strong>${Y.artist_count < Y.album_count ? ` by <strong>${plural(Y.artist_count, "artist")}</strong>` : ""}`;
  if (Y.timed_count) s += `: ${Y.timed_count < Y.album_count ? "over " : ""}<strong>${plural(hours, "hour")}</strong> of music`;
  if (Y.genre_count) s += ` across <strong>${plural(Y.genre_count, "genre")}</strong>${Y.subgenre_count ? ` and <strong>${plural(Y.subgenre_count, "subgenre")}</strong>` : ""}`;
  if (Y.oldest_release && Y.newest_release && Y.oldest_release !== Y.newest_release) s += `, released from ${Y.oldest_release} to ${Y.newest_release}`;
  s += `. We scored them <strong>${fmtInt(Y.review_count)}</strong> times and averaged <strong class="${scoreClass(Y.mean)}">${fmt(Y.mean)}</strong>`;
  s += Y.perfect_count ? `, with <strong>${plural(Y.perfect_count, "perfect score")}</strong>.` : ".";
  const [top, ...rest] = Y.top_genres;
  if (top) s += ` We picked ${genreLink(top.genre)} most (<strong>${plural(top.album_count, "album")}</strong>)${rest.length ? `, then ${names(rest.map((g) => genreLink(g.genre)))}` : ""}.`;
  const most = sups({ most_scores: Y.most_scores }).most_scores;
  const n = most.listeners.length;
  if (n && most.value === Y.album_count) s += n > 3 ? ` <strong>${n}</strong> of us scored every one.` : ` ${bold(most.listeners)} scored every one.`;
  else if (n) s += ` ${bold(most.listeners)} scored the most (<strong>${fmtInt(most.value)}</strong>).`;
  return s;
}

function renderYear() {
  const all = DATA.year_review || [];
  $("#yr-body").hidden = !all.length;
  if (!all.length) {
    $("#yr-lede").textContent = "No albums yet.";
    return;
  }
  const sw = $("#yr-switch");
  const prev = sw.querySelector('[aria-pressed="true"]')?.dataset.i; // kept across a redraw
  sw.hidden = all.length < 2;
  sw.innerHTML = all.map((Y, i) => `<button type="button" data-i="${i}">${Y.year}</button>`).join("");
  const buttons = [...sw.querySelectorAll("button")];
  const draw = (i) => {
    const Y = all[i];
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.i === i)));
    $("#yr-lede").innerHTML = yearLede(Y, i === all.length - 1);
    albumList($("#yr-best"), Y.best, (a) => fmt(a.mean));
    albumList($("#yr-worst"), Y.worst, (a) => fmt(a.mean));
    albumList($("#yr-divisive"), Y.most_divisive, (a) => `<small class="muted">${fmt(a.min, 0)}–${fmt(a.max, 0)}</small>`);

    // Who gave it, what everyone else gave, and the take itself, colored by how far off it was.
    $("#yr-takes").innerHTML = byListener(Y.hot_takes).map((t) => `<li>${albumBlock(t.album_id, { size: "sm", extra:
      `<span class="score ${t.delta < 0 ? "score-bad" : "score-good"}"><small class="muted">${esc(t.listener)} gave</small> ${fmt(t.score, 0)}<br><small class="muted">others ${fmt(t.club_avg, 0)}</small></span>` })}</li>`).join("") || `<li class="muted">No scores yet.</li>`;

    const titles = (ids) => ids.map((id) => `<a href="${albumHref(id)}">${esc(ALBUMS.get(id)?.album)}</a>`).join(", ") || "—";
    renderTable($("#yr-pickers"), [
      { key: "requester", label: "Requester" },
      { key: "picks", label: "Picks", num: true, html: (r) => fmtInt(r.picks) },
      { key: "avg_reception", label: "From others", num: true, html: (r) => `<span class="${scoreClass(r.avg_reception)}">${fmt(r.avg_reception)}</span>` },
      { key: "best", label: "Best received", html: (r) => titles(r.best_album_ids) },
    ], Y.pickers.filter((r) => shown(r.requester)), { sortKey: "avg_reception" });
  };
  buttons.forEach((b) => (b.onclick = () => draw(+b.dataset.i)));
  draw(prev !== undefined && +prev < all.length ? +prev : 0);
}
