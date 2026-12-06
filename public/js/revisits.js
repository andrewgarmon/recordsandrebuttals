"use strict";
// Stats › Revisits (/stats/revisits).

const GREW_N = 5;

function revisitLede(S) {
  if (!S.changed) return `At the <strong>${S.label}</strong> anniversary we looked back at <strong>${S.album_count}</strong> albums and nobody changed a score.`;
  const way = S.mean_change > 0 ? "up" : "down";
  let s = `At the <strong>${S.label}</strong> anniversary we looked back at <strong>${S.album_count}</strong> albums and changed <strong>${S.changed}</strong> of ${S.compared} scores: ` +
    `<strong>${S.raised}</strong> went up, <strong>${S.lowered}</strong> down. A changed score moved <strong>${fmt(Math.abs(S.mean_change))}</strong> points ${way} on average.`;
  if (S.toward_room !== null) s += ` <strong>${Math.round(S.toward_room * 100)}%</strong> of changes moved toward what everyone else gave first.`;
  if (S.own_change !== null && S.others_change !== null && Math.abs(S.own_change - S.others_change) >= 0.5) {
    s += S.own_change < S.others_change
      ? ` We were tougher on our own picks (${signedScore(S.own_change)}) than on everyone else's (${signedScore(S.others_change)}).`
      : ` We warmed to our own picks (${signedScore(S.own_change)}) more than everyone else's (${signedScore(S.others_change)}).`;
  }
  if (S.this_year_change !== null && S.earlier_change !== null) {
    s += ` Albums from the year just ended moved ${signedScore(S.this_year_change)} on average, older ones ${signedScore(S.earlier_change)}.`;
  }
  return s;
}

function renderRevisits() {
  const snaps = DATA.revisits?.snapshots || [];
  $("#rv-body").hidden = !snaps.length;
  if (!snaps.length) {
    $("#rv-lede").textContent = "No anniversary copies of the sheet yet.";
    return;
  }
  const sw = $("#rv-switch");
  const prev = sw.querySelector('[aria-pressed="true"]')?.dataset.i; // kept across a redraw
  sw.hidden = snaps.length < 2;
  sw.innerHTML = snaps.map((S, i) => `<button type="button" data-i="${i}">${esc(S.label)}</button>`).join("");
  const buttons = [...sw.querySelectorAll("button")];
  const draw = (i) => {
    const S = snaps[i];
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.i === i)));
    $("#rv-lede").innerHTML = revisitLede(S);

    const moved = (r) => `<span class="score ${r.change < 0 ? "score-bad" : "score-good"}"><small class="muted">${fmt(r.first)} → ${fmt(r.revisit)}</small> ${signed(r.change)}</span>`;
    const grew = S.albums.filter((r) => r.change > 0).slice(0, GREW_N);
    const soured = S.albums.filter((r) => r.change < 0).reverse().slice(0, GREW_N);
    const list = (el, rows, none) => (el.innerHTML = rows.map((r) => `<li>${albumBlock(r.album_id, { size: "sm", extra: moved(r) })}</li>`).join("") || `<li class="muted">${none}</li>`);
    list($("#rv-grew"), grew, "Nothing went up.");
    list($("#rv-soured"), soured, "Nothing went down.");

    const albumCell = (id, artist = true) => { const a = ALBUMS.get(id); return a ? `<a href="${albumHref(id)}">${esc(a.album)}</a>${artist ? ` <small class="muted">${esc(a.artist)}</small>` : ""}` : "—"; };
    const from = (r) => `<span class="nowrap"><span class="${scoreClass(r.first)}">${fmt(r.first, 0)}</span> → <span class="${scoreClass(r.revisit)}">${fmt(r.revisit, 0)}</span></span>`;
    renderTable($("#rv-listeners"), [
      { key: "listener", label: "Listener" },
      { key: "share", label: "Changed", num: true, html: (r) => `${r.changed} of ${r.compared}` },
      { key: "net_change", label: "Overall change", num: true, html: (r) => signedScore(r.net_change) },
      { key: "biggest", label: "Biggest rethink", html: (r) => (r.biggest ? `${albumCell(r.biggest.album_id, false)} ${from(r.biggest)}` : "—") },
    ], byListener(S.listeners), { sortKey: "share" });

    renderTable($("#rv-biggest"), [
      { key: "listener", label: "Listener" },
      { key: "album_id", label: "Album", html: (r) => albumCell(r.album_id) },
      { key: "first", label: "Score", num: true, html: from },
      { key: "change", label: "Change", num: true, html: (r) => signedScore(r.change) },
    ], byListener(S.biggest));

    const rankMove = (r) => { const d = r.first_rank - r.revisit_rank; return d ? `<span class="${d < 0 ? "score-bad" : "score-good"}">${signed(d, 0)}</span>` : "—"; };
    renderTable($("#rv-albums"), [
      { key: "album_id", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
      { key: "first", label: "First", num: true, html: (r) => `<span class="${scoreClass(r.first)}">${fmt(r.first)}</span>` },
      { key: "revisit", label: "Now", num: true, html: (r) => `<span class="${scoreClass(r.revisit)}">${fmt(r.revisit)}</span>` },
      { key: "revisit_rank", label: "Place", num: true, html: (r) => `${ordinal(r.revisit_rank)}` },
      { key: "moved", label: "Places moved", num: true, html: rankMove },
    ], S.albums.map((r) => ({ ...r, moved: r.first_rank - r.revisit_rank })), { sortKey: "revisit", desc: true });

    $("#rv-note").textContent =
      `Compared with the first scores on the master tab, which never change. "${S.tab}" is the copy made at the ${fmtDate(S.end)} anniversary; ` +
      `a score nobody touched counts as unchanged. Club averages here include the new scores; everywhere else on the site uses the first ones.` +
      (S.unmatched ? ` ${plural(S.unmatched, "row")} in the copy couldn't be matched to an album.` : "");
  };
  buttons.forEach((b) => (b.onclick = () => draw(+b.dataset.i)));
  draw(prev !== undefined && +prev < snaps.length ? +prev : snaps.length - 1);
}
