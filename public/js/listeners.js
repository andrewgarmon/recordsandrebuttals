"use strict";
// Listeners (/listeners and /listeners/<name>).

function profileLede(name, p) {
  const sds = Object.values(DATA.profiles).map((x) => x.stdev_given).filter((v) => v !== null).sort((a, b) => a - b);
  const mid = sds[Math.floor(sds.length / 2)];
  const steady = p.stdev_given === null || mid === undefined ? "" : p.stdev_given < mid - 1 ? ", and sticks closer to it than most" : p.stdev_given > mid + 1 ? ", but swings further from it than most" : "";
  let text = `<strong>${esc(name)}</strong> has scored <strong>${p.review_count}</strong> albums and gives <strong class="${scoreClass(p.avg_given)}">${fmt(p.avg_given)}</strong> on average${steady}.`;
  const picks = p.requested_album_ids.length;
  if (picks && p.avg_received !== null) text += ` Their ${plural(picks, "pick")} average <strong class="${scoreClass(p.avg_received)}">${fmt(p.avg_received)}</strong> from everyone else.`;
  return text;
}

// Albums the person hasn't scored since joining (the pipeline decides when
// that was), oldest first. A long list shows the first few and folds the rest.
const MAKEUPS_SHOWN = 6;
function makeupsSection(name, p) {
  if (!p.joined_album_id) return "";
  const ids = p.makeup_album_ids || [];
  const joined = ALBUMS.get(p.joined_album_id);
  const first = Math.min(...DATA.albums.filter((a) => a.count).map((a) => a.album_id));
  const since = joined && joined.album_id !== first ? ` since joining with <em>${esc(joined.album)}</em>` : "";
  if (!ids.length) return `<article><header>Makeups</header><p>None: ${esc(name)} has scored every album${since}.</p></article>`;
  const item = (id) => `<li>${albumBlock(id, { size: "sm", extra: ALBUMS.get(id)?.date ? `<small class="muted when">${fmtDate(ALBUMS.get(id).date)}</small>` : "" })}</li>`;
  const shownNow = ids.slice(0, MAKEUPS_SHOWN).map(item).join("");
  const rest = ids.slice(MAKEUPS_SHOWN);
  return `<article><header>Makeups<small>${plural(ids.length, "album")} ${esc(name)} hasn't scored${since}, oldest first.</small></header>
    <ul class="album-list makeups">${shownNow}</ul>
    ${rest.length ? `<details><summary>${rest.length} more</summary><ul class="album-list makeups">${rest.map(item).join("")}</ul></details>` : ""}</article>`;
}

// Genres: favorite and least favorite (against their own usual, as on
// Stats › Genres), then their average in each genre, their own picks included.
// Fewer scores than min_reviews in a genre isn't a trend (older payloads: 3).
const genreMin = () => DATA.genres?.min_reviews ?? 3;
function genreSentence(name, t) {
  const by = (g) => { const v = t.affinity[g]; return `<strong>${v > 0 ? "+" : "−"}${fmt(Math.abs(v))}</strong>`; };
  const part = (gs, word) => `${word} ${names(gs.map(genreTag))} (${by(gs[0])})`;
  if (!t.favorite.length) return `<p class="muted">Not enough albums yet to say which genres ${esc(name)} likes most.</p>`;
  return `<p>${esc(name)}'s ${part(t.favorite, `favorite genre${t.favorite.length > 1 ? "s are" : " is"}`)} and ${part(t.least_favorite, `least favorite ${t.least_favorite.length > 1 ? "are" : "is"}`)}, against their usual <strong class="${scoreClass(t.mean)}">${fmt(t.mean)}</strong>.</p>`;
}

function genresSection(name) {
  const t = DATA.genres?.tastes?.[name];
  if (!t || t.mean === null) return "";
  return `<article><header>Which genres ${esc(name)} likes<small>Their average in each genre. The dashed line is their usual; faded bars have fewer than ${genreMin()} albums.</small></header>
    ${genreSentence(name, t)}<div id="chart-listener-genres" class="chart"></div></article>`;
}

function plotListenerGenres(name) {
  const t = DATA.genres?.tastes?.[name];
  if (!t || t.mean === null) return;
  const gs = DATA.genres.chart_genres.filter((g) => t.avg[g] !== null && t.avg[g] !== undefined).sort((a, b) => t.avg[a] - t.avg[b]);
  const few = (g) => t.counts[g] < genreMin();
  const muted = getComputedStyle(document.documentElement).getPropertyValue("--pico-muted-color").trim() || "#888";
  const albums = (n) => `${Number.isInteger(n) ? n : n.toFixed(1)} album${n === 1 ? "" : "s"}`;
  plot("chart-listener-genres", [{
    type: "bar", orientation: "h", genreAxis: "y", y: gs, x: gs.map((g) => t.avg[g]),
    // A faded bar's label sits outside it: inside, its contrast is worked out for the unfaded color.
    text: gs.map((g) => fmt(t.avg[g])), textposition: gs.map((g) => (few(g) ? "outside" : "auto")), cliponaxis: false,
    marker: { color: gs.map((g) => GENRE_COLORS[g] || GENRE_COLORS.Other), opacity: gs.map((g) => (few(g) ? 0.35 : 1)), line: { color: cardSurface(), width: 2 } },
    customdata: gs.map((g) => albums(t.counts[g])),
    hovertemplate: "%{y}: %{x:.1f} over %{customdata}<extra></extra>",
  }], {
    xaxis: { range: tightRange([...gs.map((g) => t.avg[g]), t.mean], 6) },
    margin: { t: 24, r: 10, b: 30, l: 100 },
    height: Math.max(320, 40 * gs.length + 60), // .chart's min-height is 320
    shapes: [{ type: "line", xref: "x", yref: "paper", x0: t.mean, x1: t.mean, y0: 0, y1: 1, line: { dash: "dash", color: muted, width: 2 } }],
    annotations: [{ xref: "x", yref: "paper", x: t.mean, y: 1, yanchor: "bottom", text: `usual ${fmt(t.mean)}`, showarrow: false, font: { color: muted, size: 12 } }],
  });
}

// Their scores furthest from what everyone else gave the same album.
function takesSection(name, p) {
  const takes = p.hot_takes || [];
  if (!takes.length) return "";
  const item = (t) => `<li>${albumBlock(t.album_id, { size: "sm", extra:
    `<span class="score ${t.delta < 0 ? "score-bad" : "score-good"}"><small class="muted">gave</small> ${fmt(t.score, 0)}<br><small class="muted">others ${fmt(t.club_avg, 0)}</small></span>` })}</li>`;
  return `<article><header>${esc(name)}'s hottest takes<small>Their scores furthest from what everyone else gave the same album.</small></header>
    <ol class="album-list takes">${takes.map(item).join("")}</ol></article>`;
}

function renderListenerProfile(name) {
  const p = DATA.profiles[name];
  if (!p) return;
  // Their own score on each, as a chip on the cover.
  const theirs = (id) => DATA.album_pages?.[id]?.reviews.find((r) => r.listener === name)?.score ?? null;
  const albums = (ids) => ids.map((id) => albumBlock(id, { size: "md", badge: theirs(id) })).join("") || "—";
  const others = people(DATA.listeners).filter((l) => l !== name);
  $("#listener-profile").innerHTML = `
    <p class="lede">${profileLede(name, p)}</p>
    ${makeupsSection(name, p)}
    <div class="grid">
      <article><header>Favorite album${p.favorite_album_ids.length > 1 ? "s (tied)" : ""}</header>${albums(p.favorite_album_ids)}</article>
      <article><header>Least favorite album${p.least_favorite_album_ids.length > 1 ? "s (tied)" : ""}</header>${albums(p.least_favorite_album_ids)}</article>
    </div>
    ${takesSection(name, p)}
    ${p.given_histogram ? `<div class="grid">
      <article><header>How ${esc(name)} scores<small>Every score they've given, in bands of 5.</small></header><div id="chart-given-hist" class="chart"></div></article>
      ${p.received_count ? `<article><header>What ${esc(name)}'s picks get<small>Everyone else's scores on their picks.</small></header><div id="chart-received-hist" class="chart"></div></article>` : ""}
    </div>` : ""}
    ${genresSection(name)}
    <div class="grid">
      <article><header>Scores ${esc(name)} gave, by requester</header><div id="chart-given" class="chart"></div></article>
      <article><header>Scores ${esc(name)}'s picks got, by listener</header><div id="chart-received" class="chart"></div></article>
    </div>
    <article><header>Who ${esc(name)} agrees with<small>The typical gap between their scores on albums both heard. Shorter means more alike.</small></header><div id="chart-listener-dev" class="chart"></div></article>`;
  const bar = (id, labels, values) =>
    plot(id, [{ type: "bar", x: labels, y: values, marker: { color: values.map((v) => (v === null ? "#999" : v)), colorscale: RYG, cmin: CMIN, cmax: CMAX } }], {
      yaxis: { range: tightRange(values) },
    });
  plotListenerGenres(name);
  if (p.given_histogram) {
    const range = histRange(p.given_histogram, p.received_count ? p.received_histogram : []);
    scoreHistogram("chart-given-hist", p.given_histogram, range);
    if (p.received_count) scoreHistogram("chart-received-hist", p.received_histogram, range);
  }
  const reqs = people(DATA.requesters);
  bar("chart-given", reqs, reqs.map((r) => p.given_by_requester[r] ?? null));
  bar("chart-received", others, others.map((l) => p.received_by_listener[l] ?? null));
  const alike = others.filter((l) => p.deviation[l] !== null && p.deviation[l] !== undefined).sort((x, y) => p.deviation[x] - p.deviation[y]);
  plot("chart-listener-dev", [{ type: "bar", x: alike, y: alike.map((l) => p.deviation[l]), marker: { color: "#4c78a8" } }], { yaxis: { title: "Typical gap (points)", rangemode: "tozero" } });
}

// "/listeners/mary-jo" opens Mary Jo's profile: lowercase, dashes for spaces.
const listenerSlug = (name) => name.trim().toLowerCase().replace(/\s+/g, "-");
const listenerHref = (name) => `/listeners/${encodeURIComponent(listenerSlug(name))}`;
let profileShown = null;

function renderListeners() {
  const select = $("#listener-select");
  const L = people(DATA.listeners);
  select.innerHTML = L.map((l) => `<option>${esc(l)}</option>`).join("");
  select.onchange = () => navigate(listenerHref(select.value));
  profileShown = null; // redrawn (theme, Active only): the route draws the profile again
}

// The profile the path names, else the one already showing. Someone hidden by
// Active only still opens from a link to them.
function showListener(slug) {
  const select = $("#listener-select");
  const name = slug ? DATA.listeners.find((l) => listenerSlug(l) === slug) : null;
  if (slug && !name) history.replaceState(null, "", "/listeners");
  else if (name && location.pathname !== listenerHref(name)) history.replaceState(null, "", listenerHref(name)); // "/listeners/DREW" -> "/listeners/drew"
  const pick = name || select.value; // no name: whoever was showing (the first, at the start)
  if (!pick) return;
  if (![...select.options].some((o) => o.value === pick)) select.insertAdjacentHTML("beforeend", `<option>${esc(pick)}</option>`);
  select.value = pick;
  if (pick !== profileShown) {
    profileShown = pick;
    renderListenerProfile(pick);
  }
}
