"use strict";
// Validate: the sheet checks come with the club data (pipeline/validate.py); this only lists them.

const tabName = (t) => (t === "master tab" ? "the master tab" : `“${esc(t)}”`);

function checkLede(issues, tabs) {
  const fix = issues.filter((i) => i.kind === "fix").length;
  const check = issues.length - fix;
  const checked = tabs.filter((t) => t.status === "checked").map((t) => `${tabName(t.tab)} (${plural(t.rows, "album")})`);
  const missing = tabs.filter((t) => t.status === "not found").map((t) => tabName(t.tab));
  let s = !issues.length
    ? "Nothing to fix in the sheet."
    : `${fix ? `<strong>${fix}</strong> ${fix === 1 ? "thing" : "things"} to fix` : "Nothing certainly wrong"}${check ? `${fix ? " and" : ", but"} <strong>${check}</strong> to check` : ""} in the sheet.`;
  if (checked.length) s += ` Looked at ${names(checked)}.`;
  if (missing.length) s += ` Couldn't find ${names(missing)}.`;
  return s;
}

// One section per kind of problem, in this order (the pipeline tags each issue).
const CATEGORIES = [
  ["typos", "Typos", "Names and track picks spelled differently from Deezer, and requesters who look like someone else."],
  ["tracks", "Missing favorite or least favorite tracks", "Scores with no track picked."],
  ["scores", "Missing or broken scores", "Track picks with no score, scores that aren't numbers or are off the scale, and anniversary copies that disagree."],
  ["genres", "Missing or unknown genres", "Albums with no genre, and genres to fix the spelling of or add to pipeline/genre_tree.txt under their parent."],
  ["links", "Missing listen links", "Albums MusicBrainz has no streaming link for (Spotify, YouTube or any other), so the site shows none. Add a Spotify link on MusicBrainz (Harmony makes it quick); the site picks it up within a few days."],
    ["other", "Everything else", "Dates, release years, repeats and anniversary copies."],
];

// One list item per sheet row, its problems under it: reads on a phone, unlike a wide table.
function checkSection([key, title, about], issues) {
  const byRow = new Map();
  for (const i of issues) {
    const k = `${i.tab}\u0000${i.row ?? 0}`;
    if (!byRow.has(k)) byRow.set(k, []);
    byRow.get(k).push(i);
  }
  const order = { fix: 0, check: 1 };
  const tabOrder = (t) => (t === "master tab" ? "" : t);
  const item = (i) =>
    `<li>${i.kind === "fix" ? "<strong>Fix:</strong> " : ""}${i.column ? `${esc(i.column)}: ` : ""}${esc(i.problem)}${i.value ? ` <small class="muted">(${esc(i.value)})</small>` : ""}</li>`;
  const rows = [...byRow.values()]
    .sort((a, b) => tabOrder(a[0].tab).localeCompare(tabOrder(b[0].tab)) || (a[0].row ?? 0) - (b[0].row ?? 0))
    .map((list) => {
      const { tab, row, album } = list[0];
      const where = tab === "master tab" ? "" : ` <small class="muted">on ${tabName(tab)}</small>`;
      const head = row ? `<strong>Row ${row}</strong>${album ? ` · ${esc(album)}` : ""}${where}` : `<strong>The whole tab</strong>${where}`;
      return `<li>${head}<ul>${[...list].sort((x, y) => order[x.kind] - order[y.kind]).map(item).join("")}</ul></li>`;
    })
    .join("");
  return `<article id="check-${key}"><header>${esc(title)} <span class="muted">(${issues.length})</span><small>${esc(about)} Row numbers are the sheet's own.</small></header><ul class="sheet-issues">${rows}</ul></article>`;
}

function renderValidate() {
  const v = DATA.validation;
  if (!v) {
    $("#validate-lede").textContent = "This build has no sheet check yet.";
    return;
  }
  // Missing listen links aren't the sheet's fault: counted on their own.
  const links = v.issues.filter((i) => i.category === "links").length;
  $("#validate-lede").innerHTML =
    checkLede(v.issues.filter((i) => i.category !== "links"), v.tabs) +
    (links ? ` ${plural(links, "album")} ${links === 1 ? "has" : "have"} no listen link.` : "");
  const known = new Set(CATEGORIES.map(([k]) => k));
  const cat = (i) => (known.has(i.category) ? i.category : "other"); // builds from before categories
  const groups = CATEGORIES.map((c) => [c, v.issues.filter((i) => cat(i) === c[0])]).filter(([, list]) => list.length);
  const jump = groups.length > 1 ? `<p class="muted">Jump to ${groups.map(([[k, t], l]) => `<a href="#check-${k}">${esc(t.toLowerCase())}</a> (${l.length})`).join(" · ")}</p>` : "";
  $("#validate-out").innerHTML = jump + groups.map(([c, list]) => checkSection(c, list)).join("");
}
