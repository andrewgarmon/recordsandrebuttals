"use strict";
// One genre (/genre/<slug>), from pipeline/genre_pages.py: where it sits in
// the genre tree, who likes it, and its best, worst, first and latest albums.

let GENRE_SLUGS = new Map(); // genre name -> slug, for the genres that have a page
const genreHref = (name) => (GENRE_SLUGS.has(name) ? `/genre/${GENRE_SLUGS.get(name)}` : null);
// A genre name, linked to its page when it has one.
const genreLink = (name) => {
  const href = genreHref(name);
  return href ? `<a href="${href}">${esc(name)}</a>` : esc(name);
};

// Genre names in bold, each linked to its page when it has one.
const boldGenres = (list) => names(list.map((g) => `<strong>${genreLink(g)}</strong>`));

function renderGenre(slug) {
  const G = DATA.genre_pages?.[slug];
  const parts = ["#genre-lean-box", "#genre-picks-box", "#genre-albums", "#genre-page-note"];
  if (!G) {
    $("#genre-hero").innerHTML = "";
    $("#genre-page-lede").innerHTML = DATA.genre_pages
      ? "We haven't done an album in this genre. <a href=\"/stats/genres\">See the genres we have.</a>"
      : "Genre pages arrive with the next data refresh.";
    parts.forEach((sel) => ($(sel).hidden = true));
    return;
  }
  $("#genre-page-note").hidden = false;
  const n = G.album_ids.length;
  const name = esc(G.name);

  // Where it sits: the path down the tree, and any other parent.
  const path = G.path.slice(0, -1).map(genreLink).join(" › ");
  const others = G.parents.filter((p) => !G.path.includes(p));
  const where = [path && `Under ${path}`, others.length && `also under ${names(others.map(genreLink))}`].filter(Boolean).join("; ");
  const kids = G.children.length
    ? `Subgenres we've done: ${G.children.map((c) => `${genreLink(c)} <small>(${DATA.genre_pages[GENRE_SLUGS.get(c)].album_ids.length})</small>`).join(", ")}.`
    : "";
  $("#genre-hero").innerHTML = `<h2>${name}</h2>${[where && `${where}.`, kids].filter(Boolean).map((t) => `<p class="muted">${t}</p>`).join("")}`;

  // Everyone who's scored a few of its albums (all of them, if it has fewer):
  // one score is too few to call a taste once there are more to go on.
  const need = Math.min(n, DATA.genres?.min_reviews ?? 3);
  const tastes = people(Object.keys(G.tastes)).map((l) => ({ listener: l, ...G.tastes[l] })).filter((t) => t.n >= need);
  const a0 = ALBUMS.get(G.album_ids[0]);
  let lede;
  if (n === 1) {
    lede = `We've done one ${name} album: <a href="${albumHref(a0.album_id)}"><strong>${esc(a0.album)}</strong></a> by ${esc(a0.artist)}, which got <strong class="${scoreClass(a0.mean)}">${fmt(a0.mean)}</strong>.`;
  } else {
    lede = `We've done <strong>${n}</strong> ${name} albums${G.children.length ? ", counting its subgenres" : ""}, averaging <strong class="${scoreClass(G.mean)}">${fmt(G.mean)}</strong>.`;
    if (tastes.length > 1) {
      const top = Math.max(...tastes.map((t) => t.lean)), bottom = Math.min(...tastes.map((t) => t.lean));
      const who = (v) => bold(tastes.filter((t) => t.lean === v).map((t) => t.listener));
      if (bottom > 0) lede += ` Everyone here likes it more than they usually like an album, ${who(top)} most.`;
      else if (top < 0) lede += ` Everyone here likes it less than they usually like an album, ${who(bottom)} least.`;
      else lede += ` ${who(top)} likes it most and ${who(bottom)} least, compared with what they usually give.`;
    }
  }
  $("#genre-page-lede").innerHTML = lede;

  // How much each person likes it: their average on it minus their usual.
  $("#genre-lean-box").hidden = !tastes.length;
  $("#genre-lean-need").textContent = need > 1 ? ` Only people who've scored at least ${need} of its albums.` : "";
  if (tastes.length) {
    const rows = [...tastes].sort((a, b) => a.lean - b.lean);
    plot("chart-genre-lean", [{
      type: "bar", orientation: "h", y: rows.map((t) => t.listener), x: rows.map((t) => t.lean),
      text: rows.map((t) => signed(t.lean)), textposition: "auto",
      marker: { color: rows.map((t) => (t.lean < 0 ? RYG[0][1] : RYG[2][1])), line: { color: cardSurface(), width: 2 } },
      customdata: rows.map((t) => [fmt(t.avg), plural(t.n, "album")]),
      hovertemplate: "%{y}: averages %{customdata[0]} over %{customdata[1]}<extra></extra>",
    }], {
      height: 50 + rows.length * 34, bargap: 0.3,
      xaxis: { zeroline: true, zerolinewidth: 2 }, margin: { t: 10, r: 10, b: 30, l: 80 },
    });
  }

  // Best, worst, first and latest: only worth it with more than one album.
  $("#genre-picks-box").hidden = n < 2;
  if (n > 1) {
    // Four tiles, one per slot, even when one album fills two (a tie for best shows the earlier).
    const tile = (label, id) => {
      const a = ALBUMS.get(id);
      return `<a class="recent-album" href="${albumHref(id)}"><figure>
        <p class="board-label">${label}</p>
        <div class="cover-wrap">${cover(a)}<span class="score-badge ${scoreClass(a.mean)}">${fmt(a.mean)}</span></div>
        <figcaption><strong>${esc(a.album)}</strong><br><small>${esc(a.artist)}</small></figcaption>
      </figure></a>`;
    };
    $("#genre-picks").innerHTML = [["Best", G.best[0]], ["Worst", G.worst[0]], ["First", G.first], ["Latest", G.latest]]
      .map(([label, id]) => tile(label, id)).join("");
  }

  // Every album, best first, for genres with more than those four.
  $("#genre-albums").hidden = n < 5;
  if (n >= 5) {
    $("#genre-albums summary").textContent = `All ${n} albums`;
    albumList($("#genre-album-list"), [...G.album_ids].sort((x, y) => ALBUMS.get(y).mean - ALBUMS.get(x).mean), (a) => fmt(a.mean));
  }
}

// Stats › Genres: every genre with a page, as the tree nests them under the top levels.
function genreIndex() {
  const pages = DATA.genre_pages;
  if (!pages) return "";
  const count = (g) => pages[GENRE_SLUGS.get(g)].album_ids.length;
  const roots = Object.values(pages).filter((p) => !p.parents.length).map((p) => p.name).sort((a, b) => count(b) - count(a));
  // A genre with two parents goes under its first, as its page's path does.
  const branch = (g) => {
    const kids = pages[GENRE_SLUGS.get(g)].children
      .filter((c) => pages[GENRE_SLUGS.get(c)].path.at(-2) === g).map(branch).join("");
    return `<li>${genreLink(g)} <small class="muted">${count(g)}</small>${kids ? `<ul>${kids}</ul>` : ""}</li>`;
  };
  return `<ul class="genre-index">${roots.map(branch).join("")}</ul>`;
}
