// Frontend smoke test: serves public/ with the sample sheet (scripts/preview.py,
// which has the same single-page fallback as the real site), opens every page
// in headless Chromium, and fails on any script error, any failed request to
// the site itself, a page that doesn't render, an in-app link that leads
// nowhere, or an old "/#page" link that doesn't move to its path.
//
//     npm install --no-save playwright && npx playwright install chromium
//     node tests/smoke/smoke.mjs
//
// Pico and Plotly load from their CDNs, so this needs the network.
import { spawn } from "node:child_process";
import { chromium } from "playwright";

const PORT = 8765;
const BASE = `http://127.0.0.1:${PORT}`;
const PAGES = ["/", "/albums", "/predict", "/listeners", "/stats", "/stats/genres", "/stats/tracks", "/stats/world", "/stats/revisits"];

const server = spawn("python", ["scripts/preview.py", "tests/smoke/sheet.csv", "--port", String(PORT)], { stdio: "ignore" });
const failures = [];
const fail = (msg) => failures.push(msg);

async function serverUp() {
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(`${BASE}/api/club-data`)).ok) return; } catch { /* not listening yet */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("preview server didn't start");
}

let browser;
try {
  await serverUp();
  const data = await (await fetch(`${BASE}/api/club-data`)).json();
  browser = await chromium.launch();
  const page = await browser.newPage();
  // Offline: SMOKE_CDN_DIR=<a node_modules with @picocss/pico and plotly.js-dist-min>.
  if (process.env.SMOKE_CDN_DIR) {
    await page.route("https://cdn.jsdelivr.net/npm/**", (r) => {
      const m = /\/npm\/((?:@[^/]+\/)?[^/@]+)@[^/]+\/(.+)$/.exec(new URL(r.request().url()).pathname);
      return m ? r.fulfill({ path: `${process.env.SMOKE_CDN_DIR}/${m[1]}/${m[2]}` }) : r.abort();
    });
  }
  let at = "";
  page.on("pageerror", (e) => fail(`${at}: uncaught ${e.message}`));
  page.on("console", (m) => {
    // Failed requests are checked below, where the URL is known.
    if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) fail(`${at}: console error: ${m.text()}`);
  });
  page.on("response", (r) => {
    const u = new URL(r.url());
    // The preview has no album art (404 by design); everything else of ours must load.
    if (u.origin === BASE && r.status() >= 400 && u.pathname !== "/api/album-art") fail(`${at}: ${r.status()} for ${u.pathname}`);
  });
  page.on("requestfailed", (r) => { if (new URL(r.url()).origin === BASE) fail(`${at}: request failed: ${r.url()}`); });

  // The page shown, once the app has drawn it ("" if none, or still loading).
  const shown = async () => {
    await page.waitForFunction(() => !document.querySelector("#status"), null, { timeout: 15000 }).catch(() => {});
    return page.evaluate(() => {
      const s = [...document.querySelectorAll("main > section.page")].find((x) => !x.hidden);
      return s && s.innerText.trim().length > 20 ? s.id : "";
    });
  };
  const open = async (path) => {
    at = path;
    await page.goto(BASE + path);
    return shown();
  };

  const album = data.albums.find((a) => a.count > 0).album_id;
  const listener = data.listeners[0];
  const links = new Set();
  for (const path of [...PAGES, `/listeners/${listener.toUpperCase()}`, `/album/${album}`]) {
    if (!(await open(path))) fail(`${path}: nothing rendered`);
    for (const href of await page.$$eval("a[href^='/']", (as) => as.map((a) => a.getAttribute("href")))) links.add(href.split("#")[0]);
  }

  at = "/validate";
  await page.goto(BASE + "/validate");
  await page.waitForFunction(() => !document.querySelector("[aria-busy=true]"), null, { timeout: 15000 }).catch(() => {});
  if (!(await page.evaluate(() => document.querySelector("main")?.innerText.trim().length > 20))) fail("/validate: nothing rendered");

  // Every in-app link renders a page when opened directly.
  for (const href of links) {
    if (href === "/validate" || href.startsWith("/api/")) continue;
    if (!(await open(href))) fail(`link ${href}: nothing rendered`);
  }

  // Links from before paths move to the path.
  for (const [old, path, id] of [["/#genres", "/stats/genres", "genres"], [`/#album/${album}`, `/album/${album}`, "album"]]) {
    const got = await open(old);
    if (new URL(page.url()).pathname !== path || got !== id) fail(`${old}: went to ${page.url()} showing "${got}", not ${path}`);
  }

  // Clicking a tab switches pages without a reload, and Back returns.
  await open("/");
  at = "click /albums";
  await page.click("#tabs a[href='/albums']");
  if ((await shown()) !== "albums") fail("clicking the Albums tab didn't show Albums");
  await page.goBack();
  if ((await shown()) !== "overview") fail("Back from Albums didn't show the Overview");

  console.log(`Checked ${PAGES.length + 3} pages and ${links.size} links.`);
} catch (err) {
  fail(`smoke test crashed: ${err.stack || err}`);
} finally {
  await browser?.close();
  server.kill();
}

const problems = [...new Set(failures)];
if (problems.length) {
  console.error(`${problems.length} problem(s):\n` + problems.map((f) => `  - ${f}`).join("\n"));
  process.exit(1);
}
console.log("Smoke test passed.");
