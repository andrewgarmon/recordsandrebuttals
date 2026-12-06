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

function renderListenerProfile(name) {
  const p = DATA.profiles[name];
  if (!p) return;
  const albums = (ids) => ids.map((id) => albumBlock(id, { size: "sm", extra: "" })).join("") || "—";
  const others = people(DATA.listeners).filter((l) => l !== name);
  $("#listener-profile").innerHTML = `
    <p class="lede">${profileLede(name, p)}</p>
    ${makeupsSection(name, p)}
    <div class="grid">
      <article><header>Favorite album${p.favorite_album_ids.length > 1 ? "s (tied)" : ""}</header>${albums(p.favorite_album_ids)}</article>
      <article><header>Least favorite album${p.least_favorite_album_ids.length > 1 ? "s (tied)" : ""}</header>${albums(p.least_favorite_album_ids)}</article>
    </div>
    <div class="grid">
      <article><header>Scores ${esc(name)} gave, by requester</header><div id="chart-given" class="chart"></div></article>
      <article><header>Scores ${esc(name)}'s picks got, by listener</header><div id="chart-received" class="chart"></div></article>
    </div>
    <article><header>Who ${esc(name)} agrees with<small>The typical gap between their scores on albums both heard. Shorter means more alike.</small></header><div id="chart-listener-dev" class="chart"></div></article>`;
  const bar = (id, labels, values) =>
    plot(id, [{ type: "bar", x: labels, y: values, marker: { color: values.map((v) => (v === null ? "#999" : v)), colorscale: RYG, cmin: CMIN, cmax: CMAX } }], {
      yaxis: { range: tightRange(values) },
    });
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
