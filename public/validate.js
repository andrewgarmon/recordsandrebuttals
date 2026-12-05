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

// One list item per sheet row, its problems under it: reads on a phone, unlike a wide table.
function section(tab, issues) {
  const byRow = new Map();
  for (const i of issues) {
    const key = i.row ?? 0;
    if (!byRow.has(key)) byRow.set(key, []);
    byRow.get(key).push(i);
  }
  const order = { fix: 0, check: 1 };
  const item = (i) =>
    `<li>${i.kind === "fix" ? "<strong>Fix:</strong> " : ""}${i.column ? `${esc(i.column)}: ` : ""}${esc(i.problem)}${i.value ? ` <small class="muted">(${esc(i.value)})</small>` : ""}</li>`;
  const rows = [...byRow.entries()]
    .sort(([a], [b]) => a - b)
    .map(([row, list]) => {
      const head = row ? `<strong>Row ${row}</strong>${list[0].album ? ` · ${esc(list[0].album)}` : ""}` : "<strong>The whole tab</strong>";
      return `<li>${head}<ul>${[...list].sort((a, b) => order[a.kind] - order[b.kind]).map(item).join("")}</ul></li>`;
    })
    .join("");
  const title = tab === "master tab" ? "Master tab" : tab;
  return `<article><header>${esc(title)}<small>Row numbers are the sheet's own.</small></header><ul class="sheet-issues">${rows}</ul></article>`;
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
    const tabs = [...new Set(v.issues.map((i) => i.tab))];
    $("#tabs-out").innerHTML = tabs.map((t) => section(t, v.issues.filter((i) => i.tab === t))).join("");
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
