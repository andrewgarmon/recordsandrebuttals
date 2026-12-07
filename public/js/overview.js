"use strict";
// Overview (/): up next and the club at a glance.

function renderUpNext() {
  const next = DATA.predictions?.upcoming?.at(-1);
  const a = next && ALBUMS.get(next.album_id);
  if (!a) {
    $("#up-next").innerHTML = "";
    return;
  }
  const bits = [esc(a.artist), a.release_year, a.requester ? `${esc(a.requester)}'s pick` : null].filter(Boolean);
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
        <p class="muted">${bits.join(" · ")}${a.spotify ? ` · <span class="listen">${listenLinks(a)}</span>` : ""}</p>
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
}
