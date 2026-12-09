"use strict";
// Charts (Plotly, themed to match light and dark) and the genre colors.

function plotLayout(extra = {}) {
  const css = getComputedStyle(document.documentElement);
  const color = css.getPropertyValue("--pico-color").trim() || "#333";
  const grid = css.getPropertyValue("--pico-muted-border-color").trim() || "#ddd";
  return {
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color, family: "system-ui, sans-serif" },
    margin: { t: 10, r: 10, b: 50, l: 60 },
    // No drag-to-zoom: on a phone, a swipe that starts on a chart should
    // scroll the page, and with the toolbar hidden there's no reset button.
    dragmode: false,
    xaxis: { gridcolor: grid, zerolinecolor: grid, fixedrange: true, ...(extra.xaxis || {}) },
    yaxis: { gridcolor: grid, zerolinecolor: grid, fixedrange: true, ...(extra.yaxis || {}) },
    ...Object.fromEntries(Object.entries(extra).filter(([k]) => k !== "xaxis" && k !== "yaxis")),
  };
}

// The card background, for marker outlines and gaps between bar segments.
function cardSurface() {
  return getComputedStyle(document.documentElement).getPropertyValue("--pico-card-background-color").trim() || "#fff";
}

// Charts asked for before Plotly arrived, or while their page was hidden
// waiting for it: {id: [traces, layout]}. Drawn by drawPendingCharts.
const pendingCharts = new Map();

// Draws waiting charts whose page is showing. Runs when Plotly loads and
// after each page is shown (a chart drawn in a hidden page gets the wrong width).
function drawPendingCharts() {
  if (!window.Plotly) return;
  for (const [id, [traces, layout]] of pendingCharts) {
    const el = document.getElementById(id);
    if (!el) pendingCharts.delete(id);
    else if (!el.closest("[hidden]")) plot(id, traces, layout);
  }
}
document.getElementById("plotly-js")?.addEventListener("load", drawPendingCharts);

// A trace with albumIds (one per point) opens that album's page on click;
// one with genreAxis ("x" or "y": the axis that names genres), or a genre
// of its own (a stacked segment), opens that genre's page.
function plot(id, traces, layout = {}) {
  if (!window.Plotly) {
    pendingCharts.set(id, [traces, layout]);
    return;
  }
  pendingCharts.delete(id);
  const el = document.getElementById(id);
  Plotly.react(el, traces, plotLayout(layout), { displayModeBar: false, responsive: true });
  el.classList.toggle("clickable", traces.some((t) => t.albumIds || t.genreAxis || t.genre));
  if (!el.dataset.clicks) {
    el.dataset.clicks = "1";
    el.on("plotly_click", (ev) => {
      const pt = ev.points?.[0];
      const aid = pt?.data.albumIds?.[pt.pointIndex];
      const href = aid !== undefined ? albumHref(aid) : genreHref(pt?.data.genre ?? pt?.[pt?.data.genreAxis]);
      if (href) navigate(href);
    });
  }
}

// The pipeline's least-squares line ({x: [lo, hi], y: [lo, hi]}) as a
// dashed trace that sits behind the points; nothing if there isn't one.
function trendTrace(trend) {
  if (!trend) return [];
  const color = getComputedStyle(document.documentElement).getPropertyValue("--pico-muted-color").trim() || "#888";
  return [{ type: "scatter", mode: "lines", x: trend.x, y: trend.y, name: "Trend", showlegend: false, hoverinfo: "skip", line: { dash: "dash", color, width: 2 } }];
}

// An axis range that hugs the values (bar averages sit close together, so
// starting at 0, or even at the low end of the color scale, flattens them).
function tightRange(values, pad = 4) {
  const v = values.filter((x) => x !== null && x !== undefined);
  if (!v.length) return [AXIS_MIN, SCALE.max];
  const step = 5;
  return [
    Math.max(SCALE.min, Math.floor((Math.min(...v) - pad) / step) * step),
    Math.min(SCALE.max, Math.ceil((Math.max(...v) + pad) / step) * step),
  ];
}

const RYG = [[0, "#c8453b"], [0.5, "#e8c547"], [1, "#2e9d5b"]];
// Score histograms (the pipeline's bands: {lo, hi, count}), each bar colored
// by its band's score. Charts drawn side by side share a range, from the
// lowest band any of them uses up to the top of the scale.
function histRange(...hists) {
  const used = hists.flat().filter((b) => b.count);
  return used.length ? [Math.min(...used.map((b) => b.lo)), SCALE.max + 1] : [AXIS_MIN, SCALE.max + 1];
}
function scoreHistogram(id, bins, range = histRange(bins)) {
  const shownBins = bins.filter((b) => b.lo >= range[0]);
  const mid = (b) => (b.lo + b.hi + 1) / 2;
  plot(id, [{
    type: "bar", x: shownBins.map(mid), y: shownBins.map((b) => b.count), width: shownBins.map((b) => b.hi + 1 - b.lo),
    customdata: shownBins.map((b) => `${b.lo}–${b.hi}`),
    hovertemplate: "%{customdata}: %{y}<extra></extra>",
    marker: { color: shownBins.map(mid), colorscale: RYG, cmin: CMIN, cmax: CMAX, line: { color: cardSurface(), width: 1 } },
  }], { xaxis: { range, dtick: 10 }, yaxis: { rangemode: "tozero" }, bargap: 0 });
}

// ---------------------------------------------------------------------------
// Genres
// ---------------------------------------------------------------------------

// Categorical palette (validated for color-vision deficiency), light and dark
// steps of the same hues; slots 9-10 (raspberry, ochre) let ten genres be
// named. Common genres keep a fixed hue so a genre is the same color on
// every chart; "Other" is gray.
const SERIES = {
  light: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647", "#ad1457", "#a86b1f"],
  dark: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263", "#c2185b", "#b07d36"],
};
const GENRE_SLOT = { "Alternative Rock": 0, "Hip Hop": 1, "Rock": 2, "Pop": 3, "R&B / Soul / Funk": 4, "Metal": 5, "Indie Rock": 6, "Punk / Post-Punk / Hardcore": 7 };
// An explicit choice (the toggle, saved in localStorage) wins over the system setting.
const isDark = () => {
  const t = document.documentElement.dataset.theme;
  return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
};
let GENRE_COLORS = {};

function assignGenreColors(genres) {
  const palette = isDark() ? SERIES.dark : SERIES.light;
  const used = new Set();
  GENRE_COLORS = { Other: isDark() ? "#6b6b6b" : "#a3a3a3", Unknown: isDark() ? "#6b6b6b" : "#a3a3a3" };
  const named = genres.filter((g) => g !== "Other");
  named.forEach((g) => {
    const slot = GENRE_SLOT[g];
    if (slot !== undefined && !used.has(slot)) { GENRE_COLORS[g] = palette[slot]; used.add(slot); }
  });
  named.forEach((g) => {
    if (GENRE_COLORS[g]) return;
    const slot = palette.findIndex((_, i) => !used.has(i));
    GENRE_COLORS[g] = palette[slot] ?? GENRE_COLORS.Other;
    used.add(slot);
  });
}

function genreTag(g) {
  const bucket = DATA.genres?.chart_genres.includes(g) ? g : "Other";
  const inner = `<span class="swatch" style="background:${GENRE_COLORS[bucket] || GENRE_COLORS.Other}"></span>${esc(g)}`;
  const href = genreHref(g);
  return href ? `<a class="tag" href="${href}">${inner}</a>` : `<span class="tag">${inner}</span>`;
}
