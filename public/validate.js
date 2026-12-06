"use strict";

// The sheet checks come with the club data (pipeline/validate.py); this only lists them.
const $ = (sel) => document.querySelector(sel);
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const names = (list) => (list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`);
const tabName = (t) => (t === "master tab" ? "the master tab" : `“${esc(t)}”`);

function lede(issues, tabs) {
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
  ["other", "Everything else", "Dates, release years, repeats and anniversary copies."],
];

// One list item per sheet row, its problems under it: reads on a phone, unlike a wide table.
function section([key, title, about], issues) {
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
  return `<article id="${key}"><header>${esc(title)} <span class="muted">(${issues.length})</span><small>${esc(about)} Row numbers are the sheet's own.</small></header><ul class="sheet-issues">${rows}</ul></article>`;
}

async function boot() {
  const status = $("#status");
  try {
    const resp = await fetch("/api/club-data", { cache: "no-cache" });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    const v = data.validation;
    if (!v) throw new Error("this build has no sheet check yet");
    status.remove();
    $("#lede").hidden = false;
    $("#lede").innerHTML = lede(v.issues, v.tabs);
    const known = new Set(CATEGORIES.map(([k]) => k));
    const cat = (i) => (known.has(i.category) ? i.category : "other"); // builds from before categories
    const groups = CATEGORIES.map((c) => [c, v.issues.filter((i) => cat(i) === c[0])]).filter(([, list]) => list.length);
    const jump = groups.length > 1 ? `<p class="muted">Jump to ${groups.map(([[k, t], l]) => `<a href="#${k}">${esc(t.toLowerCase())}</a> (${l.length})`).join(" · ")}</p>` : "";
    $("#tabs-out").innerHTML = jump + groups.map(([c, list]) => section(c, list)).join("");
    const when = data.generated_at ? new Date(data.generated_at) : null;
    $("#footer").textContent = when
      ? `Checked ${when.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}. Fix things in the sheet; this page catches up within half an hour.`
      : "";
  } catch (err) {
    status.removeAttribute("aria-busy");
    status.textContent = `Couldn't run the sheet check: ${err.message}`;
  }
}

window.addEventListener("DOMContentLoaded", boot);
// The header is sticky on desktop; "Jump to" links land below it by reading its height.
window.addEventListener("DOMContentLoaded", () => {
  const header = $("body > header");
  new ResizeObserver(() => document.documentElement.style.setProperty("--header-h", `${header.offsetHeight}px`)).observe(header);
});
