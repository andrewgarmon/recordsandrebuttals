// Helpers for the Discord workflows (.github/workflows/discord-*.yml).
// Node 20+, no dependencies. The state format and buttons are shared with the
// Discord Worker through discord-bot/src/shared.js.

import { NO_MENTIONS, clip, comment, disabled, parseState, withState } from "../../discord-bot/src/shared.js";

export * from "../../discord-bot/src/shared.js";

const REPO = process.env.GITHUB_REPOSITORY;

// Check names to wait for when the repo has no ruleset listing them
// (discord-bot/protect-main.sh makes one). Workers Builds is always waited
// for, because the preview URL comes from its check.
export const DEFAULT_REQUIRED = ["test (3.11)", "test (3.12)", "test (3.13)", "worker-bundle", "smoke", "discord-bot"];
export const WORKERS_BUILDS = /^Workers Builds: /;
const OK = new Set(["success", "skipped", "neutral"]);

export async function gh(path, { method = "GET", body, token = process.env.GITHUB_TOKEN, raw = false, allowError = false } = {}) {
  const url = path.startsWith("https://") ? path : `https://api.github.com/repos/${REPO}${path}`;
  const res = await fetch(url, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "recordsandrebuttals-discord-workflow",
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  if (!res.ok) {
    if (allowError) return null;
    throw new Error(`GitHub ${method} ${path}: ${res.status} ${text.slice(0, 300)}`);
  }
  if (raw) return text;
  return text ? JSON.parse(text) : null;
}

export async function ghAll(path) {
  const out = [];
  for (let page = 1; ; page++) {
    const sep = path.includes("?") ? "&" : "?";
    const data = await gh(`${path}${sep}per_page=100&page=${page}`);
    const items = Array.isArray(data) ? data : data.check_runs || [];
    out.push(...items);
    if (items.length < 100) return out;
  }
}

export async function discord(method, path, body) {
  const res = await fetch(`https://discord.com/api/v10${path}`, {
    method,
    headers: {
      Authorization: `Bot ${process.env.DISCORD_BOT_TOKEN}`,
      "Content-Type": "application/json",
      "User-Agent": "DiscordBot (https://github.com/andrewgarmon/recordsandrebuttals, 1)",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`Discord ${method} ${path}: ${res.status} ${text.slice(0, 300)}`);
  return text ? JSON.parse(text) : null;
}

export function post(state, content, components) {
  return discord("POST", `/channels/${state.thread_id}/messages`, {
    content: clip(content),
    components: components || [],
    allowed_mentions: NO_MENTIONS,
  });
}

// Switches off the buttons on the last message we posted with buttons, so only
// the newest set can be clicked.
export async function retireButtons(state) {
  if (!state.buttons_message_id) return;
  try {
    const msg = await discord("GET", `/channels/${state.thread_id}/messages/${state.buttons_message_id}`);
    await discord("PATCH", `/channels/${state.thread_id}/messages/${msg.id}`, { components: disabled(msg.components) });
  } catch (err) {
    console.warn(`Couldn't switch off old buttons: ${err.message}`);
  }
}

export async function loadIssue(number) {
  const issue = await gh(`/issues/${number}`);
  return { issue, state: parseState(issue.body) };
}

// Re-reads the issue and merges `patch` into its state. The workflows that do
// this share a concurrency group per issue, so there is no lost update.
export async function saveState(number, patch) {
  const { issue, state } = await loadIssue(number);
  const next = { ...state, ...patch };
  await gh(`/issues/${number}`, { method: "PATCH", body: { body: withState(issue.body, next) } });
  return next;
}

export function addComment(number, kind, heading, text) {
  return gh(`/issues/${number}/comments`, { method: "POST", body: { body: comment(kind, heading, text) } });
}

export async function openPullFor(branch) {
  const owner = REPO.split("/")[0];
  const pulls = await gh(`/pulls?state=open&head=${encodeURIComponent(`${owner}:${branch}`)}`);
  return pulls[0] || null;
}

export function dispatch(issue, kind) {
  return gh("/dispatches", { method: "POST", body: { event_type: "discord-claude", client_payload: { issue, kind } } });
}

export async function requiredChecks() {
  const rules = (await gh("/rules/branches/main", { allowError: true })) || [];
  const names = rules
    .filter((r) => r.type === "required_status_checks")
    .flatMap((r) => r.parameters?.required_status_checks || [])
    .map((c) => c.context);
  return names.length ? [...new Set(names)] : DEFAULT_REQUIRED;
}

// Where the checks on one commit stand. A check that ran more than once (CI
// runs on both push and pull_request) counts only if every run of it passed.
export function evaluateChecks(runs, required) {
  const pending = [];
  const failed = [];
  const wanted = [...required.filter((n) => !WORKERS_BUILDS.test(n))];
  const groups = wanted.map((name) => [name, runs.filter((r) => r.name === name)]);
  groups.push(["Workers Builds", runs.filter((r) => WORKERS_BUILDS.test(r.name))]);
  for (const [name, matches] of groups) {
    if (!matches.length || matches.some((r) => r.status !== "completed")) pending.push(name);
    else if (matches.some((r) => !OK.has(r.conclusion))) failed.push(...matches.filter((r) => !OK.has(r.conclusion)));
  }
  return { pending, failed };
}

// Workers Builds' check links to the build in the dashboard:
//   https://dash.cloudflare.com/<acct>/workers/services/view/<worker>/production/previews/<alias>/builds/<id>
// and the preview lives at https://<alias>-<worker>.<subdomain>.workers.dev.
export function previewUrlFromCheck(run, subdomain) {
  const m = /\/services\/view\/([^/]+)\/[^/]+\/previews\/([^/]+)\/builds\//.exec(run?.details_url || "");
  if (!m || !subdomain) return null;
  return `https://${m[2]}-${m[1]}.${subdomain}.workers.dev`;
}

// Fallback when the check's link doesn't name the preview: Cloudflare's branch
// alias (same rule as .github/workflows/preview-link.yml).
export function previewUrlFromBranch(branch, worker, subdomain) {
  const alias = branch
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .slice(0, 63 - `-${worker}`.length)
    .replace(/^-+|-+$/g, "");
  return `https://${alias}-${worker}.${subdomain}.workers.dev`;
}

export function runUrl() {
  const { GITHUB_SERVER_URL: s, GITHUB_REPOSITORY: r, GITHUB_RUN_ID: id } = process.env;
  return `${s}/${r}/actions/runs/${id}`;
}

export function setOutput(name, value) {
  if (!process.env.GITHUB_OUTPUT) return console.log(`${name}=${value}`);
  const delim = `EOF_${Math.random().toString(36).slice(2)}`;
  return import("node:fs").then((fs) => fs.appendFileSync(process.env.GITHUB_OUTPUT, `${name}<<${delim}\n${value}\n${delim}\n`));
}

export function intArg(value, what) {
  const n = Number(value);
  if (!Number.isInteger(n) || n <= 0) throw new Error(`bad ${what}: ${value}`);
  return n;
}
