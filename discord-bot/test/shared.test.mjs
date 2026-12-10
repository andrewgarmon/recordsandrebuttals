import { test } from "node:test";
import assert from "node:assert/strict";
import {
  disabled,
  isProtected,
  issueFromBranch,
  newIssueBody,
  parseCustomId,
  parseState,
  reviewButtons,
  withState,
} from "../src/shared.js";
import { evaluateChecks, previewUrlFromBranch, previewUrlFromCheck } from "../../.github/discord/lib.mjs";

test("state survives a round trip, even with text that tries to close the comment", () => {
  const state = { v: 1, thread_id: "1", requester: "x --> <!-- discord-bot-state", request: "a\n-->\nb" };
  const body = newIssueBody(state);
  assert.deepEqual(parseState(body), state);
  const next = withState(body, { ...state, pr: 7 });
  assert.equal(parseState(next).pr, 7);
  assert.equal(next.match(/discord-bot-state\n/g).length, 1);
});

test("custom ids parse strictly", () => {
  const sha = "a".repeat(40);
  assert.deepEqual(parseCustomId(`ship:12:34:${sha}`), { action: "ship", issue: 12, pr: 34, sha });
  assert.equal(parseCustomId("ship:12:34:abc"), null);
  assert.deepEqual(parseCustomId("changes:5"), { action: "changes", issue: 5 });
  assert.equal(parseCustomId("changes:-1"), null);
  assert.equal(parseCustomId("rm:5"), null);
  for (const row of reviewButtons(12, 34, sha, "https://x")) {
    for (const b of row.components) assert.ok(!b.custom_id || b.custom_id.length <= 100);
  }
});

test("disabled() switches off buttons but keeps links", () => {
  const rows = disabled(reviewButtons(1, 2, "b".repeat(40), "https://p"));
  const [ship, changes, link] = rows[0].components;
  assert.equal(ship.disabled, true);
  assert.equal(changes.disabled, true);
  assert.equal(link.disabled, undefined);
});

test("protected paths", () => {
  for (const p of [".github/workflows/ci.yml", "discord-bot/src/index.js", "CLAUDE.md", "wrangler.jsonc", "scripts/cf-build.sh"]) {
    assert.ok(isProtected(p), p);
  }
  for (const p of ["public/js/albums.js", "pipeline/core.py", "docs/CLAUDE.md", "README.md"]) assert.ok(!isProtected(p), p);
});

test("branch names", () => {
  assert.equal(issueFromBranch("discord/issue-42"), 42);
  assert.equal(issueFromBranch("discord/issue-42x"), null);
  assert.equal(issueFromBranch("main"), null);
});

const run = (name, status, conclusion, extra = {}) => ({ name, status, conclusion, ...extra });

test("checks: waits for every required check and for Workers Builds", () => {
  const req = ["test", "smoke"];
  assert.deepEqual(evaluateChecks([run("test", "completed", "success")], req).pending, ["smoke", "Workers Builds"]);
  const all = [run("test", "completed", "success"), run("smoke", "completed", "success"), run("Workers Builds: x", "completed", "success")];
  assert.deepEqual(evaluateChecks(all, req), { pending: [], failed: [] });
  // CI runs twice (push + pull_request): both must pass.
  const twice = [...all, run("test", "completed", "failure")];
  assert.equal(evaluateChecks(twice, req).failed.length, 1);
  assert.deepEqual(evaluateChecks([...all, run("test", "in_progress", null)], req).pending, ["test"]);
});

test("preview URL comes from the Workers Builds check", () => {
  const cf = {
    details_url:
      "https://dash.cloudflare.com/6f69/workers/services/view/recordsandrebuttals/production/previews/discord-issue-12/builds/e2a2",
  };
  assert.equal(previewUrlFromCheck(cf, "andrew-garmon"), "https://discord-issue-12-recordsandrebuttals.andrew-garmon.workers.dev");
  assert.equal(previewUrlFromCheck({ details_url: "https://dash.cloudflare.com/x/production/builds/1" }, "s"), null);
  assert.equal(
    previewUrlFromBranch("discord/issue-12", "recordsandrebuttals", "andrew-garmon"),
    "https://discord-issue-12-recordsandrebuttals.andrew-garmon.workers.dev",
  );
});
