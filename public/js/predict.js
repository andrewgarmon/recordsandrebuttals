"use strict";
// Predict (/predict): who'll like it.

function levelText(factor, levels) {
  if (factor === "requester") return `${levels[0]}'s picks`;
  if (factor === "own") return "own pick";
  if (factor === "age") return `${levels[0]} years old`;
  if (factor === "trend") return "lately";
  if (factor === "anchor") return "toward the club's usual";
  return levels.join(" / ");
}

function whyText(reasons) {
  const shown = reasons.filter((r) => Math.abs(r.effect) >= 0.5).slice(0, 3);
  if (!shown.length) return `<span class="why">about their usual</span>`;
  return `<span class="why">${shown
    .map((r) => `<span class="${r.effect > 0 ? "up" : "down"}">${signed(r.effect)}</span> ${esc(levelText(r.factor, r.levels))}`)
    .join(" · ")}</span>`;
}

// Same arithmetic as predict.features and predict.Model.predict in the
// pipeline. ``inputs``: {genre: [..], subgenre: [..], requester, popularity, age, trend}.
function predictFeatures(inputs, listener) {
  const P = DATA.predictions, sc = P.model.scales, out = [];
  const genres = inputs.genre || [];
  genres.forEach((g) => out.push(["genre", g, 1 / genres.length]));
  const subs = inputs.subgenre || [];
  subs.forEach((g) => out.push(["subgenre", g, 1 / subs.length]));
  if (inputs.requester && inputs.requester === listener) out.push(["own", P.own_pick, 1]);
  else if (inputs.requester) out.push(["requester", inputs.requester, 1]);
  for (const f of ["popularity", "age", "trend"]) {
    const x = inputs[f];
    if (x !== null && x !== undefined) out.push([f, f, (x - sc[f][0]) / sc[f][1]]);
  }
  return out;
}

function predictScore(listener, inputs) {
  const m = DATA.predictions.model;
  const start = m.club_mean + (m.anchors[listener] ?? 0);
  const parts = {};
  for (const [f, level, x] of predictFeatures(inputs, listener)) {
    parts[f] = (parts[f] ?? 0) + x * ((m.club[f]?.[level] ?? 0) + (m.personal[listener]?.[f]?.[level] ?? 0));
  }
  const total = start + Object.values(parts).reduce((a, b) => a + b, 0);
  parts.anchor = start - (m.listener_means[listener] ?? m.club_mean);
  return { predicted: Math.max(SCALE.min, Math.min(SCALE.max, total)), parts };
}

// The popularity band a 0-100 score falls in, and each band's middle score.
function popBands() {
  const b = DATA.predictions.popularity_bands;
  return b.map(([low, label], i) => ({ label, low, mid: (low + (b[i + 1]?.[0] ?? 100)) / 2 }));
}
const popBandOf = (v) => popBands().filter((b) => v >= b.low).at(-1);
// "Massive (top 25%)": a band's name with the share of our picks it covers.
// Charts pass sep "<br>" to put the share on a second line.
function popBandName(label, low, nextLow, sep = " ") {
  const share = !low ? `bottom ${nextLow ?? 100}%` : nextLow === undefined ? `top ${100 - low}%` : `${low}–${nextLow}%`;
  return `${label}${sep}(${share})`;
}

function predictionCols() {
  return [
    { key: "listener", label: "Listener" },
    { key: "predicted", label: "Predicted", num: true, html: (r) => scoreBar(r.predicted) },
    { key: "average", label: "Their usual", num: true },
    { key: "why", label: "Why", html: (r) => whyText(r.reasons) },
  ];
}

// Redraws the "Try an album" table from the form; set by renderPredictForm.
let predictDraw = () => {};
// The filled album's subgenres. The form has no field for them, so they
// come only with an album (the next pick) and go once a genre is changed.
let formSubgenres = [];

// Builds the "Try an album" form, with every field blank. The album is
// scored as the next pick, picked this year.
function renderPredictForm(P) {
  const opts = (values, blank) =>
    `<option value="">${blank}</option>` + values.map((v) => `<option>${esc(v)}</option>`).join("");
  const thisYear = new Date().getFullYear();
  $("#predict-form").innerHTML = [
    `<label>Requester<select id="pf-requester">${opts(people(DATA.requesters), "Nobody in particular")}</select></label>`,
    `<label>Genre<select id="pf-genre1">${opts(P.levels.genre, "Unknown")}</select></label>`,
    `<label>Second genre<select id="pf-genre2">${opts(P.levels.genre, "None")}</select></label>`,
    `<label>Released<input id="pf-year" type="number" min="1900" max="${thisYear}" step="1" placeholder="Year" inputmode="numeric"></label>`,
    `<label>Popularity<select id="pf-popularity"><option value="">Unknown</option>${popBands().map((b, i, all) => `<option value="${b.mid}">${esc(popBandName(b.label, b.low, all[i + 1]?.low))}</option>`).join("")}</select></label>`,
  ].join("");
  const val = (id) => $(`#${id}`)?.value || "";
  predictDraw = () => {
    const year = parseInt(val("pf-year"), 10);
    const pop = val("pf-popularity");
    const inputs = {
      requester: val("pf-requester") || null,
      genre: [...new Set([val("pf-genre1"), val("pf-genre2")].filter(Boolean))],
      subgenre: formSubgenres,
      popularity: pop ? Number(pop) : null,
      age: year >= 1900 && year <= thisYear ? thisYear - year : null,
      trend: P.next_trend,
    };
    const preds = people(P.listeners).map((l) => {
      const { predicted, parts } = predictScore(l, inputs);
      const own = inputs.requester === l;
      const levels = {
        genre: inputs.genre,
        subgenre: inputs.subgenre,
        requester: inputs.requester && !own ? [inputs.requester] : [],
        own: own ? [P.own_pick] : [],
        popularity: inputs.popularity !== null ? [popBandOf(inputs.popularity).label] : [],
        age: inputs.age !== null ? [String(inputs.age)] : [],
      };
      const reasons = Object.keys(parts)
        .filter((f) => levels[f] === undefined || levels[f].length)
        .map((f) => ({ factor: f, levels: levels[f] || [], effect: parts[f] }))
        .sort((a, b) => Math.abs(b.effect) - Math.abs(a.effect));
      return { listener: l, predicted, average: P.model.listener_means[l], reasons };
    });
    renderTable($("#predict-try"), predictionCols(), preds, { sortKey: "predicted" });
  };
  $("#predict-form").querySelectorAll("select, input").forEach((s) =>
    s.addEventListener("input", () => {
      if (s.id.startsWith("pf-genre")) formSubgenres = [];
      predictDraw();
    }),
  );
  predictDraw();
}

// Sets the form from an album's details ({genre: [...], year, popularity},
// as the pipeline publishes them for upcoming albums and the lookup box
// finds them) and a requester. A genre the club has never scored is left
// out; of the rest, the first two are used.
function fillPredictForm(details, requester) {
  const set = (id, value) => {
    const el = $(`#${id}`);
    if (!el) return;
    el.value = value ?? "";
    if (el.value !== String(value ?? "")) el.value = "";
  };
  const d = details || {};
  const known = new Set(DATA.predictions?.levels.genre || []);
  const genres = (d.genre || []).filter((g) => known.has(g));
  set("pf-requester", requester);
  set("pf-genre1", genres[0]);
  set("pf-genre2", genres[1]);
  set("pf-year", d.year);
  formSubgenres = d.subgenre || [];
  // A known score is kept exactly (as an extra choice, "Massive (79)"), not
  // rounded to its band's middle, so the guesses match the pipeline's.
  const pop = $("#pf-popularity");
  if (pop) {
    pop.querySelector("option[data-exact]")?.remove();
    if (d.popularity !== null && d.popularity !== undefined) {
      const v = Math.round(d.popularity);
      pop.insertAdjacentHTML("beforeend", `<option data-exact value="${d.popularity}">${esc(popBandOf(d.popularity).label)} (${v})</option>`);
      pop.value = String(d.popularity);
    } else pop.value = "";
  }
  predictDraw();
}

const lookupDetails = (res) => ({ genre: res.genres, year: res.year, popularity: res.popularity });

// The last album found with the lookup box, so a redraw (say, flipping
// "Active only") keeps it in the form instead of going back to the next pick.
let lastLookup = null;

// The "Look it up" box: asks the Worker about any album and fills the form.
function setupPredictLookup() {
  const form = $("#predict-lookup");
  const note = $("#predict-lookup-note");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const artist = form.artist.value.trim();
    const album = form.album.value.trim();
    if (!artist || !album) return;
    const button = form.querySelector("button");
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    note.textContent = "Looking it up…";
    try {
      const resp = await fetch(`/api/album-lookup?${new URLSearchParams({ artist, album })}`);
      const res = await resp.json();
      if (resp.status === 404 && res.found === false) {
        note.textContent = "Couldn't find that one. Check the spelling, or set the details below.";
        return;
      }
      if (!resp.ok) throw new Error(res.error || resp.statusText);
      lastLookup = res;
      fillPredictForm(lookupDetails(res), $("#pf-requester")?.value);
      note.innerHTML = lookupSentence(res);
    } catch (err) {
      note.textContent = "The lookup didn't work just now. Try again in a minute, or set the details below.";
    } finally {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    }
  };
}

function lookupSentence(res) {
  const facts = [];
  if (res.genres.length) facts.push(esc(res.genres.slice(0, 2).join(" and ")));
  if (res.popularity !== null) facts.push(`popularity ${popScore(res.popularity)}`);
  if (res.seconds) facts.push(`${Math.round(res.seconds / 60)} minutes`);
  const year = res.year ? ` (${res.year})` : "";
  let s = `Found <strong>${esc(res.album)}</strong> by ${esc(res.artist)}${year}${facts.length ? `: ${facts.join(", ")}` : ""}.`;
  if (!res.genres.length && res.unmatched_genres?.length) {
    s += ` None of its genres online (${esc(res.unmatched_genres.slice(0, 4).join(", "))}) match the club's genre list, so genre is left out of this prediction.`;
  }
  if (!res.complete) s += " Some details didn't come through; looking it up again in a few minutes may fill them in.";
  return s;
}

function renderPredict() {
  const P = DATA.predictions;
  if (!P) {
    $("#predict-upcoming").innerHTML = "<p>Predictions arrive with the next data refresh.</p>";
    return;
  }
  $("#predict-upcoming").innerHTML = P.upcoming.length
    ? P.upcoming.map((u, i) => `
      <article>
        <header>Who'll like it?</header>
        ${albumBlock(u.album_id, { size: "big" })}
        <div class="table-wrap"><table id="predict-table-${i}" class="striped"></table></div>
      </article>`).join("")
    : `<article><header>Who'll like it?</header><p>Add the next pick to the sheet, with no scores yet, and the predictions show up here. Meanwhile, try one below.</p></article>`;
  P.upcoming.forEach((u, i) => renderTable($(`#predict-table-${i}`), predictionCols(), byListener(u.predictions), { sortKey: "predicted" }));
  renderPredictForm(P);
  setupPredictLookup();
  const next = P.upcoming[P.upcoming.length - 1];
  if (lastLookup) fillPredictForm(lookupDetails(lastLookup), next?.requester);
  else if (next) fillPredictForm(next.details, next.requester);
  else $("#predict-try-box").open = true;

  const a = P.accuracy;
  const pct = (v) => (v === null ? "—" : `${Math.round(v * 100)}%`);
  $("#predict-accuracy").innerHTML = a.count
    ? `Predicting each past album with its scores hidden, the guesses were off by <strong>${fmt(a.model_mae)}</strong> points on average. ` +
      `Just guessing each person's usual score would be off by <strong>${fmt(a.baseline_mae)}</strong>. ` +
      `<strong>${pct(a.within_10)}</strong> of guesses landed within 10 points.`
    : "Not enough scores yet to check the guesses.";
  renderTable($("#predict-listeners"), [
    { key: "listener", label: "Listener" },
    { key: "model_mae", label: "Typical miss", num: true },
    { key: "baseline_mae", label: "Guessing their usual", num: true },
    { key: "within_10", label: "Within 10", num: true, html: (r) => pct(r.within_10) },
    { key: "count", label: "Scores", num: true, html: (r) => fmtInt(r.count) },
  ], people(P.listeners).map((l) => ({ listener: l, ...a.listeners[l] })), { sortKey: "model_mae", desc: false });

  const pastCols = [
    { key: "listener", label: "Listener" },
    { key: "album", label: "Album", html: (r) => albumBlock(r.album_id, { size: "sm" }) },
    { key: "baseline", label: "Their usual", num: true },
    { key: "predicted", label: "Guessed", num: true, html: (r) => `<span class="${scoreClass(r.predicted)}">${fmt(r.predicted)}</span>` },
    { key: "score", label: "Gave", num: true, html: (r) => `<span class="${scoreClass(r.score)}">${fmt(r.score)}</span>` },
  ];
  renderTable($("#predict-surprises"), pastCols, byListener(P.surprises));
  // Older payloads have no closest calls; hide the section until the next refresh.
  const closestBox = $("#predict-closest").closest("article");
  closestBox.hidden = !P.closest?.length;
  if (P.closest?.length) {
    $("#predict-closest-note").textContent = `Scores the model called best, among those at least ${P.closest_min_swing} points from the person's usual.`;
    renderTable($("#predict-closest"), pastCols, byListener(P.closest));
  }

  $("#predict-note").textContent =
    `Each guess starts from the listener's usual score, pulled a little toward the club's (an unusually high or low average is partly luck of the draw), ` +
    `then adjusts for the album: its genre and subgenres, whose pick it is (people score their own picks higher), how popular it is, how old the record was when picked, and how our scores have drifted lately. ` +
    `Each adjustment combines the whole club's taste with the listener's own, leaning on the club's where they've heard few albums like it, and recent albums count more than old ones. ` +
    `A score far off what the model expected counts for less, so one bomb doesn't redraw someone's taste. ` +
    `Decade, length, track length, outside ratings and recent runs of high or low scores were tested and left out: they didn't improve guesses. Listeners with fewer than 5 scores aren't predicted.`;
}
