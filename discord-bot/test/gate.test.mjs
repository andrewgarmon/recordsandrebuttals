// gate.mjs against a fake GitHub and Discord.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

process.env.GITHUB_REPOSITORY = "o/r";
process.env.WORKERS_SUBDOMAIN = "sub";
const { gate } = await import("../../.github/discord/gate.mjs");
const { parseState, withState } = await import("../src/shared.js");

const sha = "e".repeat(40);
let calls, issueBody, runs;
const ok = (name, extra = {}) => ({ name, status: "completed", conclusion: "success", ...extra });
const cf = ok("Workers Builds: recordsandrebuttals", {
  details_url: "https://dash.cloudflare.com/a/workers/services/view/recordsandrebuttals/production/previews/discord-issue-9/builds/b",
});

beforeEach(() => {
  calls = [];
  issueBody = withState("body", { v: 1, thread_id: "th", requester: "Sam", request: "x", round: 1, preview_path: "/albums" });
  runs = [];
  globalThis.fetch = async (url, init = {}) => {
    const method = init.method || "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    url = String(url);
    calls.push({ method, url, body });
    let out = {};
    if (url.endsWith("/issues/9") && method === "GET") out = { state: "open", body: issueBody };
    else if (url.endsWith("/issues/9") && method === "PATCH") issueBody = body.body;
    else if (url.includes("/pulls?state=open")) out = [{ number: 4, head: { sha }, html_url: "https://gh/pr/4" }];
    else if (url.includes("/check-runs")) out = { check_runs: runs };
    else if (url.endsWith("/rules/branches/main")) out = [{ type: "required_status_checks", parameters: { required_status_checks: [{ context: "test" }] } }];
    else if (url.includes("/actions/jobs/")) return new Response("line1\nAssertionError: boom", { status: 200 });
    else if (url.includes("/channels/th/messages") && method === "POST") out = { id: "msg-new" };
    return new Response(JSON.stringify(out), { status: 200 });
  };
});

const posts = () => calls.filter((c) => c.method === "POST" && c.url.includes("/channels/th/messages"));

test("waits while a required check is still running", async () => {
  runs = [ok("test"), { ...cf, status: "in_progress", conclusion: null }];
  await gate(9);
  assert.equal(posts().length, 0);
});

test("posts the preview with ship buttons once, when everything passed", async () => {
  runs = [ok("test"), cf];
  await gate(9);
  const [p] = posts();
  assert.match(p.body.content, /https:\/\/discord-issue-9-recordsandrebuttals\.sub\.workers\.dev\/albums/);
  assert.equal(p.body.components[0].components[0].custom_id, `ship:9:4:${sha}`);
  assert.equal(parseState(issueBody).handled_sha, sha);
  assert.equal(parseState(issueBody).green_sha, sha);
  assert.equal(p.body.components[0].components[1].custom_id, "reply:9");
  await gate(9); // a later check event for the same commit
  assert.equal(posts().length, 1);
});

test("a failure gets one fix attempt per round, then a plain-English message", async () => {
  runs = [ok("test", { conclusion: "failure", details_url: "https://github.com/o/r/actions/runs/1/job/77" }), cf];
  await gate(9);
  assert.deepEqual(calls.find((c) => c.url.endsWith("/dispatches")).body.client_payload, { issue: 9, kind: "fix" });
  assert.match(calls.find((c) => c.url.endsWith("/issues/9/comments")).body.body, /AssertionError: boom/);

  calls = [];
  await gate(9, { force: true }); // the fix failed too
  assert.ok(!calls.some((c) => c.url.endsWith("/dispatches")));
  assert.match(posts()[0].body.content, /couldn't get this change to pass/);
  assert.deepEqual(posts()[0].body.components[0].components.map((b) => b.custom_id), ["reply:9"]);
});
