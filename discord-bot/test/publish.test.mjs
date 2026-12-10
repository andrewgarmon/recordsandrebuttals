// publish.mjs against a fake GitHub and Discord. It runs on import, so each
// test imports a fresh copy.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { parseState, withState } from "../src/shared.js";

const sha = "f".repeat(40);
let calls, issueBody, openPulls, n = 0;

beforeEach(() => {
  calls = [];
  openPulls = [];
  issueBody = withState("body", { v: 1, thread_id: "th", requester: "Sam", request: "x", round: 1 });
  Object.assign(process.env, { GITHUB_REPOSITORY: "o/r", ISSUE: "9", KIND: "reply", PUSHED: "false" });
  globalThis.fetch = async (url, init = {}) => {
    const method = init.method || "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    url = String(url);
    calls.push({ method, url, body });
    let out = {};
    if (url.endsWith("/issues/9") && method === "GET") out = { state: "open", title: "Discord: x", body: issueBody };
    else if (url.endsWith("/issues/9") && method === "PATCH") issueBody = body.body;
    else if (url.includes("/pulls?state=open")) out = openPulls;
    else if (url.endsWith("/repos/o/r/pulls") && method === "POST") out = { number: 4, head: { sha } };
    else if (url.includes("/channels/th/messages") && method === "POST") out = { id: "m" };
    return new Response(JSON.stringify(out), { status: 200 });
  };
});

const run = (result) => {
  process.env.RESULT = JSON.stringify(result);
  return import(`../../.github/discord/publish.mjs?run=${n++}`);
};
const posted = () => calls.find((c) => c.method === "POST" && c.url.includes("/channels/th/messages")).body;

test("a plain answer is posted with just a Reply button", async () => {
  await run({ reply: "Yes, that's doable: it would list every album.", preview_path: "/" });
  const p = posted();
  assert.match(p.content, /that's doable/);
  assert.deepEqual(p.components[0].components.map((b) => b.custom_id), ["reply:9"]);
  assert.equal(parseState(issueBody).round, 2);
  assert.ok(!calls.some((c) => c.url.endsWith("/repos/o/r/pulls")));
});

test("a change opens the PR and says a preview is coming", async () => {
  process.env.PUSHED = "true";
  await run({ reply: "Done: there's a new Albums page.", preview_path: "/albums" });
  assert.ok(calls.some((c) => c.method === "POST" && c.url.endsWith("/repos/o/r/pulls")));
  assert.match(posted().content, /Building a preview/);
  const state = parseState(issueBody);
  assert.equal(state.pr, 4);
  assert.equal(state.preview_path, "/albums");
});

test("talking after a passing preview keeps Ship it on offer", async () => {
  openPulls = [{ number: 4, head: { sha } }];
  issueBody = withState("body", { v: 1, thread_id: "th", requester: "Sam", request: "x", round: 1, green_sha: sha, preview_url: "https://p" });
  await run({ reply: "It sorts by score, highest first.", preview_path: "/" });
  assert.deepEqual(posted().components[0].components.map((b) => b.custom_id || b.url), [`ship:9:4:${sha}`, "reply:9", "https://p"]);
});
