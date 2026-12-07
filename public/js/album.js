"use strict";
// One album (/album/<slug>).

// Where to listen, when MusicBrainz has a link (pipeline/listen_links.py picks the service); else nothing.
function listenLinks(a) {
  return a.listen ? `Listen on <a href="${esc(a.listen.url)}" target="_blank" rel="noopener">${esc(a.listen.service)}</a>` : "";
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
  // Subgenres from the sheet's Genre column, linked to their pages; hovering one shows where it sits (genre_tree.txt).
  const sub = (n) => {
    const path = DATA.subgenre_paths?.[n];
    const title = path?.length > 1 ? ` title="${esc(path.join(" › "))}"` : "";
    const href = genreHref(n);
    return href ? `<a href="${href}"${title}>${esc(n)}</a>` : title ? `<span${title}>${esc(n)}</span>` : esc(n);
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
  const parts = ["#album-scores-box", "#album-predict-box", "#album-makeups", "#album-about", "#album-nav"];
  if (!a || !P) {
    $("#album-hero").innerHTML = "";
    $("#album-lede").innerHTML = a ? "This album's page arrives with the next data refresh." : "There's no album here. <a href=\"/albums\">See them all.</a>";
    parts.forEach((sel) => ($(sel).closest("article, nav").hidden = true));
    return;
  }
  parts.forEach((sel) => ($(sel).closest("article, nav").hidden = false));

  const bits = [esc(a.artist), a.release_year, a.requester ? `${esc(a.requester)}'s pick` : null, a.date ? fmtDate(a.date) : null].filter(Boolean);
  $("#album-hero").innerHTML = `
    <div class="hero">
      ${cover(a)}
      <div>
        <h2>${esc(a.album)}</h2>
        <p class="muted">${bits.join(" · ")}</p>
        ${a.listen ? `<p>${listenLinks(a)}.</p>` : ""}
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

  // Active members who joined before it and still owe it a score (the
  // pipeline's makeups, as on each listener page).
  const owing = Object.keys(DATA.profiles).filter((n) => !INACTIVE.has(n) && DATA.profiles[n].makeup_album_ids?.includes(id)).sort();
  $("#album-makeups-box").hidden = !owing.length;
  $("#album-makeups").innerHTML = owing.length
    ? `Still to score it: ${names(owing.map((n) => `<a href="${listenerHref(n)}"><strong>${esc(n)}</strong></a>`))}.`
    : "";

  const i = DATA.albums.findIndex((x) => x.album_id === id);
  const prev = DATA.albums[i - 1], next = DATA.albums[i + 1];
  const link = (x, label) => (x ? `<a href="${albumHref(x.album_id)}"><small class="muted">${label}</small><br>${esc(x.album)}</a>` : "<span></span>");
  $("#album-nav").innerHTML = link(prev, "← Previous pick") + link(next, "Next pick →");
}
