"use strict";
// Stats › World (/stats/world): popularity, outside ratings, album and track length.

// "Under the radar" -> "Under the<br>radar": short lines, so four bar labels fit side by side on a phone.
const wrapWords = (text, max = 10) => text.split(" ").reduce((lines, w) => {
  const last = lines[lines.length - 1];
  if (last && (last + " " + w).length <= max) lines[lines.length - 1] = last + " " + w;
  else lines.push(w);
  return lines;
}, []).join("<br>");

function renderWorld() {
  const W = DATA.world;
  if (!W) {
    $("#world").innerHTML = "<p>This page fills in after the next data refresh.</p>";
    return;
  }
  const P = W.popularity, C = W.community, sup = sups(W.superlatives);
  const albumName = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  const who = (x, k = "listeners") => (x[k].length ? x[k].map(esc).join(", ") : "—");

  const popWord = P.pearson_r === null ? "" : Math.abs(P.pearson_r) < 0.1
    ? "How popular an album is says almost nothing about how we'll score it."
    : P.pearson_r > 0 ? "We tend to score popular albums a little higher." : "We tend to score obscure albums higher. Hipsters.";
  const follow = (r) => (r < 0.1 ? "have little to do with" : r < 0.3 ? "loosely follow" : r < 0.5 ? "follow" : "closely follow");
  const commWord = C.pearson_r === null ? "" : ` Our scores ${follow(C.pearson_r)} MusicBrainz raters', and we score ${fmt(Math.abs(C.avg_gap))} points ${C.avg_gap < 0 ? "lower" : "higher"} than them on average.`;

  const gem = P.hidden_gem_ids[0], flop = P.overhyped_ids[0];
  const whoB = (x, k = "listeners") => bold(x[k] || []);
  const facts = [];
  if (sup.biggest_hipster.listeners.length && sup.most_mainstream.listeners.length)
    facts.push(`${whoB(sup.most_mainstream)} likes popular albums most, and ${whoB(sup.biggest_hipster)} goes for the obscure ones.`);
  if (sup.most_in_tune.listeners.length && sup.most_contrarian.listeners.length)
    facts.push(`${whoB(sup.most_in_tune)} agrees with MusicBrainz raters most; ${whoB(sup.most_contrarian)} least.`);
  if (sup.deepest_digger.requesters.length)
    facts.push(`${whoB(sup.deepest_digger, "requesters")} digs deepest: their typical pick has a popularity of <strong>${popScore(sup.deepest_digger.value)}</strong>.`);
  if (gem) facts.push(`Hidden gem: <strong>${albumName(P.hidden_gem_ids)}</strong>, <span class="${scoreClass(ALBUMS.get(gem).mean)}">${fmt(ALBUMS.get(gem).mean)}</span> from us with a popularity of just ${popScore(ALBUMS.get(gem).popularity)}.`);
  if (flop) facts.push(`Overhyped: <strong>${albumName(P.overhyped_ids)}</strong>, <span class="${scoreClass(ALBUMS.get(flop).mean)}">${fmt(ALBUMS.get(flop).mean)}</span> from us despite a popularity of ${popScore(ALBUMS.get(flop).popularity)}.`);
  const items = [popWord, commWord.trim(), ...facts].filter(Boolean);
  $("#world-summary").innerHTML = items.length ? `<ul>${items.map((i) => `<li>${i}</li>`).join("")}</ul>` : "";

  // Scatter: popularity vs club score, colored by genre.
  const withPop = DATA.albums.filter((a) => a.popularity !== null && a.mean !== null);
  const genreOf = (a) => DATA.genres?.album_genre[a.album_id] || "Other";
  const genresShown = DATA.genres ? DATA.genres.chart_genres : ["Other"];
  const ring = { color: cardSurface(), width: 2 };
  $("#world-pop-r").textContent = P.pearson_r === null ? "" : `Across the club, ${lean(P.pearson_r, "popular albums score higher", "obscure albums score higher")}.`;
  plot("chart-world-pop", trendTrace(P.trend).concat(genresShown.map((g) => {
    const pts = withPop.filter((a) => genreOf(a) === g);
    return {
      type: "scatter", mode: "markers", name: g,
      x: pts.map((a) => a.popularity), y: pts.map((a) => a.mean), albumIds: pts.map((a) => a.album_id),
      text: pts.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
      customdata: pts.map(albumPopRaw),
      hovertemplate: "%{text}<br>Popularity %{x:.0f} · %{y:.1f} from us<br>%{customdata}<extra></extra>",
      marker: { size: 10, color: GENRE_COLORS[g] || "#999", line: ring },
    };
  })), { xaxis: { title: "Popularity among our picks", range: [0, 100] }, yaxis: { title: "Club average" }, legend: { orientation: "h", y: -0.2 }, margin: { t: 10, r: 10, b: 90, l: 60 } });

  const bands = P.bands.filter((b) => b.album_count);
  const range = (b, i) => {
    const next = P.bands[P.bands.indexOf(b) + 1];
    return next ? `popularity ${b.min}–${next.min}` : `popularity ${b.min}+`;
  };
  plot("chart-world-bands", [{
    type: "bar", x: bands.map((b) => popBandName(wrapWords(b.label), b.min, P.bands[P.bands.indexOf(b) + 1]?.min, "<br>")), y: bands.map((b) => b.album_mean),
    text: bands.map((b) => plural(b.album_count, "album")), textposition: "auto",
    customdata: bands.map(range),
    hovertemplate: "%{x} (%{customdata})<br>%{y:.1f} average · %{text}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { xaxis: { tickangle: 0 }, yaxis: { title: "Average album score", range: tightRange(bands.map((b) => b.album_mean)) } });

  const reqs = W.requesters.filter((r) => r.median_popularity !== null && shown(r.requester));
  plot("chart-world-pickers", [{
    type: "bar", orientation: "h", y: reqs.map((r) => r.requester), x: reqs.map((r) => r.median_popularity),
    text: reqs.map((r) => popScore(r.median_popularity)), textposition: "auto",
    customdata: reqs.map((r) => `${r.deep_cuts} of ${r.picks} picks are deep cuts`),
    hovertemplate: "%{y}: typical pick has popularity %{text}<br>%{customdata}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { xaxis: { title: "Popularity of their typical pick", range: [0, 100] }, yaxis: { autorange: "reversed" }, margin: { t: 10, r: 10, b: 50, l: 80 } });

  // Scatter: community rating vs club score, with a dotted "same score" line,
  // labeled on the chart. No trend line: two lines read as one too many, and
  // the summary above already says how closely we follow them.
  const rated = DATA.albums.filter((a) => a.community !== null && a.community_votes >= C.min_votes && a.mean !== null);
  $("#world-comm-r").textContent = `Albums above the dotted line, we liked more than they did. ${C.album_count} albums with ${C.min_votes}+ votes.`;
  const lo = Math.min(...rated.map((a) => Math.min(a.mean, a.community)), 100), hi = Math.max(...rated.map((a) => Math.max(a.mean, a.community)), 0);
  plot("chart-world-comm", [
    { type: "scatter", mode: "lines", x: [lo, hi], y: [lo, hi], line: { dash: "dot", color: "#9c9c9c", width: 2 }, hoverinfo: "skip", name: "Same score" },
    {
      type: "scatter", mode: "markers", name: "Albums",
      x: rated.map((a) => a.community), y: rated.map((a) => a.mean), albumIds: rated.map((a) => a.album_id),
      text: rated.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
      customdata: rated.map((a) => a.community_votes),
      hovertemplate: "%{text}<br>MusicBrainz %{x:.0f} (%{customdata} votes) · us %{y:.1f}<extra></extra>",
      marker: { size: 10, color: "#257de0", line: ring },
    },
  ], {
    showlegend: false, xaxis: { title: "MusicBrainz community rating (stars × 20)" }, yaxis: { title: "Club average" },
    annotations: [{ x: lo + 0.1 * (hi - lo), y: lo + 0.1 * (hi - lo), text: "Same score", showarrow: false, xanchor: "left", yanchor: "top", xshift: 6, font: { size: 12, color: "#9c9c9c" } }],
  });

  const gapCols = [
    { key: "album", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
    { key: "club", label: "Us", num: true },
    { key: "community", label: "MusicBrainz", num: true, html: (r) => `${fmt(r.community, 0)} <small>(${r.votes})</small>` },
    { key: "delta", label: "Gap", num: true, html: (r) => `<span class="${r.delta < 0 ? "score-bad" : "score-good"}">${r.delta > 0 ? "+" : ""}${fmt(r.delta)}</span>` },
  ];
  renderTable($("#world-we-loved"), gapCols, C.we_loved_more);
  renderTable($("#world-they-loved"), gapCols, C.world_loved_more);

  renderTable($("#world-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "popularity_r", label: "Popularity", html: (r) => esc(lean(r.popularity_r, "likes popular albums more", "likes obscure albums more")) },
    { key: "community_r", label: "MusicBrainz raters", html: (r) => esc(lean(r.community_r, "agrees with them", "disagrees with them")) },
  ], people(DATA.listeners).map((l) => ({ listener: l, ...W.listeners[l] })), { sortKey: "popularity_r" });

  $("#world-note").textContent =
    `Popularity ranks each album among our picks from 0 to 100, averaging its rank in ${names((DATA.popularity_sources || []).map((s) => s.label))}: 50 is a typical pick for us, and each band holds about a quarter of our albums (${P.album_count} albums found). ` +
    `Community ratings are MusicBrainz user star ratings × 20, counted only with ${C.min_votes}+ votes. ` +
    `"Gap" is how far our score sits from theirs beyond the usual ${fmt(Math.abs(C.avg_gap))}-point difference. ` +
    "Critic sites like Metacritic don't offer data we can use.";
}

function renderLength() {
  const L = DATA.length;
  const box = $("#length-lede").closest("article");
  if (!L || !L.album_count) {
    box.hidden = true;
    return;
  }
  const sup = sups(L.superlatives);
  const who = (x) => (x.listeners.length ? x.listeners.map(esc).join(", ") : "—");
  const named = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  const len = (ids) => (ids.length ? fmtMin(ALBUMS.get(ids[0]).duration) : "");
  $("#length-r").textContent = L.pearson_r === null ? "" : `Across the club, ${lean(L.pearson_r, "longer albums score higher", "shorter albums score higher")}.`;
  const longest = L.longest_ids[0], shortest = L.shortest_ids[0];
  let text = `We've listened to <strong>${fmt(L.total_hours, 0)} hours</strong> of music across ${L.album_count} albums, ${fmt(L.median_minutes, 0)} minutes for a typical one.`;
  if (longest && shortest) text += ` The longest was <strong>${named(L.longest_ids)}</strong> (${len(L.longest_ids)}); the shortest, <strong>${named(L.shortest_ids)}</strong> (${len(L.shortest_ids)}).`;
  if (sup.likes_them_long.listeners.length) text += ` ${bold(sup.likes_them_long.listeners)} likes them long`;
  if (sup.likes_them_short.listeners.length) text += `${sup.likes_them_long.listeners.length ? "; " : " "}${bold(sup.likes_them_short.listeners)} prefers them short`;
  if (sup.likes_them_long.listeners.length || sup.likes_them_short.listeners.length) text += ".";
  $("#length-lede").innerHTML = text;

  const pts = DATA.albums.filter((a) => a.duration && a.mean !== null);
  const ring = { color: cardSurface(), width: 2 };
  plot("chart-length-scatter", [...trendTrace(L.trend), {
    type: "scatter", mode: "markers",
    x: pts.map((a) => a.duration / 60), y: pts.map((a) => a.mean), albumIds: pts.map((a) => a.album_id),
    text: pts.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
    customdata: pts.map((a) => `${fmtMin(a.duration)} · ${a.track_count ?? "?"} tracks`),
    hovertemplate: "%{text}<br>%{customdata} · %{y:.1f} from us<extra></extra>",
    marker: { size: 9, color: "#257de0", line: ring },
  }], { showlegend: false, xaxis: { title: "Running time (minutes)" }, yaxis: { title: "Club average" } });

  const bands = L.bands.filter((b) => b.album_count);
  plot("chart-length-bands", [{
    type: "bar", x: bands.map((b) => b.label), y: bands.map((b) => b.album_mean),
    text: bands.map((b) => plural(b.album_count, "album")), textposition: "auto",
    hovertemplate: "%{x}: %{y:.1f} average · %{text}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { yaxis: { title: "Average album score", range: tightRange(bands.map((b) => b.album_mean)) } });

  renderTable($("#length-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "r", label: "Score vs. length", html: (r) => esc(lean(r.r, "likes them longer", "likes them shorter")) },
    { key: "n", label: "Albums", num: true, html: (r) => fmtInt(r.n) },
  ], people(DATA.listeners).map((l) => ({ listener: l, ...L.listeners[l] })), { sortKey: "r" });
}

// Average track length: each album's running time over its track count.
function renderTrackLength() {
  const T = DATA.track_length;
  const box = $("#track-lede").closest("article");
  if (!T || !T.album_count) {
    box.hidden = true;
    return;
  }
  const perTrack = (a) => a.duration / a.track_count;
  const sup = sups(T.superlatives);
  const named = (ids) => ids.map((id) => esc(ALBUMS.get(id)?.album)).join(", ") || "—";
  const len = (ids) => fmtMin(perTrack(ALBUMS.get(ids[0])));
  $("#track-r").textContent = T.pearson_r === null ? "" : `Across the club, ${lean(T.pearson_r, "albums with longer tracks score higher", "albums with shorter tracks score higher")}.`;
  let text = `A typical album's tracks run <strong>${fmtMin(T.median_minutes * 60)}</strong> each.`;
  if (T.longest_ids.length && T.shortest_ids.length)
    text += ` The longest are on <strong>${named(T.longest_ids)}</strong> (${len(T.longest_ids)} a track); the shortest, on <strong>${named(T.shortest_ids)}</strong> (${len(T.shortest_ids)}).`;
  const long = sup.likes_them_long.listeners, short = sup.likes_them_short.listeners;
  if (long.length) text += ` ${bold(long)} likes long tracks`;
  if (short.length) text += `${long.length ? "; " : " "}${bold(short)} prefer${short.length > 1 ? "" : "s"} short ones`;
  if (long.length || short.length) text += ".";
  if (T.year_r !== null && Math.abs(T.year_r) >= 0.1)
    text += ` Newer albums ${lean(T.year_r, "have longer tracks", "have shorter tracks")}.`;
  $("#track-lede").innerHTML = text;

  const pts = DATA.albums.filter((a) => a.duration && a.track_count && a.mean !== null);
  const ring = { color: cardSurface(), width: 2 };
  plot("chart-track-scatter", [...trendTrace(T.trend), {
    type: "scatter", mode: "markers",
    x: pts.map((a) => perTrack(a) / 60), y: pts.map((a) => a.mean), albumIds: pts.map((a) => a.album_id),
    text: pts.map((a) => `${esc(a.album)} — ${esc(a.artist)}`),
    customdata: pts.map((a) => `${fmtMin(perTrack(a))} a track · ${a.track_count} tracks`),
    hovertemplate: "%{text}<br>%{customdata} · %{y:.1f} from us<extra></extra>",
    marker: { size: 9, color: "#257de0", line: ring },
  }], { showlegend: false, xaxis: { title: "Average track length (minutes)" }, yaxis: { title: "Club average" } });

  const bands = T.bands.filter((b) => b.album_count);
  plot("chart-track-bands", [{
    type: "bar", x: bands.map((b) => b.label), y: bands.map((b) => b.album_mean),
    text: bands.map((b) => plural(b.album_count, "album")), textposition: "auto",
    hovertemplate: "%{x}: %{y:.1f} average · %{text}<extra></extra>",
    marker: { color: "#257de0", line: ring },
  }], { yaxis: { title: "Average album score", range: tightRange(bands.map((b) => b.album_mean)) } });

  renderTable($("#track-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "r", label: "Score vs. track length", html: (r) => esc(lean(r.r, "likes longer tracks", "likes shorter tracks")) },
    { key: "n", label: "Albums", num: true, html: (r) => fmtInt(r.n) },
  ], people(DATA.listeners).map((l) => ({ listener: l, ...T.listeners[l] })), { sortKey: "r" });
}
